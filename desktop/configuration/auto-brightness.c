/* Ambient-light auto-brightness for omarchy-a.
 *
 * Uses the ALS curve, smoothing, hysteresis, ramp and manual pause policy tested
 * on the iPad 5. Reads generic IIO lux or iio-sensor-proxy; no board calibration
 * is embedded. Off by default. omarchy-auto-brightness on|off|toggle|enabled|status
 * controls it; --list and --probe [seconds] diagnose without backlight writes.
 * A board profile (a .conf file in /usr/share/omarchy/auto-brightness, chosen
 * by the device tree's compatible) gives a panel its own defaults; the user's
 * ~/.config/omarchy/als-brightness.conf (same keys) overrides both.
 * The power daemon serializes automatic brightness with screen-off/sleep/wake.
 */

#define _XOPEN_SOURCE 700
#define _DEFAULT_SOURCE

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <limits.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#ifdef __linux__
#include <sys/inotify.h>
#include <sys/syscall.h>
#endif
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define IIO_ROOT       "/sys/bus/iio/devices"
#define BACKLIGHT_ROOT "/sys/class/backlight"
#define IDLE_TICK_SECS 1.0
#define RAMP_TICK_SECS (1.0 / 30.0)
#define RAMP_GAMMA     2.2
#define RAMP_MIN_SECS  0.3
#define RAMP_MAX_SECS  3.0
#define HOLD_SETTLE    1.0
#define DEFAULT_CURVE  "0:15, 5:25, 20:38, 80:58, 250:78, 700:94, 1500:100"
#define PROFILE_DIR    "/usr/share/omarchy/auto-brightness"
#define COMPATIBLE_FILE "/sys/firmware/devicetree/base/compatible"
#define MAX_CURVE_PTS  64
#define MAX_WINDOW     16

static const char *USAGE_DOC =
	"Ambient-light auto-brightness for omarchy-a.\n"
	"\n"
	"Uses the ALS curve, smoothing, hysteresis, ramp and manual pause policy tested\n"
	"on the iPad 5. Reads generic IIO lux or iio-sensor-proxy; no board calibration\n"
	"is embedded. Off by default. omarchy-auto-brightness on|off|toggle|enabled|status\n"
	"controls it; --list and --probe [seconds] diagnose without backlight writes.\n"
	"Configuration: a board profile from /usr/share/omarchy/auto-brightness, chosen\n"
	"by the device tree's compatible, then ~/.config/omarchy/als-brightness.conf.\n"
	"The power daemon serializes automatic brightness with screen-off/sleep/wake.";

static volatile sig_atomic_t g_stop = 0;
static volatile sig_atomic_t g_reload = 0;
static int g_sig_pipe[2] = { -1, -1 };
static bool g_force_enabled = false;

static void notify_sig_pipe(void)
{
	if (g_sig_pipe[1] >= 0) {
		char b = 1;
		ssize_t r = write(g_sig_pipe[1], &b, 1);
		(void)r;
	}
}

static void handle_stop(int sig)
{
	int saved = errno;
	(void)sig;
	g_stop = 1;
	notify_sig_pipe();
	errno = saved;
}

static void handle_reload(int sig)
{
	int saved = errno;
	(void)sig;
	g_reload = 1;
	notify_sig_pipe();
	errno = saved;
}

static void sig_pipe_init(void)
{
	if (pipe(g_sig_pipe) != 0) {
		g_sig_pipe[0] = g_sig_pipe[1] = -1;
		return;
	}
	for (int i = 0; i < 2; i++) {
		int fl = fcntl(g_sig_pipe[i], F_GETFL, 0);
		if (fl >= 0)
			fcntl(g_sig_pipe[i], F_SETFL, fl | O_NONBLOCK);
		int fdfl = fcntl(g_sig_pipe[i], F_GETFD, 0);
		if (fdfl >= 0)
			fcntl(g_sig_pipe[i], F_SETFD, fdfl | FD_CLOEXEC);
	}
}

static void sig_pipe_drain(void)
{
	if (g_sig_pipe[0] < 0)
		return;
	char buf[64];
	while (read(g_sig_pipe[0], buf, sizeof(buf)) > 0)
		;
}

static void sig_pipe_close(void)
{
	/* Close write end first (and stop writing) before closing read end so a
	 * late handled signal cannot trigger SIGPIPE during shutdown. */
	int wr = g_sig_pipe[1];
	g_sig_pipe[1] = -1;
	if (wr >= 0)
		close(wr);
	int rd = g_sig_pipe[0];
	g_sig_pipe[0] = -1;
	if (rd >= 0)
		close(rd);
}

static void log_msg(const char *fmt, ...)
{
	va_list ap;
	fprintf(stderr, "omarchy-auto-brightness: ");
	va_start(ap, fmt);
	vfprintf(stderr, fmt, ap);
	va_end(ap);
	fputc('\n', stderr);
	fflush(stderr);
}

static double monotonic_now(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		return 0.0;
	return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static double realtime_now(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_REALTIME, &ts) != 0)
		return 0.0;
	return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static void sleep_secs(double secs)
{
	if (secs <= 0.0)
		return;
	struct timespec ts;
	ts.tv_sec = (time_t)secs;
	ts.tv_nsec = (long)((secs - (double)ts.tv_sec) * 1e9);
	if (ts.tv_nsec < 0)
		ts.tv_nsec = 0;
	if (ts.tv_nsec >= 1000000000L) {
		ts.tv_sec++;
		ts.tv_nsec -= 1000000000L;
	}
	nanosleep(&ts, NULL);
}

static char *trim_ws(char *s)
{
	while (*s && isspace((unsigned char)*s))
		s++;
	size_t n = strlen(s);
	while (n > 0 && isspace((unsigned char)s[n - 1]))
		s[--n] = '\0';
	return s;
}

static void mkdir_p(const char *dir)
{
	char tmp[PATH_MAX];
	size_t len = strlen(dir);
	if (len == 0 || len >= sizeof(tmp))
		return;
	memcpy(tmp, dir, len + 1);
	for (char *p = tmp + 1; *p; p++) {
		if (*p == '/') {
			*p = '\0';
			mkdir(tmp, 0755);
			*p = '/';
		}
	}
	mkdir(tmp, 0755);
}

/* --------------------------------------------------------------------------
 * Configuration and state
 * -------------------------------------------------------------------------- */

struct curve_point {
	double lux;
	double pct;
};

struct conf {
	char profile[PATH_MAX]; /* the board profile in use, or "" */
	bool enabled;
	char backlight[128];
	char curve[512];
	struct curve_point curve_points[MAX_CURVE_PTS];
	int curve_count;
	double min_pct;
	double max_pct;
	double lux_scale;
	double smooth_secs;
	double smooth_up_secs;
	double hysteresis;
	double min_pct_step;
	double min_interval;
	double min_interval_up;
	double ramp_pct_per_s;
	double override_secs;
	double poll_hz;
};

static void get_config_home(char *out, size_t cap)
{
	const char *xdg = getenv("XDG_CONFIG_HOME");
	if (xdg && *xdg) {
		snprintf(out, cap, "%s", xdg);
	} else {
		const char *home = getenv("HOME");
		snprintf(out, cap, "%s/.config", home ? home : "");
	}
}

static void get_state_path(char *out, size_t cap)
{
	const char *xdg = getenv("XDG_STATE_HOME");
	if (xdg && *xdg) {
		snprintf(out, cap, "%s/omarchy/display", xdg);
	} else {
		const char *home = getenv("HOME");
		snprintf(out, cap, "%s/.local/state/omarchy/display", home ? home : "");
	}
}

static void get_status_path(char *out, size_t cap)
{
	const char *rt = getenv("XDG_RUNTIME_DIR");
	snprintf(out, cap, "%s/omarchy-auto-brightness.json", (rt && *rt) ? rt : "/tmp");
}

static int cmp_curve_point(const void *a, const void *b)
{
	const struct curve_point *pa = a;
	const struct curve_point *pb = b;
	if (pa->lux < pb->lux)
		return -1;
	if (pa->lux > pb->lux)
		return 1;
	if (pa->pct < pb->pct)
		return -1;
	if (pa->pct > pb->pct)
		return 1;
	return 0;
}

static bool parse_curve(const char *text, struct curve_point *pts, int *out_count)
{
	char copy[512];
	size_t n = strlen(text);
	if (n >= sizeof(copy))
		return false;
	memcpy(copy, text, n + 1);
	for (size_t i = 0; i < n; i++) {
		if (copy[i] == ';')
			copy[i] = ',';
	}

	int count = 0;
	char *p = copy;
	while (p) {
		char *comma = strchr(p, ',');
		if (comma)
			*comma = '\0';
		char *part = trim_ws(p);
		if (*part) {
			char *colon = strchr(part, ':');
			if (!colon || strchr(colon + 1, ':'))
				return false;
			*colon = '\0';
			char *s_lux = trim_ws(part);
			char *s_pct = trim_ws(colon + 1);
			char *e1 = NULL, *e2 = NULL;
			double lux = strtod(s_lux, &e1);
			double pct = strtod(s_pct, &e2);
			if (e1 == s_lux || *e1 != '\0' || !isfinite(lux) ||
			    e2 == s_pct || *e2 != '\0' || !isfinite(pct))
				return false;
			if (count >= MAX_CURVE_PTS)
				return false;
			pts[count].lux = lux;
			pts[count].pct = pct;
			count++;
		}
		p = comma ? comma + 1 : NULL;
	}

	if (count < 2)
		return false;
	qsort(pts, (size_t)count, sizeof(pts[0]), cmp_curve_point);
	for (int i = 1; i < count; i++) {
		if (pts[i].lux == pts[i - 1].lux)
			return false;
	}
	*out_count = count;
	return true;
}

static void conf_defaults(struct conf *c)
{
	memset(c, 0, sizeof(*c));
	c->enabled = false;
	c->backlight[0] = '\0';
	snprintf(c->curve, sizeof(c->curve), "%s", DEFAULT_CURVE);
	c->min_pct = 5.0;
	c->max_pct = 100.0;
	c->lux_scale = 1.0;
	c->smooth_secs = 3.0;
	c->smooth_up_secs = 0.4;
	c->hysteresis = 0.20;
	c->min_pct_step = 2.0;
	c->min_interval = 2.0;
	c->min_interval_up = 0.25;
	c->ramp_pct_per_s = 40.0;
	c->override_secs = 30.0;
	c->poll_hz = 4.0;
	parse_curve(DEFAULT_CURVE, c->curve_points, &c->curve_count);
}

/* Applies the key = value lines of PATH. A board profile names the boards it
 * is for in `compatible`; COMPATIBLE receives that list (NULL: the user's
 * file, where the key means nothing). False if PATH cannot be read. */
static bool conf_apply_file(struct conf *c, const char *path, char *compatible, size_t cap)
{
	FILE *f = fopen(path, "r");
	if (!f)
		return false;
	const char *name = compatible ? path : "als-brightness.conf";
	char line[1024];
	while (fgets(line, sizeof(line), f)) {
		char *hash = strchr(line, '#');
		if (hash)
			*hash = '\0';
		char *s = trim_ws(line);
		char *eq = strchr(s, '=');
		if (!eq)
			continue;
		*eq = '\0';
		char *key = trim_ws(s);
		char *val = trim_ws(eq + 1);

		if (strcmp(key, "compatible") == 0 && compatible) {
			snprintf(compatible, cap, "%s", val);
		} else if (strcmp(key, "enabled") == 0) {
			c->enabled = (strcasecmp(val, "on") == 0 ||
				      strcasecmp(val, "yes") == 0 ||
				      strcasecmp(val, "true") == 0 ||
				      strcmp(val, "1") == 0);
		} else if (strcmp(key, "backlight") == 0) {
			snprintf(c->backlight, sizeof(c->backlight), "%s", val);
		} else if (strcmp(key, "curve") == 0) {
			snprintf(c->curve, sizeof(c->curve), "%s", val);
		} else {
			double *target = NULL;
			if (strcmp(key, "min_pct") == 0) target = &c->min_pct;
			else if (strcmp(key, "max_pct") == 0) target = &c->max_pct;
			else if (strcmp(key, "lux_scale") == 0) target = &c->lux_scale;
			else if (strcmp(key, "smooth_secs") == 0) target = &c->smooth_secs;
			else if (strcmp(key, "smooth_up_secs") == 0) target = &c->smooth_up_secs;
			else if (strcmp(key, "hysteresis") == 0) target = &c->hysteresis;
			else if (strcmp(key, "min_pct_step") == 0) target = &c->min_pct_step;
			else if (strcmp(key, "min_interval") == 0) target = &c->min_interval;
			else if (strcmp(key, "min_interval_up") == 0) target = &c->min_interval_up;
			else if (strcmp(key, "ramp_pct_per_s") == 0) target = &c->ramp_pct_per_s;
			else if (strcmp(key, "override_secs") == 0) target = &c->override_secs;
			else if (strcmp(key, "poll_hz") == 0) target = &c->poll_hz;

			if (!target) {
				log_msg("%s: unknown key %s", name, key);
			} else {
				char *end = NULL;
				double v = strtod(val, &end);
				if (end == val || *end != '\0' || !isfinite(v))
					log_msg("%s: %s = %s: not a number", name, key, val);
				else
					*target = v;
			}
		}
	}
	fclose(f);
	return true;
}

/* Whether the space-separated LIST names WANTED (compatibles hold commas). */
static bool list_has(const char *list, const char *wanted)
{
	size_t n = strlen(wanted);
	const char *p = list;
	while (*p) {
		while (*p == ' ' || *p == '\t')
			p++;
		size_t len = strcspn(p, " \t");
		if (len == n && len > 0 && strncmp(p, wanted, n) == 0)
			return true;
		p += len;
	}
	return false;
}

/* The board profile for this device: the first of the device tree's
 * compatibles (most specific first) that a profile lists. */
static bool find_profile(char *out, size_t cap)
{
	const char *cpath = getenv("IPAD_ALS_COMPATIBLE_FILE");
	FILE *f = fopen((cpath && *cpath) ? cpath : COMPATIBLE_FILE, "r");
	if (!f)
		return false;
	char compat[1024];
	size_t n = fread(compat, 1, sizeof(compat) - 1, f);
	fclose(f);
	compat[n] = '\0';

	const char *dir = getenv("IPAD_ALS_PROFILE_DIR");
	char pattern[PATH_MAX];
	snprintf(pattern, sizeof(pattern), "%s/*.conf", (dir && *dir) ? dir : PROFILE_DIR);
	glob_t g;
	if (glob(pattern, 0, NULL, &g) != 0)
		return false;

	bool found = false;
	/* The property is NUL-separated strings. */
	for (size_t at = 0; at < n && !found; at += strlen(compat + at) + 1) {
		if (!compat[at])
			continue;
		for (size_t i = 0; i < g.gl_pathc && !found; i++) {
			struct conf scratch;
			memset(&scratch, 0, sizeof(scratch));
			char boards[512] = "";
			if (conf_apply_file(&scratch, g.gl_pathv[i], boards, sizeof(boards)) &&
			    list_has(boards, compat + at)) {
				snprintf(out, cap, "%s", g.gl_pathv[i]);
				found = true;
			}
		}
	}
	globfree(&g);
	return found;
}

static void load_conf(struct conf *c)
{
	conf_defaults(c);

	char profile[PATH_MAX];
	if (find_profile(profile, sizeof(profile))) {
		char boards[512];
		conf_apply_file(c, profile, boards, sizeof(boards));
		if (parse_curve(c->curve, c->curve_points, &c->curve_count)) {
			snprintf(c->profile, sizeof(c->profile), "%s", profile);
		} else {
			log_msg("%s: curve = %s: invalid; not using this profile", profile, c->curve);
			conf_defaults(c);
		}
	}
	/* What the user's file falls back to: the profile's, or the default. */
	char base_curve[sizeof(c->curve)];
	snprintf(base_curve, sizeof(base_curve), "%s", c->curve);

	char cfg_home[PATH_MAX];
	char path[PATH_MAX + 64];
	get_config_home(cfg_home, sizeof(cfg_home));
	snprintf(path, sizeof(path), "%s/omarchy/als-brightness.conf", cfg_home);
	conf_apply_file(c, path, NULL, 0);

	if (!parse_curve(c->curve, c->curve_points, &c->curve_count)) {
		log_msg("als-brightness.conf: curve = %s: invalid; using %s", c->curve,
			c->profile[0] ? "the board profile's" : "the default");
		snprintf(c->curve, sizeof(c->curve), "%s", base_curve);
		parse_curve(c->curve, c->curve_points, &c->curve_count);
	}
	if (c->min_pct < 0.0) c->min_pct = 0.0;
	if (c->min_pct > 100.0) c->min_pct = 100.0;
	if (c->max_pct < c->min_pct) c->max_pct = c->min_pct;
	if (c->max_pct > 100.0) c->max_pct = 100.0;
}

static bool is_ident_char(char c)
{
	return isalnum((unsigned char)c) || c == '_';
}

static bool read_state_value(const char *wanted_key, char *out, size_t cap)
{
	char path[PATH_MAX];
	get_state_path(path, sizeof(path));
	FILE *f = fopen(path, "r");
	if (!f)
		return false;

	bool found = false;
	char line[512];
	while (fgets(line, sizeof(line), f)) {
		char *p = line;
		while (*p && isspace((unsigned char)*p))
			p++;
		char *kstart = p;
		while (*p && is_ident_char(*p))
			p++;
		size_t klen = (size_t)(p - kstart);
		if (klen == 0)
			continue;
		while (*p && isspace((unsigned char)*p))
			p++;
		if (*p != '=')
			continue;
		p++;
		while (*p && isspace((unsigned char)*p))
			p++;
		char *vstart = p;
		while (*p && !isspace((unsigned char)*p))
			p++;
		size_t vlen = (size_t)(p - vstart);
		if (vlen == 0)
			continue;
		if (strlen(wanted_key) == klen && memcmp(kstart, wanted_key, klen) == 0) {
			if (vlen >= cap)
				vlen = cap - 1;
			memcpy(out, vstart, vlen);
			out[vlen] = '\0';
			found = true;
		}
	}
	fclose(f);
	return found;
}

static bool set_state_value(const char *key, const char *value)
{
	char path[PATH_MAX];
	get_state_path(path, sizeof(path));

	char dir[PATH_MAX];
	snprintf(dir, sizeof(dir), "%s", path);
	char *slash = strrchr(dir, '/');
	if (slash) {
		*slash = '\0';
		mkdir_p(dir);
	}

	char tmp[PATH_MAX + 32];
	snprintf(tmp, sizeof(tmp), "%s.%ld.tmp", path, (long)getpid());
	FILE *out = fopen(tmp, "w");
	if (!out)
		return false;

	size_t key_len = strlen(key);
	FILE *in = fopen(path, "r");
	if (in) {
		char line[512];
		while (fgets(line, sizeof(line), in)) {
			char *p = line;
			while (*p && isspace((unsigned char)*p))
				p++;
			if (strncmp(p, key, key_len) == 0) {
				char *q = p + key_len;
				while (*q && isspace((unsigned char)*q))
					q++;
				if (*q == '=')
					continue;
			}
			fputs(line, out);
			if (line[0] && line[strlen(line) - 1] != '\n')
				fputc('\n', out);
		}
		fclose(in);
	}

	fprintf(out, "%s=%s\n", key, value);
	if (fclose(out) != 0) {
		unlink(tmp);
		return false;
	}
	if (rename(tmp, path) != 0) {
		unlink(tmp);
		return false;
	}
	return true;
}

static bool is_enabled(const struct conf *c)
{
	if (g_force_enabled)
		return true;
	char val[64];
	if (read_state_value("auto_brightness", val, sizeof(val))) {
		if (strcmp(val, "on") == 0)
			return true;
		if (strcmp(val, "off") == 0)
			return false;
	}
	return c->enabled;
}

/* --------------------------------------------------------------------------
 * Pure policy math
 * -------------------------------------------------------------------------- */

static double curve_pct(const struct curve_point *pts, int count, double lux)
{
	if (lux <= pts[0].lux)
		return pts[0].pct;
	if (lux >= pts[count - 1].lux)
		return pts[count - 1].pct;
	for (int i = 0; i < count - 1; i++) {
		double x0 = pts[i].lux, y0 = pts[i].pct;
		double x1 = pts[i + 1].lux, y1 = pts[i + 1].pct;
		if (x0 <= lux && lux <= x1) {
			double a = log1p(x0), b = log1p(x1), v = log1p(lux);
			return y0 + (y1 - y0) * (v - a) / (b - a);
		}
	}
	return pts[count - 1].pct;
}

struct smoother {
	double tau;
	double tau_up;
	int window;
	double readings[MAX_WINDOW];
	int count;
	bool has_level;
	double level;
	double last_time;
};

static void smoother_init(struct smoother *s, double tau, int window, bool has_tau_up, double tau_up)
{
	memset(s, 0, sizeof(*s));
	s->tau = tau > 0.0 ? tau : 0.0;
	s->tau_up = has_tau_up ? (tau_up > 0.0 ? tau_up : 0.0) : s->tau;
	s->window = (window < 1) ? 1 : (window > MAX_WINDOW ? MAX_WINDOW : window);
}

static int cmp_double(const void *a, const void *b)
{
	double da = *(const double *)a;
	double db = *(const double *)b;
	return (da < db) ? -1 : (da > db ? 1 : 0);
}

static void smoother_feed(struct smoother *s, double lux, double now)
{
	if (lux < 0.0)
		lux = 0.0;
	if (s->count == s->window) {
		memmove(&s->readings[0], &s->readings[1],
			(size_t)(s->window - 1) * sizeof(s->readings[0]));
		s->readings[s->window - 1] = lux;
	} else {
		s->readings[s->count++] = lux;
	}

	double sorted[MAX_WINDOW];
	memcpy(sorted, s->readings, (size_t)s->count * sizeof(sorted[0]));
	qsort(sorted, (size_t)s->count, sizeof(sorted[0]), cmp_double);
	double med = (s->count % 2 == 1)
		? sorted[s->count / 2]
		: 0.5 * (sorted[s->count / 2 - 1] + sorted[s->count / 2]);

	double target = log1p(med);
	double tau = (s->has_level && target > s->level) ? s->tau_up : s->tau;
	if (!s->has_level || tau == 0.0) {
		s->level = target;
		s->has_level = true;
	} else {
		double dt = now - s->last_time;
		if (dt < 0.0)
			dt = 0.0;
		double alpha = 1.0 - exp(-dt / tau);
		s->level += alpha * (target - s->level);
	}
	s->last_time = now;
}

static double smoother_lux(const struct smoother *s)
{
	return expm1(s->level);
}

static bool smoother_is_settled(const struct smoother *s, double lux)
{
	if (lux < 0.0)
		lux = 0.0;
	if (!s->has_level || s->count < s->window)
		return false;
	for (int i = 0; i < s->count; i++) {
		if (fabs(s->readings[i] - lux) > 1e-6)
			return false;
	}
	return fabs(s->level - log1p(lux)) < 1e-3;
}

struct policy {
	const struct conf *conf;
	bool has_ref_level;
	double ref_level;
	double last_move;
};

static void policy_reset(struct policy *p)
{
	p->has_ref_level = false;
	p->ref_level = 0.0;
	p->last_move = -1e9;
}

static void policy_init(struct policy *p, const struct conf *c)
{
	p->conf = c;
	policy_reset(p);
}

static double policy_goal(const struct policy *p, double lux)
{
	double pct = curve_pct(p->conf->curve_points, p->conf->curve_count, lux);
	if (pct < p->conf->min_pct) pct = p->conf->min_pct;
	if (pct > p->conf->max_pct) pct = p->conf->max_pct;
	return pct;
}

static bool policy_decide(struct policy *p, double level, double lux,
			  double now, double current_pct, double *out_goal)
{
	double goal = policy_goal(p, lux);
	if (!p->has_ref_level) {
		if (fabs(goal - current_pct) < 1.0) {
			p->has_ref_level = true;
			p->ref_level = level;
			return false;
		}
	} else {
		/*
		 * Near the curve's ends the hysteresis and step gates would
		 * strand the screen short of them: in log lux, 0.6 lux and dark
		 * are 0.47 apart, inside a wide band, so a dark room kept the
		 * level of the last move (15-30 % on a 6.5 % floor). A goal
		 * within a point of either end takes a move of a point or more.
		 */
		double lo = policy_goal(p, 0.0);
		double hi = policy_goal(p, INFINITY);
		bool at_end = fabs(goal - lo) < 1.0 || fabs(goal - hi) < 1.0;
		if (at_end) {
			if (fabs(goal - current_pct) < 1.0)
				return false;
		} else {
			if (fabs(level - p->ref_level) < log1p(p->conf->hysteresis))
				return false;
			if (fabs(goal - current_pct) < p->conf->min_pct_step)
				return false;
		}
		double interval = (goal > current_pct)
			? p->conf->min_interval_up : p->conf->min_interval;
		if (now - p->last_move < interval)
			return false;
	}
	p->has_ref_level = true;
	p->ref_level = level;
	p->last_move = now;
	*out_goal = goal;
	return true;
}

/* --------------------------------------------------------------------------
 * Power daemon IPC & Backlight
 * -------------------------------------------------------------------------- */

static bool power_request(const char *request, char *reply, size_t cap)
{
	if (cap > 0)
		reply[0] = '\0';
	const char *path = getenv("IPAD_ALS_POWER_SOCKET");
	if (!path || !*path)
		path = "/run/omarchy-powerd.sock";

	struct sockaddr_un addr;
	memset(&addr, 0, sizeof(addr));
	addr.sun_family = AF_UNIX;
	if (strlen(path) >= sizeof(addr.sun_path))
		return false;
	memcpy(addr.sun_path, path, strlen(path) + 1);

	int fd = socket(AF_UNIX, SOCK_STREAM, 0);
	if (fd < 0)
		return false;

	struct timeval tv = { .tv_sec = 0, .tv_usec = 500000 };
	setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
	setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

	if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
		close(fd);
		return false;
	}

	char req_buf[256];
	int req_len = snprintf(req_buf, sizeof(req_buf), "%s\n", request);
	if (req_len <= 0 || (size_t)req_len >= sizeof(req_buf)) {
		close(fd);
		return false;
	}
	size_t off = 0;
	while (off < (size_t)req_len) {
		ssize_t n = send(fd, req_buf + off, (size_t)req_len - off, MSG_NOSIGNAL);
		if (n <= 0) {
			if (n < 0 && errno == EINTR)
				continue;
			close(fd);
			return false;
		}
		off += (size_t)n;
	}

	ssize_t n = recv(fd, reply, cap - 1, 0);
	close(fd);
	if (n <= 0)
		return false;
	reply[n] = '\0';
	char *trimmed = trim_ws(reply);
	if (trimmed != reply)
		memmove(reply, trimmed, strlen(trimmed) + 1);
	return true;
}

static bool has_powerd_hold(void)
{
	char reply[64];
	if (!power_request("als-state", reply, sizeof(reply)))
		return true;
	return strcmp(reply, "lit") != 0;
}

static bool read_number(const char *path, double *out)
{
	FILE *f = fopen(path, "r");
	if (!f)
		return false;
	char buf[128];
	size_t n = fread(buf, 1, sizeof(buf) - 1, f);
	fclose(f);
	buf[n] = '\0';
	char *s = trim_ws(buf);
	if (!*s)
		return false;
	char *end = NULL;
	double v = strtod(s, &end);
	if (end == s || *end != '\0' || !isfinite(v))
		return false;
	*out = v;
	return true;
}

static const char *backlight_root(void)
{
	const char *env = getenv("IPAD_ALS_BACKLIGHT_ROOT");
	return (env && *env) ? env : BACKLIGHT_ROOT;
}

static bool find_backlight(const char *wanted, char *out_name, size_t cap)
{
	const char *root = backlight_root();
	char path[PATH_MAX];
	if (wanted && *wanted) {
		snprintf(path, sizeof(path), "%s/%s/brightness", root, wanted);
		if (access(path, F_OK) == 0) {
			snprintf(out_name, cap, "%s", wanted);
			return true;
		}
		return false;
	}

	char pattern[PATH_MAX];
	snprintf(pattern, sizeof(pattern), "%s/*", root);
	glob_t g;
	bool found = false;
	if (glob(pattern, 0, NULL, &g) == 0) {
		for (size_t i = 0; i < g.gl_pathc; i++) {
			char bpath[PATH_MAX], mpath[PATH_MAX];
			snprintf(bpath, sizeof(bpath), "%s/brightness", g.gl_pathv[i]);
			snprintf(mpath, sizeof(mpath), "%s/max_brightness", g.gl_pathv[i]);
			if (access(bpath, F_OK) == 0 && access(mpath, F_OK) == 0) {
				const char *base = strrchr(g.gl_pathv[i], '/');
				snprintf(out_name, cap, "%s", base ? base + 1 : g.gl_pathv[i]);
				found = true;
				break;
			}
		}
	}
	globfree(&g);
	return found;
}

struct backlight {
	char name[128];
	char dir[PATH_MAX];
	int max;
	bool failed;
};

static void backlight_init(struct backlight *bl, const char *name)
{
	memset(bl, 0, sizeof(*bl));
	snprintf(bl->name, sizeof(bl->name), "%s", name);
	snprintf(bl->dir, sizeof(bl->dir), "%s/%s", backlight_root(), name);
	char mpath[PATH_MAX + 32];
	snprintf(mpath, sizeof(mpath), "%s/max_brightness", bl->dir);
	double m = 0.0;
	if (read_number(mpath, &m))
		bl->max = (int)m;
}

static bool backlight_read(const struct backlight *bl, int *out)
{
	char bpath[PATH_MAX + 32];
	snprintf(bpath, sizeof(bpath), "%s/brightness", bl->dir);
	double v = 0.0;
	if (!read_number(bpath, &v))
		return false;
	*out = (int)v;
	return true;
}

static double backlight_pct(const struct backlight *bl, int raw)
{
	return bl->max ? (100.0 * (double)raw / (double)bl->max) : 0.0;
}

static int backlight_raw_for(const struct backlight *bl, double pct)
{
	int v = (int)llround(pct * (double)bl->max / 100.0);
	if (v < 1) v = 1;
	if (v > bl->max) v = bl->max;
	return v;
}

static bool backlight_write(struct backlight *bl, int raw, bool has_expected, int expected)
{
	int current = 0;
	if (!backlight_read(bl, &current) || current <= 0 ||
	    (has_expected && current != expected))
		return false;

	char req[256];
	char reply[64];
	snprintf(req, sizeof(req), "brightness %s %d %d", bl->name, raw, current);
	bool got = power_request(req, reply, sizeof(reply));
	bool ok = got && strcmp(reply, "ok") == 0;
	if (!ok && !bl->failed && strcmp(reply, "held") != 0)
		log_msg("powerd brightness request failed: %s",
			(got && reply[0]) ? reply : "unavailable");
	bl->failed = !ok;
	return ok;
}

/* --------------------------------------------------------------------------
 * Subprocess capture & PATH lookup
 * -------------------------------------------------------------------------- */

static bool which_cmd(const char *cmd)
{
	if (!cmd || !*cmd)
		return false;
	if (strchr(cmd, '/'))
		return access(cmd, X_OK) == 0;
	const char *path_env = getenv("PATH");
	if (!path_env)
		return false;
	char copy[4096];
	snprintf(copy, sizeof(copy), "%s", path_env);
	char *p = copy;
	while (p) {
		char *colon = strchr(p, ':');
		if (colon)
			*colon = '\0';
		char full[PATH_MAX + 64];
		if (snprintf(full, sizeof(full), "%s/%s", *p ? p : ".", cmd) < (int)sizeof(full) &&
		    access(full, X_OK) == 0)
			return true;
		p = colon ? colon + 1 : NULL;
	}
	return false;
}

static bool run_capture(char *const argv[], double timeout_s, bool merge_stderr,
			char *out, size_t cap)
{
	if (cap > 0)
		out[0] = '\0';
	int pipefd[2];
	if (pipe(pipefd) < 0)
		return false;

	pid_t pid = fork();
	if (pid < 0) {
		close(pipefd[0]);
		close(pipefd[1]);
		return false;
	}
	if (pid == 0) {
		close(pipefd[0]);
		int devnull = open("/dev/null", O_RDWR);
		if (devnull >= 0) {
			dup2(devnull, STDIN_FILENO);
			if (!merge_stderr)
				dup2(devnull, STDERR_FILENO);
			if (devnull > STDERR_FILENO)
				close(devnull);
		}
		dup2(pipefd[1], STDOUT_FILENO);
		if (merge_stderr)
			dup2(pipefd[1], STDERR_FILENO);
		if (pipefd[1] > STDERR_FILENO)
			close(pipefd[1]);
		execvp(argv[0], argv);
		_exit(127);
	}

	close(pipefd[1]);
	int flags = fcntl(pipefd[0], F_GETFL, 0);
	if (flags >= 0)
		fcntl(pipefd[0], F_SETFL, flags | O_NONBLOCK);

	double deadline = monotonic_now() + timeout_s;
	size_t len = 0;
	bool timed_out = false;
	for (;;) {
		double rem = deadline - monotonic_now();
		if (rem <= 0.0) {
			timed_out = true;
			break;
		}
		struct pollfd pfd = { .fd = pipefd[0], .events = POLLIN };
		int r = poll(&pfd, 1, (int)(rem * 1000.0) + 1);
		if (r < 0) {
			if (errno == EINTR)
				continue;
			break;
		}
		if (r == 0) {
			timed_out = true;
			break;
		}
		bool eof = false;
		for (;;) {
			char tmp[1024];
			ssize_t n = read(pipefd[0], tmp, sizeof(tmp));
			if (n < 0) {
				if (errno == EAGAIN || errno == EWOULDBLOCK)
					break;
				if (errno == EINTR)
					continue;
				eof = true;
				break;
			}
			if (n == 0) {
				eof = true;
				break;
			}
			if (len + 1 < cap) {
				size_t take = (size_t)n;
				if (len + take >= cap)
					take = cap - 1 - len;
				memcpy(out + len, tmp, take);
				len += take;
			}
		}
		if (eof)
			break;
	}
	close(pipefd[0]);
	if (cap > 0)
		out[len] = '\0';

	if (timed_out)
		kill(pid, SIGKILL);
	int status = 0;
	while (waitpid(pid, &status, 0) < 0 && errno == EINTR)
		;
	return !timed_out;
}

/* --------------------------------------------------------------------------
 * Sensor sources: IIO, mock file/FIFO, iio-sensor-proxy (monitor-sensor pty)
 * -------------------------------------------------------------------------- */

static bool find_iio_light(const char *root, char *out, size_t cap)
{
	char pattern[PATH_MAX];
	snprintf(pattern, sizeof(pattern), "%s/iio:device*", root);
	glob_t g;
	bool found = false;
	if (glob(pattern, 0, NULL, &g) == 0) {
		for (size_t i = 0; i < g.gl_pathc; i++) {
			char p1[PATH_MAX], p2[PATH_MAX];
			snprintf(p1, sizeof(p1), "%s/in_illuminance_input", g.gl_pathv[i]);
			snprintf(p2, sizeof(p2), "%s/in_illuminance_raw", g.gl_pathv[i]);
			if (access(p1, F_OK) == 0 || access(p2, F_OK) == 0) {
				if (out && cap > 0)
					snprintf(out, cap, "%s", g.gl_pathv[i]);
				found = true;
				break;
			}
		}
	}
	globfree(&g);
	return found;
}

static bool read_iio_lux(const char *dev, double *out)
{
	char path[PATH_MAX];
	snprintf(path, sizeof(path), "%s/in_illuminance_input", dev);
	if (read_number(path, out))
		return true;

	double raw = 0.0;
	snprintf(path, sizeof(path), "%s/in_illuminance_raw", dev);
	if (!read_number(path, &raw))
		return false;

	double scale = 1.0, offset = 0.0;
	snprintf(path, sizeof(path), "%s/in_illuminance_scale", dev);
	read_number(path, &scale);
	snprintf(path, sizeof(path), "%s/in_illuminance_offset", dev);
	read_number(path, &offset);
	*out = (raw + offset) * scale;
	return true;
}

static bool proxy_has_light(void)
{
	char *argv[] = {
		"busctl", "--system", "get-property",
		"net.hadess.SensorProxy", "/net/hadess/SensorProxy",
		"net.hadess.SensorProxy", "HasAmbientLight", NULL
	};
	char buf[128];
	if (!run_capture(argv, 10.0, false, buf, sizeof(buf)))
		return false;
	return strcmp(trim_ws(buf), "b true") == 0;
}

static bool have_monitor_sensor(void)
{
	const char *ov = getenv("IPAD_ALS_MONITOR_CMD");
	return (ov && *ov) || which_cmd("monitor-sensor");
}

enum source_kind {
	SRC_IIO,
	SRC_MOCK,
	SRC_PROXY,
};

struct source {
	enum source_kind kind;
	const char *kind_name;

	/* IIO */
	char iio_root[PATH_MAX];
	double interval;
	double due;
	bool warned;

	/* Mock (LineSource) */
	char mock_path[PATH_MAX];
	bool is_fifo;
	int fifo_fd;
	off_t offset;
	bool has_pending_lux;
	double pending_lux;

	/* Proxy (monitor-sensor on PTY) */
	pid_t proc_pid;
	int master_fd;
	double retry_at;

	/* Shared line buffer for FIFO / PTY */
	char buf[8192];
	size_t buf_len;
};

static bool parse_lux_line(const char *line, double *out)
{
	char copy[256];
	snprintf(copy, sizeof(copy), "%s", line);
	char *hash = strchr(copy, '#');
	if (hash)
		*hash = '\0';
	char *s = trim_ws(copy);
	if (!*s)
		return false;
	char *end = NULL;
	double v = strtod(s, &end);
	if (end == s || *end != '\0' || !isfinite(v))
		return false;
	*out = v;
	return true;
}

static void source_init_iio(struct source *src, const char *root, double hz)
{
	memset(src, 0, sizeof(*src));
	src->kind = SRC_IIO;
	src->kind_name = "iio";
	snprintf(src->iio_root, sizeof(src->iio_root), "%s", root);
	src->interval = 1.0 / (hz > 0.5 ? hz : 0.5);
	src->fifo_fd = -1;
	src->master_fd = -1;
	src->proc_pid = -1;
}

static bool source_init_mock(struct source *src, const char *path)
{
	memset(src, 0, sizeof(*src));
	src->kind = SRC_MOCK;
	src->kind_name = "mock";
	snprintf(src->mock_path, sizeof(src->mock_path), "%s", path);
	src->fifo_fd = -1;
	src->master_fd = -1;
	src->proc_pid = -1;

	struct stat st;
	if (stat(path, &st) != 0) {
		if (mkfifo(path, 0600) != 0)
			return false;
		if (stat(path, &st) != 0)
			return false;
	}
	src->is_fifo = S_ISFIFO(st.st_mode);
	if (src->is_fifo) {
		src->fifo_fd = open(path, O_RDWR | O_NONBLOCK);
		if (src->fifo_fd < 0)
			return false;
	} else {
		FILE *f = fopen(path, "r");
		if (!f)
			return false;
		char line[256];
		while (fgets(line, sizeof(line), f)) {
			double v = 0.0;
			if (parse_lux_line(line, &v)) {
				src->pending_lux = v;
				src->has_pending_lux = true;
			}
		}
		fclose(f);
		src->offset = st.st_size;
	}
	return true;
}

static void source_init_proxy(struct source *src)
{
	memset(src, 0, sizeof(*src));
	src->kind = SRC_PROXY;
	src->kind_name = "proxy";
	src->fifo_fd = -1;
	src->master_fd = -1;
	src->proc_pid = -1;
}

static void proxy_stop(struct source *src)
{
	if (src->proc_pid > 0) {
		kill(src->proc_pid, SIGTERM);
		double deadline = monotonic_now() + 3.0;
		int status = 0;
		for (;;) {
			pid_t w = waitpid(src->proc_pid, &status, WNOHANG);
			if (w == src->proc_pid || (w < 0 && errno != EINTR))
				break;
			if (monotonic_now() >= deadline) {
				kill(src->proc_pid, SIGKILL);
				while (waitpid(src->proc_pid, &status, 0) < 0 && errno == EINTR)
					;
				break;
			}
			sleep_secs(0.02);
		}
		src->proc_pid = -1;
	}
	if (src->master_fd >= 0) {
		close(src->master_fd);
		src->master_fd = -1;
	}
}

static bool proxy_start(struct source *src)
{
	char *argv[32];
	char cmd_copy[512];
	int argc = 0;

	const char *ov = getenv("IPAD_ALS_MONITOR_CMD");
	if (ov && *ov) {
		snprintf(cmd_copy, sizeof(cmd_copy), "%s", ov);
		char *p = cmd_copy;
		while (*p && argc < 30) {
			while (*p && isspace((unsigned char)*p))
				p++;
			if (!*p)
				break;
			argv[argc++] = p;
			while (*p && !isspace((unsigned char)*p))
				p++;
			if (*p)
				*p++ = '\0';
		}
		argv[argc] = NULL;
	} else {
		argv[argc++] = "monitor-sensor";
		char *hargv[] = { "monitor-sensor", "--help", NULL };
		char hbuf[2048];
		if (run_capture(hargv, 5.0, true, hbuf, sizeof(hbuf)) &&
		    strstr(hbuf, "--light"))
			argv[argc++] = "--light";
		argv[argc] = NULL;
	}

	int master = posix_openpt(O_RDWR | O_NOCTTY);
	if (master < 0)
		return false;
	if (grantpt(master) != 0 || unlockpt(master) != 0) {
		close(master);
		return false;
	}
	char *slave_name = ptsname(master);
	if (!slave_name) {
		close(master);
		return false;
	}
	int slave = open(slave_name, O_RDWR | O_NOCTTY);
	if (slave < 0) {
		close(master);
		return false;
	}

	pid_t pid = fork();
	if (pid < 0) {
		close(master);
		close(slave);
		return false;
	}
	if (pid == 0) {
		close(master);
		setsid();
		ioctl(slave, TIOCSCTTY, 0);
		int devnull = open("/dev/null", O_RDONLY);
		if (devnull >= 0) {
			dup2(devnull, STDIN_FILENO);
			if (devnull > STDERR_FILENO)
				close(devnull);
		}
		dup2(slave, STDOUT_FILENO);
		dup2(slave, STDERR_FILENO);
		if (slave > STDERR_FILENO)
			close(slave);
		execvp(argv[0], argv);
		_exit(127);
	}

	close(slave);
	src->proc_pid = pid;
	src->master_fd = master;
	src->buf_len = 0;

	char joined[512] = "";
	size_t pos = 0;
	for (int i = 0; i < argc; i++) {
		int w = snprintf(joined + pos, sizeof(joined) - pos,
				 "%s%s", i ? " " : "", argv[i]);
		if (w > 0 && pos + (size_t)w < sizeof(joined))
			pos += (size_t)w;
	}
	log_msg("started %s", joined);
	return true;
}

static bool parse_proxy_light_line(const char *text, double *out_lux,
				   char *out_unit, size_t unit_cap)
{
	/* Pattern 1: Light changed:\s*([-+0-9.eE]+)\s*\((\w+)\) */
	const char *p = strstr(text, "Light changed:");
	if (p) {
		p += 14;
		while (*p && isspace((unsigned char)*p))
			p++;
		char *end = NULL;
		double v = strtod(p, &end);
		if (end != p && isfinite(v)) {
			p = end;
			while (*p && isspace((unsigned char)*p))
				p++;
			if (*p == '(') {
				p++;
				const char *u = p;
				while (*p && is_ident_char(*p))
					p++;
				if (p > u && *p == ')') {
					size_t ulen = (size_t)(p - u);
					if (ulen >= unit_cap) ulen = unit_cap - 1;
					memcpy(out_unit, u, ulen);
					out_unit[ulen] = '\0';
					*out_lux = v;
					return true;
				}
			}
		}
	}

	/* Pattern 2 (case-insensitive): Has ambient light sensor... value:\s*<num>,\s*unit:\s*(\w+) */
	const char *q = NULL;
	for (const char *s = text; *s; s++) {
		if (strncasecmp(s, "Has ambient light sensor", 24) == 0) {
			q = s + 24;
			break;
		}
	}
	if (q) {
		const char *vp = NULL;
		for (const char *s = q; *s; s++) {
			if (strncasecmp(s, "value:", 6) == 0) {
				vp = s + 6;
				break;
			}
		}
		if (vp) {
			while (*vp && isspace((unsigned char)*vp))
				vp++;
			char *end = NULL;
			double v = strtod(vp, &end);
			if (end != vp && isfinite(v)) {
				const char *up = end;
				while (*up && isspace((unsigned char)*up))
					up++;
				if (*up == ',') {
					up++;
					while (*up && isspace((unsigned char)*up))
						up++;
					if (strncasecmp(up, "unit:", 5) == 0) {
						up += 5;
						while (*up && isspace((unsigned char)*up))
							up++;
						const char *u = up;
						while (*up && is_ident_char(*up))
							up++;
						if (up > u) {
							size_t ulen = (size_t)(up - u);
							if (ulen >= unit_cap) ulen = unit_cap - 1;
							memcpy(out_unit, u, ulen);
							out_unit[ulen] = '\0';
							*out_lux = v;
							return true;
						}
					}
				}
			}
		}
	}
	return false;
}

#ifdef __linux__
struct watch_slot {
	int wd;
	char want_name[NAME_MAX + 1];
	bool watching_leaf;
};
#endif

struct daemon_watch {
	int in_fd;
#ifdef __linux__
	struct watch_slot state;
	struct watch_slot conf;
#endif
	int pidfd;
	pid_t compositor;
	bool compositor_exited;
};

#ifdef __linux__
/* Watch the deepest existing ancestor of file_path and record the exact child
 * name we care about so unrelated files in the directory never wake us.
 * Sets *raced if a missing child directory appeared between its ENOENT and
 * arming the parent watch, so the caller can re-arm without missing its
 * creation event. */
static void watch_arm_slot(int in_fd, const char *file_path,
			   struct watch_slot *slot, bool *raced)
{
	if (raced)
		*raced = false;
	if (in_fd < 0)
		return;
	slot->wd = -1;
	slot->want_name[0] = '\0';
	slot->watching_leaf = false;

	char path[PATH_MAX];
	snprintf(path, sizeof(path), "%s", file_path);
	bool leaf = true;
	for (;;) {
		char *slash = strrchr(path, '/');
		if (!slash)
			return;
		char child[NAME_MAX + 1];
		snprintf(child, sizeof(child), "%s", slash + 1);
		char child_path[PATH_MAX];
		snprintf(child_path, sizeof(child_path), "%s", path);
		if (slash == path)
			path[1] = '\0';
		else
			*slash = '\0';
		uint32_t mask = leaf
			? (IN_CLOSE_WRITE | IN_MOVED_TO | IN_MOVED_FROM |
			   IN_CREATE | IN_DELETE | IN_DELETE_SELF | IN_MOVE_SELF)
			: (IN_CREATE | IN_MOVED_TO | IN_MOVED_FROM |
			   IN_DELETE_SELF | IN_MOVE_SELF);
		int wd = inotify_add_watch(in_fd, path, mask | IN_MASK_ADD);
		if (wd >= 0) {
			slot->wd = wd;
			snprintf(slot->want_name, sizeof(slot->want_name), "%s", child);
			slot->watching_leaf = leaf;
			if (!leaf && raced) {
				struct stat st;
				if (stat(child_path, &st) == 0 && S_ISDIR(st.st_mode))
					*raced = true;
			}
			return;
		}
		if (errno != ENOENT && errno != ENOTDIR)
			return;
		leaf = false;
		if (strcmp(path, "/") == 0)
			return;
	}
}

static void daemon_watch_disarm(struct daemon_watch *w)
{
	if (w->in_fd < 0)
		return;
	if (w->state.wd >= 0) {
		if (w->conf.wd == w->state.wd)
			w->conf.wd = -1;
		inotify_rm_watch(w->in_fd, w->state.wd);
		w->state.wd = -1;
	}
	if (w->conf.wd >= 0) {
		inotify_rm_watch(w->in_fd, w->conf.wd);
		w->conf.wd = -1;
	}
	w->state.want_name[0] = '\0';
	w->state.watching_leaf = false;
	w->conf.want_name[0] = '\0';
	w->conf.watching_leaf = false;
}

static void daemon_watch_arm(struct daemon_watch *w)
{
	if (w->in_fd < 0)
		return;
	char state_path[PATH_MAX];
	get_state_path(state_path, sizeof(state_path));

	char cfg_home[PATH_MAX];
	char conf_path[PATH_MAX + 64];
	get_config_home(cfg_home, sizeof(cfg_home));
	snprintf(conf_path, sizeof(conf_path), "%s/omarchy/als-brightness.conf", cfg_home);

	for (int attempt = 0; attempt < 8; attempt++) {
		daemon_watch_disarm(w);
		bool state_raced = false;
		bool conf_raced = false;
		watch_arm_slot(w->in_fd, state_path, &w->state, &state_raced);
		watch_arm_slot(w->in_fd, conf_path, &w->conf, &conf_raced);
		if (!state_raced && !conf_raced)
			return;
	}
	/* Persistent concurrent directory churn: disarm so poll falls back to
	 * 1 s ticks and retries instead of sleeping indefinitely. */
	daemon_watch_disarm(w);
}

static bool watch_slot_matches(const struct watch_slot *slot,
			       const struct inotify_event *ev)
{
	if (slot->wd < 0 || ev->wd != slot->wd)
		return false;
	if (ev->mask & (IN_DELETE_SELF | IN_MOVE_SELF | IN_IGNORED | IN_Q_OVERFLOW))
		return true;
	if (ev->len > 0 && slot->want_name[0] != '\0' &&
	    strcmp(ev->name, slot->want_name) == 0)
		return true;
	return false;
}
#endif

static bool daemon_watch_all_armed(const struct daemon_watch *w)
{
#ifdef __linux__
	return w && w->in_fd >= 0 && w->state.wd >= 0 && w->conf.wd >= 0 &&
	       (w->compositor <= 0 || w->pidfd >= 0);
#else
	(void)w;
	return false;
#endif
}

static void daemon_watch_init(struct daemon_watch *w, pid_t compositor)
{
	memset(w, 0, sizeof(*w));
	w->in_fd = -1;
	w->pidfd = -1;
	w->compositor = compositor;
#ifdef __linux__
	w->in_fd = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
	w->state.wd = -1;
	w->conf.wd = -1;
	daemon_watch_arm(w);
#ifdef SYS_pidfd_open
	if (compositor > 0) {
		long fd = syscall(SYS_pidfd_open, compositor, 0);
		if (fd >= 0) {
			w->pidfd = (int)fd;
			int fl = fcntl(w->pidfd, F_GETFD, 0);
			if (fl >= 0)
				fcntl(w->pidfd, F_SETFD, fl | FD_CLOEXEC);
		}
	}
#endif
#endif
}

static void daemon_watch_close(struct daemon_watch *w)
{
	if (w->in_fd >= 0) {
		close(w->in_fd);
		w->in_fd = -1;
	}
	if (w->pidfd >= 0) {
		close(w->pidfd);
		w->pidfd = -1;
	}
}

/* Wait up to timeout_secs (<0: indefinitely when event fds cover all wakes).
 * Returns true if extra_fd became readable; drains signal/inotify fds. */
static bool daemon_watch_poll(struct daemon_watch *w, int extra_fd,
			      double timeout_secs, bool *out_interrupted)
{
	if (out_interrupted)
		*out_interrupted = false;

	if (g_stop || g_reload || (w && w->compositor_exited)) {
		sig_pipe_drain();
		if (out_interrupted)
			*out_interrupted = true;
		return false;
	}

	struct pollfd pfds[4];
	int nfds = 0;
	int idx_extra = -1, idx_sig = -1, idx_in = -1, idx_pid = -1;

	if (extra_fd >= 0) {
		idx_extra = nfds;
		pfds[nfds++] = (struct pollfd){ .fd = extra_fd, .events = POLLIN };
	}
	if (g_sig_pipe[0] >= 0) {
		idx_sig = nfds;
		pfds[nfds++] = (struct pollfd){ .fd = g_sig_pipe[0], .events = POLLIN };
	}
	if (w && w->in_fd >= 0) {
		idx_in = nfds;
		pfds[nfds++] = (struct pollfd){ .fd = w->in_fd, .events = POLLIN };
	}
	if (w && w->pidfd >= 0) {
		idx_pid = nfds;
		pfds[nfds++] = (struct pollfd){ .fd = w->pidfd, .events = POLLIN };
	}

	int timeout_ms;
	bool fallback_poll = false;
	if (timeout_secs < 0.0) {
		if (daemon_watch_all_armed(w)) {
			timeout_ms = -1;
		} else {
			timeout_ms = (int)(IDLE_TICK_SECS * 1000.0);
			fallback_poll = true;
		}
	} else if (timeout_secs <= 0.0) {
		timeout_ms = 0;
	} else {
		double ms = ceil(timeout_secs * 1000.0);
		timeout_ms = (ms > (double)INT_MAX) ? INT_MAX : (int)ms;
	}

	if (nfds == 0) {
		if (timeout_ms > 0)
			sleep_secs((double)timeout_ms / 1000.0);
		if (fallback_poll)
			g_reload = 1;
		return false;
	}

	int r = poll(pfds, (nfds_t)nfds, timeout_ms);
	if (r <= 0) {
		if (r == 0 && fallback_poll) {
#ifdef __linux__
			if (w && w->in_fd >= 0)
				daemon_watch_arm(w);
#endif
			g_reload = 1;
		}
		return false;
	}

	if (idx_sig >= 0 && (pfds[idx_sig].revents & POLLIN)) {
		sig_pipe_drain();
		if (out_interrupted)
			*out_interrupted = true;
	}
#ifdef __linux__
	if (idx_in >= 0 && (pfds[idx_in].revents & (POLLIN | POLLERR | POLLHUP))) {
		union {
			struct inotify_event ev;
			char buf[4096];
		} u;
		bool relevant = false;
		bool rearm = false;
		ssize_t n;
		while ((n = read(w->in_fd, u.buf, sizeof(u.buf))) > 0) {
			ssize_t off = 0;
			while (off + (ssize_t)sizeof(struct inotify_event) <= n) {
				const struct inotify_event *ev =
					(const struct inotify_event *)(u.buf + off);
				if (ev->mask & IN_Q_OVERFLOW) {
					relevant = true;
					rearm = true;
				}
				if (watch_slot_matches(&w->state, ev)) {
					relevant = true;
					if (!w->state.watching_leaf ||
					    (ev->mask & (IN_DELETE_SELF | IN_MOVE_SELF | IN_IGNORED)))
						rearm = true;
				}
				if (watch_slot_matches(&w->conf, ev)) {
					relevant = true;
					if (!w->conf.watching_leaf ||
					    (ev->mask & (IN_DELETE_SELF | IN_MOVE_SELF | IN_IGNORED)))
						rearm = true;
				}
				off += (ssize_t)(sizeof(struct inotify_event) + ev->len);
			}
		}
		if (rearm)
			daemon_watch_arm(w);
		if (relevant) {
			g_reload = 1;
			if (out_interrupted)
				*out_interrupted = true;
		}
	}
#else
	(void)idx_in;
#endif
	if (idx_pid >= 0 && (pfds[idx_pid].revents & (POLLIN | POLLHUP | POLLERR))) {
		w->compositor_exited = true;
		if (out_interrupted)
			*out_interrupted = true;
	}
	return (idx_extra >= 0 &&
		(pfds[idx_extra].revents & (POLLIN | POLLHUP | POLLERR)));
}

static bool source_poll(struct source *src, struct daemon_watch *w,
			double timeout, double *out_latest)
{
	bool got = false;
	bool interrupted = false;
	if (src->kind == SRC_IIO) {
		double wait = src->due - monotonic_now();
		if (wait < 0.0) wait = 0.0;
		if (wait > timeout) wait = timeout;
		daemon_watch_poll(w, -1, wait, &interrupted);
		if (interrupted || monotonic_now() < src->due)
			return false;
		src->due = monotonic_now() + src->interval;
		char dev[PATH_MAX];
		double lux = 0.0;
		if (!find_iio_light(src->iio_root, dev, sizeof(dev)) ||
		    !read_iio_lux(dev, &lux)) {
			if (!src->warned) {
				log_msg("no readable IIO light sensor under %s", src->iio_root);
				src->warned = true;
			}
			return false;
		}
		src->warned = false;
		*out_latest = lux;
		return true;
	}

	if (src->kind == SRC_MOCK) {
		if (src->has_pending_lux) {
			*out_latest = src->pending_lux;
			src->has_pending_lux = false;
			got = true;
		}
		if (src->is_fifo) {
			if (daemon_watch_poll(w, src->fifo_fd, timeout, &interrupted)) {
				char chunk[4096];
				ssize_t n = read(src->fifo_fd, chunk, sizeof(chunk));
				if (n > 0) {
					for (ssize_t i = 0; i < n; i++) {
						if (chunk[i] == '\n') {
							src->buf[src->buf_len] = '\0';
							double v = 0.0;
							if (parse_lux_line(src->buf, &v)) {
								*out_latest = v;
								got = true;
							}
							src->buf_len = 0;
						} else if (src->buf_len + 1 < sizeof(src->buf)) {
							src->buf[src->buf_len++] = chunk[i];
						}
					}
				}
			}
		} else {
			daemon_watch_poll(w, -1, timeout < 0.2 ? timeout : 0.2, &interrupted);
			if (interrupted)
				return got;
			struct stat st;
			if (stat(src->mock_path, &st) == 0) {
				if (st.st_size < src->offset)
					src->offset = 0;
				if (st.st_size > src->offset) {
					int fd = open(src->mock_path, O_RDONLY);
					if (fd >= 0) {
						lseek(fd, src->offset, SEEK_SET);
						char chunk[4096];
						ssize_t n;
						while ((n = read(fd, chunk, sizeof(chunk))) > 0) {
							src->offset += n;
							for (ssize_t i = 0; i < n; i++) {
								if (chunk[i] == '\n') {
									src->buf[src->buf_len] = '\0';
									double v = 0.0;
									if (parse_lux_line(src->buf, &v)) {
										*out_latest = v;
										got = true;
									}
									src->buf_len = 0;
								} else if (src->buf_len + 1 < sizeof(src->buf)) {
									src->buf[src->buf_len++] = chunk[i];
								}
							}
						}
						if (src->buf_len > 0) {
							src->buf[src->buf_len] = '\0';
							double v = 0.0;
							if (parse_lux_line(src->buf, &v)) {
								*out_latest = v;
								got = true;
							}
							src->buf_len = 0;
						}
						close(fd);
					}
				}
			}
		}
		return got;
	}

	/* SRC_PROXY */
	if (src->proc_pid <= 0) {
		if (monotonic_now() < src->retry_at) {
			daemon_watch_poll(w, -1, timeout, &interrupted);
			return false;
		}
		if (!proxy_start(src)) {
			log_msg("cannot start monitor-sensor");
			src->retry_at = monotonic_now() + 5.0;
			return false;
		}
	}

	if (!daemon_watch_poll(w, src->master_fd, timeout, &interrupted)) {
		if (!interrupted) {
			int status = 0;
			if (waitpid(src->proc_pid, &status, WNOHANG) == src->proc_pid) {
				src->proc_pid = -1;
				log_msg("monitor-sensor exited; retrying in 3 s");
				proxy_stop(src);
				src->retry_at = monotonic_now() + 3.0;
			}
		}
		return false;
	}

	char chunk[4096];
	ssize_t n = read(src->master_fd, chunk, sizeof(chunk));
	if (n <= 0) {
		log_msg("monitor-sensor exited; retrying in 3 s");
		proxy_stop(src);
		src->retry_at = monotonic_now() + 3.0;
		return false;
	}

	for (ssize_t i = 0; i < n; i++) {
		if (chunk[i] == '\n') {
			src->buf[src->buf_len] = '\0';
			char *text = trim_ws(src->buf);
			double v = 0.0;
			char unit[32];
			if (parse_proxy_light_line(text, &v, unit, sizeof(unit))) {
				if (strcasecmp(unit, "lux") != 0) {
					log_msg("iio-sensor-proxy reports %s, not lux: ignoring", unit);
				} else {
					*out_latest = v;
					got = true;
				}
			} else if (*text) {
				log_msg("monitor-sensor: %s", text);
			}
			src->buf_len = 0;
		} else if (src->buf_len + 1 < sizeof(src->buf)) {
			src->buf[src->buf_len++] = chunk[i];
		}
	}
	return got;
}

static void source_suspend(struct source *src)
{
	if (src && src->kind == SRC_PROXY) {
		proxy_stop(src);
		src->retry_at = 0.0;
		src->buf_len = 0;
	}
}

static void source_close(struct source *src)
{
	if (src->fifo_fd >= 0) {
		close(src->fifo_fd);
		src->fifo_fd = -1;
	}
	source_suspend(src);
}

/* --------------------------------------------------------------------------
 * Daemon
 * -------------------------------------------------------------------------- */

struct daemon_state {
	struct conf conf;
	struct source *source;
	struct backlight backlight;
	bool dry;
	bool debug;

	struct smoother smoother;
	struct policy policy;

	bool has_latest;
	double latest;
	double next_sample;
	bool has_last_written;
	int last_written;
	bool has_goal_raw;
	int goal_raw;
	int ramp_from;
	double ramp_start;
	double ramp_secs;
	double override_until;
	bool held;
	double settle_until;
	bool active;
	bool suppress_status;
	bool backlight_err;
	int moves;
	bool has_shown;
	bool shown_enabled;
	double shown;
};

static void daemon_init(struct daemon_state *d, const struct conf *c,
			struct source *src, const struct backlight *bl,
			bool dry, bool debug)
{
	memset(d, 0, sizeof(*d));
	d->conf = *c;
	d->source = src;
	d->backlight = *bl;
	d->dry = dry;
	d->debug = debug;
	smoother_init(&d->smoother, d->conf.smooth_secs, 3, true, d->conf.smooth_up_secs);
	policy_init(&d->policy, &d->conf);
}

static int daemon_tolerance(const struct daemon_state *d)
{
	int t = (int)llround((double)d->backlight.max * 0.01);
	return t > 2 ? t : 2;
}

static void daemon_pause(struct daemon_state *d, const char *why)
{
	d->has_last_written = false;
	d->has_goal_raw = false;
	policy_reset(&d->policy);
	if (d->active)
		log_msg("paused: %s", why);
	d->active = false;
}

static double daemon_perceived(const struct daemon_state *d, int raw)
{
	if (d->backlight.max <= 0)
		return 0.0;
	double r = raw > 0 ? (double)raw : 0.0;
	return pow(r / (double)d->backlight.max, 1.0 / RAMP_GAMMA);
}

static int daemon_raw_from_perceived(const struct daemon_state *d, double p)
{
	if (p < 0.0) p = 0.0;
	int v = (int)llround((double)d->backlight.max * pow(p, RAMP_GAMMA));
	if (v < 1) v = 1;
	if (v > d->backlight.max) v = d->backlight.max;
	return v;
}

static void daemon_start_ramp(struct daemon_state *d, int raw, double now)
{
	d->ramp_from = raw;
	d->ramp_start = now;
	double delta = fabs(daemon_perceived(d, d->goal_raw) - daemon_perceived(d, raw)) * 100.0;
	double speed = d->conf.ramp_pct_per_s > 1.0 ? d->conf.ramp_pct_per_s : 1.0;
	double secs = delta / speed;
	if (secs < RAMP_MIN_SECS) secs = RAMP_MIN_SECS;
	if (secs > RAMP_MAX_SECS) secs = RAMP_MAX_SECS;
	d->ramp_secs = secs;
}

static void daemon_step(struct daemon_state *d, int raw, double now)
{
	double t = (d->ramp_secs > 0.0) ? ((now - d->ramp_start) / d->ramp_secs) : 1.0;
	if (t > 1.0) t = 1.0;
	int next_raw;
	if (t >= 1.0) {
		next_raw = d->goal_raw;
	} else {
		double eased = t * t * (3.0 - 2.0 * t);
		double p0 = daemon_perceived(d, d->ramp_from);
		double p1 = daemon_perceived(d, d->goal_raw);
		next_raw = daemon_raw_from_perceived(d, p0 + (p1 - p0) * eased);
	}
	if (next_raw == raw) {
		if (t >= 1.0) {
			d->has_goal_raw = false;
			d->has_last_written = true;
			d->last_written = raw;
		}
		return;
	}
	if (d->dry) {
		log_msg("would set brightness %d of %d (dry run)", next_raw, d->backlight.max);
		d->has_goal_raw = false;
		return;
	}
	if (backlight_write(&d->backlight, next_raw, true, raw)) {
		d->has_last_written = true;
		d->last_written = next_raw;
		d->moves++;
		if (next_raw == d->goal_raw)
			d->has_goal_raw = false;
	} else {
		d->has_goal_raw = false;
	}
}

static void daemon_write_status(struct daemon_state *d, double now,
				bool enabled, double override_left)
{
	if (d->suppress_status)
		return;
	if (d->has_shown && d->shown_enabled == enabled && now - d->shown < 1.0)
		return;
	d->has_shown = true;
	d->shown_enabled = enabled;
	d->shown = now;

	char path[PATH_MAX];
	char tmp[PATH_MAX + 16];
	get_status_path(path, sizeof(path));
	snprintf(tmp, sizeof(tmp), "%s.tmp", path);

	FILE *f = fopen(tmp, "w");
	if (!f)
		return;

	int raw = 0;
	bool has_raw = backlight_read(&d->backlight, &raw);
	fprintf(f, "{\"pid\": %ld, \"source\": \"%s\", \"enabled\": %s, \"backlight\": \"%s\", ",
		(long)getpid(),
		d->source ? d->source->kind_name : "test",
		enabled ? "true" : "false",
		d->backlight.name);
	if (has_raw)
		fprintf(f, "\"brightness_pct\": %.1f, ", backlight_pct(&d->backlight, raw));
	else
		fprintf(f, "\"brightness_pct\": null, ");
	if (d->has_latest)
		fprintf(f, "\"lux\": %.6g, ", d->latest);
	else
		fprintf(f, "\"lux\": null, ");
	if (d->smoother.has_level)
		fprintf(f, "\"smoothed_lux\": %.1f, ", smoother_lux(&d->smoother));
	else
		fprintf(f, "\"smoothed_lux\": null, ");
	fprintf(f, "\"hold\": [%s], \"override_secs_left\": %.1f, \"moves\": %d, \"time\": %.6f}",
		d->held ? "\"powerd\"" : "",
		override_left,
		d->moves,
		realtime_now());

	if (fclose(f) == 0)
		rename(tmp, path);
	else
		unlink(tmp);
}

static void daemon_reset_sensor_state(struct daemon_state *d)
{
	d->has_latest = false;
	d->next_sample = 0.0;
	smoother_init(&d->smoother, d->conf.smooth_secs, 3, true, d->conf.smooth_up_secs);
}

static void daemon_tick(struct daemon_state *d, double now, bool check_holds)
{
	if (!is_enabled(&d->conf)) {
		daemon_pause(d, "off");
		source_suspend(d->source);
		daemon_reset_sensor_state(d);
		daemon_write_status(d, now, false, 0.0);
		return;
	}
	bool hold = (d->dry || !check_holds) ? false : has_powerd_hold();
	if (hold != d->held) {
		if (hold)
			log_msg("holding for powerd");
		else if (d->held)
			d->settle_until = now + HOLD_SETTLE;
		d->held = hold;
	}
	if (hold || now < d->settle_until) {
		daemon_pause(d, "hold");
		if (hold) {
			source_suspend(d->source);
			daemon_reset_sensor_state(d);
		}
		daemon_write_status(d, now, true, 0.0);
		return;
	}
	int raw = 0;
	if (!backlight_read(&d->backlight, &raw)) {
		d->backlight_err = true;
		return;
	}
	d->backlight_err = false;
	if (d->has_last_written && abs(raw - d->last_written) > daemon_tolerance(d)) {
		d->override_until = now + d->conf.override_secs;
		log_msg("brightness changed by hand (%.0f -> %.0f %%): paused for %.0f s",
			backlight_pct(&d->backlight, d->last_written),
			backlight_pct(&d->backlight, raw),
			d->conf.override_secs);
		daemon_pause(d, "manual change");
	}
	if (now < d->override_until) {
		daemon_write_status(d, now, true, d->override_until - now);
		return;
	}
	if (!d->active) {
		d->active = true;
		log_msg("auto-brightness on");
	}
	if (d->has_latest && now >= d->next_sample) {
		double hz = d->conf.poll_hz > 0.5 ? d->conf.poll_hz : 0.5;
		d->next_sample = now + 1.0 / hz;
		smoother_feed(&d->smoother, d->latest * d->conf.lux_scale, now);
		double goal = 0.0;
		bool move = policy_decide(&d->policy, d->smoother.level,
					  smoother_lux(&d->smoother),
					  now, backlight_pct(&d->backlight, raw), &goal);
		if (d->debug) {
			if (move)
				log_msg("lux %.1f smoothed %.1f -> %.0f %%",
					d->latest * d->conf.lux_scale,
					smoother_lux(&d->smoother), goal);
			else
				log_msg("lux %.1f smoothed %.1f -> stay",
					d->latest * d->conf.lux_scale,
					smoother_lux(&d->smoother));
		}
		if (move) {
			d->goal_raw = backlight_raw_for(&d->backlight, goal);
			d->has_goal_raw = true;
			daemon_start_ramp(d, raw, now);
			log_msg("lux %.0f: brightness %.0f %% -> %.0f %% over %.2f s",
				smoother_lux(&d->smoother),
				backlight_pct(&d->backlight, raw), goal, d->ramp_secs);
		}
	}
	if (d->has_goal_raw)
		daemon_step(d, raw, now);
	daemon_write_status(d, now, true, 0.0);
}

static double daemon_next_wait(const struct daemon_state *d, double now,
			       bool has_seconds, double end)
{
	double wait = IDLE_TICK_SECS;

	if (d->held || d->backlight_err) {
		wait = IDLE_TICK_SECS;
	} else if (d->has_goal_raw) {
		wait = RAMP_TICK_SECS;
	} else if (now < d->settle_until) {
		double rem = d->settle_until - now;
		if (rem < wait)
			wait = rem;
	} else if (now < d->override_until) {
		double rem = d->override_until - now;
		if (rem < wait)
			wait = rem;
	} else if (d->source->kind == SRC_IIO) {
		double rem = d->source->due - now;
		if (rem < 0.0)
			rem = 0.0;
		if (rem < wait)
			wait = rem;
	} else {
		if (d->source->kind == SRC_PROXY && d->source->proc_pid <= 0 &&
		    now < d->source->retry_at) {
			double rem = d->source->retry_at - now;
			if (rem < wait)
				wait = rem;
		}
		if (d->has_latest) {
			double scaled = d->latest * d->conf.lux_scale;
			double max_iv = d->conf.min_interval > d->conf.min_interval_up
				? d->conf.min_interval : d->conf.min_interval_up;
			if (!smoother_is_settled(&d->smoother, scaled) ||
			    now - d->policy.last_move < max_iv) {
				double rem = d->next_sample - now;
				if (rem < 0.0)
					rem = 0.0;
				if (rem < wait)
					wait = rem;
			}
		}
	}

	if (has_seconds) {
		double rem = end - now;
		if (rem < 0.0)
			rem = 0.0;
		if (rem < wait)
			wait = rem;
	}
	return wait;
}

static void daemon_run(struct daemon_state *d, bool has_seconds, double seconds)
{
	/* Bounded --probe runs must not overwrite or remove a running daemon's status. */
	d->suppress_status = has_seconds;
	double end = has_seconds ? (monotonic_now() + seconds) : 0.0;
	log_msg("source %s, backlight %s (max %d)%s%s",
		d->source->kind_name, d->backlight.name, d->backlight.max,
		d->dry ? ", dry run" : "",
		is_enabled(&d->conf) ? "" : "; off until switched on");

	const char *comp_env = getenv("LABWC_PID");
	pid_t compositor = comp_env ? (pid_t)strtol(comp_env, NULL, 10) : 0;

	struct daemon_watch watch;
	daemon_watch_init(&watch, compositor);

	bool disabled_status_written = false;
	bool enabled_primed = false;

	while (!g_stop && (!has_seconds || monotonic_now() < end)) {
		if (g_reload) {
			g_reload = 0;
			load_conf(&d->conf);
			d->smoother.tau = d->conf.smooth_secs > 0.0 ? d->conf.smooth_secs : 0.0;
			d->smoother.tau_up = d->conf.smooth_up_secs > 0.0 ? d->conf.smooth_up_secs : 0.0;
			if (d->source->kind == SRC_IIO) {
				double hz = d->conf.poll_hz > 0.5 ? d->conf.poll_hz : 0.5;
				d->source->interval = 1.0 / hz;
			}
			disabled_status_written = false;
		}
		if (watch.compositor_exited ||
		    (compositor > 0 && kill(compositor, 0) < 0 && errno == ESRCH))
			break;
		if (!is_enabled(&d->conf)) {
			enabled_primed = false;
			if (!disabled_status_written) {
				daemon_tick(d, monotonic_now(), true);
				disabled_status_written = true;
			}
			double wait = has_seconds ? (end - monotonic_now()) : -1.0;
			if (has_seconds && wait <= 0.0)
				break;
			daemon_watch_poll(&watch, -1, wait, NULL);
			continue;
		}
		disabled_status_written = false;
		if (!enabled_primed) {
			enabled_primed = true;
			daemon_tick(d, monotonic_now(), true);
			if (g_stop || watch.compositor_exited)
				break;
			if (g_reload)
				continue;
		}
		double now = monotonic_now();
		double wait = daemon_next_wait(d, now, has_seconds, end);
		if (d->held) {
			/* While screen is dark/held, keep sensor suspended and wait on events. */
			daemon_watch_poll(&watch, -1, wait, NULL);
		} else {
			double lux = 0.0;
			if (source_poll(d->source, &watch, wait, &lux)) {
				d->latest = lux;
				d->has_latest = true;
			}
		}
		if (g_stop || watch.compositor_exited)
			break;
		if (g_reload)
			continue;
		daemon_tick(d, monotonic_now(), true);
	}

	daemon_watch_close(&watch);
	source_close(d->source);
	if (!d->suppress_status) {
		char path[PATH_MAX];
		get_status_path(path, sizeof(path));
		unlink(path);
	}
}

/* --------------------------------------------------------------------------
 * CLI subcommands
 * -------------------------------------------------------------------------- */

static pid_t running_pid(void)
{
	char path[PATH_MAX];
	get_status_path(path, sizeof(path));
	FILE *f = fopen(path, "r");
	if (!f)
		return 0;
	char buf[1024];
	size_t n = fread(buf, 1, sizeof(buf) - 1, f);
	fclose(f);
	buf[n] = '\0';

	char *p = strstr(buf, "\"pid\"");
	if (!p)
		return 0;
	p = strchr(p, ':');
	if (!p)
		return 0;
	long pid = strtol(p + 1, NULL, 10);
	if (pid <= 0)
		return 0;
	if (kill((pid_t)pid, 0) < 0 && errno == ESRCH)
		return 0;
	return (pid_t)pid;
}

static bool pid_is_auto_brightness(pid_t pid)
{
#ifdef __linux__
	char path[64];
	snprintf(path, sizeof(path), "/proc/%ld/comm", (long)pid);
	FILE *f = fopen(path, "r");
	if (!f)
		return false;
	char comm[64];
	bool match = false;
	if (fgets(comm, sizeof(comm), f))
		match = (strncmp(comm, "arch-ipad-auto-", 15) == 0);
	fclose(f);
	return match;
#else
	(void)pid;
	return false;
#endif
}

static int cmd_switch(const char *action, const struct conf *c)
{
	bool now = is_enabled(c);
	bool want = (strcmp(action, "toggle") == 0) ? !now : (strcmp(action, "on") == 0);
	set_state_value("auto_brightness", want ? "on" : "off");
	printf("auto-brightness %s\n", want ? "on" : "off");
	pid_t pid = running_pid();
	if (pid > 0 && pid_is_auto_brightness(pid))
		kill(pid, SIGHUP);
	else if (want && !pid)
		fprintf(stderr, "note: the daemon isn't running (no ambient light sensor, or not logged in yet)\n");
	return 0;
}

static int cmd_status(const struct conf *c)
{
	pid_t pid = running_pid();
	if (pid)
		printf("auto-brightness: %s | daemon: running (pid %ld)\n",
		       is_enabled(c) ? "on" : "off", (long)pid);
	else
		printf("auto-brightness: %s | daemon: not running\n",
		       is_enabled(c) ? "on" : "off");
	if (pid) {
		char path[PATH_MAX];
		get_status_path(path, sizeof(path));
		FILE *f = fopen(path, "r");
		if (f) {
			char buf[2048];
			size_t n = fread(buf, 1, sizeof(buf) - 1, f);
			fclose(f);
			buf[n] = '\0';
			printf("%s\n", buf);
		}
	}
	return pid ? 0 : 1;
}

static void cmd_list(const char *mock_iio, const struct conf *c)
{
	if (which_cmd("busctl"))
		printf("iio-sensor-proxy HasAmbientLight: %s\n", proxy_has_light() ? "True" : "False");
	else
		printf("iio-sensor-proxy HasAmbientLight: no busctl\n");
	printf("monitor-sensor: %s\n", have_monitor_sensor() ? "found" : "missing");

	char dev[PATH_MAX];
	if (find_iio_light(mock_iio ? mock_iio : IIO_ROOT, dev, sizeof(dev))) {
		printf("IIO light sensor: %s\n", dev);
		double lux = 0.0;
		if (read_iio_lux(dev, &lux))
			printf("  lux: %g\n", lux);
		else
			printf("  lux: None\n");
	} else {
		printf("IIO light sensor: none\n");
	}

	char bname[128];
	if (find_backlight(c->backlight, bname, sizeof(bname))) {
		printf("backlight: %s\n", bname);
		struct backlight bl;
		backlight_init(&bl, bname);
		int raw = 0;
		if (backlight_read(&bl, &raw))
			printf("  brightness %d of %d (%.0f %%)\n", raw, bl.max, backlight_pct(&bl, raw));
		else
			printf("  brightness None of %d\n", bl.max);
	} else {
		printf("backlight: none\n");
	}

	char reply[64];
	bool got = power_request("als-state", reply, sizeof(reply));
	printf("powerd: %s\n", (got && reply[0]) ? reply : "unavailable");
	printf("board profile: %s\n", c->profile[0] ? c->profile : "none");
	printf("auto-brightness: %s\n", is_enabled(c) ? "on" : "off");
}

/* --------------------------------------------------------------------------
 * Unit-test harness (--test)
 * -------------------------------------------------------------------------- */

static int run_test_mode(void)
{
	struct conf c;
	load_conf(&c);
	struct smoother sm;
	smoother_init(&sm, 0.0, 3, false, 0.0);
	struct policy pol;
	policy_init(&pol, &c);
	struct backlight bl;
	memset(&bl, 0, sizeof(bl));
	struct daemon_state d;
	memset(&d, 0, sizeof(d));

	char line[1024];
	while (fgets(line, sizeof(line), stdin)) {
		size_t len = strlen(line);
		while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r'))
			line[--len] = '\0';

		if (strncmp(line, "curve_pct ", 10) == 0) {
			double lux = strtod(line + 10, NULL);
			printf("VAL %.9f\n", curve_pct(c.curve_points, c.curve_count, lux));
		} else if (strncmp(line, "goal ", 5) == 0) {
			printf("VAL %.9f\n", policy_goal(&pol, strtod(line + 5, NULL)));
		} else if (strcmp(line, "profile") == 0) {
			printf("VAL %s\n", c.profile);
		} else if (strncmp(line, "smoother_init ", 14) == 0) {
			double tau = 0.0, tau_up = 0.0;
			int has_up = 0;
			sscanf(line + 14, "%lf %d %lf", &tau, &has_up, &tau_up);
			smoother_init(&sm, tau, 3, has_up != 0, tau_up);
			printf("OK\n");
		} else if (strncmp(line, "smoother_feed ", 14) == 0) {
			double lux = 0.0, now = 0.0;
			sscanf(line + 14, "%lf %lf", &lux, &now);
			smoother_feed(&sm, lux, now);
			printf("VAL %.9f\n", smoother_lux(&sm));
		} else if (strcmp(line, "policy_reset") == 0) {
			policy_init(&pol, &c);
			printf("OK\n");
		} else if (strncmp(line, "policy_state ", 13) == 0) {
			double ref = 0.0, last = 0.0;
			sscanf(line + 13, "%lf %lf", &ref, &last);
			pol.has_ref_level = true;
			pol.ref_level = ref;
			pol.last_move = last;
			printf("OK\n");
		} else if (strncmp(line, "policy_decide ", 14) == 0) {
			double lux = 0.0, now = 0.0, cur = 0.0;
			sscanf(line + 14, "%lf %lf %lf", &lux, &now, &cur);
			double goal = 0.0;
			if (policy_decide(&pol, log1p(lux), lux, now, cur, &goal))
				printf("VAL %.9f\n", goal);
			else
				printf("NONE\n");
		} else if (strcmp(line, "holds") == 0) {
			printf("VAL %s\n", has_powerd_hold() ? "powerd" : "");
		} else if (strncmp(line, "bl_write ", 9) == 0) {
			char name[128];
			int raw = 0, exp = 0;
			if (sscanf(line + 9, "%127s %d %d", name, &raw, &exp) == 3) {
				backlight_init(&bl, name);
				printf("VAL %d\n", backlight_write(&bl, raw, true, exp) ? 1 : 0);
			} else {
				printf("ERR\n");
			}
		} else if (strncmp(line, "override_test ", 14) == 0) {
			char name[128];
			int last_w = 0;
			double latest = 0.0, now = 0.0;
			sscanf(line + 14, "%127s %d %lf %lf", name, &last_w, &latest, &now);
			load_conf(&c);
			c.enabled = true;
			backlight_init(&bl, name);
			daemon_init(&d, &c, NULL, &bl, false, false);
			d.has_last_written = true;
			d.last_written = last_w;
			d.has_latest = true;
			d.latest = latest;
			daemon_tick(&d, now, false);
			printf("VAL %.9f %d\n", d.override_until, d.moves);
		} else if (strncmp(line, "ramp_test ", 10) == 0) {
			char name[128];
			int start_raw = 0, goal_raw = 0;
			sscanf(line + 10, "%127s %d %d", name, &start_raw, &goal_raw);
			load_conf(&c);
			c.enabled = true;
			backlight_init(&bl, name);
			daemon_init(&d, &c, NULL, &bl, false, false);
			d.has_goal_raw = true;
			d.goal_raw = goal_raw;
			daemon_start_ramp(&d, start_raw, 0.0);
			printf("RAMP %.9f\n", d.ramp_secs);
			double t = 0.0;
			int cur = start_raw;
			while (d.has_goal_raw && t < 10.0) {
				double tt = (d.ramp_secs > 0.0) ? (t / d.ramp_secs) : 1.0;
				if (tt > 1.0) tt = 1.0;
				int next_raw;
				if (tt >= 1.0) {
					next_raw = d.goal_raw;
				} else {
					double eased = tt * tt * (3.0 - 2.0 * tt);
					double p0 = daemon_perceived(&d, d.ramp_from);
					double p1 = daemon_perceived(&d, d.goal_raw);
					next_raw = daemon_raw_from_perceived(&d, p0 + (p1 - p0) * eased);
				}
				if (next_raw != cur) {
					cur = next_raw;
					printf("STEP %d %.9f\n", cur, daemon_perceived(&d, cur));
					if (cur == d.goal_raw)
						d.has_goal_raw = false;
				} else if (tt >= 1.0) {
					d.has_goal_raw = false;
				}
				t += RAMP_TICK_SECS;
			}
			printf("DONE\n");
		} else {
			printf("ERR\n");
		}
		fflush(stdout);
	}
	return 0;
}

/* --------------------------------------------------------------------------
 * Main entry point
 * -------------------------------------------------------------------------- */

int main(int argc, char **argv)
{
	if (argc > 1 && strcmp(argv[1], "--test") == 0)
		return run_test_mode();

	const char *command = "daemon";
	const char *source_arg = NULL;
	const char *mock_path = NULL;
	const char *mock_iio = NULL;
	bool dry_run = false;
	bool has_probe = false;
	double probe_secs = 20.0;
	bool do_list = false;
	bool debug = false;

	for (int i = 1; i < argc; i++) {
		const char *a = argv[i];
		if (strcmp(a, "-h") == 0 || strcmp(a, "--help") == 0) {
			printf("%s\n", USAGE_DOC);
			return 0;
		} else if (strcmp(a, "--dry-run") == 0) {
			dry_run = true;
		} else if (strcmp(a, "--list") == 0) {
			do_list = true;
		} else if (strcmp(a, "--debug") == 0) {
			debug = true;
		} else if (strcmp(a, "--source") == 0 && i + 1 < argc) {
			source_arg = argv[++i];
		} else if (strcmp(a, "--mock") == 0 && i + 1 < argc) {
			mock_path = argv[++i];
		} else if (strcmp(a, "--mock-iio") == 0 && i + 1 < argc) {
			mock_iio = argv[++i];
		} else if (strcmp(a, "--probe") == 0) {
			has_probe = true;
			if (i + 1 < argc && argv[i + 1][0] != '-') {
				char *end = NULL;
				double v = strtod(argv[i + 1], &end);
				if (end != argv[i + 1] && *end == '\0' && isfinite(v)) {
					probe_secs = v;
					i++;
				}
			}
		} else if (a[0] != '-') {
			command = a;
		} else {
			fprintf(stderr, "Unknown option: %s\n", a);
			return 2;
		}
	}

	if (strcmp(command, "daemon") != 0 && strcmp(command, "on") != 0 &&
	    strcmp(command, "off") != 0 && strcmp(command, "toggle") != 0 &&
	    strcmp(command, "status") != 0 && strcmp(command, "enabled") != 0 &&
	    strcmp(command, "available") != 0) {
		fprintf(stderr, "Unknown command: %s\n", command);
		return 2;
	}

	struct conf c;
	load_conf(&c);
	if (!source_arg) {
		const char *env_src = getenv("IPAD_ALS_SOURCE");
		source_arg = (env_src && *env_src) ? env_src : "auto";
	}

	if (do_list) {
		cmd_list(mock_iio, &c);
		return 0;
	}
	if (strcmp(command, "on") == 0 || strcmp(command, "off") == 0 ||
	    strcmp(command, "toggle") == 0)
		return cmd_switch(command, &c);
	if (strcmp(command, "status") == 0)
		return cmd_status(&c);
	if (strcmp(command, "enabled") == 0)
		return is_enabled(&c) ? 0 : 1;
	if (strcmp(command, "available") == 0) {
		char bname[128];
		return (find_iio_light(mock_iio ? mock_iio : IIO_ROOT, NULL, 0) &&
			find_backlight(c.backlight, bname, sizeof(bname))) ? 0 : 1;
	}

	if (has_probe) {
		dry_run = true;
		debug = true;
		g_force_enabled = true;
	}

	char bname[128];
	if (!find_backlight(c.backlight, bname, sizeof(bname))) {
		log_msg("no backlight under %s", backlight_root());
		if (has_probe)
			return 1;
		const char *comp_env = getenv("LABWC_PID");
		pid_t compositor = comp_env ? (pid_t)strtol(comp_env, NULL, 10) : 0;
		while (!find_backlight(c.backlight, bname, sizeof(bname))) {
			if (compositor > 0 && kill(compositor, 0) < 0 && errno == ESRCH)
				return 0;
			sleep_secs(1.0);
		}
	}

	struct source src;
	const char *root = mock_iio ? mock_iio : IIO_ROOT;
	if (mock_path) {
		if (!source_init_mock(&src, mock_path)) {
			perror(mock_path);
			return 1;
		}
	} else if (mock_iio || strcmp(source_arg, "iio") == 0) {
		source_init_iio(&src, root, c.poll_hz);
	} else if (strcmp(source_arg, "proxy") == 0) {
		source_init_proxy(&src);
	} else {
		bool announced = false;
		const char *disc_env = getenv("IPAD_ALS_DISCOVERY_SECS");
		double disc_secs = (disc_env && *disc_env) ? strtod(disc_env, NULL) : 15.0;
		double deadline = monotonic_now() + disc_secs;
		for (;;) {
			if (have_monitor_sensor() && proxy_has_light()) {
				source_init_proxy(&src);
				break;
			}
			if (find_iio_light(root, NULL, 0)) {
				source_init_iio(&src, root, c.poll_hz);
				break;
			}
			if (has_probe) {
				log_msg("no ambient light sensor: iio-sensor-proxy has none and there is no IIO device");
				return 1;
			}
			if (monotonic_now() >= deadline) {
				log_msg("no ambient light sensor after discovery window; exiting");
				return 0;
			}
			if (!announced) {
				log_msg("no ambient light sensor yet (iio-sensor-proxy has none, no IIO device); waiting");
				announced = true;
			}
			sleep_secs(3.0);
		}
	}

	struct backlight bl;
	backlight_init(&bl, bname);
	struct daemon_state d;
	daemon_init(&d, &c, &src, &bl, dry_run, debug);

	sig_pipe_init();
	struct sigaction sa_stop, sa_reload;
	memset(&sa_stop, 0, sizeof(sa_stop));
	sa_stop.sa_handler = handle_stop;
	sigaction(SIGTERM, &sa_stop, NULL);
	sigaction(SIGINT, &sa_stop, NULL);
	memset(&sa_reload, 0, sizeof(sa_reload));
	sa_reload.sa_handler = handle_reload;
	sigaction(SIGHUP, &sa_reload, NULL);

	daemon_run(&d, has_probe, probe_secs);
	sig_pipe_close();
	return 0;
}
