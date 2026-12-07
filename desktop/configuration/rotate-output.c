/* Debounced iio-sensor-proxy rotation with a persistent user lock.
 *
 * Only a sustained orientation is applied. Repeated identical sensor messages do
 * not reset the deadline; undefined/flat readings cancel a pending transition.
 * A cooldown prevents rapid flips back. Unlock applies the latest stable reading.
 * A quick half turn becomes one 180 degree change instead of two of 90: a settled
 * reading waits a little longer while the tablet is still being turned, or while
 * gravity already points at another orientation than the one reported (the
 * sensor proxy reports the final orientation up to a second late).
 *
 * Only a pending turn runs a clock. Idle or locked, it sleeps until the sensor,
 * the lock or the compositor changes, so unlocking turns the screen at once.
 */

#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <limits.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifdef __linux__
#include <sys/inotify.h>
#include <sys/syscall.h>
#endif

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define J120_SPEAKERS "/sys/firmware/devicetree/base/sound-speaker-transport"

static volatile sig_atomic_t g_running = 1;
/* Self-pipe: a signal that lands just before poll() still wakes it. */
static int g_wake[2] = { -1, -1 };

static void handle_signal(int sig)
{
	(void)sig;
	g_running = 0;
	if (g_wake[1] >= 0) {
		int saved = errno;
		ssize_t ignored = write(g_wake[1], "", 1);
		(void)ignored;
		errno = saved;
	}
}

static double monotonic_now(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		return 0.0;
	return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static void sleep_ms(int ms)
{
	struct timespec ts;
	ts.tv_sec = ms / 1000;
	ts.tv_nsec = (long)(ms % 1000) * 1000000L;
	while (nanosleep(&ts, &ts) == -1 && errno == EINTR)
		;
}

/* For this process's own end of a pipe: no blocking, not inherited by children. */
static void set_cloexec_nonblock(int fd)
{
	fcntl(fd, F_SETFD, FD_CLOEXEC);
	int flags = fcntl(fd, F_GETFL, 0);
	if (flags >= 0)
		fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}

static bool trace_enabled(void)
{
	const char *v = getenv("ORCHARD_ROTATION_TRACE");
	return v && strcmp(v, "1") == 0;
}

#define TRACE(fmt, ...) do { \
	if (trace_enabled()) { \
		printf("rotation trace t=%.3f " fmt "\n", monotonic_now(), ##__VA_ARGS__); \
		fflush(stdout); \
	} \
} while (0)

/* --------------------------------------------------------------------------
 * Orientations & transforms
 * -------------------------------------------------------------------------- */

enum orient {
	ORIENT_NONE = 0,
	ORIENT_NORMAL,
	ORIENT_BOTTOM_UP,
	ORIENT_LEFT_UP,
	ORIENT_RIGHT_UP,
};

static enum orient parse_known_orient(const char *s)
{
	if (!s)
		return ORIENT_NONE;
	if (strcmp(s, "normal") == 0)
		return ORIENT_NORMAL;
	if (strcmp(s, "bottom-up") == 0)
		return ORIENT_BOTTOM_UP;
	if (strcmp(s, "left-up") == 0)
		return ORIENT_LEFT_UP;
	if (strcmp(s, "right-up") == 0)
		return ORIENT_RIGHT_UP;
	return ORIENT_NONE;
}

static const char *orient_name(enum orient o)
{
	switch (o) {
	case ORIENT_NORMAL:    return "normal";
	case ORIENT_BOTTOM_UP: return "bottom-up";
	case ORIENT_LEFT_UP:   return "left-up";
	case ORIENT_RIGHT_UP:  return "right-up";
	default:               return NULL;
	}
}

static const char *orient_transform(enum orient o)
{
	switch (o) {
	case ORIENT_NORMAL:    return "normal";
	case ORIENT_BOTTOM_UP: return "180";
	case ORIENT_LEFT_UP:   return "90";
	case ORIENT_RIGHT_UP:  return "270";
	default:               return NULL;
	}
}

static bool is_valid_transform(const char *t)
{
	return t && (strcmp(t, "normal") == 0 || strcmp(t, "180") == 0 ||
		     strcmp(t, "90") == 0 || strcmp(t, "270") == 0);
}

/* Match: orientation(?: changed)?:\s*([a-z-]+)(?=[,\s)]|$) */
static bool extract_orientation_token(const char *line, char *out, size_t cap)
{
	const char *p = line;
	while ((p = strstr(p, "orientation")) != NULL) {
		const char *q = p + 11;
		if (strncmp(q, " changed", 8) == 0)
			q += 8;
		if (*q != ':') {
			p += 11;
			continue;
		}
		q++;
		while (*q && isspace((unsigned char)*q))
			q++;
		const char *start = q;
		while (*q && ((*q >= 'a' && *q <= 'z') || *q == '-'))
			q++;
		if (q > start && (*q == '\0' || *q == ',' || *q == ')' ||
				  isspace((unsigned char)*q))) {
			size_t len = (size_t)(q - start);
			if (len >= cap)
				len = cap - 1;
			memcpy(out, start, len);
			out[len] = '\0';
			return true;
		}
		p += 11;
	}
	return false;
}

/* --------------------------------------------------------------------------
 * Orientation state machine
 * -------------------------------------------------------------------------- */

struct orientation_state {
	double settle;
	double cooldown;
	double hold;
	double lag;
	enum orient pending;
	double since;
	enum orient applied;
	double last_apply;
};

static void orientation_init(struct orientation_state *s,
			     double settle, double cooldown, double hold, double lag)
{
	s->settle = settle;
	s->cooldown = cooldown;
	s->hold = hold;
	s->lag = lag;
	s->pending = ORIENT_NONE;
	s->since = 0.0;
	s->applied = ORIENT_NONE;
	s->last_apply = -INFINITY;
}

static void orientation_observe(struct orientation_state *s, enum orient value, double now)
{
	if (value != s->pending) {
		s->pending = value;
		s->since = now;
	}
}

static bool orientation_waiting(const struct orientation_state *s)
{
	return s->pending != ORIENT_NONE && s->pending != s->applied;
}

/* The earliest a pending orientation can be applied: settled and cooled down. */
static double orientation_due(const struct orientation_state *s)
{
	return fmax(s->since + s->settle, s->last_apply + s->cooldown);
}

static enum orient orientation_ready(const struct orientation_state *s, double now,
				     bool locked, bool turning, enum orient facing)
{
	if (locked || !orientation_waiting(s) || now < orientation_due(s))
		return ORIENT_NONE;
	if (turning && now - s->since < s->settle + s->hold)
		return ORIENT_NONE;
	if (facing != ORIENT_NONE && facing != s->pending &&
	    now - s->since < s->settle + s->lag)
		return ORIENT_NONE;
	return s->pending;
}

static void orientation_committed(struct orientation_state *s, enum orient value, double now)
{
	s->applied = value;
	s->last_apply = now;
}

/* --------------------------------------------------------------------------
 * Subprocess helper with timeout
 * -------------------------------------------------------------------------- */

static int run_cmd_capture(char *const argv[], double timeout_s,
			   char **out_buf, size_t *out_len)
{
	int pipefd[2] = { -1, -1 };
	if (out_buf && pipe(pipefd) < 0)
		return -1;

	pid_t pid = fork();
	if (pid < 0) {
		if (out_buf) {
			close(pipefd[0]);
			close(pipefd[1]);
		}
		return -1;
	}
	if (pid == 0) {
		int devnull = open("/dev/null", O_RDWR);
		if (devnull >= 0) {
			dup2(devnull, STDIN_FILENO);
			dup2(devnull, STDERR_FILENO);
			if (!out_buf)
				dup2(devnull, STDOUT_FILENO);
			if (devnull > STDERR_FILENO)
				close(devnull);
		}
		if (out_buf) {
			close(pipefd[0]);
			dup2(pipefd[1], STDOUT_FILENO);
			if (pipefd[1] > STDERR_FILENO)
				close(pipefd[1]);
		}
		execvp(argv[0], argv);
		_exit(127);
	}

	if (out_buf)
		close(pipefd[1]);

	double deadline = monotonic_now() + timeout_s;
	bool timed_out = false;
	char *buf = NULL;
	size_t cap = 0, len = 0;

	if (out_buf) {
		set_cloexec_nonblock(pipefd[0]);
		cap = 8192;
		buf = malloc(cap);
		if (!buf) {
			close(pipefd[0]);
			kill(pid, SIGKILL);
			waitpid(pid, NULL, 0);
			return -1;
		}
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
				if (len + 4096 > cap) {
					if (cap >= 1024 * 1024) {
						eof = true;
						break;
					}
					cap *= 2;
					char *nb = realloc(buf, cap);
					if (!nb) {
						eof = true;
						break;
					}
					buf = nb;
				}
				ssize_t n = read(pipefd[0], buf + len, cap - 1 - len);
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
				len += (size_t)n;
			}
			if (eof)
				break;
		}
		close(pipefd[0]);
		buf[len] = '\0';
	}

	int status = 0;
	if (timed_out) {
		kill(pid, SIGKILL);
		while (waitpid(pid, &status, 0) < 0 && errno == EINTR)
			;
		free(buf);
		return -1;
	}

	for (;;) {
		pid_t w = waitpid(pid, &status, WNOHANG);
		if (w == pid)
			break;
		if (w < 0) {
			if (errno == EINTR)
				continue;
			free(buf);
			return -1;
		}
		if (monotonic_now() >= deadline) {
			kill(pid, SIGKILL);
			while (waitpid(pid, &status, 0) < 0 && errno == EINTR)
				;
			free(buf);
			return -1;
		}
		sleep_ms(10);
	}

	if (out_buf) {
		*out_buf = buf;
		if (out_len)
			*out_len = len;
	}
	return (WIFEXITED(status) && WEXITSTATUS(status) == 0) ? 0 : -1;
}

/* --------------------------------------------------------------------------
 * Turning / accelerometer gravity detector
 * -------------------------------------------------------------------------- */

#define MAX_SAMPLES 64

struct accel_sample {
	double t;
	double angle;
};

struct turning_state {
	char directory[PATH_MAX];
	double speed;
	double window;
	struct accel_sample samples[MAX_SAMPLES];
	int sample_count;
	enum orient facing;
	int disagreed;
	double matrix[2][3];
};

static bool parse_mount_matrix_str(const char *text, double out[2][3])
{
	double rows[3][3];
	const char *p = text;
	for (int r = 0; r < 3; r++) {
		bool any_nonzero = false;
		for (int c = 0; c < 3; c++) {
			while (*p && isspace((unsigned char)*p))
				p++;
			char *end = NULL;
			double v = strtod(p, &end);
			if (end == p || !isfinite(v))
				return false;
			rows[r][c] = v;
			if (v != 0.0)
				any_nonzero = true;
			p = end;
			while (*p && isspace((unsigned char)*p))
				p++;
			if (c < 2) {
				if (*p != ',')
					return false;
				p++;
			}
		}
		if (!any_nonzero)
			return false;
		if (r < 2) {
			if (*p != ';')
				return false;
			p++;
		}
	}
	while (*p && isspace((unsigned char)*p))
		p++;
	if (*p != '\0')
		return false;
	memcpy(out[0], rows[0], sizeof(rows[0]));
	memcpy(out[1], rows[1], sizeof(rows[1]));
	return true;
}

static bool read_file_text(const char *path, char *buf, size_t cap)
{
	int fd = open(path, O_RDONLY);
	if (fd < 0)
		return false;
	size_t total = 0;
	while (total + 1 < cap) {
		ssize_t n = read(fd, buf + total, cap - 1 - total);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			close(fd);
			return false;
		}
		if (n == 0)
			break;
		total += (size_t)n;
	}
	close(fd);
	buf[total] = '\0';
	return true;
}

static void turning_read_mount_matrix(const char *directory, double out[2][3])
{
	/* Default identity */
	out[0][0] = 1.0; out[0][1] = 0.0; out[0][2] = 0.0;
	out[1][0] = 0.0; out[1][1] = 1.0; out[1][2] = 0.0;

	char resolved[PATH_MAX];
	if (realpath(directory, resolved)) {
		char *argv[] = { "udevadm", "info", "--query=property", "--path", resolved, NULL };
		char *buf = NULL;
		if (run_cmd_capture(argv, 1.0, &buf, NULL) == 0 && buf) {
			char *p = buf;
			while (*p) {
				char *nl = strchr(p, '\n');
				if (nl)
					*nl = '\0';
				if (strncmp(p, "ACCEL_MOUNT_MATRIX=", 19) == 0) {
					if (parse_mount_matrix_str(p + 19, out)) {
						free(buf);
						return;
					}
				}
				if (!nl)
					break;
				p = nl + 1;
			}
		}
		free(buf);
	}

	static const char *const names[] = {
		"mount_matrix", "in_accel_mount_matrix", "in_mount_matrix"
	};
	for (size_t i = 0; i < 3; i++) {
		char path[PATH_MAX];
		char buf[512];
		snprintf(path, sizeof(path), "%s/%s", directory, names[i]);
		if (read_file_text(path, buf, sizeof(buf)) &&
		    parse_mount_matrix_str(buf, out))
			return;
	}
}

static void turning_init(struct turning_state *t, const char *directory,
			 double speed, double window)
{
	memset(t, 0, sizeof(*t));
	snprintf(t->directory, sizeof(t->directory), "%s", directory ? directory : "");
	t->speed = speed;
	t->window = window;
	turning_read_mount_matrix(t->directory, t->matrix);
}

static void turning_forget(struct turning_state *t)
{
	t->sample_count = 0;
	t->facing = ORIENT_NONE;
}

static void turning_sample_xyz(struct turning_state *t, double now,
			       double x, double y, double z)
{
	double length = sqrt(x * x + y * y + z * z);
	if (length == 0.0 || hypot(x, y) < 0.25 * length) {
		turning_forget(t);
		return;
	}
	double across = t->matrix[0][0] * x + t->matrix[0][1] * y + t->matrix[0][2] * z;
	double along  = t->matrix[1][0] * x + t->matrix[1][1] * y + t->matrix[1][2] * z;
	if (fabs(along) >= fabs(across))
		t->facing = (along < 0.0) ? ORIENT_NORMAL : ORIENT_BOTTOM_UP;
	else
		t->facing = (across < 0.0) ? ORIENT_RIGHT_UP : ORIENT_LEFT_UP;

	double angle = atan2(y, x) * (180.0 / M_PI);
	if (t->sample_count == MAX_SAMPLES) {
		memmove(&t->samples[0], &t->samples[1],
			(MAX_SAMPLES - 1) * sizeof(t->samples[0]));
		t->sample_count--;
	}
	t->samples[t->sample_count].t = now;
	t->samples[t->sample_count].angle = angle;
	t->sample_count++;

	int drop = 0;
	while (drop < t->sample_count && now - t->samples[drop].t > t->window)
		drop++;
	if (drop > 0) {
		t->sample_count -= drop;
		memmove(&t->samples[0], &t->samples[drop],
			(size_t)t->sample_count * sizeof(t->samples[0]));
	}
}

static bool read_accel_axis(const char *dir, char axis, double *out)
{
	char path[PATH_MAX];
	char buf[64];
	snprintf(path, sizeof(path), "%s/in_accel_%c_raw", dir, axis);
	if (!read_file_text(path, buf, sizeof(buf)))
		return false;
	char *end = NULL;
	errno = 0;
	long v = strtol(buf, &end, 10);
	if (errno != 0 || end == buf)
		return false;
	*out = (double)v;
	return true;
}

static void turning_sample(struct turning_state *t, double now)
{
	double x, y, z;
	if (!read_accel_axis(t->directory, 'x', &x) ||
	    !read_accel_axis(t->directory, 'y', &y) ||
	    !read_accel_axis(t->directory, 'z', &z)) {
		t->sample_count = 0;
		return;
	}
	turning_sample_xyz(t, now, x, y, z);
}

static void turning_judged(struct turning_state *t, enum orient applied)
{
	if (t->facing != ORIENT_NONE)
		t->disagreed = (t->facing == applied) ? 0 : t->disagreed + 1;
}

static enum orient turning_trusted_facing(const struct turning_state *t)
{
	return (t->disagreed < 3) ? t->facing : ORIENT_NONE;
}

static bool turning_is_turning(const struct turning_state *t)
{
	if (t->sample_count < 2)
		return false;
	double dt = t->samples[t->sample_count - 1].t - t->samples[0].t;
	if (dt < 0.1)
		return false;
	double diff = t->samples[t->sample_count - 1].angle - t->samples[0].angle + 180.0;
	double wrapped = fmod(fmod(diff, 360.0) + 360.0, 360.0) - 180.0;
	return fabs(wrapped) / dt > t->speed;
}

/* --------------------------------------------------------------------------
 * Output selection, wlr-randr & speaker transform
 * -------------------------------------------------------------------------- */

static const char *internal_output(char *const *outputs, int count)
{
	for (int i = 0; i < count; i++) {
		if (strncmp(outputs[i], "eDP-", 4) == 0 ||
		    strncmp(outputs[i], "DSI-", 4) == 0 ||
		    strncmp(outputs[i], "LVDS-", 5) == 0)
			return outputs[i];
	}
	return count == 1 ? outputs[0] : NULL;
}

static void publish_speaker_transform(const char *path, const char *transform)
{
	char staging[PATH_MAX];
	snprintf(staging, sizeof(staging), "%s.new", path);
	int fd = open(staging, O_WRONLY | O_CREAT | O_TRUNC, 0644);
	if (fd < 0) {
		printf("speaker transform update failed: %s\n", strerror(errno));
		fflush(stdout);
		return;
	}
	char line[32];
	int n = snprintf(line, sizeof(line), "%s\n", transform);
	ssize_t written = write(fd, line, (size_t)n);
	int close_rc = close(fd);
	if (written != n || close_rc != 0 || rename(staging, path) != 0) {
		printf("speaker transform update failed: %s\n", strerror(errno));
		fflush(stdout);
		unlink(staging);
	}
}

/* Minimal JSON helpers for seed_speaker_transform (wlr-randr --json) */
struct jcur {
	const char *p;
	const char *end;
};

static void j_ws(struct jcur *c)
{
	while (c->p < c->end && (*c->p == ' ' || *c->p == '\t' || *c->p == '\r' || *c->p == '\n'))
		c->p++;
}

static bool j_str(struct jcur *c, char *out, size_t cap)
{
	j_ws(c);
	if (c->p >= c->end || *c->p != '"')
		return false;
	c->p++;
	size_t len = 0;
	while (c->p < c->end && *c->p != '"') {
		char ch = *c->p++;
		if (ch == '\\') {
			if (c->p >= c->end)
				return false;
			ch = *c->p++;
			if (ch == 'u') {
				if (c->end - c->p < 4)
					return false;
				c->p += 4;
				ch = '?';
			}
		}
		if (out && len + 1 < cap)
			out[len++] = ch;
	}
	if (c->p >= c->end || *c->p != '"')
		return false;
	c->p++;
	if (out && cap > 0)
		out[len] = '\0';
	return true;
}

static bool j_skip(struct jcur *c, int depth)
{
	if (depth > 32)
		return false;
	j_ws(c);
	if (c->p >= c->end)
		return false;
	if (*c->p == '"')
		return j_str(c, NULL, 0);
	if (*c->p == '[') {
		c->p++;
		j_ws(c);
		if (c->p < c->end && *c->p == ']') { c->p++; return true; }
		for (;;) {
			if (!j_skip(c, depth + 1)) return false;
			j_ws(c);
			if (c->p >= c->end) return false;
			if (*c->p == ']') { c->p++; return true; }
			if (*c->p != ',') return false;
			c->p++;
		}
	}
	if (*c->p == '{') {
		c->p++;
		j_ws(c);
		if (c->p < c->end && *c->p == '}') { c->p++; return true; }
		for (;;) {
			if (!j_str(c, NULL, 0)) return false;
			j_ws(c);
			if (c->p >= c->end || *c->p != ':') return false;
			c->p++;
			if (!j_skip(c, depth + 1)) return false;
			j_ws(c);
			if (c->p >= c->end) return false;
			if (*c->p == '}') { c->p++; return true; }
			if (*c->p != ',') return false;
			c->p++;
		}
	}
	while (c->p < c->end && !isspace((unsigned char)*c->p) &&
	       *c->p != ',' && *c->p != ']' && *c->p != '}')
		c->p++;
	return true;
}

static void seed_speaker_transform(const char *path)
{
	char *argv[] = { "wlr-randr", "--json", NULL };
	char *buf = NULL;
	size_t len = 0;
	if (run_cmd_capture(argv, 3.0, &buf, &len) != 0 || !buf) {
		printf("speaker transform query failed\n");
		fflush(stdout);
		free(buf);
		return;
	}

	char names[16][64];
	char transforms[16][32];
	char *name_ptrs[16];
	int count = 0;

	struct jcur c = { buf, buf + len };
	j_ws(&c);
	if (c.p < c.end && *c.p == '[') {
		c.p++;
		j_ws(&c);
		while (c.p < c.end && *c.p == '{' && count < 16) {
			c.p++;
			char name[64] = "";
			char tf[32] = "";
			bool enabled = false;
			j_ws(&c);
			if (c.p < c.end && *c.p == '}') {
				c.p++;
			} else {
				for (;;) {
					char key[32];
					if (!j_str(&c, key, sizeof(key))) break;
					j_ws(&c);
					if (c.p >= c.end || *c.p != ':') break;
					c.p++;
					j_ws(&c);
					if (strcmp(key, "name") == 0) {
						j_str(&c, name, sizeof(name));
					} else if (strcmp(key, "transform") == 0) {
						j_str(&c, tf, sizeof(tf));
					} else if (strcmp(key, "enabled") == 0) {
						if (c.end - c.p >= 4 && memcmp(c.p, "true", 4) == 0) {
							enabled = true;
							c.p += 4;
						} else {
							j_skip(&c, 1);
						}
					} else {
						if (!j_skip(&c, 1)) break;
					}
					j_ws(&c);
					if (c.p >= c.end) break;
					if (*c.p == '}') { c.p++; break; }
					if (*c.p != ',') break;
					c.p++;
				}
			}
			if (enabled && name[0]) {
				memcpy(names[count], name, sizeof(names[count]));
				memcpy(transforms[count], tf, sizeof(transforms[count]));
				name_ptrs[count] = names[count];
				count++;
			}
			j_ws(&c);
			if (c.p < c.end && *c.p == ',') {
				c.p++;
				j_ws(&c);
			} else {
				break;
			}
		}
	}

	const char *chosen = internal_output(name_ptrs, count);
	if (chosen) {
		for (int i = 0; i < count; i++) {
			if (name_ptrs[i] == chosen && is_valid_transform(transforms[i])) {
				publish_speaker_transform(path, transforms[i]);
				break;
			}
		}
	}
	free(buf);
}

/* The panel's name, once found: a turn then runs one wlr-randr, not two.
 * Forgotten when a request fails, so the next try looks it up again. */
static char panel[64];

/* Returns: 1 applied, 0 no eligible output, -1 error */
static int apply_orientation(enum orient value, const char *speaker_transform)
{
	const char *name = orient_name(value);
	const char *tf = orient_transform(value);
	if (!name || !tf)
		return 0;

	if (!panel[0]) {
		double started = monotonic_now();
		TRACE("output query start orientation=%s", name);

		char *qargv[] = { "wlr-randr", NULL };
		char *buf = NULL;
		if (run_cmd_capture(qargv, 3.0, &buf, NULL) != 0 || !buf) {
			free(buf);
			return -1;
		}

		char outputs[16][64];
		char *ptrs[16];
		int count = 0;
		char *p = buf;
		while (*p && count < 16) {
			char *nl = strchr(p, '\n');
			if (nl)
				*nl = '\0';
			if (*p && !isspace((unsigned char)*p)) {
				size_t len = 0;
				while (p[len] && !isspace((unsigned char)p[len]) && len + 1 < sizeof(outputs[0]))
					len++;
				memcpy(outputs[count], p, len);
				outputs[count][len] = '\0';
				ptrs[count] = outputs[count];
				count++;
			}
			if (!nl)
				break;
			p = nl + 1;
		}
		free(buf);

		const char *output = internal_output(ptrs, count);
		if (!output)
			return 0;
		snprintf(panel, sizeof(panel), "%s", output);
		TRACE("output query done ms=%.0f", (monotonic_now() - started) * 1000.0);
	}

	double queried = monotonic_now();
	TRACE("request %s %s", panel, tf);
	char *sargv[] = { "wlr-randr", "--output", panel, "--transform", (char *)tf, NULL };
	if (run_cmd_capture(sargv, 4.0, NULL, NULL) != 0) {
		panel[0] = '\0';
		return -1;
	}

	TRACE("output request done ms=%.0f", (monotonic_now() - queried) * 1000.0);
	if (speaker_transform)
		publish_speaker_transform(speaker_transform, tf);
	printf("rotation applied: %s %s -> %s\n", panel, name, tf);
	fflush(stdout);
	return 1;
}

/* --------------------------------------------------------------------------
 * monitor-sensor lifecycle
 * -------------------------------------------------------------------------- */

struct monitor_proc {
	pid_t pid;
	int fd;
};

static bool start_monitor(struct monitor_proc *m)
{
	m->pid = -1;
	m->fd = -1;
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
		dup2(pipefd[1], STDOUT_FILENO);
		if (pipefd[1] > STDERR_FILENO)
			close(pipefd[1]);
		execlp("monitor-sensor", "monitor-sensor", "--accel", (char *)NULL);
		_exit(127);
	}

	close(pipefd[1]);
	set_cloexec_nonblock(pipefd[0]);
	m->pid = pid;
	m->fd = pipefd[0];
	return true;
}

static void stop_monitor(struct monitor_proc *m)
{
	if (m->pid > 0) {
		kill(m->pid, SIGTERM);
		double deadline = monotonic_now() + 2.0;
		int status = 0;
		for (;;) {
			pid_t w = waitpid(m->pid, &status, WNOHANG);
			if (w == m->pid || (w < 0 && errno != EINTR))
				break;
			if (monotonic_now() >= deadline) {
				kill(m->pid, SIGKILL);
				while (waitpid(m->pid, &status, 0) < 0 && errno == EINTR)
					;
				break;
			}
			sleep_ms(10);
		}
		m->pid = -1;
	}
	if (m->fd >= 0) {
		close(m->fd);
		m->fd = -1;
	}
}

/* --------------------------------------------------------------------------
 * Unit-test harness (--test)
 * -------------------------------------------------------------------------- */

static int run_test_mode(void)
{
	struct orientation_state ostate;
	orientation_init(&ostate, 0.4, 0.75, 0.6, 1.2);
	struct turning_state tstate;
	turning_init(&tstate, "/nonexistent", 40.0, 0.25);

	char line[1024];
	while (fgets(line, sizeof(line), stdin)) {
		size_t len = strlen(line);
		while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r'))
			line[--len] = '\0';

		if (strncmp(line, "parse ", 6) == 0) {
			char tok[64];
			if (extract_orientation_token(line + 6, tok, sizeof(tok)))
				printf("VAL %s\n", tok);
			else
				printf("NONE\n");
		} else if (strncmp(line, "orient_init ", 12) == 0) {
			double settle = 0.4, cooldown = 0.75, hold = 0.6, lag = 1.2;
			sscanf(line + 12, "%lf %lf %lf %lf", &settle, &cooldown, &hold, &lag);
			orientation_init(&ostate, settle, cooldown, hold, lag);
			printf("OK\n");
		} else if (strncmp(line, "observe ", 8) == 0) {
			char val[32];
			double now = 0.0;
			if (sscanf(line + 8, "%31s %lf", val, &now) == 2)
				orientation_observe(&ostate, parse_known_orient(val), now);
			printf("OK\n");
		} else if (strncmp(line, "committed ", 10) == 0) {
			char val[32];
			double now = 0.0;
			if (sscanf(line + 10, "%31s %lf", val, &now) == 2)
				orientation_committed(&ostate, parse_known_orient(val), now);
			printf("OK\n");
		} else if (strncmp(line, "ready ", 6) == 0) {
			double now = 0.0;
			int locked = 0, turning = 0;
			char facing_s[32] = "none";
			sscanf(line + 6, "%lf %d %d %31s", &now, &locked, &turning, facing_s);
			enum orient facing = strcmp(facing_s, "none") == 0
				? ORIENT_NONE : parse_known_orient(facing_s);
			enum orient r = orientation_ready(&ostate, now, locked != 0,
							  turning != 0, facing);
			const char *rn = orient_name(r);
			if (rn)
				printf("VAL %s\n", rn);
			else
				printf("NONE\n");
		} else if (strcmp(line, "turning_reset") == 0) {
			turning_init(&tstate, "/nonexistent", 40.0, 0.25);
			printf("OK\n");
		} else if (strncmp(line, "turning_matrix ", 15) == 0) {
			double m[2][3];
			if (sscanf(line + 15, "%lf %lf %lf %lf %lf %lf",
				   &m[0][0], &m[0][1], &m[0][2],
				   &m[1][0], &m[1][1], &m[1][2]) == 6)
				memcpy(tstate.matrix, m, sizeof(m));
			printf("OK\n");
		} else if (strncmp(line, "turning_sample ", 15) == 0) {
			double now, x, y, z;
			if (sscanf(line + 15, "%lf %lf %lf %lf", &now, &x, &y, &z) == 4)
				turning_sample_xyz(&tstate, now, x, y, z);
			printf("OK\n");
		} else if (strncmp(line, "turning_judged ", 15) == 0) {
			turning_judged(&tstate, parse_known_orient(line + 15));
			printf("OK\n");
		} else if (strcmp(line, "turning_facing") == 0) {
			const char *fn = orient_name(turning_trusted_facing(&tstate));
			if (fn)
				printf("VAL %s\n", fn);
			else
				printf("NONE\n");
		} else if (strcmp(line, "turning_is") == 0) {
			printf("VAL %d\n", turning_is_turning(&tstate) ? 1 : 0);
		} else {
			printf("ERR\n");
		}
		fflush(stdout);
	}
	return 0;
}

/* --------------------------------------------------------------------------
 * Main daemon loop
 * -------------------------------------------------------------------------- */

static double env_double(const char *name, double def)
{
	const char *v = getenv(name);
	if (!v || !*v)
		return def;
	char *end = NULL;
	double parsed = strtod(v, &end);
	return (end != v && isfinite(parsed)) ? parsed : def;
}

/* Events in place of clocks: these return -1 where the kernel has no such
 * event, and the loop then checks the lock or the compositor once a second. */

/* The lock is a file that comes and goes, so watch the directory it lives in. */
static int watch_lock_dir(const char *lock_path)
{
#ifdef __linux__
	char dir[PATH_MAX];
	snprintf(dir, sizeof(dir), "%s", lock_path);
	char *slash = strrchr(dir, '/');
	if (!slash)
		return -1;
	*slash = '\0';
	int fd = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
	if (fd >= 0 && inotify_add_watch(fd, dir, IN_CREATE | IN_DELETE | IN_MOVED_FROM |
					 IN_MOVED_TO | IN_MOVE_SELF) < 0) {
		close(fd);
		fd = -1;
	}
	return fd;
#else
	(void)lock_path;
	return -1;
#endif
}

/* Drains the watch; false once it no longer watches the lock's directory:
 * removed, or moved away (a watch follows its directory, not the path). */
static bool lock_watch_alive(int fd)
{
#ifdef __linux__
	char buf[4096] __attribute__((aligned(__alignof__(struct inotify_event))));
	bool alive = true;
	ssize_t n;
	while ((n = read(fd, buf, sizeof(buf))) > 0) {
		for (char *p = buf; p < buf + n;) {
			const struct inotify_event *ev = (const struct inotify_event *)p;
			if (ev->mask & (IN_IGNORED | IN_MOVE_SELF))
				alive = false;
			p += sizeof(*ev) + ev->len;
		}
	}
	return alive;
#else
	(void)fd;
	return false;
#endif
}

/* Readable once the compositor has exited, reaped or not. */
static int watch_parent(pid_t parent)
{
#if defined(__linux__) && defined(SYS_pidfd_open)
	return parent > 0 ? (int)syscall(SYS_pidfd_open, parent, 0) : -1;
#else
	(void)parent;
	return -1;
#endif
}

int main(int argc, char **argv)
{
	if (argc > 1 && strcmp(argv[1], "--test") == 0)
		return run_test_mode();

	char lock_path[PATH_MAX];
	const char *xdg_config = getenv("XDG_CONFIG_HOME");
	if (xdg_config && *xdg_config) {
		snprintf(lock_path, sizeof(lock_path), "%s/omarchy/rotation-lock", xdg_config);
	} else {
		const char *home = getenv("HOME");
		snprintf(lock_path, sizeof(lock_path), "%s/.config/omarchy/rotation-lock",
			 home ? home : "");
	}

	struct orientation_state state;
	orientation_init(&state,
			 env_double("ROTATE_SETTLE", 0.4),
			 env_double("ROTATE_COOLDOWN", 0.75),
			 0.6, 1.2);

	const char *parent_env = getenv("LABWC_PID");
	pid_t parent = parent_env ? (pid_t)strtol(parent_env, NULL, 10) : 0;

	char speaker_path[PATH_MAX];
	const char *speaker_transform = NULL;
	const char *runtime = getenv("XDG_RUNTIME_DIR");
	struct stat st;
	if (runtime && *runtime && stat(J120_SPEAKERS, &st) == 0 && S_ISDIR(st.st_mode)) {
		snprintf(speaker_path, sizeof(speaker_path),
			 "%s/omarchy-j120-speaker-transform", runtime);
		speaker_transform = speaker_path;
		seed_speaker_transform(speaker_transform);
	}

	const char *accel_glob = getenv("ROTATE_ACCEL");
	if (!accel_glob)
		accel_glob = "/sys/bus/iio/devices/iio:device*";
	char pattern[PATH_MAX];
	snprintf(pattern, sizeof(pattern), "%s/in_accel_x_raw", accel_glob);

	bool has_sensors = false;
	struct turning_state motion_storage;
	struct turning_state *motion = NULL;
	glob_t g;
	if (glob(pattern, 0, NULL, &g) == 0 && g.gl_pathc > 0) {
		has_sensors = true;
		char dir[PATH_MAX];
		snprintf(dir, sizeof(dir), "%s", g.gl_pathv[0]);
		char *slash = strrchr(dir, '/');
		if (slash)
			*slash = '\0';
		turning_init(&motion_storage, dir, 40.0, 0.25);
		motion = &motion_storage;
	}
	globfree(&g);

	double discovery_timeout = env_double("ROTATE_DISCOVERY_TIMEOUT", 15.0);
	double started = monotonic_now();
	bool saw_proxy = false;

	if (pipe(g_wake) == 0) {
		set_cloexec_nonblock(g_wake[0]);
		set_cloexec_nonblock(g_wake[1]);
	}
	int lock_fd = watch_lock_dir(lock_path);
	int parent_fd = watch_parent(parent);
	bool locked = false;	/* read after every wake, before it is used */

	struct sigaction sa;
	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = handle_signal;
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGINT, &sa, NULL);

	struct monitor_proc monitor;
	if (!start_monitor(&monitor)) {
		perror("start_monitor");
		return 1;
	}

	bool has_restart_at = false;
	double restart_at = 0.0;
	char pending[8192];
	size_t pending_len = 0;
	bool discard_line = false;
	bool eof = false;

	while (g_running) {
		if (parent > 0) {
			if (kill(parent, 0) < 0 && errno == ESRCH)
				break;
		}

		/* A pending, unlocked turn samples the accelerometer every 100 ms
		 * and wakes the moment its settle time and cooldown have passed.
		 * Everything else is an event, except where the kernel offers none. */
		bool waiting = orientation_waiting(&state);
		int wait_ms = -1;
		if (eof) {
			wait_ms = 100;
		} else if (waiting && !locked) {
			double due = orientation_due(&state) - monotonic_now();
			wait_ms = (due > 0.0 && due < 0.1) ? (int)ceil(due * 1000.0) : 100;
		} else if ((parent > 0 && parent_fd < 0) ||
			   (lock_fd < 0 && locked && waiting) ||
			   (!has_sensors && !saw_proxy && discovery_timeout > 0.0)) {
			wait_ms = 1000;
		}

		struct pollfd pfd[4] = {
			{ .fd = eof ? -1 : monitor.fd, .events = POLLIN },
			{ .fd = lock_fd, .events = POLLIN },
			{ .fd = parent_fd, .events = POLLIN },
			{ .fd = g_wake[0], .events = POLLIN },
		};
		int r = poll(pfd, 4, wait_ms);
		if (r > 0 && pfd[2].revents)
			break;	/* the compositor is gone */
		if (r > 0 && pfd[1].revents && !lock_watch_alive(lock_fd)) {
			close(lock_fd);
			lock_fd = -1;
		}
		if (r > 0 && (pfd[0].revents & (POLLIN | POLLHUP | POLLERR))) {
			for (;;) {
				char chunk[8192];
				ssize_t n = read(monitor.fd, chunk, sizeof(chunk));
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
				for (ssize_t i = 0; i < n && g_running; i++) {
					char c = chunk[i];
					if (c == '\n') {
						if (!discard_line) {
							pending[pending_len] = '\0';
							if (strstr(pending, "=== No accelerometer") && !has_sensors) {
								printf("rotation: no accelerometer; exiting\n");
								fflush(stdout);
								g_running = 0;
								break;
							}
							if (strstr(pending, "=== Has accelerometer") ||
							    strstr(pending, "iio-sensor-proxy appeared"))
								saw_proxy = true;
							char tok[64];
							if (extract_orientation_token(pending, tok, sizeof(tok))) {
								saw_proxy = true;
								TRACE("sensor orientation=%s", tok);
								orientation_observe(&state, parse_known_orient(tok),
										    monotonic_now());
							}
						}
						pending_len = 0;
						discard_line = false;
					} else if (!discard_line) {
						if (pending_len + 1 < sizeof(pending))
							pending[pending_len++] = c;
						else
							discard_line = true;
					}
				}
			}
		}

		double now = monotonic_now();
		if (!g_running)
			break;

		if (!has_sensors && !saw_proxy && discovery_timeout > 0.0 &&
		    now - started >= discovery_timeout) {
			printf("rotation: no accelerometer or iio-sensor-proxy after discovery window; exiting\n");
			fflush(stdout);
			break;
		}

		locked = (access(lock_path, F_OK) == 0);
		if (motion) {
			if (orientation_waiting(&state) && !locked)
				turning_sample(motion, now);
			else
				turning_forget(motion);
		}

		enum orient ready = orientation_ready(
			&state, now, locked,
			motion && turning_is_turning(motion),
			motion ? turning_trusted_facing(motion) : ORIENT_NONE);

		if (ready != ORIENT_NONE) {
			TRACE("stable orientation=%s waited_ms=%.0f",
			      orient_name(ready), (now - state.since) * 1000.0);
			int rc = apply_orientation(ready, speaker_transform);
			if (rc == 1) {
				orientation_committed(&state, ready, now);
				if (motion)
					turning_judged(motion, ready);
			} else {
				if (rc < 0) {
					printf("rotation failed\n");
					fflush(stdout);
				}
				/* Retry at the cooldown's pace, also when no output
				 * fits: not a wlr-randr every 100 ms. */
				state.last_apply = now;
			}
		}

		if (eof) {
			if (!(locked || state.pending == ORIENT_NONE || state.pending == state.applied ||
			      now - state.since > state.settle + state.cooldown + 5.0))
				continue;
			if (!parent)
				break;
			if (!has_restart_at) {
				printf("rotation: monitor-sensor ended; restarting\n");
				fflush(stdout);
				has_restart_at = true;
				restart_at = now + 2.0;
			} else if (now >= restart_at) {
				stop_monitor(&monitor);
				if (!start_monitor(&monitor))
					break;
				pending_len = 0;
				discard_line = false;
				eof = false;
				has_restart_at = false;
			}
		}
	}

	stop_monitor(&monitor);
	return 0;
}
