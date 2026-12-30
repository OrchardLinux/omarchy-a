/* Session controller for the theme-matched Wayland keyboard, and its policy.
 *
 *     omarchy-keyboard show|hide|toggle   what the person asks for (the control center's
 *                                         keyboard tile, a keyboard button)
 *     omarchy-keyboard quiet              the window opening next was not asked for by a tap
 *     omarchy-keyboard hold|release       a shell surface (the control center, the notification
 *                                         center, a bar panel) is over the app
 *                                         and has its keyboard: its field going off is no reason
 *     omarchy-keyboard listen             the policy: reads the compositor's facts on stdin
 *     omarchy-keyboard restart|run        (re)start the keyboard process itself
 *
 * When it opens or closes on its own is decided here and nowhere else; no app,
 * the shell included, opens or closes it. Two states:
 *
 *   enabled  off after a key on a physical keyboard; on again by the tile, or
 *            by a tap on a field that already has focus
 *   visible  shown whenever a field takes focus or asks for it, while enabled;
 *            hidden when that field goes, a physical key is typed, or the tile
 *            turns it off (which also turns enabled off)
 *
 * Each window keeps it as it left it. When a window's field loses the focus
 * (to the control center, a dialog, the lock screen, the overview, another
 * window), whether the keyboard was up is that window's; when the field comes
 * back by itself, so does the keyboard, or it stays away. Only the person
 * changes that: a tap on a field, putting it away, the tile. A window met for
 * the first time goes by `visible` above. (Labwc tells which window a field is
 * in; without that, every field is met for the first time.)
 * The
 * compositor only reports facts, one line each on `listen`'s standard input
 * (Labwc: <onScreenKeyboard listener="omarchy-keyboard listen" />, see its
 * input/osk.h): text fields going on and off, apps asking for the keyboard,
 * taps, keys typed on a physical keyboard, how many such keyboards there are.
 */

#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <linux/sched.h>
#include <linux/sched/types.h>
#include <sys/syscall.h>
#endif

static char g_binary[PATH_MAX];
static char g_pid_file[PATH_MAX];
static char g_state_file[PATH_MAX];
static char g_log_file[PATH_MAX];
static char g_policy_socket[PATH_MAX];
static const char *g_argv0 = "omarchy-keyboard";

static void init_paths(void)
{
	const char *root = getenv("OMARCHY_PATH");
	if (!root)
		root = "/usr/share/omarchy";
	const char *runtime = getenv("XDG_RUNTIME_DIR");
	if (!runtime)
		runtime = "/tmp";

	snprintf(g_binary, sizeof(g_binary),
		 "%s/trials/wvkbd-mobintl-v0.20-font18-special15-state", root);
	snprintf(g_pid_file, sizeof(g_pid_file), "%s/omarchy-keyboard.pid", runtime);
	snprintf(g_state_file, sizeof(g_state_file), "%s/omarchy-keyboard-visible", runtime);
	snprintf(g_log_file, sizeof(g_log_file), "%s/omarchy-keyboard.log", runtime);
	snprintf(g_policy_socket, sizeof(g_policy_socket), "%s/omarchy-keyboard.sock", runtime);
}

static double monotonic_now(void *ctx)
{
	(void)ctx;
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

static char *trim_whitespace(char *s)
{
	while (*s && isspace((unsigned char)*s))
		s++;
	size_t len = strlen(s);
	while (len > 0 && isspace((unsigned char)s[len - 1]))
		s[--len] = '\0';
	return s;
}

/* The file's bytes, NUL terminated, and their count in *out_len. */
static bool read_small_file_len(const char *path, char *buf, size_t cap, size_t *out_len)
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
	*out_len = total;
	return true;
}

static bool read_small_file(const char *path, char *buf, size_t cap)
{
	size_t len;
	return read_small_file_len(path, buf, cap, &len);
}

static bool write_small_file(const char *path, const char *data)
{
	int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
	if (fd < 0)
		return false;
	size_t len = strlen(data);
	size_t off = 0;
	while (off < len) {
		ssize_t n = write(fd, data + off, len - off);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			close(fd);
			return false;
		}
		off += (size_t)n;
	}
	return close(fd) == 0;
}

/* The binary's path as /proc/PID/exe names it, also once an update has
 * removed the file itself. */
static bool binary_path(char out[PATH_MAX])
{
	if (realpath(g_binary, out))
		return true;
	char dir[PATH_MAX];
	char resolved[PATH_MAX];
	snprintf(dir, sizeof(dir), "%s", g_binary);
	char *slash = strrchr(dir, '/');
	if (!slash || slash == dir)
		return false;
	*slash = '\0';
	if (!realpath(dir, resolved))
		return false;
	int n = snprintf(out, PATH_MAX, "%s/%s", resolved, slash + 1);
	return n > 0 && n < PATH_MAX;
}

static pid_t live_pid(void)
{
	char buf[64];
	if (!read_small_file(g_pid_file, buf, sizeof(buf)))
		return 0;
	char *s = trim_whitespace(buf);
	if (*s == '\0')
		return 0;
	char *end = NULL;
	errno = 0;
	long val = strtol(s, &end, 10);
	if (errno != 0 || end == s || *end != '\0' || val <= 0)
		return 0;

	char proc_exe[64];
	char exe[PATH_MAX];
	char binary[PATH_MAX];
	snprintf(proc_exe, sizeof(proc_exe), "/proc/%ld/exe", val);
	ssize_t n = readlink(proc_exe, exe, sizeof(exe) - 1);
	if (n < 0)
		return 0;
	exe[n] = '\0';
	if (!binary_path(binary))
		return 0;
	/* A package update replaces the binary under the running keyboard: the
	 * kernel then names its old file with " (deleted)" after the path. */
	size_t len = strlen(binary);
	if (strncmp(exe, binary, len) != 0 ||
	    (exe[len] != '\0' && strcmp(exe + len, " (deleted)") != 0))
		return 0;
	return (pid_t)val;
}

static bool visible(void *ctx)
{
	(void)ctx;
	char buf[32];
	if (!read_small_file(g_state_file, buf, sizeof(buf)))
		return false;
	return strcmp(trim_whitespace(buf), "1") == 0;
}

static void launch(void)
{
	char self_path[PATH_MAX];
	const char *exe = realpath("/proc/self/exe", self_path);
	if (!exe)
		exe = g_argv0;

	int log_fd = open(g_log_file, O_WRONLY | O_CREAT | O_APPEND, 0644);
	if (log_fd < 0) {
		perror("open log_file");
		exit(1);
	}

	pid_t first = fork();
	if (first < 0) {
		close(log_fd);
		perror("fork");
		exit(1);
	}
	if (first == 0) {
		/* Double-fork so the daemon is reparented to init and never zombies. */
		pid_t second = fork();
		if (second < 0)
			_exit(127);
		if (second > 0)
			_exit(0);

		setsid();
		int devnull = open("/dev/null", O_RDONLY);
		if (devnull >= 0) {
			dup2(devnull, STDIN_FILENO);
			if (devnull > STDERR_FILENO)
				close(devnull);
		}
		dup2(log_fd, STDOUT_FILENO);
		dup2(log_fd, STDERR_FILENO);
		if (log_fd > STDERR_FILENO)
			close(log_fd);

		execl(exe, exe, "run", (char *)NULL);
		_exit(127);
	}

	close(log_fd);
	int status = 0;
	while (waitpid(first, &status, 0) < 0 && errno == EINTR)
		;
}

static pid_t wait_for_start(void)
{
	char status_path[64];
	char buf[4096];

	for (int i = 0; i < 40; i++) {
		pid_t pid = live_pid();
		if (pid > 0) {
			snprintf(status_path, sizeof(status_path),
				 "/proc/%ld/status", (long)pid);
			if (read_small_file(status_path, buf, sizeof(buf))) {
				char *p = buf;
				while (*p) {
					char *nl = strchr(p, '\n');
					if (nl)
						*nl = '\0';
					if (strncmp(p, "SigBlk:", 7) == 0) {
						char *val = trim_whitespace(p + 7);
						char *end = NULL;
						unsigned long long mask = strtoull(val, &end, 16);
						if (end != val &&
						    (mask & (1ULL << (SIGUSR2 - 1))))
							return pid;
						break;
					}
					if (!nl)
						break;
					p = nl + 1;
				}
			}
		}
		sleep_ms(50);
	}
	fprintf(stderr, "Keyboard did not start; see %s\n", g_log_file);
	exit(1);
}

static void show_keyboard(void *ctx)
{
	(void)ctx;
	pid_t pid = live_pid();
	if (!pid) {
		launch();
		pid = wait_for_start();
	}
	kill(pid, SIGUSR2);
}

static void hide_keyboard(void *ctx)
{
	(void)ctx;
	pid_t pid = live_pid();
	if (pid)
		kill(pid, SIGUSR1);
}

/* --------------------------------------------------------------------------
 * Auto-show / auto-hide policy
 * -------------------------------------------------------------------------- */

#define POLICY_TAP_MS        350
#define POLICY_TAP_PX        12
#define POLICY_TOUCH_WINDOW  0.6
#define POLICY_SHOW_WAIT     0.5
#define POLICY_HIDE_DELAY    0.25
#define POLICY_WINDOWS       32

/* What a window left: whether the keyboard was up as its field went. */
struct policy_window {
	unsigned id;
	bool open;
	unsigned long used;
};

struct policy {
	void (*show)(void *);
	void (*hide)(void *);
	bool (*visible)(void *);
	double (*now)(void *);
	void *ctx;

	int field;
	double touched_until;
	double tapped_until;
	double asked_until;
	bool has_hide_at;
	double hide_at;
	bool hide_asked;
	bool pressing;
	bool opened_here;
	/* labwc's overview is open: the keyboard is drawn into its window's
	 * card, and that window losing focus there does not put it away. */
	bool overview;
	bool hardware;
	/* Shell surfaces over the app holding it (hold … release): counted, as
	 * one can open over another. */
	int holds;
	int field_at_press;
	double quiet_until;
	double field_on_at;
	bool field_seen;
	int keyboards;
	/* Labwc's `window ID`: the window of the next field on, and of the
	 * field on now (0: not told). */
	unsigned next_window;
	unsigned field_window;
	/* The field's window came back with the keyboard put away: only the
	 * person brings it up again, not the app asking by itself. */
	bool kept_away;
	struct policy_window windows[POLICY_WINDOWS];
	unsigned long windows_used;
};

static void policy_init(struct policy *p,
			void (*show_fn)(void *),
			void (*hide_fn)(void *),
			bool (*visible_fn)(void *),
			double (*now_fn)(void *),
			void *ctx)
{
	memset(p, 0, sizeof(*p));
	p->show = show_fn;
	p->hide = hide_fn;
	p->visible = visible_fn;
	p->now = now_fn;
	p->ctx = ctx;
}

static void policy_open(struct policy *p)
{
	p->touched_until = 0.0;
	p->tapped_until = 0.0;
	p->asked_until = 0.0;
	p->has_hide_at = false;
	p->hide_asked = false;
	p->kept_away = false;
	if (p->hardware)
		return;
	/* One already up stays whose it is: the person's stays when a field
	 * goes, one a field brought up goes with the fields. */
	if (p->visible(p->ctx))
		return;
	p->opened_here = true;
	p->show(p->ctx);
}

static void policy_close(struct policy *p)
{
	p->has_hide_at = false;
	p->hide_asked = false;
	if (p->opened_here) {
		p->opened_here = false;
		/* Not again when the person already put it away (a swipe). */
		if (p->visible(p->ctx))
			p->hide(p->ctx);
	}
}

static struct policy_window *policy_window_find(struct policy *p, unsigned id)
{
	for (int i = 0; id && i < POLICY_WINDOWS; i++) {
		if (p->windows[i].id == id)
			return &p->windows[i];
	}
	return NULL;
}

/* The window's field went: it keeps the keyboard as it is now. A window not
 * kept yet takes the place of the one that left longest ago. */
static void policy_window_leave(struct policy *p, unsigned id)
{
	if (!id)
		return;
	struct policy_window *w = policy_window_find(p, id);
	if (!w) {
		w = &p->windows[0];
		for (int i = 1; i < POLICY_WINDOWS; i++) {
			if (p->windows[i].used < w->used)
				w = &p->windows[i];
		}
		w->id = id;
	}
	w->open = p->visible(p->ctx);
	w->used = ++p->windows_used;
}

static bool parse_nonneg_int(const char *s, int *out)
{
	if (!s || !*s)
		return false;
	for (const char *c = s; *c; c++) {
		if (!isdigit((unsigned char)*c))
			return false;
	}
	errno = 0;
	long v = strtol(s, NULL, 10);
	if (errno != 0 || v < 0 || v > INT_MAX)
		return false;
	*out = (int)v;
	return true;
}

static void policy_fact(struct policy *p, const char *line)
{
	double now = p->now(p->ctx);
	char copy[512];
	size_t n = strlen(line);
	if (n >= sizeof(copy))
		return;
	memcpy(copy, line, n + 1);

	char *words[4];
	int count = 0;
	char *cur = copy;
	while (*cur) {
		while (*cur && isspace((unsigned char)*cur))
			cur++;
		if (!*cur)
			break;
		if (count == 4) {
			count++;
			break;
		}
		words[count++] = cur;
		while (*cur && !isspace((unsigned char)*cur))
			cur++;
		if (*cur)
			*cur++ = '\0';
	}

	int v1 = 0, v2 = 0;
	if (count == 2 && strcmp(words[0], "window") == 0 &&
	    parse_nonneg_int(words[1], &v1)) {
		p->next_window = (unsigned)v1;
	} else if (count == 3 && strcmp(words[0], "field") == 0 &&
	    strcmp(words[1], "on") == 0 && parse_nonneg_int(words[2], &v1)) {
		unsigned window = p->next_window;
		/* Straight from another window's field: that one keeps what it had. */
		if (p->field && p->field_window && p->field_window != window)
			policy_window_leave(p, p->field_window);
		/* Another field after one went: its own, not the last one's. */
		if (p->field == 0 && p->field_seen)
			p->field_on_at = now;
		p->field_seen = true;
		p->field = v1;
		p->field_window = window;
		p->has_hide_at = false;
		p->hide_asked = false;
		p->kept_away = false;
		/* Its window back, the field coming on by itself: the keyboard as
		 * the window left it. A version 1 field coming on with a tap is the
		 * person's (it cannot ask); a version 2 one asks (show). */
		struct policy_window *w = policy_window_find(p, window);
		if (w && !(v1 < 2 && now < p->touched_until)) {
			if (w->open) {
				policy_open(p);
			} else {
				p->kept_away = true;
				policy_close(p);
			}
			return;
		}
		/* A field taking focus, by a tap or by itself: open while enabled;
		 * not in a window opened only to read (quiet). */
		if (now >= p->quiet_until)
			policy_open(p);
	} else if (count == 2 && strcmp(words[0], "field") == 0 &&
		   strcmp(words[1], "off") == 0) {
		/* Its window keeps the keyboard as it is as the field goes. */
		policy_window_leave(p, p->field_window);
		p->field_window = 0;
		p->kept_away = false;
		p->field = 0;
		if (p->opened_here && !p->holds && !p->overview) {
			p->has_hide_at = true;
			p->hide_at = now + POLICY_HIDE_DELAY;
		}
	} else if (count == 1 && strcmp(words[0], "show") == 0) {
		/* The app asks right after a touch. When its field already had
		 * focus at the press, the finger landed on that field: the person
		 * asking for the keyboard again, after typing on a physical one
		 * too. A tap elsewhere (a button) brings no request; a tap that
		 * moves focus to a field is not asking again. */
		if (now < p->touched_until && p->field_at_press > 0)
			p->hardware = false;
		/* Asked by itself as a window comes back (quiet, no touch): the
		 * app's, not the person's; a keyboard they put away stays away. */
		if (now < p->quiet_until && now >= p->touched_until)
			return;
		/* Its window came back with it put away: the app asking by itself
		 * is not the person asking. */
		if (p->kept_away && now >= p->touched_until)
			return;
		/* A field asking for it: open while enabled. */
		policy_open(p);
	} else if (count == 1 && strcmp(words[0], "hide") == 0) {
		/* A hide just after another field took focus is the previous
		 * field's (the lock screen going as the search comes on). */
		if (p->field && p->field_on_at > 0.0 && now - p->field_on_at < POLICY_HIDE_DELAY)
			return;
		if (p->opened_here && !p->overview) {
			p->has_hide_at = true;
			p->hide_at = now + POLICY_HIDE_DELAY;
			p->hide_asked = true;
		}
	} else if (count == 2 && strcmp(words[0], "overview") == 0 &&
		   parse_nonneg_int(words[1], &v1)) {
		/* The overview opening holds it, as it is in a card; closing on a
		 * window without a field (another one) puts it away. */
		p->overview = v1 != 0;
		p->has_hide_at = false;
		p->hide_asked = false;
		if (!p->overview) {
			/* labwc tells this before the window it brings back has the
			 * focus again: its field coming back is not the person's
			 * choice, so a keyboard they put away stays away. */
			p->touched_until = 0.0;
			p->tapped_until = 0.0;
			p->asked_until = 0.0;
			p->quiet_until = now + POLICY_TOUCH_WINDOW;
			if (p->opened_here && !p->holds && !p->field) {
				p->has_hide_at = true;
				p->hide_at = now + POLICY_HIDE_DELAY;
			}
		}
	} else if (count == 1 && strcmp(words[0], "frame") == 0) {
		/* labwc: a press on a window's frame (moving it), told before that
		 * window has the focus: its field coming back with the focus is
		 * not the person's choice. */
		p->touched_until = 0.0;
		p->tapped_until = 0.0;
		p->asked_until = 0.0;
		p->quiet_until = now + POLICY_TOUCH_WINDOW;
	} else if (count == 1 && strcmp(words[0], "restore") == 0) {
		/* labwc: the window it was up in is in front again (it went with
		 * that window): up again, while enabled. */
		p->has_hide_at = false;
		p->hide_asked = false;
		p->quiet_until = 0.0;
		policy_open(p);
	} else if (count == 1 && strcmp(words[0], "home") == 0) {
		/* The windows went to the home screen: no keyboard there, whoever
		 * opened it. It stays enabled for the next field. */
		p->has_hide_at = false;
		p->hide_asked = false;
		p->opened_here = false;
		p->overview = false;
		if (p->visible(p->ctx))
			p->hide(p->ctx);
	} else if (count == 1 && strcmp(words[0], "press") == 0) {
		p->touched_until = now + POLICY_TOUCH_WINDOW;
		p->pressing = true;
		p->field_at_press = p->field;
	} else if (count == 3 && strcmp(words[0], "release") == 0 &&
		   parse_nonneg_int(words[1], &v1) &&
		   parse_nonneg_int(words[2], &v2)) {
		p->pressing = false;
		if (v1 <= POLICY_TAP_MS && v2 <= POLICY_TAP_PX) {
			p->touched_until = now + POLICY_TOUCH_WINDOW;
			p->tapped_until = now + POLICY_TOUCH_WINDOW;
			if (p->field > 0 && p->field < 2)
				policy_open(p);
		} else {
			p->touched_until = 0.0;
			p->tapped_until = 0.0;
		}
	} else if (count == 1 && strcmp(words[0], "key") == 0) {
		if (p->keyboards > 0) {
			p->hardware = true;
			p->touched_until = 0.0;
			p->tapped_until = 0.0;
			p->asked_until = 0.0;
			p->opened_here = false;
			if (p->visible(p->ctx))
				p->hide(p->ctx);
		}
	} else if (count == 2 && strcmp(words[0], "keyboards") == 0 &&
		   parse_nonneg_int(words[1], &v1)) {
		p->keyboards = v1;
		if (p->keyboards == 0)
			p->hardware = false;
	}
}

static void policy_person(struct policy *p, const char *action)
{
	if (strcmp(action, "hold") == 0) {
		p->holds++;
		p->has_hide_at = false;
		p->hide_asked = false;
		return;
	}
	if (strcmp(action, "release") == 0) {
		if (p->holds > 0)
			p->holds--;
		if (!p->holds && p->opened_here && !p->field) {
			p->has_hide_at = true;
			p->hide_at = p->now(p->ctx) + POLICY_HIDE_DELAY;
		}
		return;
	}
	if (strcmp(action, "quiet") == 0) {
		p->touched_until = 0.0;
		p->tapped_until = 0.0;
		p->asked_until = 0.0;
		p->quiet_until = p->now(p->ctx) + POLICY_TOUCH_WINDOW;
		return;
	}
	/* The tile turning it off: hidden, and disabled until the tile or a tap
	 * on a focused field turns it on again. */
	if (strcmp(action, "disable") == 0) {
		p->hardware = true;
		p->opened_here = false;
		p->has_hide_at = false;
		p->hide_asked = false;
		return;
	}
	p->opened_here = false;
	p->has_hide_at = false;
	if (strcmp(action, "show") == 0)
		p->hardware = false;
}

static void policy_tick(struct policy *p)
{
	if (p->has_hide_at && p->now(p->ctx) >= p->hide_at) {
		if (p->hide_asked || !p->field)
			policy_close(p);
		p->has_hide_at = false;
		p->hide_asked = false;
	}
}

/* --------------------------------------------------------------------------
 * Policy IPC & compositor listener
 * -------------------------------------------------------------------------- */

static void tell_policy(const char *action)
{
	struct sockaddr_un addr;
	memset(&addr, 0, sizeof(addr));
	addr.sun_family = AF_UNIX;
	if (strlen(g_policy_socket) >= sizeof(addr.sun_path))
		return;
	memcpy(addr.sun_path, g_policy_socket, strlen(g_policy_socket) + 1);

	int fd = socket(AF_UNIX, SOCK_DGRAM, 0);
	if (fd < 0)
		return;
	(void)sendto(fd, action, strlen(action), 0,
		     (struct sockaddr *)&addr, sizeof(addr));
	close(fd);
}

static void listen_loop(void)
{
	struct policy pol;
	policy_init(&pol, show_keyboard, hide_keyboard, visible, monotonic_now, NULL);

	unlink(g_policy_socket);
	struct sockaddr_un addr;
	memset(&addr, 0, sizeof(addr));
	addr.sun_family = AF_UNIX;
	if (strlen(g_policy_socket) >= sizeof(addr.sun_path)) {
		fprintf(stderr, "omarchy-keyboard: socket path too long\n");
		exit(1);
	}
	memcpy(addr.sun_path, g_policy_socket, strlen(g_policy_socket) + 1);

	int sock = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
	if (sock < 0) {
		perror("socket");
		exit(1);
	}
	if (bind(sock, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
		perror("bind");
		close(sock);
		exit(1);
	}

	int flags = fcntl(STDIN_FILENO, F_GETFL, 0);
	if (flags >= 0)
		fcntl(STDIN_FILENO, F_SETFL, flags | O_NONBLOCK);

	char pending[8192];
	size_t pending_len = 0;
	bool discard_line = false;

	for (;;) {
		int timeout_ms = -1;
		if (pol.has_hide_at) {
			double rem = pol.hide_at - pol.now(pol.ctx);
			if (rem <= 0.0)
				timeout_ms = 0;
			else
				timeout_ms = (int)(rem * 1000.0) + 1;
		}

		struct pollfd fds[2];
		fds[0].fd = STDIN_FILENO;
		fds[0].events = POLLIN;
		fds[0].revents = 0;
		fds[1].fd = sock;
		fds[1].events = POLLIN;
		fds[1].revents = 0;

		int ready = poll(fds, 2, timeout_ms);
		if (ready < 0) {
			if (errno == EINTR)
				continue;
			break;
		}

		if (fds[1].revents & POLLIN) {
			for (;;) {
				char msg[65];
				ssize_t n = recv(sock, msg, sizeof(msg) - 1, 0);
				if (n <= 0)
					break;
				msg[n] = '\0';
				policy_person(&pol, trim_whitespace(msg));
			}
		}

		if (fds[0].revents & (POLLIN | POLLHUP | POLLERR)) {
			for (;;) {
				char chunk[4096];
				ssize_t n = read(STDIN_FILENO, chunk, sizeof(chunk));
				if (n < 0) {
					if (errno == EAGAIN || errno == EWOULDBLOCK)
						break;
					if (errno == EINTR)
						continue;
					close(sock);
					return;
				}
				if (n == 0) {
					close(sock);
					return;
				}

				for (ssize_t i = 0; i < n; i++) {
					char c = chunk[i];
					if (c == '\n') {
						if (!discard_line) {
							pending[pending_len] = '\0';
							policy_fact(&pol, pending);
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

		policy_tick(&pol);
	}

	close(sock);
}

/* --------------------------------------------------------------------------
 * Minimal JSON parser for `wlr-randr --json` phone detection
 * -------------------------------------------------------------------------- */

struct json_cursor {
	const char *p;
	const char *end;
};

static void json_skip_ws(struct json_cursor *c)
{
	while (c->p < c->end &&
	       (*c->p == ' ' || *c->p == '\t' || *c->p == '\r' || *c->p == '\n'))
		c->p++;
}

static bool json_parse_string(struct json_cursor *c, char *out, size_t cap)
{
	json_skip_ws(c);
	if (c->p >= c->end || *c->p != '"')
		return false;
	c->p++;
	size_t len = 0;
	while (c->p < c->end && *c->p != '"') {
		char ch = *c->p++;
		if (ch == '\\') {
			if (c->p >= c->end)
				return false;
			char esc = *c->p++;
			if (esc == 'u') {
				if (c->end - c->p < 4)
					return false;
				c->p += 4;
				ch = '?';
			} else {
				ch = esc;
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

static bool json_parse_number(struct json_cursor *c, double *out)
{
	json_skip_ws(c);
	if (c->p >= c->end)
		return false;
	const char *start = c->p;
	if (*c->p == '-')
		c->p++;
	if (c->p >= c->end || !isdigit((unsigned char)*c->p))
		return false;
	while (c->p < c->end && isdigit((unsigned char)*c->p))
		c->p++;
	if (c->p < c->end && *c->p == '.') {
		c->p++;
		if (c->p >= c->end || !isdigit((unsigned char)*c->p))
			return false;
		while (c->p < c->end && isdigit((unsigned char)*c->p))
			c->p++;
	}
	if (c->p < c->end && (*c->p == 'e' || *c->p == 'E')) {
		c->p++;
		if (c->p < c->end && (*c->p == '+' || *c->p == '-'))
			c->p++;
		if (c->p >= c->end || !isdigit((unsigned char)*c->p))
			return false;
		while (c->p < c->end && isdigit((unsigned char)*c->p))
			c->p++;
	}
	if (out) {
		char tmp[64];
		size_t len = (size_t)(c->p - start);
		if (len >= sizeof(tmp))
			return false;
		memcpy(tmp, start, len);
		tmp[len] = '\0';
		*out = strtod(tmp, NULL);
	}
	return true;
}

static bool json_skip_value(struct json_cursor *c, int depth);

static bool json_skip_array(struct json_cursor *c, int depth)
{
	if (depth > 32 || c->p >= c->end || *c->p != '[')
		return false;
	c->p++;
	json_skip_ws(c);
	if (c->p < c->end && *c->p == ']') {
		c->p++;
		return true;
	}
	for (;;) {
		if (!json_skip_value(c, depth + 1))
			return false;
		json_skip_ws(c);
		if (c->p >= c->end)
			return false;
		if (*c->p == ']') {
			c->p++;
			return true;
		}
		if (*c->p != ',')
			return false;
		c->p++;
	}
}

static bool json_skip_object(struct json_cursor *c, int depth)
{
	if (depth > 32 || c->p >= c->end || *c->p != '{')
		return false;
	c->p++;
	json_skip_ws(c);
	if (c->p < c->end && *c->p == '}') {
		c->p++;
		return true;
	}
	for (;;) {
		if (!json_parse_string(c, NULL, 0))
			return false;
		json_skip_ws(c);
		if (c->p >= c->end || *c->p != ':')
			return false;
		c->p++;
		if (!json_skip_value(c, depth + 1))
			return false;
		json_skip_ws(c);
		if (c->p >= c->end)
			return false;
		if (*c->p == '}') {
			c->p++;
			return true;
		}
		if (*c->p != ',')
			return false;
		c->p++;
	}
}

static bool json_skip_value(struct json_cursor *c, int depth)
{
	json_skip_ws(c);
	if (c->p >= c->end)
		return false;
	if (*c->p == '"')
		return json_parse_string(c, NULL, 0);
	if (*c->p == '{')
		return json_skip_object(c, depth);
	if (*c->p == '[')
		return json_skip_array(c, depth);
	if (*c->p == '-' || isdigit((unsigned char)*c->p))
		return json_parse_number(c, NULL);
	if (c->end - c->p >= 4 && memcmp(c->p, "true", 4) == 0) {
		c->p += 4;
		return true;
	}
	if (c->end - c->p >= 5 && memcmp(c->p, "false", 5) == 0) {
		c->p += 5;
		return true;
	}
	if (c->end - c->p >= 4 && memcmp(c->p, "null", 4) == 0) {
		c->p += 4;
		return true;
	}
	return false;
}

static bool json_parse_bool(struct json_cursor *c, bool *out)
{
	json_skip_ws(c);
	if (c->end - c->p >= 4 && memcmp(c->p, "true", 4) == 0) {
		c->p += 4;
		*out = true;
		return true;
	}
	if (c->end - c->p >= 5 && memcmp(c->p, "false", 5) == 0) {
		c->p += 5;
		*out = false;
		return true;
	}
	return false;
}

static bool parse_modes_array(struct json_cursor *c, bool *found_current,
			      double *cur_w, double *cur_h)
{
	json_skip_ws(c);
	if (c->p >= c->end || *c->p != '[')
		return false;
	c->p++;
	json_skip_ws(c);
	if (c->p < c->end && *c->p == ']') {
		c->p++;
		return true;
	}
	for (;;) {
		json_skip_ws(c);
		if (c->p >= c->end || *c->p != '{')
			return false;
		c->p++;
		bool is_current = false;
		bool has_w = false, has_h = false;
		double w = 0.0, h = 0.0;

		json_skip_ws(c);
		if (c->p < c->end && *c->p == '}') {
			c->p++;
		} else {
			for (;;) {
				char key[32];
				if (!json_parse_string(c, key, sizeof(key)))
					return false;
				json_skip_ws(c);
				if (c->p >= c->end || *c->p != ':')
					return false;
				c->p++;
				json_skip_ws(c);
				if (strcmp(key, "current") == 0) {
					if (!json_parse_bool(c, &is_current)) {
						if (!json_skip_value(c, 2))
							return false;
					}
				} else if (strcmp(key, "width") == 0) {
					if (json_parse_number(c, &w))
						has_w = true;
					else if (!json_skip_value(c, 2))
						return false;
				} else if (strcmp(key, "height") == 0) {
					if (json_parse_number(c, &h))
						has_h = true;
					else if (!json_skip_value(c, 2))
						return false;
				} else {
					if (!json_skip_value(c, 2))
						return false;
				}
				json_skip_ws(c);
				if (c->p >= c->end)
					return false;
				if (*c->p == '}') {
					c->p++;
					break;
				}
				if (*c->p != ',')
					return false;
				c->p++;
			}
		}

		if (is_current && has_w && has_h && !*found_current) {
			*found_current = true;
			*cur_w = w;
			*cur_h = h;
		}

		json_skip_ws(c);
		if (c->p >= c->end)
			return false;
		if (*c->p == ']') {
			c->p++;
			return true;
		}
		if (*c->p != ',')
			return false;
		c->p++;
	}
}

static bool is_phone_json(const char *data, size_t len)
{
	struct json_cursor c = { data, data + len };
	json_skip_ws(&c);
	if (c.p >= c.end || *c.p != '[')
		return false;
	c.p++;
	json_skip_ws(&c);
	if (c.p < c.end && *c.p == ']')
		return false;

	for (;;) {
		json_skip_ws(&c);
		if (c.p >= c.end || *c.p != '{')
			return false;
		c.p++;

		bool enabled = false;
		bool has_scale = false;
		double scale = 1.0;
		bool found_current = false;
		double cur_w = 0.0, cur_h = 0.0;

		json_skip_ws(&c);
		if (c.p < c.end && *c.p == '}') {
			c.p++;
		} else {
			for (;;) {
				char key[32];
				if (!json_parse_string(&c, key, sizeof(key)))
					return false;
				json_skip_ws(&c);
				if (c.p >= c.end || *c.p != ':')
					return false;
				c.p++;
				json_skip_ws(&c);
				if (strcmp(key, "enabled") == 0) {
					if (!json_parse_bool(&c, &enabled)) {
						if (!json_skip_value(&c, 1))
							return false;
					}
				} else if (strcmp(key, "scale") == 0) {
					if (json_parse_number(&c, &scale))
						has_scale = true;
					else if (!json_skip_value(&c, 1))
						return false;
				} else if (strcmp(key, "modes") == 0) {
					if (!parse_modes_array(&c, &found_current,
							       &cur_w, &cur_h))
						return false;
				} else {
					if (!json_skip_value(&c, 1))
						return false;
				}
				json_skip_ws(&c);
				if (c.p >= c.end)
					return false;
				if (*c.p == '}') {
					c.p++;
					break;
				}
				if (*c.p != ',')
					return false;
				c.p++;
			}
		}

		double effective_scale = (has_scale && scale != 0.0) ? scale : 1.0;
		if (enabled && found_current && effective_scale > 0.0) {
			double short_side = cur_w < cur_h ? cur_w : cur_h;
			return (short_side / effective_scale) < 480.0;
		}

		json_skip_ws(&c);
		if (c.p >= c.end)
			return false;
		if (*c.p == ']')
			return false;
		if (*c.p != ',')
			return false;
		c.p++;
	}
}

/* wlr-randr --json, or NULL: the caller frees it. */
static char *read_randr(size_t *out_len)
{
	int pipefd[2];
	if (pipe(pipefd) < 0)
		return NULL;

	pid_t pid = fork();
	if (pid < 0) {
		close(pipefd[0]);
		close(pipefd[1]);
		return NULL;
	}
	if (pid == 0) {
		close(pipefd[0]);
		dup2(pipefd[1], STDOUT_FILENO);
		close(pipefd[1]);
		int devnull = open("/dev/null", O_WRONLY);
		if (devnull >= 0) {
			dup2(devnull, STDERR_FILENO);
			if (devnull > STDERR_FILENO)
				close(devnull);
		}
		execlp("wlr-randr", "wlr-randr", "--json", (char *)NULL);
		_exit(127);
	}

	close(pipefd[1]);
	int flags = fcntl(pipefd[0], F_GETFL, 0);
	if (flags >= 0)
		fcntl(pipefd[0], F_SETFL, flags | O_NONBLOCK);

	size_t cap = 16384;
	size_t len = 0;
	char *buf = malloc(cap);
	if (!buf) {
		close(pipefd[0]);
		kill(pid, SIGKILL);
		waitpid(pid, NULL, 0);
		return NULL;
	}

	double deadline = monotonic_now(NULL) + 5.0;
	bool timed_out = false;
	for (;;) {
		double rem = deadline - monotonic_now(NULL);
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
		for (;;) {
			if (len + 4096 > cap) {
				if (cap >= 1024 * 1024) {
					timed_out = true;
					break;
				}
				cap *= 2;
				char *nb = realloc(buf, cap);
				if (!nb) {
					timed_out = true;
					break;
				}
				buf = nb;
			}
			ssize_t n = read(pipefd[0], buf + len, cap - len);
			if (n < 0) {
				if (errno == EAGAIN || errno == EWOULDBLOCK)
					break;
				if (errno == EINTR)
					continue;
				goto done;
			}
			if (n == 0)
				goto done;
			len += (size_t)n;
		}
		if (timed_out)
			break;
	}

done:
	close(pipefd[0]);
	if (timed_out)
		kill(pid, SIGKILL);
	int status = 0;
	while (waitpid(pid, &status, 0) < 0 && errno == EINTR)
		;

	if (timed_out) {
		free(buf);
		return NULL;
	}
	*out_len = len;
	return buf;
}

/* --------------------------------------------------------------------------
 * Rounded panel corners: the screen shape orchard installs for this board
 * (/usr/lib/orchard/screens.json, from Apple's data, keyed by device-tree
 * compatible), the same entry the bar reads (BarModel.js parseScreens), and
 * the same panel match (physical mode, either way up), so the keyboard keeps
 * its last row clear of them.
 * -------------------------------------------------------------------------- */

#define SCREENS_FILE "/usr/lib/orchard/screens.json"
#define SCREENS_MAX (1 << 20) /* every board's outline of a platform fits many times over */
#define COMPATIBLE_FILE "/sys/firmware/devicetree/base/compatible"

enum jtype { J_NULL, J_BOOL, J_NUM, J_STR, J_ARR, J_OBJ };

struct jval {
	enum jtype type;
	bool b;
	double num;
	char *str;
	struct jval *kids; /* array items, or an object's values */
	char **keys;       /* an object's names */
	size_t count;
};

static void jval_free(struct jval *v)
{
	free(v->str);
	for (size_t i = 0; i < v->count; i++) {
		jval_free(&v->kids[i]);
		if (v->keys)
			free(v->keys[i]);
	}
	free(v->kids);
	free(v->keys);
	memset(v, 0, sizeof(*v));
}

static bool jval_parse(struct json_cursor *c, struct jval *v, int depth)
{
	memset(v, 0, sizeof(*v));
	json_skip_ws(c);
	if (depth > 16 || c->p >= c->end)
		return false;
	if (*c->p == '"') {
		size_t cap = (size_t)(c->end - c->p) + 1;
		v->str = malloc(cap);
		if (!v->str)
			return false;
		v->type = J_STR;
		if (!json_parse_string(c, v->str, cap))
			return false;
		char *fit = realloc(v->str, strlen(v->str) + 1); /* the buffer was sized for the rest of the input */
		if (fit)
			v->str = fit;
		return true;
	}
	if (*c->p == '[' || *c->p == '{') {
		bool object = *c->p == '{';
		char close = object ? '}' : ']';
		v->type = object ? J_OBJ : J_ARR;
		c->p++;
		json_skip_ws(c);
		if (c->p < c->end && *c->p == close) {
			c->p++;
			return true;
		}
		for (;;) {
			char *key = NULL;
			if (object) {
				json_skip_ws(c);
				size_t cap = (size_t)(c->end - c->p) + 1;
				key = malloc(cap);
				if (!key || !json_parse_string(c, key, cap)) {
					free(key);
					return false;
				}
				char *fit = realloc(key, strlen(key) + 1);
				if (fit)
					key = fit;
				json_skip_ws(c);
				if (c->p >= c->end || *c->p != ':') {
					free(key);
					return false;
				}
				c->p++;
			}
			struct jval *kids = realloc(v->kids, (v->count + 1) * sizeof(*kids));
			if (!kids) {
				free(key);
				return false;
			}
			v->kids = kids;
			if (object) {
				char **keys = realloc(v->keys, (v->count + 1) * sizeof(*keys));
				if (!keys) {
					free(key);
					return false;
				}
				v->keys = keys;
				v->keys[v->count] = key;
			}
			if (!jval_parse(c, &v->kids[v->count], depth + 1)) {
				jval_free(&v->kids[v->count]); /* what it built before failing */
				if (object)
					free(v->keys[v->count]);
				return false;
			}
			v->count++;
			json_skip_ws(c);
			if (c->p >= c->end)
				return false;
			if (*c->p == close) {
				c->p++;
				return true;
			}
			if (*c->p != ',')
				return false;
			c->p++;
		}
	}
	if (json_parse_number(c, &v->num)) {
		v->type = J_NUM;
		return true;
	}
	if (json_parse_bool(c, &v->b)) {
		v->type = J_BOOL;
		return true;
	}
	if (c->end - c->p >= 4 && memcmp(c->p, "null", 4) == 0) {
		c->p += 4;
		return true;
	}
	return false;
}

static bool near(double a, double b)
{
	return (a > b ? a - b : b - a) <= 4.0;
}

static const struct jval *jval_get(const struct jval *v, const char *key)
{
	if (v->type != J_OBJ)
		return NULL;
	for (size_t i = 0; i < v->count; i++)
		if (strcmp(v->keys[i], key) == 0)
			return &v->kids[i];
	return NULL;
}

static double jval_num(const struct jval *v, const char *key)
{
	const struct jval *n = jval_get(v, key);
	return n && n->type == J_NUM ? n->num : 0.0;
}

/* This board's entry in orchard's screens.json: the first of the board's
 * device-tree compatibles (`compat`, NUL separated, most specific first) that
 * the file describes, or NULL. */
static const struct jval *board_screen(const struct jval *table, const char *compat, size_t compat_len)
{
	const struct jval *schema = jval_get(table, "schema");
	const struct jval *screens = jval_get(table, "screens");
	if (!schema || schema->type != J_NUM || schema->num != 1.0 || !screens || screens->type != J_ARR)
		return NULL;
	for (size_t at = 0; at < compat_len; at += strlen(compat + at) + 1) {
		if (!compat[at])
			continue;
		for (size_t i = 0; i < screens->count; i++) {
			const struct jval *entry = jval_get(&screens->kids[i], "compatible");
			if (entry && entry->type == J_STR && strcmp(entry->str, compat + at) == 0)
				return &screens->kids[i];
		}
	}
	return NULL;
}

/* The corner radius, notch depth (the bottom of orchard's `notch`) and sides,
 * all physical pixels, of the panel the keyboard opens on: the first enabled
 * output, as phone() uses. 0 when the board has no rounded corners or notch
 * in orchard's screen data, or that output is not its panel. Where the notch
 * is now (it moves when the output is turned) is not decided here: wvkbd
 * follows the output's transform itself, so a rotation needs no restart. */
static bool panel_corner(const char *randr, size_t randr_len, const char *screens,
			 size_t screens_len, const char *compat, size_t compat_len,
			 double *radius, double *long_side, double *short_side,
			 double *notch)
{
	*radius = *long_side = *short_side = *notch = 0.0;
	struct jval outputs, table;
	struct json_cursor rc = { randr, randr + randr_len };
	struct json_cursor cc = { screens, screens + screens_len };
	if (!jval_parse(&rc, &outputs, 0)) {
		jval_free(&outputs);
		return false;
	}
	if (!jval_parse(&cc, &table, 0)) {
		jval_free(&outputs);
		jval_free(&table);
		return false;
	}

	const struct jval *screen = board_screen(&table, compat, compat_len);
	double pw = screen ? jval_num(screen, "width") : 0.0;
	double ph = screen ? jval_num(screen, "height") : 0.0;
	double corner = screen ? jval_num(screen, "corner_radius") * jval_num(screen, "scale") : 0.0;
	const struct jval *cutout = screen ? jval_get(screen, "notch") : NULL;
	double top = cutout ? jval_num(cutout, "bottom") : 0.0;
	if (!(top > 0.0 && top < ph))
		top = 0.0;
	bool found = false;
	for (size_t i = 0; outputs.type == J_ARR && pw > 0.0 && ph > 0.0 && (corner > 0.0 || top > 0.0) &&
			   i < outputs.count && !found; i++) {
		const struct jval *out = &outputs.kids[i];
		const struct jval *name = jval_get(out, "name");
		const struct jval *enabled = jval_get(out, "enabled");
		const struct jval *modes = jval_get(out, "modes");
		if (!name || name->type != J_STR || !enabled || !enabled->b ||
		    !modes || modes->type != J_ARR)
			continue;
		double w = 0.0, h = 0.0;
		for (size_t m = 0; m < modes->count; m++) {
			const struct jval *cur = jval_get(&modes->kids[m], "current");
			if (cur && cur->type == J_BOOL && cur->b) {
				w = jval_num(&modes->kids[m], "width");
				h = jval_num(&modes->kids[m], "height");
				break;
			}
		}
		if (!(w > 0.0) || !(h > 0.0))
			continue;
		found = true; /* the first enabled output decides */
		/* The board's panel, whatever its connector is called: its mode is
		 * the screen's size either way up. Logical sizes are rounded: a
		 * couple of pixels off still match. */
		bool upright = near(w, pw) && near(h, ph);
		bool sideways = near(w, ph) && near(h, pw);
		if (upright || sideways) {
			*radius = corner > 0.0 ? corner : 0.0;
			*notch = top;
			*long_side = w > h ? w : h;
			*short_side = w > h ? h : w;
		}
	}
	jval_free(&outputs);
	jval_free(&table);
	return true;
}

/* --------------------------------------------------------------------------
 * Theme colors.toml parser and keyboard exec
 * -------------------------------------------------------------------------- */

struct theme_colors {
	char background[8];
	char lighter_background[8];
	char selection[8];
	char accent[8];
	char foreground[8];
	char bright_foreground[8];
};

static bool parse_hex_color(const char *val, char out[8])
{
	if (strlen(val) != 7 || val[0] != '#')
		return false;
	memcpy(out, val + 1, 7);
	return true;
}

static bool load_colors(const char *path, struct theme_colors *c)
{
	memset(c, 0, sizeof(*c));
	FILE *f = fopen(path, "r");
	if (!f) {
		perror(path);
		return false;
	}
	char line[512];
	while (fgets(line, sizeof(line), f)) {
		char *s = trim_whitespace(line);
		if (*s == '\0' || *s == '#' || *s == '[')
			continue;
		char *eq = strchr(s, '=');
		if (!eq)
			continue;
		*eq = '\0';
		char *key = trim_whitespace(s);
		char *val = trim_whitespace(eq + 1);
		if (*val != '"' && *val != '\'')
			continue;
		char quote = *val++;
		char *end = strchr(val, quote);
		if (!end)
			continue;
		*end = '\0';

		if (strcmp(key, "background") == 0)
			parse_hex_color(val, c->background);
		else if (strcmp(key, "lighter_background") == 0)
			parse_hex_color(val, c->lighter_background);
		else if (strcmp(key, "selection") == 0)
			parse_hex_color(val, c->selection);
		else if (strcmp(key, "accent") == 0)
			parse_hex_color(val, c->accent);
		else if (strcmp(key, "foreground") == 0)
			parse_hex_color(val, c->foreground);
		else if (strcmp(key, "bright_foreground") == 0)
			parse_hex_color(val, c->bright_foreground);
	}
	fclose(f);

	const char *missing = NULL;
	if (!c->background[0])
		missing = "background";
	else if (!c->lighter_background[0])
		missing = "lighter_background";
	else if (!c->selection[0])
		missing = "selection";
	else if (!c->accent[0])
		missing = "accent";
	else if (!c->foreground[0])
		missing = "foreground";
	if (missing) {
		fprintf(stderr, "Invalid Omarchy colour: %s\n", missing);
		return false;
	}
	if (!c->bright_foreground[0])
		memcpy(c->bright_foreground, c->foreground, sizeof(c->bright_foreground));
	return true;
}

static void run_keyboard(void)
{
	pid_t pid = live_pid();
	if (pid && pid != getpid()) {
		fprintf(stderr, "Keyboard already running\n");
		exit(1);
	}

	const char *home = getenv("HOME");
	if (!home || !*home) {
		fprintf(stderr, "HOME is not set\n");
		exit(1);
	}
	char colors_path[PATH_MAX];
	snprintf(colors_path, sizeof(colors_path),
		 "%s/.local/state/omarchy/current/theme/colors.toml", home);

	struct theme_colors colors;
	if (!load_colors(colors_path, &colors))
		exit(1);

	char *args[40];
	int argc = 0;
	args[argc++] = g_binary;
	args[argc++] = "--hidden";
	/* No key bubbles: Henrik found them jarring (2026-12-11). */
	args[argc++] = "--no-popup";
	args[argc++] = "-H";
	args[argc++] = "270";
	args[argc++] = "-L";
	args[argc++] = "220";
	args[argc++] = "--bg";
	args[argc++] = colors.background;
	args[argc++] = "--fg";
	args[argc++] = colors.lighter_background;
	args[argc++] = "--fg-sp";
	args[argc++] = colors.selection;
	args[argc++] = "--press";
	args[argc++] = colors.accent;
	args[argc++] = "--press-sp";
	args[argc++] = colors.accent;
	args[argc++] = "--text";
	args[argc++] = colors.foreground;
	args[argc++] = "--text-sp";
	args[argc++] = colors.bright_foreground;

	/* Upright on a phone: ten keys across under a short row of terminal keys,
	 * and 123 and #+= for the rest (desktop/keyboard/friendly-layout.py). */
	size_t randr_len = 0;
	char *randr = read_randr(&randr_len);
	if (randr && is_phone_json(randr, randr_len)) {
		args[argc++] = "-l";
		args[argc++] = "phone,phonenum,phonesym";
	}

	/* A panel with rounded corners: the keyboard keeps its last row clear of
	 * them (desktop/keyboard/orchard-corner.h). It works out the strip from
	 * the output's scale as it changes, so it is told the physical sizes. */
	char corner_radius[32], corner_panel[32], corner_short[32], notch_depth[32];
	char compatible[1024];
	char *screens = malloc(SCREENS_MAX);
	size_t screens_len = 0, compatible_len = 0;
	if (randr && screens && read_small_file_len(SCREENS_FILE, screens, SCREENS_MAX, &screens_len) &&
	    read_small_file_len(COMPATIBLE_FILE, compatible, sizeof(compatible), &compatible_len)) {
		double radius, long_side, short_side, notch;
		if (panel_corner(randr, randr_len, screens, screens_len, compatible,
				 compatible_len, &radius, &long_side, &short_side, &notch) &&
		    (radius > 0.0 || notch > 0.0)) {
			snprintf(corner_radius, sizeof(corner_radius), "%.0f", radius);
			snprintf(corner_panel, sizeof(corner_panel), "%.0f", long_side);
			snprintf(notch_depth, sizeof(notch_depth), "%.0f", notch);
			if (radius > 0.0) {
				args[argc++] = "--corner-radius";
				args[argc++] = corner_radius;
			}
			if (notch > 0.0) {
				args[argc++] = "--notch-depth";
				args[argc++] = notch_depth;
			}
			snprintf(corner_short, sizeof(corner_short), "%.0f", short_side);
			args[argc++] = "--corner-panel";
			args[argc++] = corner_panel;
			args[argc++] = "--corner-panel-short";
			args[argc++] = corner_short;
		}
	}
	free(screens);
	free(randr);
	args[argc] = NULL;

	if (!write_small_file(g_state_file, "0\n")) {
		perror("write state_file");
		exit(1);
	}
	char pid_buf[32];
	snprintf(pid_buf, sizeof(pid_buf), "%ld\n", (long)getpid());
	if (!write_small_file(g_pid_file, pid_buf)) {
		perror("write pid_file");
		exit(1);
	}
	setenv("WVKBD_STATE_FILE", g_state_file, 1);

	execv(g_binary, args);
	perror(g_binary);
	exit(127);
}

/* --------------------------------------------------------------------------
 * Test harnesses (--test-policy, --test-phone)
 * -------------------------------------------------------------------------- */

struct test_ctx {
	double clock;
	bool shown;
};

static void test_show(void *ctx)
{
	struct test_ctx *tc = ctx;
	tc->shown = true;
	printf("CALL show\n");
}

static void test_hide(void *ctx)
{
	struct test_ctx *tc = ctx;
	tc->shown = false;
	printf("CALL hide\n");
}

static bool test_visible(void *ctx)
{
	struct test_ctx *tc = ctx;
	return tc->shown;
}

static double test_now(void *ctx)
{
	struct test_ctx *tc = ctx;
	return tc->clock;
}

static int run_test_policy(void)
{
	struct test_ctx tc = { .clock = 100.0, .shown = false };
	struct policy pol;
	policy_init(&pol, test_show, test_hide, test_visible, test_now, &tc);

	char line[1024];
	while (fgets(line, sizeof(line), stdin)) {
		size_t len = strlen(line);
		while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r'))
			line[--len] = '\0';

		if (strncmp(line, "clock ", 6) == 0) {
			tc.clock = strtod(line + 6, NULL);
		} else if (strncmp(line, "visible ", 8) == 0) {
			tc.shown = atoi(line + 8) != 0;
		} else if (strncmp(line, "fact ", 5) == 0) {
			policy_fact(&pol, line + 5);
		} else if (strcmp(line, "fact") == 0) {
			policy_fact(&pol, "");
		} else if (strncmp(line, "person ", 7) == 0) {
			policy_person(&pol, line + 7);
		} else if (strcmp(line, "tick") == 0) {
			policy_tick(&pol);
		} else if (strcmp(line, "state") == 0) {
			printf("STATE hardware=%d opened_here=%d\n",
			       pol.hardware ? 1 : 0, pol.opened_here ? 1 : 0);
		}
		printf("OK\n");
		fflush(stdout);
	}
	return 0;
}

static int run_test_phone(void)
{
	size_t cap = 16384, len = 0;
	char *buf = malloc(cap);
	if (!buf)
		return 1;
	for (;;) {
		if (len + 4096 > cap) {
			cap *= 2;
			char *nb = realloc(buf, cap);
			if (!nb) {
				free(buf);
				return 1;
			}
			buf = nb;
		}
		size_t n = fread(buf + len, 1, cap - len, stdin);
		len += n;
		if (n == 0)
			break;
	}
	bool result = is_phone_json(buf, len);
	free(buf);
	return result ? 0 : 1;
}

/* --test-corner SCREENS [COMPATIBLE...]: wlr-randr --json on standard input;
 * prints "radius long-side short-side notch" (physical pixels) or "none". */
static int run_test_corner(int argc, char **argv)
{
	if (argc < 3)
		return 2;
	static char screens[SCREENS_MAX];
	size_t screens_len = 0;
	if (!read_small_file_len(argv[2], screens, sizeof(screens), &screens_len))
		return 2;
	char compatible[1024];
	size_t compatible_len = 0;
	for (int i = 3; i < argc; i++) {
		size_t n = strlen(argv[i]) + 1;
		if (compatible_len + n > sizeof(compatible))
			return 2;
		memcpy(compatible + compatible_len, argv[i], n);
		compatible_len += n;
	}
	size_t cap = 16384, len = 0;
	char *buf = malloc(cap);
	if (!buf)
		return 2;
	for (;;) {
		if (len + 4096 > cap) {
			cap *= 2;
			char *nb = realloc(buf, cap);
			if (!nb) {
				free(buf);
				return 2;
			}
			buf = nb;
		}
		size_t n = fread(buf + len, 1, cap - len, stdin);
		len += n;
		if (n == 0)
			break;
	}
	double radius, long_side, short_side, notch;
	bool ok = panel_corner(buf, len, screens, screens_len, compatible, compatible_len,
			       &radius, &long_side, &short_side, &notch);
	free(buf);
	if (!ok)
		return 1;
	if (radius > 0.0 || notch > 0.0)
		printf("%.0f %.0f %.0f %.0f\n", radius, long_side, short_side, notch);
	else
		printf("none\n");
	return 0;
}

static int run_mode(const char *mode);

/* Labwc starts `listen` itself and the shell runs the rest, and both have a
 * speed floor (uclamp_min) that everything they start inherits. The policy and
 * the keyboard process it starts go without. */
static void reset_uclamp(void)
{
#if defined(__linux__) && defined(SYS_sched_setattr) && defined(SCHED_FLAG_KEEP_ALL) && defined(SCHED_FLAG_UTIL_CLAMP_MIN)
	struct sched_attr attr;
	memset(&attr, 0, sizeof(attr));
	attr.size = sizeof(attr);
	attr.sched_flags = SCHED_FLAG_KEEP_ALL | SCHED_FLAG_UTIL_CLAMP_MIN;
	attr.sched_util_min = 0;
	(void)syscall(SYS_sched_setattr, 0, &attr, 0U);
#endif
}

int main(int argc, char **argv)
{
	reset_uclamp();
	if (argc > 0 && argv[0])
		g_argv0 = argv[0];
	init_paths();

	const char *mode = argc > 1 ? argv[1] : "run";
	if (strcmp(mode, "--test-policy") == 0)
		return run_test_policy();
	if (strcmp(mode, "--test-phone") == 0)
		return run_test_phone();
	if (strcmp(mode, "--test-corner") == 0)
		return run_test_corner(argc, argv);

	return run_mode(mode);
}

static int run_mode(const char *mode)
{
	/* The shell's KeyboardSession: show or hold the keyboard while the
	 * caller keeps this process's input open, and hide or release it when
	 * the input closes, even if the caller went away first. */
	if (strcmp(mode, "hold-while-open") == 0 || strcmp(mode, "show-while-open") == 0) {
		const char *start = mode[0] == 'h' ? "hold" : "show";
		const char *end = mode[0] == 'h' ? "release" : "hide";
		int status = run_mode(start);
		char byte;
		while (read(STDIN_FILENO, &byte, 1) < 0 && errno == EINTR)
			;
		int closing = run_mode(end);
		return status ? status : closing;
	}

	/* The tile: off hides it and disables it, on shows and enables it. */
	if (strcmp(mode, "toggle") == 0) {
		if (visible(NULL)) {
			hide_keyboard(NULL);
			tell_policy("disable");
			return 0;
		}
		mode = "show";
	}

	if (strcmp(mode, "show") == 0) {
		show_keyboard(NULL);
		tell_policy("show");
	} else if (strcmp(mode, "hide") == 0) {
		hide_keyboard(NULL);
		tell_policy("hide");
	} else if (strcmp(mode, "quiet") == 0 ||
		   strcmp(mode, "hold") == 0 ||
		   strcmp(mode, "release") == 0) {
		tell_policy(mode);
	} else if (strcmp(mode, "listen") == 0) {
		listen_loop();
	} else if (strcmp(mode, "restart") == 0) {
		pid_t pid = live_pid();
		if (pid) {
			kill(pid, SIGTERM);
			for (int i = 0; i < 40; i++) {
				if (!live_pid())
					break;
				sleep_ms(50);
			}
			if (live_pid()) {
				fprintf(stderr, "Prior keyboard did not stop\n");
				return 1;
			}
		}
		launch();
	} else if (strcmp(mode, "run") == 0) {
		run_keyboard();
	} else {
		fprintf(stderr,
			"Usage: omarchy-keyboard [show|hide|toggle|quiet|hold|release|hold-while-open|show-while-open|listen|restart|run]\n");
		return 1;
	}

	return 0;
}
