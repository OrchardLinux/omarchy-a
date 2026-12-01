/* Session controller for the theme-matched Wayland keyboard, and its policy.
 *
 *     omarchy-keyboard show|hide|toggle   what the person asks for (swipe up, bar button)
 *     omarchy-keyboard quiet              the window opening next was not asked for by a tap
 *     omarchy-keyboard hold|release       a shell surface (the control center) is over the app
 *                                         and has its keyboard: its field going off is no reason
 *     omarchy-keyboard listen             the policy: reads the compositor's facts on stdin
 *     omarchy-keyboard restart|run        (re)start the keyboard process itself
 *
 * When it opens or closes on its own is decided here and nowhere else. The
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

static bool read_small_file(const char *path, char *buf, size_t cap)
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
	bool hardware;
	bool held;
	int keyboards;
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
	if (p->hardware)
		return;
	p->opened_here = true;
	if (!p->visible(p->ctx))
		p->show(p->ctx);
}

static void policy_close(struct policy *p)
{
	p->has_hide_at = false;
	p->hide_asked = false;
	if (p->opened_here) {
		p->opened_here = false;
		p->hide(p->ctx);
	}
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
	if (count == 3 && strcmp(words[0], "field") == 0 &&
	    strcmp(words[1], "on") == 0 && parse_nonneg_int(words[2], &v1)) {
		p->field = v1;
		p->has_hide_at = false;
		if (now < p->asked_until ||
		    (p->pressing && now < p->touched_until) ||
		    (p->field < 2 && now < p->tapped_until))
			policy_open(p);
	} else if (count == 2 && strcmp(words[0], "field") == 0 &&
		   strcmp(words[1], "off") == 0) {
		p->field = 0;
		if (p->opened_here && !p->held) {
			p->has_hide_at = true;
			p->hide_at = now + POLICY_HIDE_DELAY;
		}
	} else if (count == 1 && strcmp(words[0], "show") == 0) {
		if (now < p->touched_until)
			policy_open(p);
	} else if (count == 1 && strcmp(words[0], "hide") == 0) {
		if (p->opened_here) {
			p->has_hide_at = true;
			p->hide_at = now + POLICY_HIDE_DELAY;
			p->hide_asked = true;
		}
	} else if (count == 1 && strcmp(words[0], "press") == 0) {
		p->touched_until = now + POLICY_TOUCH_WINDOW;
		p->pressing = true;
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
		p->held = true;
		p->has_hide_at = false;
		p->hide_asked = false;
		return;
	}
	if (strcmp(action, "release") == 0) {
		p->held = false;
		if (p->opened_here && !p->field) {
			p->has_hide_at = true;
			p->hide_at = p->now(p->ctx) + POLICY_HIDE_DELAY;
		}
		return;
	}
	if (strcmp(action, "quiet") == 0) {
		p->touched_until = 0.0;
		p->tapped_until = 0.0;
		p->asked_until = 0.0;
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

static bool phone(void)
{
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
		return false;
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

	bool result = false;
	if (!timed_out)
		result = is_phone_json(buf, len);
	free(buf);
	return result;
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

	char *args[26];
	int argc = 0;
	args[argc++] = g_binary;
	args[argc++] = "--hidden";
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
	if (phone()) {
		args[argc++] = "-l";
		args[argc++] = "phone,phonenum,phonesym";
	}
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

static int run_mode(const char *mode);

int main(int argc, char **argv)
{
	if (argc > 0 && argv[0])
		g_argv0 = argv[0];
	init_paths();

	const char *mode = argc > 1 ? argv[1] : "run";
	if (strcmp(mode, "--test-policy") == 0)
		return run_test_policy();
	if (strcmp(mode, "--test-phone") == 0)
		return run_test_phone();

	return run_mode(mode);
}

static int run_mode(const char *mode)
{
	/* The shell's KeyboardSession: show or hold the keyboard while the
	 * caller keeps this process's input open, and hide or release it when
	 * the input closes, even if the caller went away first. */
	if (strcmp(mode, "hold-while-open") == 0 || strcmp(mode, "show-while-open") == 0) {
		bool hold = mode[0] == 'h';
		int status = run_mode(hold ? "hold" : "show");
		char byte;
		while (read(STDIN_FILENO, &byte, 1) < 0 && errno == EINTR)
			;
		int closing = run_mode(hold ? "release" : "hide");
		return status ? status : closing;
	}

	if (strcmp(mode, "toggle") == 0)
		mode = visible(NULL) ? "hide" : "show";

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
