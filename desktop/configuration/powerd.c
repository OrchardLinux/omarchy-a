/* The one owner of screen, lock request and sleep. See docs/power-and-lock.md.
 *
 * Machine is the state machine: no I/O, no clocks, every input defined in every
 * state. Daemon around it reads the keys, drives the backlight and talks to
 * logind (via sd-bus) and the session. The state is never inferred from
 * brightness or files.
 */

#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <grp.h>
#include <limits.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <linux/netlink.h>
#include <math.h>
#include <poll.h>
#include <pthread.h>
#include <pwd.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#ifdef HAVE_SD_BUS
#include <systemd/sd-bus.h>
#endif
#include <time.h>
#include <unistd.h>

#ifndef CLOCK_BOOTTIME
#define CLOCK_BOOTTIME CLOCK_MONOTONIC
#endif

#ifndef SW_MACHINE_COVER
#define SW_MACHINE_COVER 0x10
#endif

#ifndef MCL_ONFAULT
#define MCL_ONFAULT 4
#endif

#ifndef INPUT_PROP_ACCELEROMETER
#define INPUT_PROP_ACCELEROMETER 0x06
#endif

#define LOGIND_BUS          "org.freedesktop.login1"
#define LOGIND_PATH         "/org/freedesktop/login1"
#define LOGIND_IFACE        "org.freedesktop.login1.Manager"
#define SYSTEMD_BUS         "org.freedesktop.systemd1"
#define SYSTEMD_SUSPEND_OBJ "/org/freedesktop/systemd1/unit/systemd_2dsuspend_2eservice"
#define SYSTEMD_UNIT_IFACE  "org.freedesktop.systemd1.Unit"

#define DEFAULT_IDLE_GRACE_SECONDS  8.0
#define DEFAULT_FADE_SECONDS        0.24
#define DEFAULT_SETTLE_SECONDS      10.0
/* A lock request never gives up: input stays blocked and the screen dark
 * until the session lock holds. A shell that cannot take it yet (still
 * starting, its lock not yet loaded, hung) is asked again every
 * LOCK_RETRY_FAST_SECONDS for this long (a shell's first start after boot
 * takes tens of seconds on the slowest boards), then every
 * LOCK_RETRY_SLOW_SECONDS. A press asks again at once. */
#define DEFAULT_LOCK_FAST_RETRY_SECONDS 60.0
#define LOCK_RETRY_FAST_SECONDS     0.5
#define LOCK_RETRY_SLOW_SECONDS     5.0
/* Once the shell said "ok": how long until the compositor confirms the lock,
 * before it is asked again. */
#define LOCK_SECURE_SECONDS         8.0
/* A shell that has run this long and cannot take the lock for
 * LOCK_RECOVER_SECONDS is broken (hung, its GPU lost), not starting: the
 * screen would stay dark for good, a tablet that looks dead. The desktop
 * session starts again, as after boot: the new one starts locked, its lock
 * holds and the screen lights. With no shell at all, the same after
 * LOCK_SHELL_STARTED_SECONDS. At most once per LOCK_RESTART_GAP_SECONDS. */
#define LOCK_SHELL_STARTED_SECONDS  60.0
#define LOCK_RECOVER_SECONDS        10.0
#define LOCK_RESTART_GAP_SECONDS    90.0
/* No input for this long while lit: idle (dark, then the lock after the
 * grace). The session's shell sends the user's own value (idle.lock, 0 when
 * Stay Awake is on) and holds it off while an idle inhibitor is active
 * (`idle-config`, `active`); this is the value until it does. */
#define DEFAULT_IDLE_SECONDS        300.0
/* The idle dim comes this long before the idle timeout. */
#define IDLE_DIM_AHEAD_SECONDS      10.0
/* While lit, input devices are read for activity this often (their queues are
 * drained, not watched event by event); during the idle grace and the dim,
 * at once. */
#define ACTIVITY_SAMPLE_SECONDS     1.0
#define RETRY_SECONDS               60.0
/* While dark: how often sleep inhibitors are asked again, and how
 * long after `pw-dump --monitor` ended (no session, PipeWire restarting) it
 * starts again. Playback itself arrives as PipeWire reports it. */
#define PLAYBACK_RECHECK_SECONDS    10.0
#define ABORTS_BEFORE_DARK          3
#define BACKOFF_SECONDS             600.0
#define TICK_SECONDS                0.05
#define SUSPEND_AWAKE_SECONDS       30.0
#define SLEEP_END_AWAKE_SECONDS     120.0
#define AWAKE_STEP_MAX              1.0
#define FRAME_SECONDS               (1.0 / 60.0)
#define LOGIND_END_WAIT_SECONDS     5.0
#define LONG_HOLD_SECONDS           1.5
/* Power held this long opens the menu: with the menu's own moment to show,
 * it is up about 1.5 s after the press. Shorter is a press. */
#define POWER_HOLD_SECONDS          1.0
#define EMPTY_PERCENT               2
/* Powerd's own holds on sleep (an SSH or serial session in use, a pacman
 * transaction) keep the tablet awake only while it can afford it: under this
 * charge, discharging, it sleeps as if nothing held it. */
#define HOLD_MIN_PERCENT            10
/* An SSH or serial session holds sleep only while it was used (anything typed
 * or shown in it) within this long; an idle one lets the tablet sleep. */
#define SESSION_IDLE_SECONDS        600
#define INPUT_EVENT_BATCH          64

#define DEFAULT_SOCKET        "/run/omarchy-powerd.sock"
#define SHELL_ROOT            "/usr/share/omarchy"
#define DEFAULT_STATS         "/sys/power/suspend_stats"
#define DEFAULT_WAKEUP_COUNT  "/sys/power/wakeup_count"
#define DEFAULT_BACKLIGHTS    "/sys/class/backlight"
#define DEFAULT_BRIGHTNESS    "/var/lib/omarchy-powerd/brightness"
#define DEFAULT_USB_DEVICES   "/sys/bus/usb/devices"
#define DEFAULT_UDC_DIR       "/sys/class/udc"
#define DEFAULT_POWER_SUPPLIES "/sys/class/power_supply"
#define DEFAULT_WPCTL         "/usr/bin/wpctl"
#define DEFAULT_USER_RUNTIME  "/run/user"
#define DEFAULT_LOGIND_RUN    "/run/systemd"
#define DEFAULT_PROC          "/proc"
#define DEFAULT_DEV           "/dev"
#define DEFAULT_PACMAN_LOCK   "/var/lib/pacman/db.lck"
/* One wpctl call: PipeWire answers in milliseconds; a hung one costs this
 * much of the volume worker's time, never the key loop's. */
#define VOLUME_CMD_SECONDS    2.0
/* Presses that arrive while one is being applied add up, to this many steps. */
#define VOLUME_MAX_STEPS      20
/* A volume key held down on a device whose driver sends no repeats (the side
 * buttons of 64-bit boards: macsmc-input, and the arm64 gpio-keys nodes) steps
 * again after the delay, then each period. The delay is longer than the
 * kernel's own 250 ms, so a device that does repeat is known by then. */
#define VOLUME_HOLD_DELAY     0.4
#define VOLUME_HOLD_PERIOD    0.11
/* The shell's OSD connection is kept this long, so the shell can answer. */
#define VOLUME_NOTIFY_SECONDS 2.0

static volatile sig_atomic_t g_sigterm = 0;
static volatile sig_atomic_t g_sigint = 0;
static int g_sig_wake_fd = -1;

static void handle_sigterm(int sig)
{
	(void)sig;
	g_sigterm = 1;
	if (g_sig_wake_fd >= 0) {
		char b = 'T';
		ssize_t r = write(g_sig_wake_fd, &b, 1);
		(void)r;
	}
}

static void handle_sigint(int sig)
{
	(void)sig;
	g_sigint = 1;
	if (g_sig_wake_fd >= 0) {
		char b = 'I';
		ssize_t r = write(g_sig_wake_fd, &b, 1);
		(void)r;
	}
}

static bool g_quiet_log = false;

static void log_msg(const char *fmt, ...)
{
	if (g_quiet_log)
		return;
	va_list ap;
	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
	putchar('\n');
	fflush(stdout);
}

static double monotonic_now(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		return 0.0;
	return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static double boottime_now(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_BOOTTIME, &ts) != 0)
		return monotonic_now();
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

static char *trim_ws(char *s)
{
	while (*s && isspace((unsigned char)*s))
		s++;
	size_t n = strlen(s);
	while (n > 0 && isspace((unsigned char)s[n - 1]))
		s[--n] = '\0';
	return s;
}

static bool read_text_file(const char *path, char *buf, size_t cap)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC);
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

static bool write_text_file_flags(const char *path, const char *text, int flags)
{
	int fd = open(path, O_WRONLY | O_TRUNC | flags, 0644);
	if (fd < 0)
		return false;
	size_t len = strlen(text);
	size_t off = 0;
	while (off < len) {
		ssize_t n = write(fd, text + off, len - off);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			int err = errno;
			close(fd);
			errno = err;
			return false;
		}
		off += (size_t)n;
	}
	return close(fd) == 0;
}

static bool write_text_file(const char *path, const char *text)
{
	return write_text_file_flags(path, text, O_CREAT);
}

static bool read_int_file(const char *path, int *out)
{
	char buf[64];
	if (!read_text_file(path, buf, sizeof(buf)))
		return false;
	char *s = trim_ws(buf);
	if (!*s)
		return false;
	char *end = NULL;
	errno = 0;
	long v = strtol(s, &end, 10);
	if (errno != 0 || end == s || *end != '\0')
		return false;
	*out = (int)v;
	return true;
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

static const char *env_str(const char *name, const char *def)
{
	const char *v = getenv(name);
	return (v && *v) ? v : def;
}

/* --------------------------------------------------------------------------
 * State Machine (exact parity with docs/power-and-lock.md)
 * -------------------------------------------------------------------------- */

enum pstate {
	ST_ON = 0,
	ST_GRACE,
	ST_SETTLING,
	ST_DARK,
	ST_SUSPENDING,
};

static const char *state_name(enum pstate st)
{
	switch (st) {
	case ST_ON:         return "ON";
	case ST_GRACE:      return "GRACE";
	case ST_SETTLING:   return "SETTLING";
	case ST_DARK:       return "DARK";
	case ST_SUSPENDING: return "SUSPENDING";
	}
	return "ON";
}

static bool parse_state_name(const char *s, enum pstate *out)
{
	if (strcmp(s, "ON") == 0) { *out = ST_ON; return true; }
	if (strcmp(s, "GRACE") == 0) { *out = ST_GRACE; return true; }
	if (strcmp(s, "SETTLING") == 0) { *out = ST_SETTLING; return true; }
	if (strcmp(s, "DARK") == 0) { *out = ST_DARK; return true; }
	if (strcmp(s, "SUSPENDING") == 0) { *out = ST_SUSPENDING; return true; }
	return false;
}

enum pevent {
	EV_INVALID = -1,
	EV_POWER = 0,
	EV_HOME,
	EV_WAKE,
	EV_IDLE,
	EV_SETTLE,
	EV_LOCK_OK,
	EV_PLAYING,
	EV_NOT_PLAYING,
	EV_SUSPEND_REFUSED,
	EV_SUSPEND_UNAVAILABLE,
	EV_SUSPEND_BLOCKED,
	EV_SUSPEND_BUSY,
	EV_SLEEP_SIGNAL,
	EV_SLEEP_ENDED,
	EV_SLEEP_ABORTED,
	EV_TIMEOUT,
	EV_GRACE_ENDED,
	EV_LOCK,
};

static const char *const EVENT_NAMES[] = {
	"power", "home", "wake", "idle", "settle", "lock-ok",
	"playing", "not-playing", "suspend-refused", "suspend-unavailable",
	"suspend-blocked", "suspend-busy", "sleep-signal", "sleep-ended",
	"sleep-aborted", "timeout", "grace-ended", "lock",
};

static enum pevent parse_event(const char *s)
{
	for (size_t i = 0; i < sizeof(EVENT_NAMES) / sizeof(EVENT_NAMES[0]); i++) {
		if (strcmp(s, EVENT_NAMES[i]) == 0)
			return (enum pevent)i;
	}
	return EV_INVALID;
}

enum paction {
	ACT_DARK = 0,
	ACT_LIGHT,
	ACT_BLOCK_INPUT,
	ACT_UNBLOCK_INPUT,
	ACT_LOCK,
	ACT_WOKE,
	ACT_ARM_GRACE,
	ACT_CANCEL_GRACE,
	ACT_ARM_SETTLE,
	ACT_ARM_BACKOFF,
	ACT_CANCEL_SETTLE,
	ACT_ARM_RETRY,
	ACT_TAKE_INHIBITOR,
	ACT_RELEASE_INHIBITOR,
	ACT_CANCEL_SUSPEND,
	ACT_SUSPEND,
};

static const char *action_name(enum paction a)
{
	switch (a) {
	case ACT_DARK:              return "dark";
	case ACT_LIGHT:             return "light";
	case ACT_BLOCK_INPUT:       return "block-input";
	case ACT_UNBLOCK_INPUT:     return "unblock-input";
	case ACT_LOCK:              return "lock";
	case ACT_WOKE:              return "woke";
	case ACT_ARM_GRACE:         return "arm-grace";
	case ACT_CANCEL_GRACE:      return "cancel-grace";
	case ACT_ARM_SETTLE:        return "arm-settle";
	case ACT_ARM_BACKOFF:       return "arm-backoff";
	case ACT_CANCEL_SETTLE:     return "cancel-settle";
	case ACT_ARM_RETRY:         return "arm-retry";
	case ACT_TAKE_INHIBITOR:    return "take-inhibitor";
	case ACT_RELEASE_INHIBITOR: return "release-inhibitor";
	case ACT_CANCEL_SUSPEND:    return "cancel-suspend";
	case ACT_SUSPEND:           return "suspend";
	}
	return "";
}

struct action_list {
	enum paction items[8];
	int count;
};

static void al_push(struct action_list *al, enum paction a)
{
	if (al->count < 8)
		al->items[al->count++] = a;
}

/* locking: a lock was asked for and the session lock is not confirmed yet.
 * Input is blocked (the daemon holds every input device) and the screen
 * stays dark for all that time: a press then only sets wake_due, and the
 * screen lights when the lock is confirmed. There is no failed lock: it is
 * asked for until it holds, so a hung shell means a dark tablet that takes
 * no input, never an unlocked one. */
struct machine {
	enum pstate state;
	bool lock_ok;
	bool locking;
	bool wake_due;
	bool settle_due;
	bool inflight;
	bool playing;
	bool no_suspend;
	bool hold_release;
	int aborts;
	bool empty;
};

static void machine_init(struct machine *m)
{
	memset(m, 0, sizeof(*m));
	m->state = ST_ON;
}

/* Input is blocked first, in the same step as the dark, before the shell is
 * asked for anything. */
static void m_lock(struct machine *m, struct action_list *al)
{
	m->lock_ok = false;
	m->locking = true;
	m->wake_due = false;
	al_push(al, ACT_BLOCK_INPUT);
	al_push(al, ACT_DARK);
	al_push(al, ACT_LOCK);
}

static void m_darken(struct machine *m, struct action_list *al)
{
	m->settle_due = false;
	m->no_suspend = false;
	m->playing = false;
	m->state = ST_SETTLING;
	m_lock(m, al);
	al_push(al, ACT_ARM_SETTLE);
}

static void m_light(struct machine *m, struct action_list *al)
{
	m->state = ST_ON;
	m->wake_due = false;
	m->aborts = 0;
	m->playing = false;
	m->settle_due = false;
	al_push(al, ACT_LIGHT);
	al_push(al, ACT_WOKE);
}

static void m_settle_again(struct machine *m, struct action_list *al)
{
	m->state = ST_SETTLING;
	m->settle_due = false;
	al_push(al, m->aborts >= ABORTS_BEFORE_DARK ? ACT_ARM_BACKOFF : ACT_ARM_SETTLE);
}

static void m_begin_suspend(struct machine *m, struct action_list *al)
{
	m->state = ST_SUSPENDING;
	m->inflight = true;
	al_push(al, ACT_SUSPEND);
}

static void m_external_sleep(struct machine *m, struct action_list *al)
{
	if (m->state == ST_ON || m->state == ST_GRACE) {
		if (m->state == ST_GRACE)
			al_push(al, ACT_CANCEL_GRACE);
		m_lock(m, al);
	}
	m->state = ST_SUSPENDING;
	m->inflight = true;
	if (m->lock_ok)
		al_push(al, ACT_RELEASE_INHIBITOR);
	else
		m->hold_release = true;
}

/* The session lock holds: the compositor now gives input only to the lock
 * screen, so the daemon lets the devices go. */
static void m_lock_confirmed(struct machine *m, struct action_list *al)
{
	m->lock_ok = true;
	m->locking = false;
	al_push(al, ACT_UNBLOCK_INPUT);
	if (m->hold_release) {
		m->hold_release = false;
		al_push(al, ACT_RELEASE_INHIBITOR);
	}
}

/* A press while the lock is not confirmed yet lights nothing: it is kept,
 * and the screen lights on the lock screen once it holds. */
static bool m_wake_waits(struct machine *m, enum pevent ev)
{
	if (!m->locking || (ev != EV_POWER && ev != EV_HOME && ev != EV_WAKE))
		return false;
	m->wake_due = true;
	return true;
}

static struct action_list machine_handle(struct machine *m, enum pevent ev)
{
	struct action_list al = { .count = 0 };
	if (ev == EV_SLEEP_ENDED)
		m->aborts = 0;

	bool is_end_ev = (ev == EV_SLEEP_ENDED || ev == EV_SLEEP_ABORTED ||
			  ev == EV_SUSPEND_REFUSED || ev == EV_SUSPEND_UNAVAILABLE ||
			  ev == EV_SUSPEND_BLOCKED || ev == EV_SUSPEND_BUSY ||
			  ev == EV_TIMEOUT);
	if (is_end_ev && m->state != ST_SUSPENDING) {
		if (m->inflight) {
			m->inflight = false;
			al_push(&al, ACT_TAKE_INHIBITOR);
			if (m->state == ST_SETTLING && m->settle_due && m->lock_ok)
				m_begin_suspend(m, &al);
		}
		return al;
	}

	switch (m->state) {
	case ST_ON:
		if (ev == EV_POWER || ev == EV_LOCK) {
			m_darken(m, &al);
		} else if (ev == EV_IDLE) {
			m->state = ST_GRACE;
			m->lock_ok = false;
			al_push(&al, ACT_DARK);
			al_push(&al, ACT_ARM_GRACE);
		} else if (ev == EV_SLEEP_SIGNAL) {
			if (!m->inflight)
				m_external_sleep(m, &al);
		} else if (ev == EV_LOCK_OK) {
			m_lock_confirmed(m, &al);
		}
		break;

	case ST_GRACE:
		if (ev == EV_POWER || ev == EV_HOME || ev == EV_WAKE) {
			al_push(&al, ACT_CANCEL_GRACE);
			m_light(m, &al);
		} else if (ev == EV_GRACE_ENDED) {
			m_darken(m, &al);
		} else if (ev == EV_LOCK) {
			al_push(&al, ACT_CANCEL_GRACE);
			m_darken(m, &al);
		} else if (ev == EV_SLEEP_SIGNAL) {
			m_external_sleep(m, &al);
		} else if (ev == EV_LOCK_OK) {
			m_lock_confirmed(m, &al);
		}
		break;

	case ST_SETTLING:
		if ((ev == EV_POWER || ev == EV_HOME) && m->empty)
			break;
		if (m_wake_waits(m, ev))
			break;
		if (ev == EV_POWER || ev == EV_HOME || ev == EV_WAKE) {
			al_push(&al, ACT_CANCEL_SETTLE);
			m_light(m, &al);
		} else if (ev == EV_SETTLE) {
			m->settle_due = true;
			if (m->lock_ok && !m->inflight)
				m_begin_suspend(m, &al);
		} else if (ev == EV_LOCK_OK) {
			m_lock_confirmed(m, &al);
			if (m->wake_due) {
				al_push(&al, ACT_CANCEL_SETTLE);
				m_light(m, &al);
			} else if (m->settle_due && !m->inflight) {
				m_begin_suspend(m, &al);
			}
		} else if (ev == EV_PLAYING) {
			m->state = ST_DARK;
			m->playing = true;
			al_push(&al, ACT_CANCEL_SETTLE);
		} else if (ev == EV_SLEEP_SIGNAL) {
			al_push(&al, ACT_CANCEL_SETTLE);
			m_external_sleep(m, &al);
		}
		break;

	case ST_DARK:
		if ((ev == EV_POWER || ev == EV_HOME) && m->empty)
			break;
		if (m_wake_waits(m, ev))
			break;
		if (ev == EV_POWER || ev == EV_HOME || ev == EV_WAKE) {
			m_light(m, &al);
		} else if (ev == EV_LOCK_OK) {
			m_lock_confirmed(m, &al);
			if (m->wake_due)
				m_light(m, &al);
		} else if (ev == EV_PLAYING) {
			m->playing = true;
		} else if (ev == EV_NOT_PLAYING) {
			m->playing = false;
			if (!m->no_suspend)
				m_settle_again(m, &al);
		} else if (ev == EV_SLEEP_SIGNAL) {
			m_external_sleep(m, &al);
		}
		break;

	case ST_SUSPENDING:
		if ((ev == EV_POWER || ev == EV_HOME) && m->empty)
			break;
		if (m_wake_waits(m, ev))
			break;
		if (ev == EV_POWER || ev == EV_HOME || ev == EV_WAKE) {
			al_push(&al, ACT_CANCEL_SUSPEND);
			m_light(m, &al);
		} else if (ev == EV_LOCK_OK) {
			m_lock_confirmed(m, &al);
			if (m->wake_due) {
				al_push(&al, ACT_CANCEL_SUSPEND);
				m_light(m, &al);
			}
		} else if (ev == EV_SLEEP_ENDED || ev == EV_SLEEP_ABORTED) {
			if (ev == EV_SLEEP_ABORTED && m->aborts < ABORTS_BEFORE_DARK)
				m->aborts++;
			m->inflight = false;
			al_push(&al, ACT_TAKE_INHIBITOR);
			m_settle_again(m, &al);
		} else if (ev == EV_SUSPEND_BUSY || ev == EV_TIMEOUT) {
			m->inflight = false;
			al_push(&al, ACT_TAKE_INHIBITOR);
			m_settle_again(m, &al);
		} else if (ev == EV_SUSPEND_REFUSED) {
			m->inflight = false;
			m->state = ST_SETTLING;
			m->settle_due = false;
			al_push(&al, ACT_TAKE_INHIBITOR);
			al_push(&al, ACT_ARM_RETRY);
		} else if (ev == EV_SUSPEND_UNAVAILABLE) {
			m->inflight = false;
			m->no_suspend = true;
			m->state = ST_DARK;
			al_push(&al, ACT_TAKE_INHIBITOR);
		} else if (ev == EV_SUSPEND_BLOCKED) {
			m->inflight = false;
			m->playing = true;
			m->state = ST_DARK;
			al_push(&al, ACT_TAKE_INHIBITOR);
		}
		break;
	}
	return al;
}

/* --------------------------------------------------------------------------
 * Pure helpers: battery, supplies, USB, evdev bitmaps, Cover, Buttons, JSON
 * -------------------------------------------------------------------------- */

static DIR *opendir_cloexec(const char *path)
{
	int fd = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
	if (fd < 0)
		return NULL;
	DIR *dir = fdopendir(fd);
	if (!dir)
		close(fd);
	return dir;
}

/* A battery discharging at max_percent or less. */
static bool battery_discharging_at_most(const char *supplies_dir, int max_percent)
{
	DIR *d = opendir_cloexec(supplies_dir);
	if (!d)
		return false;
	struct dirent *de;
	bool empty = false;
	while ((de = readdir(d)) != NULL) {
		if (de->d_name[0] == '.')
			continue;
		char p[PATH_MAX];
		char buf[64];
		if (snprintf(p, sizeof(p), "%s/%s/type", supplies_dir, de->d_name) >= (int)sizeof(p))
			continue;
		if (!read_text_file(p, buf, sizeof(buf)) || strcmp(trim_ws(buf), "Battery") != 0)
			continue;
		if (snprintf(p, sizeof(p), "%s/%s/status", supplies_dir, de->d_name) >= (int)sizeof(p))
			continue;
		if (!read_text_file(p, buf, sizeof(buf)) || strcmp(trim_ws(buf), "Discharging") != 0)
			continue;
		int cap = 0;
		if (snprintf(p, sizeof(p), "%s/%s/capacity", supplies_dir, de->d_name) >= (int)sizeof(p))
			continue;
		if (read_int_file(p, &cap) && cap <= max_percent) {
			empty = true;
			break;
		}
	}
	closedir(d);
	return empty;
}

static bool battery_empty(const char *supplies_dir)
{
	return battery_discharging_at_most(supplies_dir, EMPTY_PERCENT);
}

/* Under HOLD_MIN_PERCENT and discharging: powerd's own holds let go. */
static bool battery_too_low_for_holds(const char *supplies_dir)
{
	return battery_discharging_at_most(supplies_dir, HOLD_MIN_PERCENT - 1);
}

static bool parse_supply_uevent(const char *msg, size_t len,
				char *out_name, size_t name_cap, bool *out_online)
{
	bool is_ps = false;
	bool has_online = false;
	bool online = false;
	out_name[0] = '\0';

	size_t pos = 0;
	while (pos < len) {
		const char *item = msg + pos;
		size_t ilen = strnlen(item, len - pos);
		if (ilen == 0) {
			pos++;
			continue;
		}
		if (strncmp(item, "SUBSYSTEM=", 10) == 0 && ilen == 22 &&
		    memcmp(item + 10, "power_supply", 12) == 0) {
			is_ps = true;
		} else if (strncmp(item, "POWER_SUPPLY_ONLINE=", 20) == 0) {
			has_online = true;
			online = (ilen == 21 && item[20] == '1');
		} else if (strncmp(item, "POWER_SUPPLY_NAME=", 18) == 0) {
			size_t vlen = ilen - 18;
			if (vlen >= name_cap)
				vlen = name_cap - 1;
			memcpy(out_name, item + 18, vlen);
			out_name[vlen] = '\0';
		}
		pos += ilen + 1;
	}
	if (!is_ps || !has_online)
		return false;
	*out_online = online;
	return true;
}

struct supply_entry {
	char name[64];
	bool online;
};

struct supply_map {
	struct supply_entry items[16];
	int count;
};

static bool supply_plugged_in(struct supply_map *map, const char *name, bool online)
{
	for (int i = 0; i < map->count; i++) {
		if (strcmp(map->items[i].name, name) == 0) {
			bool was = map->items[i].online;
			map->items[i].online = online;
			return online && !was;
		}
	}
	if (map->count < 16) {
		snprintf(map->items[map->count].name, sizeof(map->items[0].name), "%s", name);
		map->items[map->count].online = online;
		map->count++;
	}
	return online;
}

/* While the screen is locked a device plugged in is not taken up, but one on
 * a port the kernel knows as hard-wired still is (authorized_default 2). The
 * iPad mini 1's Wi-Fi sits on such a port and comes back from sleep as a new
 * device: refused like a plugged one, it stayed off after the unlock too, and
 * the tablet had no Wi-Fi from its first sleep until a restart. */
static void usb_new_devices(const char *usb_root, bool allowed)
{
	char pattern[PATH_MAX];
	snprintf(pattern, sizeof(pattern), "%s/usb*/authorized_default", usb_root);
	glob_t g;
	if (glob(pattern, 0, NULL, &g) == 0) {
		for (size_t i = 0; i < g.gl_pathc; i++) {
			if (!write_text_file(g.gl_pathv[i], allowed ? "1" : "2"))
				log_msg("%s: %s", g.gl_pathv[i], strerror(errno));
		}
	}
	globfree(&g);
}

/* A sysfs bitmap (hex words, the lowest last) has BIT set in its last word. */
static bool last_word_has(const char *bitmap, int bit)
{
	const char *last_start = NULL;
	const char *p = bitmap;
	while (*p) {
		while (*p && isspace((unsigned char)*p))
			p++;
		if (!*p)
			break;
		last_start = p;
		while (*p && !isspace((unsigned char)*p))
			p++;
	}
	if (!last_start)
		return false;
	unsigned long long bits = strtoull(last_start, NULL, 16);
	return ((bits >> bit) & 1ULL) != 0;
}

static bool reports_cover(const char *cap_sw)
{
	return last_word_has(cap_sw, SW_MACHINE_COVER);
}

/* A device that gives the session input: it has keys or buttons (a keyboard,
 * a touchscreen's BTN_TOUCH, a mouse, gpio-keys) and is no accelerometer,
 * whose steady reports are no one's input. */
static bool gives_input(const char *cap_ev, const char *properties)
{
	if (!last_word_has(cap_ev, EV_KEY))
		return false;
	return !(properties && last_word_has(properties, INPUT_PROP_ACCELEROMETER));
}

static const int watched_keys[] = { KEY_POWER, KEY_HOMEPAGE, KEY_VOLUMEDOWN, KEY_WAKEUP,
				     KEY_VOLUMEUP, KEY_MUTE };
#define BITS_PER_WORD (sizeof(unsigned long) * 8)

/* The watched keys that wake the device from sleep: the first of them. */
#define WAKE_KEYS 4

static bool reports_some(const char *cap_key, size_t first);

static bool reports_keys(const char *cap_key)
{
	return reports_some(cap_key, sizeof(watched_keys) / sizeof(watched_keys[0]));
}

/* A device with one of these can be woken by hand. One with none (a TV
 * stick: no button at all) would sleep for good. */
static bool reports_wake_key(const char *cap_key)
{
	return reports_some(cap_key, WAKE_KEYS);
}

static bool reports_some(const char *cap_key, size_t first)
{
	unsigned long words[32];
	int count = 0;
	const char *p = cap_key;
	while (*p && count < 32) {
		while (*p && isspace((unsigned char)*p))
			p++;
		if (!*p)
			break;
		char *end = NULL;
		unsigned long w = strtoul(p, &end, 16);
		if (end == p)
			return false;
		words[count++] = w;
		p = end;
	}
	if (count == 0)
		return false;

	for (size_t i = 0; i < first; i++) {
		int idx_from_right = watched_keys[i] / BITS_PER_WORD;
		int bit = watched_keys[i] % BITS_PER_WORD;
		if (idx_from_right < count) {
			unsigned long w = words[count - 1 - idx_from_right];
			if ((w >> bit) & 1UL)
				return true;
		}
	}
	return false;
}

struct cover_entry {
	int key;
	bool closed;
};

struct cover_state {
	struct cover_entry items[16];
	int count;
};

static bool cover_any_closed(const struct cover_state *c)
{
	for (int i = 0; i < c->count; i++) {
		if (c->items[i].closed)
			return true;
	}
	return false;
}

static void cover_set_initial(struct cover_state *c, int key, bool closed)
{
	for (int i = 0; i < c->count; i++) {
		if (c->items[i].key == key) {
			c->items[i].closed = closed;
			return;
		}
	}
	if (c->count < 16) {
		c->items[c->count].key = key;
		c->items[c->count].closed = closed;
		c->count++;
	}
}

static enum pevent cover_change(struct cover_state *c, int key, bool closed)
{
	bool before = cover_any_closed(c);
	cover_set_initial(c, key, closed);
	bool after = cover_any_closed(c);
	if (after == before)
		return EV_INVALID;
	return after ? EV_LOCK : EV_WAKE;
}

static void cover_forget(struct cover_state *c, int key)
{
	for (int i = 0; i < c->count; i++) {
		if (c->items[i].key == key) {
			c->items[i] = c->items[--c->count];
			return;
		}
	}
}

enum button_result {
	BTN_NONE = 0,
	BTN_POWER,
	BTN_HOME,
	BTN_HOME_UP,
	BTN_SCREENSHOT,
	BTN_POWER_LONG,
};

struct buttons {
	bool has_held;
	double held;
	bool spoiled;
	bool has_home_down;
	double home_down;
	bool has_vol_down;
	double vol_down;
	bool has_combo;
	double combo;
	bool combo_spent;
	bool home_in_combo;
	bool home_woke;
	bool long_fired;
};

static void buttons_start_combo(struct buttons *b, double when)
{
	b->spoiled = true;
	b->has_combo = true;
	b->combo = when;
	b->combo_spent = false;
	if (b->has_home_down)
		b->home_in_combo = true;
}

static enum button_result buttons_end_combo(struct buttons *b, double when)
{
	if (!b->has_combo || b->combo_spent)
		return BTN_NONE;
	b->combo_spent = true;
	return (when - b->combo < LONG_HOLD_SECONDS) ? BTN_SCREENSHOT : BTN_NONE;
}

static void buttons_both_up(struct buttons *b)
{
	if (!b->has_held && !b->has_home_down && !b->has_vol_down)
		b->has_combo = false;
}

static enum button_result buttons_edge(struct buttons *b, int key_code, bool down,
				       double when, bool lit)
{
	if (key_code == KEY_VOLUMEDOWN) {
		if (down) {
			b->has_vol_down = true;
			b->vol_down = when;
			if (b->has_held)
				buttons_start_combo(b, when);
			return BTN_NONE;
		}
		b->has_vol_down = false;
		enum button_result ev = buttons_end_combo(b, when);
		buttons_both_up(b);
		return ev;
	}
	if (key_code == KEY_HOMEPAGE) {
		if (down) {
			b->has_home_down = true;
			b->home_down = when;
			b->home_in_combo = false;
			b->home_woke = !lit;
			if (b->has_held)
				buttons_start_combo(b, when);
			return BTN_HOME;
		}
		bool pressed = b->has_home_down;
		b->has_home_down = false;
		enum button_result ev = buttons_end_combo(b, when);
		buttons_both_up(b);
		if (ev == BTN_NONE && pressed && !b->home_in_combo && !b->home_woke)
			return BTN_HOME_UP;
		return ev;
	}
	/* KEY_POWER */
	if (down) {
		if (!lit) {
			b->has_held = false;
			return BTN_POWER;
		}
		b->has_held = true;
		b->held = when;
		b->spoiled = false;
		b->long_fired = false;
		if (b->has_home_down || b->has_vol_down)
			buttons_start_combo(b, when);
		return BTN_NONE;
	}
	if (!b->has_held)
		return BTN_NONE;
	enum button_result ev = buttons_end_combo(b, when);
	bool is_short = (when - b->held < POWER_HOLD_SECONDS) && !b->spoiled;
	bool fired = b->long_fired;
	b->has_held = false;
	b->long_fired = false;
	buttons_both_up(b);
	if (ev != BTN_NONE || b->has_combo || b->spoiled)
		return ev;
	/* A long hold already acted while held (buttons_hold); letting go then
	 * does nothing. Missed by the timer, it acts now. */
	if (fired)
		return BTN_NONE;
	return is_short ? BTN_POWER : BTN_POWER_LONG;
}

/* Power held on a lit screen acts after POWER_HOLD_SECONDS, still held: the
 * menu with System (lock, log out, restart, power off) and the actions
 * (omarchy-power-hold). Seconds until then, or -1 when nothing waits. */
static double buttons_hold_due(const struct buttons *b, double now)
{
	if (!b->has_held || b->spoiled || b->has_combo || b->long_fired)
		return -1.0;
	double rem = b->held + POWER_HOLD_SECONDS - now;
	return rem < 0.0 ? 0.0 : rem;
}

static enum button_result buttons_hold(struct buttons *b, double now)
{
	double due = buttons_hold_due(b, now);
	if (due < 0.0 || due > 0.0)
		return BTN_NONE;
	b->long_fired = true;
	return BTN_POWER_LONG;
}

/* Volume and Mute: the daemon changes the volume itself, on the press, so a
 * busy or hung shell (or compositor) can never delay it; the shell only draws
 * the OSD afterwards. A volume key is no machine event: it lights nothing and
 * leaves every timer alone.
 *
 * Steps a volume key edge asks for, read before the edge reaches
 * buttons_edge: Volume Up and Down step on the press and on its repeats (the
 * kernel's or volume_hold's); Volume Down pressed while Power is held is the
 * screenshot chord instead, and its repeats then change nothing either. */
static int volume_key_steps(const struct buttons *b, int key_code, int value)
{
	if (value != 1 && value != 2)
		return 0;
	if (key_code == KEY_VOLUMEUP)
		return 1;
	if (key_code != KEY_VOLUMEDOWN)
		return 0;
	if (value == 1 ? b->has_held : b->has_combo)
		return 0;
	return -1;
}

/* The volume key held down, for the repeats its device does not send. */
struct volume_hold {
	int key;     /* 0: none */
	int steps;   /* repeats so far: the whole range, then no more wake-ups */
	double due;  /* the next one, CLOCK_MONOTONIC */
};

/* A press starts the hold; the key's release, or a repeat from the kernel
 * itself (a keyboard), ends it. */
static void volume_hold_edge(struct volume_hold *h, int key_code, int value, double now)
{
	if (key_code != KEY_VOLUMEUP && key_code != KEY_VOLUMEDOWN)
		return;
	if (value == 1)
		*h = (struct volume_hold){ .key = key_code, .due = now + VOLUME_HOLD_DELAY };
	else if (key_code == h->key)
		h->key = 0;
}

/* The key to repeat now, or 0. */
static int volume_hold_repeat(struct volume_hold *h, double now)
{
	int key_code = h->key;
	if (key_code == 0 || now < h->due)
		return 0;
	h->due = now + VOLUME_HOLD_PERIOD;
	if (++h->steps >= VOLUME_MAX_STEPS)
		h->key = 0;
	return key_code;
}

/* The side ring/silent switch reports KEY_MUTE, held down on silent: from
 * gpio-keys, or on A11 and newer iPhones from the Apple SMC's input device.
 * omarchy-mute-switch follows it, so its KEY_MUTE is no Mute key press here.
 * The same test as omarchy-mute-switch's (mute-switch.c). */
static bool mute_is_switch(const char *name, const char *phys)
{
	return strcmp(name, "gpio-keys") == 0 || strncmp(phys, "gpio-keys/", 10) == 0 ||
	       strcmp(name, "Apple SMC power/lid events") == 0 ||
	       strncmp(phys, "macsmc-input", 12) == 0;
}

/* Steps land on multiples of 5 %: 12 % goes up to 15 % and down to 10 %. */
static int volume_step(int percent, int steps)
{
	for (; steps != 0; steps += steps > 0 ? -1 : 1) {
		percent = steps > 0 ? percent / 5 * 5 + 5 : (percent + 4) / 5 * 5 - 5;
		if (percent > 100)
			percent = 100;
		if (percent < 0)
			percent = 0;
	}
	return percent;
}

/*
 * The shell's volume curve (Commons/VolumeCurve.js): the percent the slider,
 * the keys and the OSD show is a position, and PipeWire's volume is
 * position ^ (2/3). wpctl rounds to 0.01, so a level a step has set can read
 * 1 % off: within 1 % of a multiple of 5 it is that multiple.
 */
static int volume_position(double volume)
{
	int percent = volume >= 1.0 ? 100 : (int)(pow(volume, 1.5) * 100.0 + 0.5);
	int near = (percent + 2) / 5 * 5;
	return abs(percent - near) <= 1 ? near : percent;
}

static double volume_level(int percent)
{
	return pow(percent / 100.0, 2.0 / 3.0);
}

/* wpctl get-volume: "Volume: 0.45" or "Volume: 0.45 [MUTED]", as a position. */
static bool parse_wpctl_volume(const char *text, int *percent, bool *muted)
{
	const char *p = strstr(text, "Volume:");
	if (!p)
		return false;
	p += 7;
	char *end = NULL;
	double v = strtod(p, &end);
	if (end == p || !isfinite(v) || v < 0.0)
		return false;
	*percent = volume_position(v);
	*muted = strstr(end, "[MUTED]") != NULL;
	return true;
}

/* Minimal JSON helpers for pw-dump (`streams_running`), lock status, and test monitor */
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

/* What one pw-dump object says about playback. A `pw-dump --monitor` update
 * repeats only the objects that changed, and `"info": null` for one that is
 * gone. */
struct pw_object {
	bool has_id;
	long id;
	bool info_null;
	bool has_state;
	bool running;
	bool has_class;
	bool stream_out;
};

static bool j_parse_props_media(struct jcur *c, struct pw_object *o)
{
	j_ws(c);
	if (c->p >= c->end || *c->p != '{')
		return j_skip(c, 3);
	c->p++;
	j_ws(c);
	if (c->p < c->end && *c->p == '}') { c->p++; return true; }
	for (;;) {
		char key[64];
		if (!j_str(c, key, sizeof(key))) return false;
		j_ws(c);
		if (c->p >= c->end || *c->p != ':') return false;
		c->p++;
		j_ws(c);
		if (strcmp(key, "media.class") == 0 && c->p < c->end && *c->p == '"') {
			char val[64];
			if (!j_str(c, val, sizeof(val))) return false;
			o->has_class = true;
			o->stream_out = strncmp(val, "Stream/Output/", 14) == 0;
		} else {
			if (!j_skip(c, 4)) return false;
		}
		j_ws(c);
		if (c->p >= c->end) return false;
		if (*c->p == '}') { c->p++; return true; }
		if (*c->p != ',') return false;
		c->p++;
	}
}

static bool j_parse_info(struct jcur *c, struct pw_object *o)
{
	j_ws(c);
	if (c->end - c->p >= 4 && memcmp(c->p, "null", 4) == 0) {
		c->p += 4;
		o->info_null = true;
		return true;
	}
	if (c->p >= c->end || *c->p != '{')
		return j_skip(c, 2);
	c->p++;
	j_ws(c);
	if (c->p < c->end && *c->p == '}') { c->p++; return true; }
	for (;;) {
		char key[32];
		if (!j_str(c, key, sizeof(key))) return false;
		j_ws(c);
		if (c->p >= c->end || *c->p != ':') return false;
		c->p++;
		j_ws(c);
		if (strcmp(key, "state") == 0 && c->p < c->end && *c->p == '"') {
			char sval[32];
			if (!j_str(c, sval, sizeof(sval))) return false;
			o->has_state = true;
			o->running = strcmp(sval, "running") == 0;
		} else if (strcmp(key, "props") == 0) {
			if (!j_parse_props_media(c, o)) return false;
		} else {
			if (!j_skip(c, 3)) return false;
		}
		j_ws(c);
		if (c->p >= c->end) return false;
		if (*c->p == '}') { c->p++; return true; }
		if (*c->p != ',') return false;
		c->p++;
	}
}

static bool j_parse_object(struct jcur *c, struct pw_object *o)
{
	memset(o, 0, sizeof(*o));
	j_ws(c);
	if (c->p >= c->end || *c->p != '{')
		return false;
	c->p++;
	j_ws(c);
	if (c->p < c->end && *c->p == '}') { c->p++; return true; }
	for (;;) {
		char key[32];
		if (!j_str(c, key, sizeof(key))) return false;
		j_ws(c);
		if (c->p >= c->end || *c->p != ':') return false;
		c->p++;
		j_ws(c);
		if (strcmp(key, "id") == 0) {
			char *e = NULL;
			long v = strtol(c->p, &e, 10);
			if (e == c->p || e > c->end) return false;
			o->has_id = true;
			o->id = v;
			c->p = e;
		} else if (strcmp(key, "info") == 0) {
			if (!j_parse_info(c, o)) return false;
		} else {
			if (!j_skip(c, 2)) return false;
		}
		j_ws(c);
		if (c->p >= c->end) return false;
		if (*c->p == '}') { c->p++; return true; }
		if (*c->p != ',') return false;
		c->p++;
	}
}

/* Calls FN for every object of one pw-dump array; false if it is no array. */
static bool pw_dump_each(const char *dump, size_t len,
			 void (*fn)(const struct pw_object *, void *), void *ctx)
{
	struct jcur c = { dump, dump + len };
	j_ws(&c);
	if (c.p >= c.end || *c.p != '[')
		return false;
	c.p++;
	j_ws(&c);
	if (c.p < c.end && *c.p == ']')
		return true;
	for (;;) {
		struct pw_object o;
		if (!j_parse_object(&c, &o))
			return false;
		fn(&o, ctx);
		j_ws(&c);
		if (c.p >= c.end) return false;
		if (*c.p == ']') return true;
		if (*c.p != ',') return false;
		c.p++;
	}
}

static void note_running_output(const struct pw_object *o, void *ctx)
{
	if (o->running && o->stream_out)
		*(bool *)ctx = true;
}

static bool streams_running(const char *dump, size_t len)
{
	bool running = false;
	return pw_dump_each(dump, len, note_running_output, &running) && running;
}

/* The playback streams `pw-dump --monitor` has shown so far, by object id. */
#define MAX_STREAMS 256
struct stream_table {
	int count;
	struct { long id; bool running; } items[MAX_STREAMS];
};

static void stream_table_note(const struct pw_object *o, void *ctx)
{
	struct stream_table *t = ctx;
	if (!o->has_id)
		return;
	int i = 0;
	while (i < t->count && t->items[i].id != o->id)
		i++;
	bool known = i < t->count;
	/* Gone, or something other than a playback stream: forget it. An
	 * update without props keeps what an earlier one said. */
	if (o->info_null || (o->has_class && !o->stream_out)) {
		if (known)
			t->items[i] = t->items[--t->count];
		return;
	}
	if (!known) {
		if (!o->has_class || t->count >= MAX_STREAMS)
			return;
		t->items[t->count].id = o->id;
		t->items[t->count].running = false;
		t->count++;
	}
	if (o->has_state)
		t->items[i].running = o->running;
}

static bool stream_table_apply(struct stream_table *t, const char *dump, size_t len)
{
	return pw_dump_each(dump, len, stream_table_note, t);
}

static bool stream_table_playing(const struct stream_table *t)
{
	for (int i = 0; i < t->count; i++) {
		if (t->items[i].running)
			return true;
	}
	return false;
}

static bool json_has_secure_true(const char *s, size_t len)
{
	struct jcur c = { s, s + len };
	j_ws(&c);
	if (c.p >= c.end || *c.p != '{')
		return false;
	c.p++;
	j_ws(&c);
	if (c.p < c.end && *c.p == '}')
		return false;
	for (;;) {
		char key[32];
		if (!j_str(&c, key, sizeof(key))) return false;
		j_ws(&c);
		if (c.p >= c.end || *c.p != ':') return false;
		c.p++;
		j_ws(&c);
		if (strcmp(key, "secure") == 0) {
			return (c.end - c.p >= 4 && memcmp(c.p, "true", 4) == 0);
		}
		if (!j_skip(&c, 1)) return false;
		j_ws(&c);
		if (c.p >= c.end) return false;
		if (*c.p == '}') return false;
		if (*c.p != ',') return false;
		c.p++;
	}
}

/* --------------------------------------------------------------------------
 * Subprocess execution helpers
 * -------------------------------------------------------------------------- */

struct user_info {
	char name[128];
	char home[PATH_MAX];
	uid_t uid;
	gid_t gid;
};

/* The daemon runs at a raised priority (omarchy-powerd.service): what it
 * starts runs at the normal one. Raising the nice value is always allowed. */
static void child_normal_priority(void)
{
	if (setpriority(PRIO_PROCESS, 0, 0) != 0) {
		/* Nothing to do: the child keeps the daemon's priority. */
	}
}

/* AS: run as that user (only when this process is root; a test runs as
 * itself). Only system calls between fork and exec: no lookups. */
static int run_cmd_ids(char *const argv[], char *const envp[], const char *cwd,
		       double timeout_s, char **out_buf, size_t *out_len,
		       const struct user_info *as)
{
	int pipefd[2] = { -1, -1 };
	if (out_buf && pipe(pipefd) < 0)
		return -1;

	pid_t pid = fork();
	if (pid < 0) {
		if (out_buf) { close(pipefd[0]); close(pipefd[1]); }
		return -1;
	}
	if (pid == 0) {
		child_normal_priority();
		if (cwd && chdir(cwd) != 0)
			_exit(127);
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
		if (as && geteuid() == 0) {
			gid_t gid = as->gid;
			if (setgroups(1, &gid) != 0 || setgid(as->gid) != 0 || setuid(as->uid) != 0)
				_exit(126);
		}
		if (envp) {
			extern char **environ;
			environ = (char **)envp;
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
		int flags = fcntl(pipefd[0], F_GETFL, 0);
		if (flags >= 0)
			fcntl(pipefd[0], F_SETFL, flags | O_NONBLOCK);
		cap = 4096;
		buf = malloc(cap);
		if (!buf) {
			close(pipefd[0]);
			kill(pid, SIGKILL);
			waitpid(pid, NULL, 0);
			return -1;
		}
		for (;;) {
			double rem = deadline - monotonic_now();
			if (rem <= 0.0) { timed_out = true; break; }
			struct pollfd pfd = { .fd = pipefd[0], .events = POLLIN };
			int r = poll(&pfd, 1, (int)(rem * 1000.0) + 1);
			if (r < 0) {
				if (errno == EINTR) continue;
				break;
			}
			if (r == 0) { timed_out = true; break; }
			bool eof = false;
			for (;;) {
				if (len + 4096 > cap) {
					if (cap >= 4 * 1024 * 1024) { eof = true; break; }
					cap *= 2;
					char *nb = realloc(buf, cap);
					if (!nb) { eof = true; break; }
					buf = nb;
				}
				ssize_t n = read(pipefd[0], buf + len, cap - 1 - len);
				if (n < 0) {
					if (errno == EAGAIN || errno == EWOULDBLOCK) break;
					if (errno == EINTR) continue;
					eof = true;
					break;
				}
				if (n == 0) { eof = true; break; }
				len += (size_t)n;
			}
			if (eof) break;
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
		if (w == pid) break;
		if (w < 0) {
			if (errno == EINTR) continue;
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
		if (out_len) *out_len = len;
	}
	return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

static int run_cmd(char *const argv[], char *const envp[], const char *cwd,
		   double timeout_s, char **out_buf, size_t *out_len)
{
	return run_cmd_ids(argv, envp, cwd, timeout_s, out_buf, out_len, NULL);
}

static bool get_session_user(struct user_info *u)
{
	if (getenv("OMARCHY_POWERD_NO_SESSION"))
		return false;
	const char *test_user = getenv("OMARCHY_POWERD_TEST_USER");
	if (test_user && *test_user) {
		snprintf(u->name, sizeof(u->name), "%s", test_user);
		snprintf(u->home, sizeof(u->home), "/home/%s", test_user);
		u->uid = 1000;
		u->gid = 1000;
		return true;
	}

	char *a1[] = { "loginctl", "show-seat", "seat0", "-p", "ActiveSession", "--value", NULL };
	char *out = NULL;
	if (run_cmd(a1, NULL, NULL, 5.0, &out, NULL) != 0 || !out) {
		free(out);
		return false;
	}
	char *sess = trim_ws(out);
	if (!*sess) {
		free(out);
		return false;
	}
	char sess_id[128];
	snprintf(sess_id, sizeof(sess_id), "%s", sess);
	free(out);

	char *a2[] = { "loginctl", "show-session", sess_id, "-p", "Name", "-p", "Class", NULL };
	out = NULL;
	if (run_cmd(a2, NULL, NULL, 5.0, &out, NULL) != 0 || !out) {
		free(out);
		return false;
	}
	bool is_user = false;
	char uname[128] = "";
	char *p = out;
	while (*p) {
		char *nl = strchr(p, '\n');
		if (nl) *nl = '\0';
		if (strcmp(p, "Class=user") == 0)
			is_user = true;
		else if (strncmp(p, "Name=", 5) == 0)
			snprintf(uname, sizeof(uname), "%s", p + 5);
		if (!nl) break;
		p = nl + 1;
	}
	free(out);
	if (!is_user || !uname[0])
		return false;

	struct passwd *pw = getpwnam(uname);
	if (!pw)
		return false;
	snprintf(u->name, sizeof(u->name), "%s", pw->pw_name);
	snprintf(u->home, sizeof(u->home), "%s", pw->pw_dir);
	u->uid = pw->pw_uid;
	u->gid = pw->pw_gid;
	return true;
}

/* As root (the service) through setpriv; a test, not root, runs the command
 * itself with its own PATH. */
static int run_as_user(const struct user_info *u, char *const user_argv[],
		       double timeout_s, char **out_buf, size_t *out_len)
{
	if (geteuid() != 0) {
		char e_path[PATH_MAX + 8];
		snprintf(e_path, sizeof(e_path), "PATH=%s", env_str("PATH", "/usr/local/bin:/usr/bin"));
		char e_rt[64];
		snprintf(e_rt, sizeof(e_rt), "XDG_RUNTIME_DIR=/run/user/%lu", (unsigned long)u->uid);
		char *envp[] = { e_path, e_rt, "OMARCHY_PATH=" SHELL_ROOT, "LANG=C.UTF-8", NULL };
		return run_cmd(user_argv, envp, "/", timeout_s, out_buf, out_len);
	}
	char reuid[32], regid[32];
	snprintf(reuid, sizeof(reuid), "--reuid=%lu", (unsigned long)u->uid);
	snprintf(regid, sizeof(regid), "--regid=%lu", (unsigned long)u->gid);

	char *argv[24];
	int argc = 0;
	argv[argc++] = "setpriv";
	argv[argc++] = reuid;
	argv[argc++] = regid;
	argv[argc++] = "--init-groups";
	argv[argc++] = "--";
	for (int i = 0; user_argv[i] && argc < 23; i++)
		argv[argc++] = user_argv[i];
	argv[argc] = NULL;

	char e_home[PATH_MAX + 8], e_user[160], e_rt[64];
	snprintf(e_home, sizeof(e_home), "HOME=%s", u->home);
	snprintf(e_user, sizeof(e_user), "USER=%s", u->name);
	snprintf(e_rt, sizeof(e_rt), "XDG_RUNTIME_DIR=/run/user/%lu", (unsigned long)u->uid);
	char *envp[] = {
		e_home, e_user, e_rt,
		"OMARCHY_PATH=" SHELL_ROOT,
		"PATH=/usr/local/bin:/usr/bin",
		/* Without a UTF-8 locale Qt prints a warning into the shell's answer. */
		"LANG=C.UTF-8",
		NULL
	};
	return run_cmd(argv, envp, "/", timeout_s, out_buf, out_len);
}

static void spawn_as_user(const struct user_info *u, const char *cmd, const char *labwc_pid)
{
	const char *test_log = getenv("OMARCHY_POWERD_SPAWN_LOG");
	if (test_log && *test_log) {
		FILE *f = fopen(test_log, "a");
		if (f) {
			fprintf(f, "%s\n", cmd);
			fclose(f);
		}
		return;
	}

	pid_t first = fork();
	if (first < 0)
		return;
	if (first == 0) {
		pid_t second = fork();
		if (second != 0)
			_exit(0);
		setsid();
		child_normal_priority();
		if (chdir("/") != 0)
			_exit(127);
		int devnull = open("/dev/null", O_RDWR);
		if (devnull >= 0) {
			dup2(devnull, STDIN_FILENO);
			dup2(devnull, STDOUT_FILENO);
			dup2(devnull, STDERR_FILENO);
			if (devnull > STDERR_FILENO)
				close(devnull);
		}
		char reuid[32], regid[32];
		snprintf(reuid, sizeof(reuid), "--reuid=%lu", (unsigned long)u->uid);
		snprintf(regid, sizeof(regid), "--regid=%lu", (unsigned long)u->gid);

		char e_home[PATH_MAX + 8], e_user[160], e_rt[64], e_labwc[48];
		snprintf(e_home, sizeof(e_home), "HOME=%s", u->home);
		snprintf(e_user, sizeof(e_user), "USER=%s", u->name);
		snprintf(e_rt, sizeof(e_rt), "XDG_RUNTIME_DIR=/run/user/%lu", (unsigned long)u->uid);
		char *envp[7];
		int ei = 0;
		envp[ei++] = e_home;
		envp[ei++] = e_user;
		envp[ei++] = e_rt;
		envp[ei++] = "OMARCHY_PATH=" SHELL_ROOT;
		envp[ei++] = "PATH=/usr/local/bin:/usr/bin";
		if (labwc_pid && *labwc_pid) {
			snprintf(e_labwc, sizeof(e_labwc), "LABWC_PID=%s", labwc_pid);
			envp[ei++] = e_labwc;
		}
		envp[ei] = NULL;

		extern char **environ;
		environ = envp;
		execlp("setpriv", "setpriv", reuid, regid, "--init-groups", "--", cmd, (char *)NULL);
		_exit(127);
	}
	int st = 0;
	while (waitpid(first, &st, 0) < 0 && errno == EINTR)
		;
}

/* --------------------------------------------------------------------------
 * Daemon state & queues
 * -------------------------------------------------------------------------- */

#define MAX_EVENTS_Q 64
#define MAX_JOBS_Q   32
#define MAX_INPUT_FDS 32

struct event_item {
	bool is_sleep_over;
	int sleep_record;
	enum pevent ev;
};

enum session_job {
	JOB_LOCK = 0,
	JOB_WOKE,
	JOB_SCREENSHOT,
};

struct input_dev {
	int fd;
	char path[128];
	bool dropped;
	bool grabbed;     /* held with EVIOCGRAB: its events reach nobody else */
	bool mute_switch; /* its KEY_MUTE is the side switch (mute_is_switch) */
	bool wake_key;    /* has a key that wakes the device (reports_wake_key) */
	/* Held since the idle dim, so the tap that takes the dim back only
	 * lights the screen: let go once lit and nothing on it is pressed. */
	bool dim_held;
	unsigned char pressed[(KEY_CNT + 7) / 8]; /* while dim_held */
	unsigned char partial[sizeof(struct input_event)];
	size_t partial_len;
};

static bool input_events_feed(struct input_dev *dev, const void *data, size_t length,
			      struct input_event *events, size_t capacity, size_t *event_count)
{
	const unsigned char *bytes = data;
	const size_t event_size = sizeof(struct input_event);
	if (dev->partial_len >= event_size || (dev->partial_len + length) / event_size > capacity)
		return false;

	size_t count = 0;
	if (dev->partial_len > 0) {
		size_t needed = event_size - dev->partial_len;
		size_t take = length < needed ? length : needed;
		memcpy(dev->partial + dev->partial_len, bytes, take);
		dev->partial_len += take;
		bytes += take;
		length -= take;
		if (dev->partial_len == event_size) {
			memcpy(&events[count++], dev->partial, event_size);
			dev->partial_len = 0;
		}
	}

	while (length >= event_size) {
		memcpy(&events[count++], bytes, event_size);
		bytes += event_size;
		length -= event_size;
	}
	if (length > 0) {
		memcpy(dev->partial, bytes, length);
		dev->partial_len = length;
	}
	*event_count = count;
	return true;
}

static bool input_events_finish(struct input_dev *dev)
{
	if (dev->partial_len == 0)
		return true;
	dev->partial_len = 0;
	return false;
}

static ssize_t input_events_read(struct input_dev *dev, struct input_event *events,
				 size_t capacity, size_t *event_count)
{
	unsigned char raw[INPUT_EVENT_BATCH * sizeof(struct input_event)];
	*event_count = 0;
	if (capacity > INPUT_EVENT_BATCH)
		capacity = INPUT_EVENT_BATCH;
	ssize_t n = read(dev->fd, raw, capacity * sizeof(struct input_event));
	if (n < 0)
		return n;
	if (n == 0) {
		if (!input_events_finish(dev)) {
			errno = EPROTO;
			return -1;
		}
		return 0;
	}
	if (!input_events_feed(dev, raw, (size_t)n, events, capacity, event_count)) {
		errno = EOVERFLOW;
		return -1;
	}
	return n;
}

struct fade_state {
	bool active;
	char panel[PATH_MAX];
	int start;
	int target;
	double began;
	double written;
};

struct daemon {
	/* Configurable paths & timings (overridable in tests) */
	const char *socket_path;
	const char *stats_dir;
	const char *wakeup_count_path;
	const char *backlights_dir;
	const char *brightness_path;
	const char *usb_devices_dir;
	const char *udc_dir;
	const char *power_supplies_dir;
	double settle_seconds;
	double fade_seconds;
	double idle_grace_seconds;
	double lock_fast_retry_seconds;
	double lock_shell_started_seconds;
	double lock_recover_seconds;
	const char *greetd_run;
	double scan_seconds;
	const char *sys_input;
	const char *dev_input;
	/* Tests: input devices are FIFOs and pipes, so no evdev ioctl is made;
	 * grabs and releases are written to this file instead. */
	const char *fake_evdev_log;
	const char *wpctl;
	const char *user_runtime;
	const char *logind_run;
	const char *proc_dir;
	const char *dev_dir;
	const char *pacman_lock_path;
	double playback_recheck_seconds;
	bool no_dbus;
	bool no_chown;

	struct machine machine;
	struct cover_state cover;
	struct buttons buttons;
	struct supply_map supplies;

	struct input_dev keys[MAX_INPUT_FDS];
	int key_count;
	struct input_dev covers[MAX_INPUT_FDS];
	int cover_count;
	/* Every device that gives the session input (a key, a touch, a button):
	 * read for activity (the idle timer) and grabbed while input is blocked.
	 * A device also in keys is grabbed through its keys fd, which the daemon
	 * keeps reading. */
	struct input_dev inputs[MAX_INPUT_FDS];
	int input_count;
	bool input_blocked;
	bool covers_resync;

	/* Idle: no input for idle_seconds while lit (0: never) locks, after
	 * the grace. blank_seconds (0: with the lock) turns the screen off
	 * sooner, unlocked: the grace then lasts until idle_seconds, or until
	 * input when idle_seconds is 0. */
	double idle_seconds;
	double blank_seconds;
	double last_activity;
	double last_sample;
	bool idle_dim; /* the dim before the idle timeout is ours */

	int wake_read;
	int wake_write;
	int uevents_fd;
	int test_monitor_fd;
	char monitor_buf[8192];
	size_t monitor_buf_len;

#ifdef HAVE_SD_BUS
	sd_bus *bus;
	sd_bus_slot *slot_sleep;
	sd_bus_slot *slot_owner;
#endif
	int inhibitor_fd;
	bool want_inhibitor;
	double next_inhibitor;

	double next_scan;
	bool has_settle_at;
	double settle_at;
	bool has_grace_at;
	double grace_at;

	struct fade_state fade;
	bool has_saved;
	int saved;
	bool has_dim;
	int dim_saved;
	int dim_level;

	int counters_ok;
	int counters_fail;
	int seen_ok;
	int seen_fail;
	double sleep_started;
	bool sleep_begun;
	double awake;
	double last_turn;
	bool logind_asleep;
	double logind_busy_until;
	double key_time;
	bool has_lit_at;
	double lit_at;
	bool watching_unit;
	bool urgent_sleep;

	/* Shared with worker threads (protected by lock) */
	pthread_mutex_t lock;
	pthread_cond_t dark_cv;
	pthread_cond_t job_cv;
	pthread_cond_t lock_cv; /* CLOCK_MONOTONIC: the lock job's waits */
	/* Volume presses waiting for the volume worker: net steps, Mute presses. */
	pthread_cond_t volume_cv;
	int vol_steps;
	int vol_toggles;
	struct volume_hold vol_hold; /* the key loop's own, no lock */
	/* Wakes the playback worker when the screen lights or the daemon stops. */
	int playback_wake_read;
	int playback_wake_write;

	bool stopping;
	bool lock_job_pending; /* a lock job is queued or waits for the lock */
	bool lock_kick;        /* a press while it waits: ask again now */
	bool dark_flag;
	unsigned dark_periods; /* counts each start of a dark screen */
	bool cancel_flag;
	bool inflight_shared;
	bool playing_shared;
	bool urgent_sleep_shared;
	/* Under lock: the UDC wake turned off for one sleep (udc_disarm_wake),
	 * to turn on again when it ends; "" when nothing was turned off. */
	char udc_wake_off[PATH_MAX];
	bool kernel_attempted_shared;
	pid_t playback_pid;
	int sleep_record_shared;

	struct event_item ev_q[MAX_EVENTS_Q];
	int ev_head, ev_tail, ev_count;

	enum session_job job_q[MAX_JOBS_Q];
	int job_head, job_tail, job_count;
};

static double env_double(const char *name, double def)
{
	const char *v = getenv(name);
	if (!v || !*v)
		return def;
	char *end = NULL;
	double d = strtod(v, &end);
	return (end != v && isfinite(d)) ? d : def;
}

static void daemon_init(struct daemon *d)
{
	memset(d, 0, sizeof(*d));
	d->socket_path = env_str("OMARCHY_POWERD_SOCKET", DEFAULT_SOCKET);
	d->stats_dir = env_str("OMARCHY_POWERD_STATS", DEFAULT_STATS);
	d->wakeup_count_path = env_str("OMARCHY_POWERD_WAKEUP_COUNT", DEFAULT_WAKEUP_COUNT);
	d->backlights_dir = env_str("OMARCHY_POWERD_BACKLIGHTS", DEFAULT_BACKLIGHTS);
	d->brightness_path = env_str("OMARCHY_POWERD_BRIGHTNESS", DEFAULT_BRIGHTNESS);
	d->usb_devices_dir = env_str("OMARCHY_POWERD_USB_DEVICES", DEFAULT_USB_DEVICES);
	d->udc_dir = env_str("OMARCHY_POWERD_UDC_DIR", DEFAULT_UDC_DIR);
	d->power_supplies_dir = env_str("OMARCHY_POWERD_POWER_SUPPLIES", DEFAULT_POWER_SUPPLIES);
	d->settle_seconds = env_double("OMARCHY_POWERD_SETTLE_SECONDS", DEFAULT_SETTLE_SECONDS);
	d->fade_seconds = env_double("OMARCHY_POWERD_FADE_SECONDS", DEFAULT_FADE_SECONDS);
	d->idle_grace_seconds = env_double("OMARCHY_POWERD_IDLE_GRACE_SECONDS", DEFAULT_IDLE_GRACE_SECONDS);
	d->lock_fast_retry_seconds = env_double("OMARCHY_POWERD_LOCK_FAST_RETRY_SECONDS", DEFAULT_LOCK_FAST_RETRY_SECONDS);
	d->lock_shell_started_seconds = env_double("OMARCHY_POWERD_LOCK_SHELL_STARTED_SECONDS",
						   LOCK_SHELL_STARTED_SECONDS);
	d->lock_recover_seconds = env_double("OMARCHY_POWERD_LOCK_RECOVER_SECONDS", LOCK_RECOVER_SECONDS);
	d->greetd_run = env_str("OMARCHY_POWERD_GREETD_RUN", "/run/greetd.run");
	d->scan_seconds = env_double("OMARCHY_POWERD_SCAN_SECONDS", 5.0);
	d->sys_input = env_str("OMARCHY_POWERD_SYS_INPUT", "/sys/class/input");
	d->dev_input = env_str("OMARCHY_POWERD_DEV_INPUT", "/dev/input");
	d->fake_evdev_log = getenv("OMARCHY_POWERD_FAKE_EVDEV");
	d->idle_seconds = env_double("OMARCHY_POWERD_IDLE_SECONDS", DEFAULT_IDLE_SECONDS);
	d->wpctl = env_str("OMARCHY_POWERD_WPCTL", DEFAULT_WPCTL);
	d->user_runtime = env_str("OMARCHY_POWERD_USER_RUNTIME", DEFAULT_USER_RUNTIME);
	d->logind_run = env_str("OMARCHY_POWERD_LOGIND_RUN", DEFAULT_LOGIND_RUN);
	d->proc_dir = env_str("OMARCHY_POWERD_PROC", DEFAULT_PROC);
	d->dev_dir = env_str("OMARCHY_POWERD_DEV", DEFAULT_DEV);
	d->pacman_lock_path = env_str("OMARCHY_POWERD_PACMAN_LOCK", DEFAULT_PACMAN_LOCK);
	d->playback_recheck_seconds = env_double("OMARCHY_POWERD_PLAYBACK_RECHECK_SECONDS",
						 PLAYBACK_RECHECK_SECONDS);
	if (d->playback_recheck_seconds < 1.0)
		d->playback_recheck_seconds = 1.0;
	d->no_dbus = getenv("OMARCHY_POWERD_NO_DBUS") != NULL;
	d->no_chown = getenv("OMARCHY_POWERD_NO_CHOWN") != NULL;

	machine_init(&d->machine);
	d->wake_read = -1;
	d->wake_write = -1;
	d->uevents_fd = -1;
	d->test_monitor_fd = -1;
	d->inhibitor_fd = -1;
	d->last_turn = monotonic_now();
	d->last_activity = d->last_turn;
	d->last_sample = d->last_turn;
	d->logind_busy_until = INFINITY;

	pthread_mutex_init(&d->lock, NULL);
	pthread_cond_init(&d->dark_cv, NULL);
	pthread_cond_init(&d->job_cv, NULL);
	pthread_condattr_t monotonic;
	pthread_condattr_init(&monotonic);
	pthread_condattr_setclock(&monotonic, CLOCK_MONOTONIC);
	pthread_cond_init(&d->lock_cv, &monotonic);
	pthread_condattr_destroy(&monotonic);
	pthread_cond_init(&d->volume_cv, NULL);

	int pfd[2];
	if (pipe(pfd) == 0) {
		fcntl(pfd[0], F_SETFL, O_NONBLOCK);
		fcntl(pfd[1], F_SETFL, O_NONBLOCK);
		d->wake_read = pfd[0];
		d->wake_write = pfd[1];
	}
	d->playback_wake_read = -1;
	d->playback_wake_write = -1;
	d->playback_pid = -1;
	if (pipe(pfd) == 0) {
		for (int i = 0; i < 2; i++) {
			fcntl(pfd[i], F_SETFL, O_NONBLOCK);
			fcntl(pfd[i], F_SETFD, FD_CLOEXEC);
		}
		d->playback_wake_read = pfd[0];
		d->playback_wake_write = pfd[1];
	}
}

static void wake_playback_worker(struct daemon *d)
{
	if (d->playback_wake_write >= 0) {
		char b = 1;
		ssize_t n = write(d->playback_wake_write, &b, 1);
		(void)n;
	}
}

static void daemon_post_event(struct daemon *d, enum pevent ev)
{
	pthread_mutex_lock(&d->lock);
	if (d->ev_count < MAX_EVENTS_Q) {
		d->ev_q[d->ev_tail].is_sleep_over = false;
		d->ev_q[d->ev_tail].ev = ev;
		d->ev_tail = (d->ev_tail + 1) % MAX_EVENTS_Q;
		d->ev_count++;
	}
	pthread_mutex_unlock(&d->lock);
	if (d->wake_write >= 0) {
		char b = '.';
		ssize_t r = write(d->wake_write, &b, 1);
		(void)r;
	}
}

static void daemon_post_sleep_over(struct daemon *d, int record)
{
	pthread_mutex_lock(&d->lock);
	if (d->ev_count < MAX_EVENTS_Q) {
		d->ev_q[d->ev_tail].is_sleep_over = true;
		d->ev_q[d->ev_tail].sleep_record = record;
		d->ev_tail = (d->ev_tail + 1) % MAX_EVENTS_Q;
		d->ev_count++;
	}
	pthread_mutex_unlock(&d->lock);
	if (d->wake_write >= 0) {
		char b = '.';
		ssize_t r = write(d->wake_write, &b, 1);
		(void)r;
	}
}

static void daemon_push_job(struct daemon *d, enum session_job job)
{
	pthread_mutex_lock(&d->lock);
	if (d->job_count < MAX_JOBS_Q) {
		d->job_q[d->job_tail] = job;
		d->job_tail = (d->job_tail + 1) % MAX_JOBS_Q;
		d->job_count++;
		pthread_cond_signal(&d->job_cv);
	}
	pthread_mutex_unlock(&d->lock);
}

/* --------------------------------------------------------------------------
 * Backlight & brightness persistence
 * -------------------------------------------------------------------------- */

static bool find_backlight(const struct daemon *d, char *out, size_t cap)
{
	DIR *dir = opendir(d->backlights_dir);
	if (!dir)
		return false;
	struct dirent *de;
	char found[256] = "";
	int count = 0;
	while ((de = readdir(dir)) != NULL) {
		if (de->d_name[0] == '.')
			continue;
		count++;
		if (count == 1)
			snprintf(found, sizeof(found), "%s", de->d_name);
	}
	closedir(dir);
	if (count != 1)
		return false;
	snprintf(out, cap, "%s/%s", d->backlights_dir, found);
	return true;
}

static bool bl_read_int(const char *panel, const char *attr, int *out)
{
	char path[PATH_MAX + 32];
	snprintf(path, sizeof(path), "%s/%s", panel, attr);
	return read_int_file(path, out);
}

static void bl_write_int(const char *panel, int val)
{
	char path[PATH_MAX + 32];
	char buf[32];
	snprintf(path, sizeof(path), "%s/brightness", panel);
	snprintf(buf, sizeof(buf), "%d\n", val);
	write_text_file(path, buf);
}

static void bl_set_power(const char *panel, int power)
{
	char path[PATH_MAX + 32];
	char buf[32];
	snprintf(path, sizeof(path), "%s/bl_power", panel);
	snprintf(buf, sizeof(buf), "%d\n", power);
	if (!write_text_file_flags(path, buf, 0) && errno != ENOENT && errno != EINVAL)
		log_msg("cannot set %s: %s", path, strerror(errno));
}

static bool bl_is_blanked(const char *panel)
{
	int power;
	return bl_read_int(panel, "bl_power", &power) && power != FB_BLANK_UNBLANK;
}

/* Returns whether the fade must start from zero rather than the old level. */
static bool bl_unblank(const char *panel)
{
	/* Don't flash a brightness that was written while the panel was blanked. */
	bool was_blanked = bl_is_blanked(panel);
	if (was_blanked)
		bl_write_int(panel, 0);
	bl_set_power(panel, FB_BLANK_UNBLANK);
	return was_blanked;
}

static void bl_write_lit(const char *panel, int level)
{
	bl_unblank(panel);
	bl_write_int(panel, level);
}

static void bl_write_fade_target(const char *panel, int target)
{
	bl_write_int(panel, target);
	/* Some panels clamp brightness 0 to their minimum lit level. */
	if (target == 0)
		bl_set_power(panel, FB_BLANK_POWERDOWN);
}

static void remember_brightness(const struct daemon *d, int level)
{
	char dir[PATH_MAX];
	snprintf(dir, sizeof(dir), "%s", d->brightness_path);
	char *slash = strrchr(dir, '/');
	if (slash) {
		*slash = '\0';
		mkdir_p(dir);
	}
	char tmp[PATH_MAX + 16];
	snprintf(tmp, sizeof(tmp), "%s.new", d->brightness_path);
	char buf[32];
	snprintf(buf, sizeof(buf), "%d\n", level);
	if (!write_text_file(tmp, buf) || rename(tmp, d->brightness_path) != 0)
		log_msg("brightness not remembered: %s", strerror(errno));
}

static int remembered_level(const struct daemon *d, const char *panel)
{
	int maximum = 100;
	bl_read_int(panel, "max_brightness", &maximum);
	int floor_val = maximum / 20;
	if (floor_val < 1) floor_val = 1;
	int level = maximum;
	if (read_int_file(d->brightness_path, &level)) {
		if (level < floor_val)
			level = floor_val;
	} else {
		level = maximum;
	}
	if (level > maximum)
		level = maximum;
	return level;
}

static void restore_brightness(struct daemon *d)
{
	char panel[PATH_MAX];
	if (!find_backlight(d, panel, sizeof(panel)))
		return;
	d->saved = remembered_level(d, panel);
	d->has_saved = true;
	bl_write_lit(panel, d->saved);
}

static void start_fade(struct daemon *d, const char *panel, int target, double now)
{
	bool was_blanked = target > 0 && bl_unblank(panel);
	int current = 0;
	if (!was_blanked)
		bl_read_int(panel, "brightness", &current);
	if (d->fade_seconds <= 0.0 || current == target) {
		d->fade.active = false;
		bl_write_fade_target(panel, target);
		return;
	}
	d->fade.active = true;
	snprintf(d->fade.panel, sizeof(d->fade.panel), "%s", panel);
	d->fade.start = current;
	d->fade.target = target;
	d->fade.began = now;
	d->fade.written = -INFINITY;
}

static double next_frame(const struct daemon *d, double now)
{
	if (!d->fade.active)
		return 1.0;
	double rem = d->fade.written + FRAME_SECONDS - now;
	return rem > 0.0 ? rem : 0.0;
}

static void tick_fade(struct daemon *d, double now)
{
	if (!d->fade.active)
		return;
	double t = (now - d->fade.began) / d->fade_seconds;
	if (t < 0.0) t = 0.0;
	if (t > 1.0) t = 1.0;
	if (t < 1.0 && now - d->fade.written < FRAME_SECONDS)
		return;
	double eased = t * t * (3.0 - 2.0 * t);
	int level = (int)llround((double)d->fade.start + (double)(d->fade.target - d->fade.start) * eased);
	if (t >= 1.0 || (level == 0 && d->fade.target == 0)) {
		bl_write_fade_target(d->fade.panel, d->fade.target);
		d->fade.active = false;
	} else {
		bl_write_int(d->fade.panel, level);
		d->fade.written = now;
	}
}

static void finish_dark_fade(struct daemon *d)
{
	if (d->fade.active && d->fade.target == 0) {
		bl_write_fade_target(d->fade.panel, 0);
		d->fade.active = false;
	}
}

static void stop_brightness(struct daemon *d)
{
	char panel[PATH_MAX];
	if (find_backlight(d, panel, sizeof(panel))) {
		if (d->has_dim && d->machine.state == ST_ON && !d->fade.active)
			bl_write_lit(panel, d->dim_saved);
		else if (d->fade.active)
			bl_write_fade_target(panel, d->fade.target);
		int current = 0;
		bl_read_int(panel, "brightness", &current);
		if (d->fade.active && d->has_saved && d->saved > 0)
			remember_brightness(d, d->saved);
		else if (current > 0 && d->machine.state == ST_ON)
			remember_brightness(d, current);
	}
}

/* --------------------------------------------------------------------------
 * Sleep counters, wakeup_count, logind / sd-bus
 * -------------------------------------------------------------------------- */

static void read_sleep_counters(const struct daemon *d, int *ok_out, int *fail_out)
{
	char p[PATH_MAX + 32];
	int ok = 0, fail = 0;
	snprintf(p, sizeof(p), "%s/success", d->stats_dir);
	read_int_file(p, &ok);
	snprintf(p, sizeof(p), "%s/fail", d->stats_dir);
	read_int_file(p, &fail);
	*ok_out = ok;
	*fail_out = fail;
}

static bool arm_wakeup(const struct daemon *d)
{
	char buf[64];
	if (!read_text_file(d->wakeup_count_path, buf, sizeof(buf))) {
		log_msg("wakeup_count: %s", strerror(errno));
		return false;
	}
	char out[64];
	snprintf(out, sizeof(out), "%s\n", trim_ws(buf));
	if (!write_text_file(d->wakeup_count_path, out)) {
		log_msg("wakeup_count: %s", strerror(errno));
		return false;
	}
	return true;
}

static bool logind_busy(const struct daemon *d, double now)
{
	return d->logind_asleep && now < d->logind_busy_until;
}

static void take_inhibitor(struct daemon *d)
{
	d->want_inhibitor = true;
	if (logind_busy(d, monotonic_now()))
		return;
#ifdef HAVE_SD_BUS
	if (d->inhibitor_fd >= 0 || d->no_dbus || !d->bus)
		return;

	sd_bus_error err = SD_BUS_ERROR_NULL;
	sd_bus_message *reply = NULL;
	int r = sd_bus_call_method(d->bus, LOGIND_BUS, LOGIND_PATH, LOGIND_IFACE, "Inhibit",
				   &err, &reply, "ssss",
				   "sleep", "omarchy-powerd", "Lock and darken first", "delay");
	if (r >= 0) {
		int fd = -1;
		if (sd_bus_message_read(reply, "h", &fd) >= 0 && fd >= 0)
			d->inhibitor_fd = dup(fd);
	}
	sd_bus_error_free(&err);
	sd_bus_message_unref(reply);
#endif
}

static void keep_inhibitor(struct daemon *d, double now)
{
	if (d->want_inhibitor && !d->machine.inflight && !logind_busy(d, now) &&
	    d->inhibitor_fd < 0 && now >= d->next_inhibitor) {
		d->next_inhibitor = now + 2.0;
		take_inhibitor(d);
	}
}

static void release_inhibitor(struct daemon *d)
{
	d->want_inhibitor = false;
	if (d->inhibitor_fd >= 0) {
		close(d->inhibitor_fd);
		d->inhibitor_fd = -1;
	}
}

static void renew_inhibitor(struct daemon *d)
{
	if (d->want_inhibitor) {
		release_inhibitor(d);
		take_inhibitor(d);
	}
}

/* Forward declarations */
static void daemon_feed(struct daemon *d, enum pevent ev, bool has_when, double when);
static void block_input(struct daemon *d);
static void unblock_input(struct daemon *d);
static void dim_hold_inputs(struct daemon *d);
static void dim_release_inputs(struct daemon *d);
static bool drain_inputs(struct daemon *d);
static void sleep_began(struct daemon *d, const char *how);
static void sleep_finished(struct daemon *d, const char *how);
static void begin_sleep_record(struct daemon *d);

static void handle_prepare_for_sleep(struct daemon *d, bool sleeping)
{
	d->logind_asleep = sleeping;
	d->logind_busy_until = INFINITY;
	if (sleeping && d->machine.inflight) {
		sleep_began(d, "logind");
	} else if (sleeping) {
		d->has_lit_at = false;
		begin_sleep_record(d);
		arm_wakeup(d);
		daemon_feed(d, EV_SLEEP_SIGNAL, false, 0.0);
		sleep_began(d, "logind");
	} else {
		sleep_finished(d, "logind");
	}
}

#ifdef HAVE_SD_BUS
static int on_prepare_for_sleep(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	(void)ret_err;
	struct daemon *d = userdata;
	int sleeping = 0;
	if (sd_bus_message_read(m, "b", &sleeping) >= 0)
		handle_prepare_for_sleep(d, sleeping != 0);
	return 0;
}

static int on_name_owner_changed(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	(void)ret_err;
	struct daemon *d = userdata;
	const char *name = NULL, *old_owner = NULL, *new_owner = NULL;
	if (sd_bus_message_read(m, "sss", &name, &old_owner, &new_owner) >= 0) {
		if (name && strcmp(name, LOGIND_BUS) == 0 && new_owner && *new_owner) {
			log_msg("logind started");
			d->logind_asleep = false;
			renew_inhibitor(d);
		}
	}
	return 0;
}

static void start_dbus(struct daemon *d)
{
	if (d->no_dbus)
		return;
	if (sd_bus_open_system(&d->bus) < 0) {
		log_msg("sd-bus open failed");
		d->bus = NULL;
		return;
	}
	sd_bus_add_match(d->bus, &d->slot_sleep,
			 "type='signal',interface='org.freedesktop.login1.Manager',member='PrepareForSleep'",
			 on_prepare_for_sleep, d);
	sd_bus_add_match(d->bus, &d->slot_owner,
			 "type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.freedesktop.login1'",
			 on_name_owner_changed, d);
}
#else
static void start_dbus(struct daemon *d)
{
	(void)d;
}
#endif

/* --------------------------------------------------------------------------
 * Worker threads: unit watcher, suspend request, session jobs, playback
 * -------------------------------------------------------------------------- */

struct unit_watch_args {
	struct daemon *d;
	int record;
};

static bool query_suspend_unit_state(const struct daemon *d, char *out, size_t cap)
{
	out[0] = '\0';
#ifdef HAVE_SD_BUS
	if (!d->no_dbus) {
		sd_bus *bus = NULL;
		if (sd_bus_open_system(&bus) >= 0) {
			char *val = NULL;
			sd_bus_error err = SD_BUS_ERROR_NULL;
			int r = sd_bus_get_property_string(bus, SYSTEMD_BUS, SYSTEMD_SUSPEND_OBJ,
							   SYSTEMD_UNIT_IFACE, "ActiveState",
							   &err, &val);
			if (r >= 0 && val) {
				snprintf(out, cap, "%s", val);
				free(val);
				sd_bus_error_free(&err);
				sd_bus_unref(bus);
				return true;
			}
			sd_bus_error_free(&err);
			sd_bus_unref(bus);
		}
	}
#else
	(void)d;
#endif
	char *argv[] = { "systemctl", "show", "-p", "ActiveState", "--value", "systemd-suspend.service", NULL };
	char *buf = NULL;
	if (run_cmd(argv, NULL, NULL, 5.0, &buf, NULL) == 0 && buf) {
		snprintf(out, cap, "%s", trim_ws(buf));
		free(buf);
		return true;
	}
	free(buf);
	return false;
}

static void *wait_for_unit_thread(void *arg)
{
	struct unit_watch_args *ua = arg;
	struct daemon *d = ua->d;
	int record = ua->record;
	free(ua);

	bool running = false;
	for (;;) {
		pthread_mutex_lock(&d->lock);
		bool go = !d->stopping && d->inflight_shared && d->sleep_record_shared == record;
		bool k_att = d->kernel_attempted_shared;
		pthread_mutex_unlock(&d->lock);
		if (!go)
			return NULL;

		char state[64];
		if (query_suspend_unit_state(d, state, sizeof(state))) {
			if ((strcmp(state, "inactive") == 0 || strcmp(state, "failed") == 0) &&
			    (running || k_att)) {
				daemon_post_sleep_over(d, record);
				return NULL;
			}
			if (strcmp(state, "activating") == 0 ||
			    strcmp(state, "active") == 0 ||
			    strcmp(state, "deactivating") == 0)
				running = true;
		}
		sleep_ms(100);
	}
}

static bool query_block_inhibited(const struct daemon *d)
{
#ifdef HAVE_SD_BUS
	if (!d->no_dbus) {
		sd_bus *bus = NULL;
		if (sd_bus_open_system(&bus) >= 0) {
			char *val = NULL;
			sd_bus_error err = SD_BUS_ERROR_NULL;
			int r = sd_bus_get_property_string(bus, LOGIND_BUS, LOGIND_PATH,
							   LOGIND_IFACE, "BlockInhibited",
							   &err, &val);
			bool blocked = (r >= 0 && val && strstr(val, "sleep") != NULL);
			free(val);
			sd_bus_error_free(&err);
			sd_bus_unref(bus);
			if (r >= 0)
				return blocked;
		}
	}
#else
	(void)d;
#endif
	char *argv[] = { "busctl", "get-property", LOGIND_BUS, LOGIND_PATH, LOGIND_IFACE, "BlockInhibited", NULL };
	char *buf = NULL;
	int rc = run_cmd(argv, NULL, NULL, 5.0, &buf, NULL);
	bool blocked = (rc == 0 && buf && strstr(buf, "sleep") != NULL);
	free(buf);
	return blocked;
}

static bool is_numeric_name(const char *s)
{
	if (!s || !*s)
		return false;
	for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
		if (!isdigit(*p))
			return false;
	}
	return true;
}

static bool read_proc_stat(const char *proc_dir, const char *pid_str,
			   char *comm_out, size_t comm_cap,
			   char *state_out, long *ppid_out)
{
	char path[PATH_MAX];
	int n = snprintf(path, sizeof(path), "%s/%s/stat", proc_dir, pid_str);
	if (n < 0 || (size_t)n >= sizeof(path))
		return false;
	char buf[1024];
	if (!read_text_file(path, buf, sizeof(buf)))
		return false;
	char *lp = strchr(buf, '(');
	char *rp = strrchr(buf, ')');
	if (!lp || !rp || rp <= lp)
		return false;
	char state = '\0';
	long ppid = -1;
	if (sscanf(rp + 1, " %c %ld", &state, &ppid) != 2)
		return false;
	size_t clen = (size_t)(rp - (lp + 1));
	if (comm_out && comm_cap > 0) {
		if (clen >= comm_cap)
			clen = comm_cap - 1;
		memcpy(comm_out, lp + 1, clen);
		comm_out[clen] = '\0';
	}
	if (state_out)
		*state_out = state;
	if (ppid_out)
		*ppid_out = ppid;
	return true;
}

static bool is_dropbear_session_child(const char *proc_dir, long ppid)
{
	if (ppid <= 1)
		return false;
	char pid_s[32], comm[64];
	char state = '\0';
	long gppid = -1;
	snprintf(pid_s, sizeof(pid_s), "%ld", ppid);
	if (!read_proc_stat(proc_dir, pid_s, comm, sizeof(comm), &state, &gppid) ||
	    state == 'Z' || strcmp(comm, "dropbear") != 0 || gppid <= 1)
		return false;
	snprintf(pid_s, sizeof(pid_s), "%ld", gppid);
	char gpcomm[64], gpstate = '\0';
	long ggppid = -1;
	return read_proc_stat(proc_dir, pid_s, gpcomm, sizeof(gpcomm), &gpstate, &ggppid) &&
	       gpstate != 'Z' && strcmp(gpcomm, "dropbear") == 0;
}

static bool read_key_value(const char *path, const char *key, char *out, size_t cap);

/* When an SSH or serial session was last used: the newest access or change
 * time of the files a session process reads and writes (its stdin, stdout and
 * stderr), or of its terminal.
 *
 * The kernel stamps a terminal's inode on every read (atime) and write
 * (mtime), to 8 seconds (tty_update_time, drivers/tty/tty_io.c): what `w`
 * shows as IDLE. So a terminal's times say when something was last typed in
 * the session or shown in it, whether over SSH (/dev/pts/N) or the serial
 * console (/dev/ttyGS0, a UART). A command dropbear runs without a terminal
 * (ssh HOST CMD, scp, sftp, orchard shell CMD) talks over pipes instead, and
 * a pipe's inode gets its mtime on every write (pipe_write, fs/pipe.c): the
 * same answer for those. SSH keepalives never reach the session's files, so
 * a connection left open and unused does not count as use. */
static time_t newer_time(time_t a, const struct stat *st)
{
	if (st->st_atime > a)
		a = st->st_atime;
	if (st->st_mtime > a)
		a = st->st_mtime;
	return a;
}

static time_t process_io_time(const char *proc_dir, const char *pid_str)
{
	time_t newest = 0;
	for (int fd = 0; fd <= 2; fd++) {
		char path[PATH_MAX];
		int n = snprintf(path, sizeof(path), "%s/%s/fd/%d", proc_dir, pid_str, fd);
		struct stat st;
		if (n > 0 && (size_t)n < sizeof(path) && stat(path, &st) == 0)
			newest = newer_time(newest, &st);
	}
	return newest;
}

/* Used within SESSION_IDLE_SECONDS. A time ahead of the clock (the clock set
 * back since) counts as used. */
static bool used_recently(time_t last, time_t now)
{
	return last > 0 && now - last < SESSION_IDLE_SECONDS;
}

/* A logind session's last use: its terminal (TTY=ttyGS0, pts/3), else its
 * leader's files. */
static time_t session_io_time(const char *session_path, const char *proc_dir,
			      const char *dev_dir)
{
	char tty[64], leader[32];
	if (read_key_value(session_path, "TTY", tty, sizeof(tty)) && tty[0] != '\0' &&
	    strstr(tty, "..") == NULL) {
		char path[PATH_MAX];
		struct stat st;
		int n = snprintf(path, sizeof(path), "%s/%s", dev_dir, tty);
		if (n > 0 && (size_t)n < sizeof(path) && stat(path, &st) == 0)
			return newer_time(0, &st);
		return 0;
	}
	if (proc_dir && *proc_dir &&
	    read_key_value(session_path, "LEADER", leader, sizeof(leader)) &&
	    is_numeric_name(leader))
		return process_io_time(proc_dir, leader);
	return 0;
}

/* Powerd's own holds on idle sleep, or NULL: an SSH session or serial console
 * login used within SESSION_IDLE_SECONDS, or a running pacman transaction. */
static const char *sleep_inhibit_local(const char *proc_dir, const char *logind_run,
				       const char *pacman_lock_path, const char *dev_dir,
				       time_t now)
{
	bool has_pacman_lock = pacman_lock_path && *pacman_lock_path &&
			       access(pacman_lock_path, F_OK) == 0;
	bool found_pacman = false;

	if (proc_dir && *proc_dir) {
		DIR *dir = opendir_cloexec(proc_dir);
		if (dir) {
			struct dirent *de;
			while ((de = readdir(dir)) != NULL) {
				if (!is_numeric_name(de->d_name))
					continue;
				char comm[64], state = '\0';
				long ppid = -1;
				if (!read_proc_stat(proc_dir, de->d_name, comm, sizeof(comm),
						    &state, &ppid))
					continue;
				if (state == 'Z')
					continue;
				if (is_dropbear_session_child(proc_dir, ppid) &&
				    used_recently(process_io_time(proc_dir, de->d_name), now)) {
					closedir(dir);
					return "dropbear";
				}
				if (has_pacman_lock && strcmp(comm, "pacman") == 0)
					found_pacman = true;
			}
			closedir(dir);
		}
	}
	if (found_pacman)
		return "pacman";

	if (logind_run && *logind_run) {
		char sdir_path[PATH_MAX];
		int n = snprintf(sdir_path, sizeof(sdir_path), "%s/sessions", logind_run);
		if (n > 0 && (size_t)n < sizeof(sdir_path)) {
			DIR *sdir = opendir_cloexec(sdir_path);
			if (sdir) {
				struct dirent *de;
				while ((de = readdir(sdir)) != NULL) {
					if (de->d_name[0] == '.' || strchr(de->d_name, '.') != NULL)
						continue;
					char spath[PATH_MAX];
					int sn = snprintf(spath, sizeof(spath), "%s/sessions/%s",
							  logind_run, de->d_name);
					if (sn < 0 || (size_t)sn >= sizeof(spath))
						continue;
					struct stat st;
					if (stat(spath, &st) != 0 || !S_ISREG(st.st_mode))
						continue;
					char cls[32], state[32], remote[16], seat[64], tty[64];
					if (!read_key_value(spath, "CLASS", cls, sizeof(cls)) ||
					    (strcmp(cls, "user") != 0 &&
					     strcmp(cls, "user-early") != 0))
						continue;
					if (!read_key_value(spath, "STATE", state, sizeof(state)) ||
					    strcmp(state, "active") != 0)
						continue;
					bool remote_session =
						read_key_value(spath, "REMOTE", remote, sizeof(remote)) &&
						strcmp(remote, "1") == 0;
					bool has_seat = read_key_value(spath, "SEAT", seat, sizeof(seat)) &&
							seat[0] != '\0';
					bool console = !has_seat &&
						       read_key_value(spath, "TTY", tty, sizeof(tty)) &&
						       tty[0] != '\0';
					if ((remote_session || console) &&
					    used_recently(session_io_time(spath, proc_dir, dev_dir), now)) {
						closedir(sdir);
						return "session";
					}
				}
				closedir(sdir);
			}
		}
	}
	return NULL;
}

static const char *sleep_inhibit_reason(const struct daemon *d, bool ignore_local)
{
	if (!ignore_local && !battery_too_low_for_holds(d->power_supplies_dir)) {
		const char *local = sleep_inhibit_local(d->proc_dir, d->logind_run,
							d->pacman_lock_path, d->dev_dir,
							time(NULL));
		if (local)
			return local;
	}
	return query_block_inhibited(d) ? "logind" : NULL;
}

/* A gadget configured by an active USB host: a computer the tablet is
 * plugged into has set it up and talks to it (`state` reads "configured"
 * and the bus is not suspended). `state` can stay "configured" after a move
 * to a charger, so a gadget whose bus is suspended (gadget/suspended reads
 * 1) does not count; a kernel without that file counts on `state` alone. */
static bool udc_configured(const char *dir, char *name, size_t cap)
{
	DIR *dh = opendir(dir);
	if (!dh)
		return false;
	struct dirent *de;
	bool configured = false;
	while (!configured && (de = readdir(dh)) != NULL) {
		if (de->d_name[0] == '.')
			continue;
		char p[PATH_MAX];
		char buf[64];
		if (snprintf(p, sizeof(p), "%s/%s/state", dir, de->d_name) >= (int)sizeof(p))
			continue;
		if (!read_text_file(p, buf, sizeof(buf)) || strcmp(trim_ws(buf), "configured") != 0)
			continue;
		if (snprintf(p, sizeof(p), "%s/%s/gadget/suspended", dir, de->d_name) >= (int)sizeof(p))
			continue;
		if (!read_text_file(p, buf, sizeof(buf)) || strcmp(trim_ws(buf), "1") != 0) {
			configured = true;
			snprintf(name, cap, "%s", de->d_name);
		}
	}
	closedir(dh);
	return configured;
}

/* A sleep asked for while an active host has configured the gadget would be
 * ended within seconds by the next packet the host sends (IPv6 multicast,
 * mDNS): the UDC is a wake source (every A7 to A12 board describes it as
 * one, so a host can wake a retained USB session). Waking and sleeping again
 * every ~13 s for hours, an iPhone 6 Plus (N56) never came back from its
 * 163rd suspend. So for this one sleep the UDC's wake is turned off, and
 * turned on again when the sleep ends (or is not entered); the buttons and
 * every other wake source still wake it. A wake the kernel did not enable is
 * left alone. Not a board quirk: any device with a UDC that a host
 * configured. */
static void udc_disarm_wake(struct daemon *d)
{
	char udc[256] = "";
	if (!udc_configured(d->udc_dir, udc, sizeof(udc)) || !udc[0])
		return;
	char p[PATH_MAX];
	char buf[32];
	if (snprintf(p, sizeof(p), "%s/%s/device/power/wakeup", d->udc_dir, udc) >= (int)sizeof(p))
		return;
	if (!read_text_file(p, buf, sizeof(buf)) || strcmp(trim_ws(buf), "enabled") != 0)
		return;
	if (!write_text_file(p, "disabled")) {
		log_msg("usb-host: %s: the host's wake could not be turned off: %s", udc, strerror(errno));
		return;
	}
	pthread_mutex_lock(&d->lock);
	snprintf(d->udc_wake_off, sizeof(d->udc_wake_off), "%s", p);
	pthread_mutex_unlock(&d->lock);
	log_msg("usb-host: %s: the host's wake is off for this sleep", udc);
}

static void udc_rearm_wake(struct daemon *d)
{
	char p[PATH_MAX];
	pthread_mutex_lock(&d->lock);
	snprintf(p, sizeof(p), "%s", d->udc_wake_off);
	d->udc_wake_off[0] = '\0';
	pthread_mutex_unlock(&d->lock);
	if (!p[0])
		return;
	if (write_text_file(p, "enabled"))
		log_msg("usb-host: the host's wake is on again");
	else
		log_msg("usb-host: the host's wake could not be turned on again: %s", strerror(errno));
}

/* Whether a key is there to wake the device once it sleeps. Without the
 * scan (tests hand their keys in) nothing is known: yes. */
static bool has_wake_key(const struct daemon *d)
{
	if (getenv("OMARCHY_POWERD_NO_SCAN"))
		return true;
	for (int i = 0; i < d->key_count; i++) {
		if (d->keys[i].wake_key)
			return true;
	}
	return false;
}

static bool query_can_suspend(const struct daemon *d, char *out, size_t cap)
{
	out[0] = '\0';
#ifdef HAVE_SD_BUS
	if (!d->no_dbus) {
		sd_bus *bus = NULL;
		if (sd_bus_open_system(&bus) >= 0) {
			sd_bus_error err = SD_BUS_ERROR_NULL;
			sd_bus_message *reply = NULL;
			int r = sd_bus_call_method(bus, LOGIND_BUS, LOGIND_PATH, LOGIND_IFACE,
						   "CanSuspend", &err, &reply, "");
			if (r >= 0) {
				const char *ans = NULL;
				if (sd_bus_message_read(reply, "s", &ans) >= 0 && ans) {
					snprintf(out, cap, "%s", ans);
					sd_bus_message_unref(reply);
					sd_bus_error_free(&err);
					sd_bus_unref(bus);
					return true;
				}
			}
			sd_bus_message_unref(reply);
			sd_bus_error_free(&err);
			sd_bus_unref(bus);
		}
	}
#else
	(void)d;
#endif
	char *argv[] = { "busctl", "call", LOGIND_BUS, LOGIND_PATH, LOGIND_IFACE, "CanSuspend", NULL };
	char *buf = NULL;
	int rc = run_cmd(argv, NULL, NULL, 5.0, &buf, NULL);
	if (rc == 0 && buf) {
		char *s = trim_ws(buf);
		/* Parse `s "yes"` -> `yes` */
		char *q1 = strchr(s, '"');
		char *q2 = q1 ? strchr(q1 + 1, '"') : NULL;
		if (q1 && q2) {
			size_t len = (size_t)(q2 - q1 - 1);
			if (len >= cap) len = cap - 1;
			memcpy(out, q1 + 1, len);
			out[len] = '\0';
		}
		free(buf);
		return true;
	}
	free(buf);
	return false;
}

static void *request_suspend_thread(void *arg)
{
	struct daemon *d = arg;
	char ans[32] = "";
	query_can_suspend(d, ans, sizeof(ans));

	if (strcmp(ans, "na") == 0 || strcmp(ans, "no") == 0) {
		log_msg("no suspend on this board: CanSuspend s \"%s\"", ans);
		daemon_post_event(d, EV_SUSPEND_UNAVAILABLE);
		return NULL;
	}
	if (strcmp(ans, "yes") != 0) {
		log_msg("suspend refused for now: CanSuspend %s", ans);
		daemon_post_event(d, EV_SUSPEND_REFUSED);
		return NULL;
	}
	pthread_mutex_lock(&d->lock);
	bool urgent = d->urgent_sleep_shared;
	pthread_mutex_unlock(&d->lock);
	const char *reason = sleep_inhibit_reason(d, urgent);
	if (reason) {
		log_msg("sleep inhibited: %s", reason);
		daemon_post_event(d, EV_SUSPEND_BLOCKED);
		return NULL;
	}
	pthread_mutex_lock(&d->lock);
	bool cancelled = d->cancel_flag;
	pthread_mutex_unlock(&d->lock);
	if (cancelled) {
		daemon_post_event(d, EV_TIMEOUT);
		return NULL;
	}
	/* Armed only now, for a suspend that is really asked for: writing
	 * wakeup_count turns the kernel's wakeup event check on for the rest of
	 * the boot, so after an unavailable, refused or blocked suspend the next
	 * key press would make every later suspend fail with EBUSY
	 * (omarchy-a#175). A press from here on still aborts this one. */
	if (!arm_wakeup(d)) {
		daemon_post_event(d, EV_SUSPEND_BUSY);
		return NULL;
	}
	pthread_mutex_lock(&d->lock);
	cancelled = d->cancel_flag;
	pthread_mutex_unlock(&d->lock);
	if (cancelled) {
		daemon_post_event(d, EV_TIMEOUT);
		return NULL;
	}
	udc_disarm_wake(d);
	char *argv[] = { "systemctl", "suspend", NULL };
	if (run_cmd(argv, NULL, NULL, 10.0, NULL, NULL) != 0) {
		log_msg("systemctl suspend failed");
		udc_rearm_wake(d);
		daemon_post_event(d, EV_SUSPEND_BUSY);
	}
	return NULL;
}

static bool active_session_user(const struct daemon *d, struct user_info *u);

static bool daemon_stopping(struct daemon *d)
{
	pthread_mutex_lock(&d->lock);
	bool stopping = d->stopping;
	pthread_mutex_unlock(&d->lock);
	return stopping;
}

/* Waits SECONDS, or less when a press asks for the lock again (lock_kick)
 * or the daemon stops. */
static void lock_wait(struct daemon *d, double seconds)
{
	struct timespec until;
	clock_gettime(CLOCK_MONOTONIC, &until);
	long ns = (long)((seconds - floor(seconds)) * 1e9);
	until.tv_sec += (time_t)floor(seconds);
	until.tv_nsec += ns;
	if (until.tv_nsec >= 1000000000L) {
		until.tv_sec++;
		until.tv_nsec -= 1000000000L;
	}
	pthread_mutex_lock(&d->lock);
	while (!d->lock_kick && !d->stopping) {
		if (pthread_cond_timedwait(&d->lock_cv, &d->lock, &until) == ETIMEDOUT)
			break;
	}
	d->lock_kick = false;
	pthread_mutex_unlock(&d->lock);
}

static bool lock_secure(struct daemon *d, const struct user_info *u)
{
	char *a2[] = { "omarchy-shell", "lock", "status", NULL };
	double deadline = monotonic_now() + LOCK_SECURE_SECONDS;
	while (monotonic_now() < deadline && !daemon_stopping(d)) {
		size_t len = 0;
		char *out = NULL;
		if (run_as_user(u, a2, 5.0, &out, &len) == 0 && out &&
		    json_has_secure_true(out, len)) {
			free(out);
			return true;
		}
		free(out);
		sleep_ms(100);
	}
	return false;
}

/* Seconds since the session's shell started (its newest display socket,
 * made at its start, as notify_osd() finds it), or -1 with no shell. */
static double shell_age(const struct daemon *d, const struct user_info *u)
{
	char pattern[PATH_MAX];
	snprintf(pattern, sizeof(pattern), "%s/%lu/omarchy-shell-display-wayland-*.sock",
		 d->user_runtime, (unsigned long)u->uid);
	glob_t g;
	if (glob(pattern, 0, NULL, &g) != 0)
		return -1.0;
	time_t newest = 0;
	for (size_t i = 0; i < g.gl_pathc; i++) {
		struct stat st;
		if (stat(g.gl_pathv[i], &st) == 0 && S_ISSOCK(st.st_mode) && st.st_mtime > newest)
			newest = st.st_mtime;
	}
	globfree(&g);
	return newest ? difftime(time(NULL), newest) : -1.0;
}

/* The desktop session again, as after boot (greetd runs its autologin once
 * per boot, marked by /run/greetd.run): a plain restart of greetd would leave
 * the old compositor and shell running without a session. Those two are
 * killed first: a hung shell may never handle the session's SIGTERM (its
 * event loop stuck), and while it or its compositor holds on, the new
 * session's shell does not start. */
static void restart_session(const struct daemon *d, const struct user_info *u)
{
	char uid[16];
	snprintf(uid, sizeof(uid), "%lu", (unsigned long)u->uid);
	char *argv[] = { "/bin/sh", "-c",
			 "pkill -KILL -u \"$2\" -x quickshell; pkill -KILL -u \"$2\" -x labwc; "
			 "rm -f \"$1\"; systemctl restart greetd",
			 "sh", (char *)d->greetd_run, uid, NULL };
	if (run_cmd(argv, NULL, NULL, 30.0, NULL, NULL) != 0)
		log_msg("lock: restarting the desktop session failed");
}

/* The shell's answer is its last line: anything a library printed before it
 * (a Qt locale warning, say) is not part of the answer. */
static const char *last_line(const char *s)
{
	const char *nl = strrchr(s, '\n');
	return nl ? nl + 1 : s;
}

/* Asks the session's shell for the lock (`omarchy-shell lock lock`), then
 * waits for the compositor to confirm it (`secure` in `lock status`), and
 * asks again until it holds: input stays blocked and the screen dark all that
 * time, so there is nothing to give up to. A shell that cannot be reached
 * (none, still starting: "not ready", "Target not found." before its lock
 * has loaded; hung; too busy to answer in time) or that answers otherwise
 * ("missing-pam", "failed") is asked again, at once after a press. Asking
 * twice is harmless: a lock already taken answers "ok". A shell that has run
 * for a while and still cannot take it is broken: the desktop session starts
 * again (LOCK_SHELL_STARTED_SECONDS), and the new shell's lock holds. False
 * only when the daemon stops. */
static bool lock_session(struct daemon *d, const struct user_info *u)
{
	char *a1[] = { "omarchy-shell", "lock", "lock", NULL };
	double began = monotonic_now();
	double next_report = began + 60.0;
	int tries = 0;
	while (!daemon_stopping(d)) {
		char *out = NULL;
		int rc = run_as_user(u, a1, 5.0, &out, NULL);
		tries++;
		const char *answer = rc == 0 && out ? last_line(trim_ws(out)) : NULL;
		bool asked = answer && strcmp(answer, "ok") == 0;
		if (!asked && tries == 1)
			log_msg("lock: the shell cannot lock yet (%s): input stays blocked and the screen "
				"dark until it does", answer ? answer : rc < 0 ? "no answer" : "not reachable");
		free(out);
		if (asked) {
			if (lock_secure(d, u)) {
				if (tries > 1)
					log_msg("lock: the session lock holds after %.1f s (%d tries)",
						monotonic_now() - began, tries);
				return true;
			}
			log_msg("lock: the session lock was not confirmed in %.0f s; asking again",
				LOCK_SECURE_SECONDS);
		}
		double now = monotonic_now();
		if (now >= next_report) {
			log_msg("lock: still waiting for the session lock after %.0f s (%d tries)",
				now - began, tries);
			next_report = now + 60.0;
		}
		/* A broken shell: the session again (LOCK_SHELL_STARTED_SECONDS) */
		static double last_restart = -1e9;
		const double age = shell_age(d, u);
		if (now - began >= d->lock_recover_seconds &&
		    (age >= d->lock_shell_started_seconds ||
		     (age < 0 && now - began >= d->lock_shell_started_seconds)) &&
		    now - last_restart >= LOCK_RESTART_GAP_SECONDS) {
			if (age < 0)
				log_msg("lock: no shell after %.0f s: restarting the desktop session",
					now - began);
			else
				log_msg("lock: the shell (up %.0f s) has not taken the lock in %.0f s: "
					"restarting the desktop session", age, now - began);
			last_restart = now;
			restart_session(d, u);
		}
		lock_wait(d, now - began < d->lock_fast_retry_seconds ? LOCK_RETRY_FAST_SECONDS
			  : LOCK_RETRY_SLOW_SECONDS);
	}
	return false;
}

static void *session_worker_thread(void *arg)
{
	struct daemon *d = arg;
	for (;;) {
		pthread_mutex_lock(&d->lock);
		while (d->job_count == 0 && !d->stopping)
			pthread_cond_wait(&d->job_cv, &d->lock);
		if (d->stopping) {
			pthread_mutex_unlock(&d->lock);
			return NULL;
		}
		enum session_job job = d->job_q[d->job_head];
		d->job_head = (d->job_head + 1) % MAX_JOBS_Q;
		d->job_count--;
		pthread_mutex_unlock(&d->lock);

		/* The active user from logind's files: no loginctl before the lock. */
		struct user_info u;
		bool has_user = active_session_user(d, &u);
		if (job == JOB_LOCK) {
			/* No session (or greetd's fallback): nothing to lock. */
			if (has_user && !lock_session(d, &u))
				return NULL;
			usb_new_devices(d->usb_devices_dir, false);
			pthread_mutex_lock(&d->lock);
			d->lock_job_pending = false;
			pthread_mutex_unlock(&d->lock);
			daemon_post_event(d, EV_LOCK_OK);
			/* After the lock: the keyboard is not left up behind it. */
			if (has_user) {
				char *ka[] = { "omarchy-keyboard", "hide", NULL };
				run_as_user(&u, ka, 5.0, NULL, NULL);
			}
		} else if (has_user && job == JOB_WOKE) {
			char *wa[] = { "omarchy-shell", "-q", "lock", "woke", NULL };
			run_as_user(&u, wa, 5.0, NULL, NULL);
		} else if (has_user && job == JOB_SCREENSHOT) {
			char *sa[] = { "omarchy-capture-screenshot", "fullscreen", NULL };
			run_as_user(&u, sa, 15.0, NULL, NULL);
		}
	}
}

/* --------------------------------------------------------------------------
 * Volume and Mute keys
 *
 * The volume worker applies presses as they come, in its own thread: the key
 * loop only counts them, so neither PipeWire nor the shell can hold up a key
 * or the lock, and a lock job never holds up a volume press. Presses that
 * arrive while one is applied add up and go out together.
 *
 * The change goes through wpctl, as the session's user: WirePlumber's own
 * client, which knows the default sink and sets the volume where it belongs
 * (the card's route or the node). Speaking PipeWire from here instead would
 * keep libpipewire, a connection and WirePlumber's mixer rules in this
 * daemon for good, for two short processes per press.
 * -------------------------------------------------------------------------- */

/* KEY=value from a logind state file (/run/systemd/seats/seat0, sessions/ID). */
static bool read_key_value(const char *path, const char *key, char *out, size_t cap)
{
	char buf[4096];
	if (!read_text_file(path, buf, sizeof(buf)))
		return false;
	size_t klen = strlen(key);
	for (char *line = buf; line && *line; ) {
		char *nl = strchr(line, '\n');
		if (nl)
			*nl = '\0';
		if (strncmp(line, key, klen) == 0 && line[klen] == '=') {
			snprintf(out, cap, "%s", line + klen + 1);
			return true;
		}
		line = nl ? nl + 1 : NULL;
	}
	return false;
}

/* The active session's user from logind's state files: no process per press.
 * Without those files, loginctl as for the lock. */
static bool active_session_user(const struct daemon *d, struct user_info *u)
{
	if (getenv("OMARCHY_POWERD_NO_SESSION"))
		return false;
	if (getenv("OMARCHY_POWERD_TEST_USER"))
		return get_session_user(u);
	char seat[PATH_MAX], session[64];
	snprintf(seat, sizeof(seat), "%s/seats/seat0", d->logind_run);
	if (!read_key_value(seat, "ACTIVE", session, sizeof(session)) || !session[0])
		return access(seat, F_OK) == 0 ? false : get_session_user(u);
	if (strchr(session, '/'))
		return false;
	char path[PATH_MAX], cls[32], name[128];
	snprintf(path, sizeof(path), "%s/sessions/%s", d->logind_run, session);
	if (!read_key_value(path, "CLASS", cls, sizeof(cls)) || strcmp(cls, "user") != 0 ||
	    !read_key_value(path, "USER", name, sizeof(name)) || !name[0])
		return false;
	struct passwd pw, *found = NULL;
	char pwbuf[4096];
	if (getpwnam_r(name, &pw, pwbuf, sizeof(pwbuf), &found) != 0 || !found)
		return false;
	snprintf(u->name, sizeof(u->name), "%s", pw.pw_name);
	snprintf(u->home, sizeof(u->home), "%s", pw.pw_dir);
	u->uid = pw.pw_uid;
	u->gid = pw.pw_gid;
	return true;
}

static int run_wpctl(const struct daemon *d, const struct user_info *u, char *const argv[], char **out)
{
	char e_home[PATH_MAX + 8], e_user[160], e_rt[PATH_MAX + 32];
	snprintf(e_home, sizeof(e_home), "HOME=%s", u->home);
	snprintf(e_user, sizeof(e_user), "USER=%s", u->name);
	snprintf(e_rt, sizeof(e_rt), "XDG_RUNTIME_DIR=%s/%lu", d->user_runtime, (unsigned long)u->uid);
	char *envp[] = { e_home, e_user, e_rt, "PATH=/usr/local/bin:/usr/bin", NULL };
	return run_cmd_ids(argv, envp, "/", VOLUME_CMD_SECONDS, out, NULL, u);
}

/* Ask the shell to show its volume OSD, as omarchy-volume does: one request
 * on the shell's own socket (shell.qml's SocketServer), sent without
 * waiting. A shell that is busy, hung or not there changes nothing: the
 * connect and the send never block, and the volume is already set. The
 * connection stays open until the next OSD or VOLUME_NOTIFY_SECONDS, so the
 * shell can answer as it does every client. */
static void notify_osd(const struct daemon *d, const struct user_info *u, int percent,
		       bool muted, int *fd_io)
{
	if (*fd_io >= 0) {
		close(*fd_io);
		*fd_io = -1;
	}
	char pattern[PATH_MAX];
	snprintf(pattern, sizeof(pattern), "%s/%lu/omarchy-shell-display-wayland-*.sock",
		 d->user_runtime, (unsigned long)u->uid);
	glob_t g;
	if (glob(pattern, 0, NULL, &g) != 0)
		return;
	/* The newest display's shell, as omarchy-shell picks the newest display. */
	const char *best = NULL;
	time_t best_time = 0;
	for (size_t i = 0; i < g.gl_pathc; i++) {
		struct stat st;
		if (stat(g.gl_pathv[i], &st) == 0 && S_ISSOCK(st.st_mode) &&
		    (!best || st.st_mtime >= best_time)) {
			best = g.gl_pathv[i];
			best_time = st.st_mtime;
		}
	}
	struct sockaddr_un addr = { .sun_family = AF_UNIX };
	if (!best || strlen(best) >= sizeof(addr.sun_path)) {
		globfree(&g);
		return;
	}
	memcpy(addr.sun_path, best, strlen(best) + 1);
	globfree(&g);

	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
	if (fd < 0)
		return;
	if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
		close(fd);
		return;
	}
	char req[256];
	int n = snprintf(req, sizeof(req),
			 "shell" "\x1f" "summon" "\x1f" "omarchy.osd" "\x1f"
			 "{\"icon\":\"%s\",\"message\":\"\",\"value\":\"%d\","
			 "\"progressText\":\"%d%%\",\"max\":\"100\",\"duration\":\"\"}" "\x1e",
			 (muted || percent == 0) ? "volume-muted" : "volume-high", percent, percent);
	if (n <= 0 || n >= (int)sizeof(req) ||
	    send(fd, req, (size_t)n, MSG_DONTWAIT | MSG_NOSIGNAL) != n) {
		close(fd);
		return;
	}
	*fd_io = fd;
}

static void apply_volume(const struct daemon *d, int steps, int toggles, int *notify_fd)
{
	struct user_info u;
	if (!active_session_user(d, &u)) {
		log_msg("volume: no session");
		return;
	}
	char *get[] = { (char *)d->wpctl, "get-volume", "@DEFAULT_AUDIO_SINK@", NULL };
	char *out = NULL;
	int percent = 0;
	bool muted = false;
	int rc = run_wpctl(d, &u, get, &out);
	bool ok = rc == 0 && out && parse_wpctl_volume(out, &percent, &muted);
	free(out);
	if (!ok) {
		log_msg("volume: wpctl get-volume failed (%d)", rc);
		return;
	}
	if (steps != 0) {
		int target = volume_step(percent, steps);
		char arg[16];
		snprintf(arg, sizeof(arg), "%.4f", volume_level(target));
		char *set[] = { (char *)d->wpctl, "set-volume", "@DEFAULT_AUDIO_SINK@", arg, NULL };
		if ((rc = run_wpctl(d, &u, set, NULL)) != 0) {
			log_msg("volume: wpctl set-volume failed (%d)", rc);
			return;
		}
		percent = target;
	}
	if (toggles & 1) {
		char *mute[] = { (char *)d->wpctl, "set-mute", "@DEFAULT_AUDIO_SINK@", muted ? "0" : "1", NULL };
		if ((rc = run_wpctl(d, &u, mute, NULL)) != 0) {
			log_msg("volume: wpctl set-mute failed (%d)", rc);
			return;
		}
		muted = !muted;
	}
	if (percent > 100)
		percent = 100;
	log_msg("volume: %d%%%s", percent, muted ? " muted" : "");
	notify_osd(d, &u, percent, muted, notify_fd);
}

static void *volume_worker_thread(void *arg)
{
	struct daemon *d = arg;
	int notify_fd = -1;
	pthread_mutex_lock(&d->lock);
	for (;;) {
		while (d->vol_steps == 0 && d->vol_toggles == 0 && !d->stopping) {
			if (notify_fd < 0) {
				pthread_cond_wait(&d->volume_cv, &d->lock);
				continue;
			}
			struct timespec until;
			clock_gettime(CLOCK_REALTIME, &until);
			until.tv_sec += (time_t)VOLUME_NOTIFY_SECONDS;
			if (pthread_cond_timedwait(&d->volume_cv, &d->lock, &until) == ETIMEDOUT &&
			    d->vol_steps == 0 && d->vol_toggles == 0) {
				close(notify_fd);
				notify_fd = -1;
			}
		}
		if (d->stopping)
			break;
		int steps = d->vol_steps, toggles = d->vol_toggles;
		d->vol_steps = 0;
		d->vol_toggles = 0;
		pthread_mutex_unlock(&d->lock);
		apply_volume(d, steps, toggles, &notify_fd);
		pthread_mutex_lock(&d->lock);
	}
	pthread_mutex_unlock(&d->lock);
	if (notify_fd >= 0)
		close(notify_fd);
	return NULL;
}

/* From the key loop: count the press for the worker and go on at once. */
static void volume_queue(struct daemon *d, int steps, int toggles)
{
	if (steps == 0 && toggles == 0)
		return;
	pthread_mutex_lock(&d->lock);
	d->vol_steps += steps;
	if (d->vol_steps > VOLUME_MAX_STEPS)
		d->vol_steps = VOLUME_MAX_STEPS;
	if (d->vol_steps < -VOLUME_MAX_STEPS)
		d->vol_steps = -VOLUME_MAX_STEPS;
	d->vol_toggles += toggles;
	pthread_cond_signal(&d->volume_cv);
	pthread_mutex_unlock(&d->lock);
}

static void volume_key(struct daemon *d, const struct input_dev *dev, int key_code, int value)
{
	if (key_code == KEY_MUTE)
		volume_queue(d, 0, (value == 1 && !dev->mute_switch) ? 1 : 0);
	else
		volume_queue(d, volume_key_steps(&d->buttons, key_code, value), 0);
}

/* `pw-dump --monitor` as the session's user, for as long as the screen is
 * dark: PipeWire tells us when a stream starts or stops, instead of a new
 * pw-dump process (and two loginctl) every second. */
struct playback_watch {
	pid_t pid;
	int fd;
	char *buf;
	size_t len, cap, scanned, start;
	int depth;
	bool in_str, esc;
	bool seen; /* its first array (the whole graph) has arrived */
};

static void watch_reset_buffer(struct playback_watch *w)
{
	w->len = w->scanned = w->start = 0;
	w->depth = 0;
	w->in_str = w->esc = false;
	w->seen = false;
}

static bool watch_start(struct daemon *d, struct playback_watch *w, const struct user_info *u)
{
	/* Tests run a fake monitor directly, without a session or setpriv. */
	const char *test_cmd = getenv("OMARCHY_POWERD_PLAYBACK_MONITOR");
	bool test = test_cmd && *test_cmd;
	if (!test && !u)
		return false;

	char reuid[32] = "", regid[32] = "";
	char e_home[PATH_MAX + 8] = "", e_user[160] = "", e_rt[64] = "";
	if (u) {
		snprintf(reuid, sizeof(reuid), "--reuid=%lu", (unsigned long)u->uid);
		snprintf(regid, sizeof(regid), "--regid=%lu", (unsigned long)u->gid);
		snprintf(e_home, sizeof(e_home), "HOME=%s", u->home);
		snprintf(e_user, sizeof(e_user), "USER=%s", u->name);
		snprintf(e_rt, sizeof(e_rt), "XDG_RUNTIME_DIR=/run/user/%lu", (unsigned long)u->uid);
	}
	char *argv_user[] = { "setpriv", reuid, regid, "--init-groups", "--",
			      "pw-dump", "--monitor", "--no-colors", NULL };
	char *argv_test[] = { (char *)test_cmd, NULL };
	char *envp[] = { e_home, e_user, e_rt, "PATH=/usr/local/bin:/usr/bin", NULL };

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
		child_normal_priority();
		if (chdir("/") != 0)
			_exit(127);
		int devnull = open("/dev/null", O_RDWR);
		if (devnull >= 0) {
			dup2(devnull, STDIN_FILENO);
			dup2(devnull, STDERR_FILENO);
			if (devnull > STDERR_FILENO)
				close(devnull);
		}
		close(pipefd[0]);
		dup2(pipefd[1], STDOUT_FILENO);
		if (pipefd[1] > STDERR_FILENO)
			close(pipefd[1]);
		if (test) {
			execv(test_cmd, argv_test);
		} else {
			extern char **environ;
			environ = envp;
			execvp(argv_user[0], argv_user);
		}
		_exit(127);
	}
	close(pipefd[1]);
	fcntl(pipefd[0], F_SETFL, O_NONBLOCK);
	fcntl(pipefd[0], F_SETFD, FD_CLOEXEC);
	w->pid = pid;
	w->fd = pipefd[0];
	watch_reset_buffer(w);
	pthread_mutex_lock(&d->lock);
	d->playback_pid = pid;
	pthread_mutex_unlock(&d->lock);
	return true;
}

static void watch_stop(struct daemon *d, struct playback_watch *w)
{
	if (w->fd >= 0)
		close(w->fd);
	w->fd = -1;
	if (w->pid > 0) {
		pthread_mutex_lock(&d->lock);
		d->playback_pid = -1;
		pthread_mutex_unlock(&d->lock);
		kill(w->pid, SIGTERM);
		double deadline = monotonic_now() + 1.0;
		while (waitpid(w->pid, NULL, WNOHANG) == 0) {
			if (monotonic_now() >= deadline) {
				kill(w->pid, SIGKILL);
				while (waitpid(w->pid, NULL, 0) < 0 && errno == EINTR)
					;
				break;
			}
			sleep_ms(10);
		}
	}
	w->pid = -1;
	watch_reset_buffer(w);
}

/* Reads what pw-dump wrote and applies each complete array to T. False once
 * it has ended or wrote something we cannot read. */
static bool watch_read(struct playback_watch *w, struct stream_table *t)
{
	for (;;) {
		if (w->len + 4096 + 1 > w->cap) {
			if (w->cap >= 4 * 1024 * 1024)
				return false;
			size_t cap = w->cap ? w->cap * 2 : 65536;
			char *nb = realloc(w->buf, cap);
			if (!nb)
				return false;
			w->buf = nb;
			w->cap = cap;
		}
		ssize_t n = read(w->fd, w->buf + w->len, w->cap - 1 - w->len);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return errno == EAGAIN || errno == EWOULDBLOCK;
		}
		if (n == 0)
			return false;
		w->len += (size_t)n;

		/* One array per update; find where each ends, strings aside. */
		for (; w->scanned < w->len; w->scanned++) {
			char ch = w->buf[w->scanned];
			if (w->in_str) {
				if (w->esc)
					w->esc = false;
				else if (ch == '\\')
					w->esc = true;
				else if (ch == '"')
					w->in_str = false;
			} else if (ch == '"') {
				w->in_str = true;
			} else if (ch == '[' || ch == '{') {
				if (w->depth++ == 0)
					w->start = w->scanned;
			} else if ((ch == ']' || ch == '}') && w->depth > 0) {
				if (--w->depth == 0) {
					size_t end = w->scanned + 1;
					char saved = w->buf[end];
					w->buf[end] = '\0';
					bool ok = stream_table_apply(t, w->buf + w->start, end - w->start);
					w->buf[end] = saved;
					if (!ok)
						return false;
					w->seen = true;
					memmove(w->buf, w->buf + end, w->len - end);
					w->len -= end;
					w->scanned = (size_t)-1; /* the loop's ++ makes it 0 */
					w->start = 0;
				}
			}
		}
	}
}

static void *playback_worker_thread(void *arg)
{
	struct daemon *d = arg;
	struct playback_watch w = { .pid = -1, .fd = -1 };
	struct stream_table *streams = calloc(1, sizeof(*streams));
	if (!streams)
		return NULL;
	for (;;) {
		pthread_mutex_lock(&d->lock);
		while (!d->dark_flag && !d->stopping)
			pthread_cond_wait(&d->dark_cv, &d->lock);
		bool stop = d->stopping;
		bool reported = d->playing_shared;
		unsigned period = d->dark_periods;
		pthread_mutex_unlock(&d->lock);
		if (stop)
			break;

		char drain[64];
		while (d->playback_wake_read >= 0 && read(d->playback_wake_read, drain, sizeof(drain)) > 0)
			;
		bool blocked = false, audio = false;
		const char *last_reason = NULL;
		double next_inhibit = 0.0, next_watch = 0.0;
		streams->count = 0;
		for (;;) {
			/* A new dark period starts with playing unknown again. */
			pthread_mutex_lock(&d->lock);
			bool same = d->dark_flag && d->dark_periods == period;
			bool urgent = d->urgent_sleep_shared;
			stop = d->stopping;
			pthread_mutex_unlock(&d->lock);
			if (!same || stop)
				break;

			double now = monotonic_now();
			if (now >= next_inhibit) {
				const char *reason = sleep_inhibit_reason(d, urgent);
				blocked = reason != NULL;
				if (reason && (!last_reason || strcmp(reason, last_reason) != 0))
					log_msg("sleep inhibited: %s", reason);
				last_reason = reason;
				next_inhibit = now + d->playback_recheck_seconds;
			}
			if (w.pid < 0 && now >= next_watch) {
				struct user_info u;
				bool has_user = get_session_user(&u);
				streams->count = 0;
				audio = false;
				if (!watch_start(d, &w, has_user ? &u : NULL))
					next_watch = now + d->playback_recheck_seconds;
			}

			/* Silence counts once pw-dump has shown the whole graph, or
			 * when there is no pw-dump to wait for. */
			bool known = blocked || w.pid < 0 || w.seen;
			bool playing = blocked || audio;
			if (known && playing != reported) {
				daemon_post_event(d, playing ? EV_PLAYING : EV_NOT_PLAYING);
				reported = playing;
			}

			double until = next_inhibit;
			if (w.pid < 0 && next_watch < until)
				until = next_watch;
			double wait_s = until - monotonic_now();
			struct pollfd pfd[2] = {
				{ .fd = d->playback_wake_read, .events = POLLIN },
				{ .fd = w.fd, .events = POLLIN },
			};
			int r = poll(pfd, w.fd >= 0 ? 2 : 1, wait_s > 0.0 ? (int)(wait_s * 1000.0) + 1 : 0);
			if (r < 0 && errno != EINTR)
				sleep_ms(1000);
			if (r <= 0)
				continue;
			if (pfd[0].revents)
				while (read(d->playback_wake_read, drain, sizeof(drain)) > 0)
					;
			if (w.fd >= 0 && pfd[1].revents) {
				if (watch_read(&w, streams)) {
					audio = stream_table_playing(streams);
				} else {
					log_msg("playback: pw-dump --monitor ended; again in %.0f s",
						d->playback_recheck_seconds);
					watch_stop(d, &w);
					streams->count = 0;
					audio = false;
					next_watch = monotonic_now() + d->playback_recheck_seconds;
				}
			}
		}
		watch_stop(d, &w);
	}
	watch_stop(d, &w);
	free(w.buf);
	free(streams);
	return NULL;
}

/* --------------------------------------------------------------------------
 * Machine action execution
 * -------------------------------------------------------------------------- */

static void begin_sleep_record(struct daemon *d)
{
	pthread_mutex_lock(&d->lock);
	d->sleep_record_shared++;
	d->kernel_attempted_shared = false;
	pthread_mutex_unlock(&d->lock);

	d->sleep_begun = false;
	d->awake = 0.0;
	d->sleep_started = boottime_now();
	read_sleep_counters(d, &d->counters_ok, &d->counters_fail);
	d->seen_ok = d->counters_ok;
	d->seen_fail = d->counters_fail;
	d->watching_unit = false;
}

static void sleep_began(struct daemon *d, const char *how)
{
	if (!d->sleep_begun) {
		d->sleep_begun = true;
		d->awake = 0.0;
		log_msg("sleep began: %s", how);
	}
	if (!d->watching_unit) {
		d->watching_unit = true;
		struct unit_watch_args *ua = malloc(sizeof(*ua));
		if (ua) {
			ua->d = d;
			pthread_mutex_lock(&d->lock);
			ua->record = d->sleep_record_shared;
			pthread_mutex_unlock(&d->lock);
			pthread_t tid;
			if (pthread_create(&tid, NULL, wait_for_unit_thread, ua) == 0)
				pthread_detach(tid);
			else
				free(ua);
		}
	}
}

static void sleep_finished(struct daemon *d, const char *how)
{
	if (!d->machine.inflight)
		return;
	int ok = 0, fail = 0;
	read_sleep_counters(d, &ok, &fail);
	const char *result = (ok != d->counters_ok) ? "slept"
		: (fail != d->counters_fail) ? "aborted" : "not-entered";
	char irq[64] = "none";
	if (read_text_file("/sys/power/pm_wakeup_irq", irq, sizeof(irq)))
		trim_ws(irq);
	log_msg("sleep-ended result=%s seconds=%.3f wakeup_irq=%s end=%s awake=%.1f",
		result, boottime_now() - d->sleep_started, irq, how, d->awake);
	udc_rearm_wake(d);
	if (strcmp(how, "logind") != 0 && d->logind_asleep)
		d->logind_busy_until = monotonic_now() + LOGIND_END_WAIT_SECONDS;
	daemon_feed(d, strcmp(result, "aborted") == 0 ? EV_SLEEP_ABORTED : EV_SLEEP_ENDED,
		    false, 0.0);
}

static void do_dark(struct daemon *d, double now)
{
	char panel[PATH_MAX];
	if (find_backlight(d, panel, sizeof(panel))) {
		int current = 0;
		bl_read_int(panel, "brightness", &current);
		if (current > 0 && !d->fade.active) {
			d->saved = (d->has_dim && d->dim_saved > 0) ? d->dim_saved : current;
			d->has_saved = true;
			remember_brightness(d, d->saved);
		}
		d->has_dim = false;
		start_fade(d, panel, 0, now);
	}
	if (d->machine.state != ST_GRACE)
		dim_hold_inputs(d);
}

static void do_light(struct daemon *d, enum pstate origin, double now)
{
	char panel[PATH_MAX];
	if (find_backlight(d, panel, sizeof(panel))) {
		int maximum = 100;
		bl_read_int(panel, "max_brightness", &maximum);
		int half = maximum / 2;
		if (half < 1) half = 1;
		int target = (d->has_saved && d->saved > 0) ? d->saved : half;
		if (target > maximum) target = maximum;
		start_fade(d, panel, target, now);
	}
	double lit = monotonic_now();
	d->lit_at = lit;
	d->has_lit_at = true;
	const char *came_from = (origin == ST_SUSPENDING) ? "ASLEEP-or-entering" : state_name(origin);
	log_msg("wake from=%s press=%.6f lit=%.6f press_to_lit_ms=%.1f",
		came_from, d->key_time, lit, (lit - d->key_time) * 1000.0);
}

static void daemon_feed(struct daemon *d, enum pevent ev, bool has_when, double when)
{
	enum pstate before = d->machine.state;
	if (ev == EV_POWER || ev == EV_HOME) {
		d->machine.empty = battery_empty(d->power_supplies_dir);
		if (d->machine.empty && before != ST_ON)
			log_msg("%s: the battery is empty and not charging: stays asleep", EVENT_NAMES[ev]);
	}
	double now = has_when ? when : monotonic_now();
	d->key_time = now;
	struct action_list al = machine_handle(&d->machine, ev);

	if (ev == EV_SLEEP_SIGNAL && d->machine.state == ST_SUSPENDING)
		d->urgent_sleep = true;
	else if (d->machine.state == ST_ON)
		d->urgent_sleep = false;

	if (al.count > 0 || before != d->machine.state || ev != EV_WAKE) {
		char abuf[256] = "";
		size_t pos = 0;
		for (int i = 0; i < al.count; i++) {
			int w = snprintf(abuf + pos, sizeof(abuf) - pos, "%s%s",
					 i ? " " : "", action_name(al.items[i]));
			if (w > 0 && pos + (size_t)w < sizeof(abuf))
				pos += (size_t)w;
		}
		log_msg("t=%.6f %s: %s -> %s %s", now, EVENT_NAMES[ev],
			state_name(before), state_name(d->machine.state),
			al.count ? abuf : "-");
	}

	pthread_mutex_lock(&d->lock);
	d->inflight_shared = d->machine.inflight;
	d->playing_shared = d->machine.playing;
	d->urgent_sleep_shared = d->urgent_sleep;
	pthread_mutex_unlock(&d->lock);

	for (int i = 0; i < al.count; i++) {
		double tnow = monotonic_now();
		switch (al.items[i]) {
		case ACT_DARK:
			do_dark(d, tnow);
			break;
		case ACT_LIGHT:
			do_light(d, before, tnow);
			break;
		case ACT_BLOCK_INPUT:
			block_input(d);
			break;
		case ACT_UNBLOCK_INPUT:
			unblock_input(d);
			break;
		case ACT_LOCK: {
			/* One lock job at a time: it asks until the lock holds. */
			pthread_mutex_lock(&d->lock);
			bool pending = d->lock_job_pending;
			d->lock_job_pending = true;
			pthread_mutex_unlock(&d->lock);
			if (!pending)
				daemon_push_job(d, JOB_LOCK);
			break;
		}
		case ACT_WOKE:
			daemon_push_job(d, JOB_WOKE);
			break;
		case ACT_ARM_GRACE:
			d->has_grace_at = true;
			d->grace_at = tnow + d->idle_grace_seconds;
			break;
		case ACT_CANCEL_GRACE:
			d->has_grace_at = false;
			break;
		case ACT_ARM_SETTLE:
			d->has_settle_at = true;
			d->settle_at = tnow + d->settle_seconds;
			break;
		case ACT_ARM_BACKOFF:
			log_msg("%d sleeps in a row aborted: asking again in %.0f s",
				ABORTS_BEFORE_DARK, BACKOFF_SECONDS);
			d->has_settle_at = true;
			d->settle_at = tnow + BACKOFF_SECONDS;
			break;
		case ACT_CANCEL_SETTLE:
			d->has_settle_at = false;
			break;
		case ACT_ARM_RETRY:
			d->has_settle_at = true;
			d->settle_at = tnow + RETRY_SECONDS;
			break;
		case ACT_TAKE_INHIBITOR:
			take_inhibitor(d);
			break;
		case ACT_RELEASE_INHIBITOR:
			finish_dark_fade(d);
			release_inhibitor(d);
			break;
		case ACT_CANCEL_SUSPEND:
			pthread_mutex_lock(&d->lock);
			d->cancel_flag = true;
			pthread_mutex_unlock(&d->lock);
			break;
		case ACT_SUSPEND:
			finish_dark_fade(d);
			d->has_settle_at = false;
			d->has_lit_at = false;
			pthread_mutex_lock(&d->lock);
			d->cancel_flag = false;
			pthread_mutex_unlock(&d->lock);
			begin_sleep_record(d);
			release_inhibitor(d);
			if (access(d->wakeup_count_path, F_OK) != 0 && errno == ENOENT) {
				/* A kernel without suspend (the iPhone 5) has no
				 * wakeup_count either: arming it failed as "busy" and
				 * the machine retried every settle period for good.
				 * Unavailable keeps it dark and locked until a key, as
				 * CanSuspend "na" does. */
				log_msg("no suspend on this kernel: no %s", d->wakeup_count_path);
				daemon_post_event(d, EV_SUSPEND_UNAVAILABLE);
			} else if (!has_wake_key(d)) {
				/* Nothing could wake it again. Dark and locked until
				 * input, as on a kernel without suspend. */
				log_msg("no suspend: no key on this device to wake it");
				daemon_post_event(d, EV_SUSPEND_UNAVAILABLE);
			} else {
				/* request_suspend_thread arms wakeup_count once logind
				 * would really suspend. */
				pthread_t tid;
				if (pthread_create(&tid, NULL, request_suspend_thread, d) == 0)
					pthread_detach(tid);
			}
			break;
		}
	}

	/* A press while the lock waits for the shell: ask it again now. */
	if (d->machine.locking && (ev == EV_POWER || ev == EV_HOME || ev == EV_WAKE)) {
		pthread_mutex_lock(&d->lock);
		d->lock_kick = true;
		pthread_cond_signal(&d->lock_cv);
		pthread_mutex_unlock(&d->lock);
	}
	/* Lit again: the idle time counts from now. */
	if (before != ST_ON && d->machine.state == ST_ON) {
		drain_inputs(d);
		dim_release_inputs(d);
		d->last_activity = monotonic_now();
	}

	pthread_mutex_lock(&d->lock);
	bool is_dark = (d->machine.state == ST_SETTLING || d->machine.state == ST_DARK);
	bool was_dark = d->dark_flag;
	d->dark_flag = is_dark;
	if (is_dark && !was_dark)
		d->dark_periods++;
	if (is_dark)
		pthread_cond_signal(&d->dark_cv);
	pthread_mutex_unlock(&d->lock);
	if (was_dark && !is_dark)
		wake_playback_worker(d);
}

/* --------------------------------------------------------------------------
 * Input devices, uevents, control socket, home action
 * -------------------------------------------------------------------------- */

static int open_input(const struct daemon *d, const char *path)
{
	/* Each reader has its own evdev queue. */
	int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
	if (fd < 0)
		return -1;
	int clkid = CLOCK_MONOTONIC;
	if (!d->fake_evdev_log && ioctl(fd, EVIOCSCLOCKID, &clkid) < 0) {
		close(fd);
		return -1;
	}
	return fd;
}

/* Evdev masks are per reader. Touch and pointer motion stay with the
 * compositor instead of filling our queue between the wake key's edges. */
static void mask_key_input(int fd, int (*set_mask)(int, unsigned long, ...))
{
	unsigned long keys[(KEY_CNT + BITS_PER_WORD - 1) / BITS_PER_WORD] = {0};
	for (size_t i = 0; i < sizeof(watched_keys) / sizeof(watched_keys[0]); i++) {
		int code = watched_keys[i];
		keys[code / BITS_PER_WORD] |= 1UL << (code % BITS_PER_WORD);
	}
	struct input_mask masks[] = {
		{ .type = EV_KEY, .codes_size = sizeof(keys), .codes_ptr = (uintptr_t)keys },
		{ .type = EV_ABS },
		{ .type = EV_MSC },
		{ .type = EV_REL },
	};
	for (size_t i = 0; i < sizeof(masks) / sizeof(masks[0]); i++) {
		if (set_mask(fd, EVIOCSMASK, &masks[i]) < 0 && errno != ENOTTY)
			log_msg("cannot mask input events (type %u): %s", masks[i].type, strerror(errno));
	}
}

static bool cover_is_closed(int fd, bool *out_closed)
{
	unsigned long bits = 0;
	if (ioctl(fd, EVIOCGSW(sizeof(bits)), &bits) < 0)
		return false;
	*out_closed = ((bits >> SW_MACHINE_COVER) & 1UL) != 0;
	return true;
}

static bool path_in(const struct input_dev *devs, int count, const char *path)
{
	for (int i = 0; i < count; i++)
		if (strcmp(devs[i].path, path) == 0) return true;
	return false;
}

/* EVIOCGRAB: while held, the device's events come only to this fd, so
 * neither the compositor nor any app gets them. */
static bool grab_input(const struct daemon *d, struct input_dev *dev, bool grab)
{
	if (dev->grabbed == grab)
		return true;
	if (d->fake_evdev_log) {
		FILE *f = fopen(d->fake_evdev_log, "a");
		if (f) {
			fprintf(f, "%s %s\n", grab ? "grab" : "release", dev->path);
			fclose(f);
		}
	} else if (ioctl(dev->fd, EVIOCGRAB, grab ? 1 : 0) < 0) {
		log_msg("cannot %s %s: %s", grab ? "grab" : "release", dev->path, strerror(errno));
		if (grab)
			return false;
	}
	dev->grabbed = grab;
	return true;
}

/* A device in keys is held through its keys fd, which the daemon keeps
 * reading (Power, Home, the volume keys); every other one through its
 * inputs fd. */
static void grab_inputs_twin(struct daemon *d, const char *path, bool grab)
{
	for (int i = 0; i < d->input_count; i++)
		if (strcmp(d->inputs[i].path, path) == 0)
			grab_input(d, &d->inputs[i], grab);
}

/* Lock, first step: from here no input reaches the session, whatever the
 * shell does, until the session lock holds. */
static void block_input(struct daemon *d)
{
	d->input_blocked = true;
	int held = 0;
	/* The lock holds them now, and lets them go when it holds. */
	for (int i = 0; i < d->input_count; i++)
		d->inputs[i].dim_held = false;
	for (int i = 0; i < d->key_count; i++)
		held += grab_input(d, &d->keys[i], true);
	for (int i = 0; i < d->input_count; i++)
		if (!path_in(d->keys, d->key_count, d->inputs[i].path))
			held += grab_input(d, &d->inputs[i], true);
	log_msg("input blocked: %d devices held until the session lock holds", held);
}

/* The session lock holds: the compositor gives input only to the lock
 * screen now. A cover sensor that shares a device with keys heard nothing
 * while held, so the covers are read again. Non-key input devices (e.g. the
 * touchscreen) stay grabbed via dim_held while the screen is dark so pocket
 * touches cannot hit the invisible PIN keypad before suspend. */
static void unblock_input(struct daemon *d)
{
	if (!d->input_blocked)
		return;
	d->input_blocked = false;
	for (int i = 0; i < d->key_count; i++)
		grab_input(d, &d->keys[i], false);
	bool keep_dark = d->machine.state != ST_ON;
	for (int i = 0; i < d->input_count; i++) {
		struct input_dev *dev = &d->inputs[i];
		if (keep_dark && dev->grabbed && !path_in(d->keys, d->key_count, dev->path)) {
			memset(dev->pressed, 0, sizeof(dev->pressed));
			if (!d->fake_evdev_log)
				ioctl(dev->fd, EVIOCGKEY(sizeof(dev->pressed)), dev->pressed);
			dev->dim_held = true;
			continue;
		}
		grab_input(d, dev, false);
	}
	d->covers_resync = true;
	log_msg("input unblocked: the session lock holds%s", keep_dark ? " (touch held while dark)" : "");
}

/* A held device's keys and buttons (BTN_TOUCH for a touchscreen) as they go
 * down and up, so it is let go only between touches: the compositor then
 * never sees half of one. */
static void note_pressed(struct input_dev *dev, const unsigned char *raw, size_t n)
{
	for (size_t off = 0; off + sizeof(struct input_event) <= n; off += sizeof(struct input_event)) {
		struct input_event ev;
		memcpy(&ev, raw + off, sizeof(ev));
		if (ev.type != EV_KEY || ev.code >= KEY_CNT)
			continue;
		unsigned char bit = (unsigned char)(1u << (ev.code % 8));
		if (ev.value == 0)
			dev->pressed[ev.code / 8] &= (unsigned char)~bit;
		else
			dev->pressed[ev.code / 8] |= bit;
	}
}

static bool any_pressed(const unsigned char *bits, size_t size)
{
	for (size_t i = 0; i < size; i++)
		if (bits[i])
			return true;
	return false;
}

/* The idle dim holds every input device the daemon does not read for its
 * own keys (those act at once, dimmed or not), so the first touch only takes
 * the dim back and reaches no app. A device with something already pressed
 * (a resting finger) stays with the session: holding it would cut its touch
 * in half. */
static void dim_hold_inputs(struct daemon *d)
{
	if (d->input_blocked)
		return;
	for (int i = 0; i < d->input_count; i++) {
		struct input_dev *dev = &d->inputs[i];
		if (dev->grabbed || path_in(d->keys, d->key_count, dev->path))
			continue;
		memset(dev->pressed, 0, sizeof(dev->pressed));
		if (!d->fake_evdev_log &&
		    (ioctl(dev->fd, EVIOCGKEY(sizeof(dev->pressed)), dev->pressed) < 0 ||
		     any_pressed(dev->pressed, sizeof(dev->pressed))))
			continue;
		if (grab_input(d, dev, true))
			dev->dim_held = true;
	}
}

static bool dim_holding(const struct daemon *d)
{
	for (int i = 0; i < d->input_count; i++)
		if (d->inputs[i].dim_held)
			return true;
	return false;
}

/* Lit and no longer dimmed: each held device goes back to the session as
 * soon as nothing on it is pressed, i.e. once the waking touch has ended. */
static void dim_release_inputs(struct daemon *d)
{
	if (d->has_dim || d->machine.state != ST_ON)
		return;
	for (int i = 0; i < d->input_count; i++) {
		struct input_dev *dev = &d->inputs[i];
		if (!dev->dim_held || any_pressed(dev->pressed, sizeof(dev->pressed)))
			continue;
		dev->dim_held = false;
		if (!d->input_blocked)
			grab_input(d, dev, false);
	}
}

/* Reads (and drops) what waits on the input devices: true if anything did,
 * which is activity. A device that is gone is let go. */
static bool drain_inputs(struct daemon *d)
{
	bool any = false;
	for (int i = d->input_count - 1; i >= 0; i--) {
		for (int round = 0; round < 16; round++) {
			unsigned char raw[INPUT_EVENT_BATCH * sizeof(struct input_event)];
			ssize_t n = read(d->inputs[i].fd, raw, sizeof(raw));
			if (n > 0) {
				any = true;
				if (d->inputs[i].dim_held)
					note_pressed(&d->inputs[i], raw, (size_t)n);
				if ((size_t)n < sizeof(raw))
					break;
				continue;
			}
			if (n < 0 && errno == EINTR)
				continue;
			if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
				break;
			log_msg("input lost: %s", d->inputs[i].path);
			if (d->inputs[i].dim_held && !d->input_blocked)
				grab_input(d, &d->inputs[i], false);
			close(d->inputs[i].fd);
			d->inputs[i] = d->inputs[--d->input_count];
			break;
		}
	}
	return any;
}

static void add_input(struct input_dev *list, int *count, int fd, const char *path)
{
	memset(&list[*count], 0, sizeof(list[0]));
	list[*count].fd = fd;
	snprintf(list[*count].path, sizeof(list[0].path), "%s", path);
	(*count)++;
}

static void scan_keys(struct daemon *d)
{
	if (getenv("OMARCHY_POWERD_NO_SCAN"))
		return;
	DIR *dir = opendir(d->sys_input);
	if (!dir)
		return;
	struct dirent *de;
	while ((de = readdir(dir)) != NULL) {
		if (strncmp(de->d_name, "event", 5) != 0)
			continue;
		char path[128];
		if (snprintf(path, sizeof(path), "%s/%s", d->dev_input, de->d_name) >= (int)sizeof(path))
			continue;
		bool cover_known = path_in(d->covers, d->cover_count, path);
		bool key_known = path_in(d->keys, d->key_count, path);
		bool input_known = path_in(d->inputs, d->input_count, path);
		if (cover_known && key_known && input_known)
			continue;

		char sw_path[PATH_MAX], key_path[PATH_MAX], ev_path[PATH_MAX], prop_path[PATH_MAX];
		char sw_buf[256], key_buf[512], ev_buf[64], prop_buf[64];
		snprintf(sw_path, sizeof(sw_path), "%s/%s/device/capabilities/sw", d->sys_input, de->d_name);
		snprintf(key_path, sizeof(key_path), "%s/%s/device/capabilities/key", d->sys_input, de->d_name);
		snprintf(ev_path, sizeof(ev_path), "%s/%s/device/capabilities/ev", d->sys_input, de->d_name);
		snprintf(prop_path, sizeof(prop_path), "%s/%s/device/properties", d->sys_input, de->d_name);
		if (!cover_known && d->cover_count < MAX_INPUT_FDS &&
		    read_text_file(sw_path, sw_buf, sizeof(sw_buf)) && reports_cover(sw_buf)) {
			int fd = open_input(d, path);
			bool closed = false;
			if (fd < 0 || !cover_is_closed(fd, &closed)) {
				if (fd >= 0) close(fd);
				log_msg("cannot read %s: %s", path, strerror(errno));
			} else {
				add_input(d->covers, &d->cover_count, fd, path);
				cover_set_initial(&d->cover, fd, closed);
				log_msg("cover: %s (%s)", path, closed ? "closed" : "open");
			}
		}
		if (!key_known && d->key_count < MAX_INPUT_FDS &&
		    read_text_file(key_path, key_buf, sizeof(key_buf)) && reports_keys(key_buf)) {
			int fd = open_input(d, path);
			if (fd < 0) {
				log_msg("cannot read %s: %s", path, strerror(errno));
			} else {
				if (!d->fake_evdev_log)
					mask_key_input(fd, ioctl);
				char name_path[PATH_MAX], phys_path[PATH_MAX], name[256] = "", phys[256] = "";
				snprintf(name_path, sizeof(name_path), "%s/%s/device/name", d->sys_input, de->d_name);
				snprintf(phys_path, sizeof(phys_path), "%s/%s/device/phys", d->sys_input, de->d_name);
				if (!read_text_file(name_path, name, sizeof(name)))
					name[0] = '\0';
				if (!read_text_file(phys_path, phys, sizeof(phys)))
					phys[0] = '\0';
				add_input(d->keys, &d->key_count, fd, path);
				struct input_dev *key = &d->keys[d->key_count - 1];
				key->mute_switch = mute_is_switch(trim_ws(name), trim_ws(phys));
				key->wake_key = reports_wake_key(key_buf);
				log_msg("keys: %s", path);
				if (d->input_blocked) {
					/* Held through the keys fd from now on. */
					grab_inputs_twin(d, path, false);
					grab_input(d, key, true);
					log_msg("input blocked: %s held as it appeared", path);
				}
			}
		}
		if (!input_known && d->input_count < MAX_INPUT_FDS &&
		    read_text_file(ev_path, ev_buf, sizeof(ev_buf)) &&
		    gives_input(ev_buf, read_text_file(prop_path, prop_buf, sizeof(prop_buf)) ? prop_buf : NULL)) {
			int fd = open_input(d, path);
			if (fd < 0) {
				log_msg("cannot read %s: %s", path, strerror(errno));
			} else {
				add_input(d->inputs, &d->input_count, fd, path);
				log_msg("input: %s", path);
				if (d->input_blocked && !path_in(d->keys, d->key_count, path)) {
					grab_input(d, &d->inputs[d->input_count - 1], true);
					log_msg("input blocked: %s held as it appeared", path);
				}
			}
		}
	}
	closedir(dir);
}

static void home_action(struct daemon *d, double when)
{
	if (d->machine.state != ST_ON) {
		log_msg("t=%.6f home-up: %s, nothing", when, state_name(d->machine.state));
		return;
	}
	struct user_info u;
	if (!get_session_user(&u))
		return;
	char uid_s[32];
	snprintf(uid_s, sizeof(uid_s), "%lu", (unsigned long)u.uid);
	char *argv[] = { "pgrep", "-u", uid_s, "-x", "labwc", NULL };
	char *out = NULL;
	char labwc_pid[32] = "";
	if (run_cmd(argv, NULL, NULL, 2.0, &out, NULL) == 0 && out) {
		char *s = trim_ws(out);
		char *sp = s;
		while (*sp && !isspace((unsigned char)*sp)) sp++;
		*sp = '\0';
		snprintf(labwc_pid, sizeof(labwc_pid), "%s", s);
	}
	free(out);
	spawn_as_user(&u, "omarchy-home-button", labwc_pid[0] ? labwc_pid : NULL);
	log_msg("t=%.6f home-up: omarchy-home-button", when);
}

static void power_hold_action(double when)
{
	struct user_info u;
	if (!get_session_user(&u))
		return;
	spawn_as_user(&u, "omarchy-power-hold", NULL);
	log_msg("t=%.6f power-long: omarchy-power-hold", when);
}

static void start_uevents(struct daemon *d)
{
	DIR *dir = opendir(d->power_supplies_dir);
	if (dir) {
		struct dirent *de;
		while ((de = readdir(dir)) != NULL) {
			if (de->d_name[0] == '.') continue;
			char p[PATH_MAX];
			char buf[32];
			if (snprintf(p, sizeof(p), "%s/%s/online", d->power_supplies_dir, de->d_name) < (int)sizeof(p) &&
			    read_text_file(p, buf, sizeof(buf))) {
				supply_plugged_in(&d->supplies, de->d_name, strcmp(trim_ws(buf), "1") == 0);
			}
		}
		closedir(dir);
	}
	const char *ufd_s = getenv("OMARCHY_POWERD_UEVENT_FD");
	if (ufd_s && *ufd_s) {
		d->uevents_fd = atoi(ufd_s);
		fcntl(d->uevents_fd, F_SETFL, O_NONBLOCK);
		return;
	}
	if (d->no_dbus)
		return;
	int fd = socket(AF_NETLINK, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, NETLINK_KOBJECT_UEVENT);
	if (fd < 0)
		return;
	struct sockaddr_nl nl;
	memset(&nl, 0, sizeof(nl));
	nl.nl_family = AF_NETLINK;
	nl.nl_groups = 1;
	if (bind(fd, (struct sockaddr *)&nl, sizeof(nl)) < 0) {
		close(fd);
		return;
	}
	d->uevents_fd = fd;
}

static void read_uevents(struct daemon *d)
{
	char buf[8192];
	for (;;) {
		ssize_t n = recv(d->uevents_fd, buf, sizeof(buf), 0);
		if (n <= 0)
			break;
		/* A keyboard that connects (Bluetooth, USB): its volume keys work
		 * at once, not at the next periodic scan. */
		if (n > 4 && strncmp(buf, "add@", 4) == 0 && memchr(buf, '\0', (size_t)n) &&
		    strstr(buf, "/input/") && strstr(buf, "/event"))
			d->next_scan = 0.0;
		char name[64];
		bool online = false;
		if (parse_supply_uevent(buf, (size_t)n, name, sizeof(name), &online)) {
			/* Always record the supply's online state so a later
			 * uevent after the cover opens does not look like a new
			 * plug-in; wake only while the cover is open. */
			if (supply_plugged_in(&d->supplies, name, online)) {
				if (cover_any_closed(&d->cover)) {
					if (d->machine.state != ST_ON)
						log_msg("charger (%s): cover is closed: stays dark",
							name[0] ? name : "power_supply");
				} else {
					daemon_feed(d, EV_WAKE, false, 0.0);
				}
			}
		}
	}
}

static void undim(struct daemon *d)
{
	char panel[PATH_MAX];
	if (d->has_dim && find_backlight(d, panel, sizeof(panel))) {
		if (d->machine.state == ST_ON)
			bl_write_lit(panel, d->dim_saved);
	}
	d->has_dim = false;
	dim_release_inputs(d);
}

/* Half the range while lit, never brighter than it is: the warning before
 * the idle timeout, which any input takes back. */
static void dim(struct daemon *d)
{
	char panel[PATH_MAX];
	if (d->machine.state == ST_ON && !d->has_dim && find_backlight(d, panel, sizeof(panel))) {
		int current = 0, maximum = 0;
		if (bl_read_int(panel, "brightness", &current) &&
		    bl_read_int(panel, "max_brightness", &maximum)) {
			int level = maximum / 2;
			if (level < 1) level = 1;
			if (current > level) {
				d->has_dim = true;
				d->dim_saved = current;
				d->dim_level = level;
				bl_write_int(panel, level);
				dim_hold_inputs(d);
			}
		}
	}
}

/* Input while lit: the idle time starts again and the dim is taken back.
 * During the idle grace it wakes, unless it is only the shell holding the
 * screen up for an idle inhibitor (`active`). */
static void note_activity(struct daemon *d, double now, bool wakes)
{
	d->last_activity = now;
	if (d->has_dim)
		undim(d);
	if (wakes && d->machine.state == ST_GRACE)
		daemon_feed(d, EV_WAKE, false, 0.0);
}

/* Seconds without input until the screen goes off (0: never): the user's
 * screen-off time when it comes before the lock, else the lock's. */
static double screen_off_seconds(const struct daemon *d)
{
	if (d->blank_seconds > 0.0 && (d->idle_seconds <= 0.0 || d->blank_seconds < d->idle_seconds))
		return d->blank_seconds;
	return d->idle_seconds > 0.0 ? d->idle_seconds : 0.0;
}

/* The screen went off at the screen-off time, before the lock's: the idle
 * grace lasts until the lock is due (at least the usual grace), or with no
 * lock until input. Input is held as in the dim, so the tap that lights the
 * screen reaches no app; with the panel already below half (no dim), the
 * dim held nothing yet. */
static void blank_grace(struct daemon *d, double now)
{
	if (d->idle_seconds > 0.0) {
		double lock_at = d->last_activity + d->idle_seconds;
		d->has_grace_at = true;
		d->grace_at = fmax(lock_at, now + d->idle_grace_seconds);
		log_msg("screen off: locks in %.0f s", d->grace_at - now);
	} else {
		d->has_grace_at = false;
		log_msg("screen off: no lock (idle lock never)");
	}
	dim_hold_inputs(d);
}

/* The idle timer, the daemon's own: no input on any device for the
 * screen-off time while lit is `idle` (dark; the lock follows after the
 * grace), and IDLE_DIM_AHEAD_SECONDS before it the dim. Input devices are
 * drained once a second, at once while the grace or the dim wait for input
 * (READY). */
static void idle_tick(struct daemon *d, double now, bool ready)
{
	if (ready || now - d->last_sample >= ACTIVITY_SAMPLE_SECONDS) {
		d->last_sample = now;
		bool any = drain_inputs(d);
		if (any && (d->machine.state == ST_ON || d->machine.state == ST_GRACE))
			note_activity(d, now, true);
	}
	dim_release_inputs(d);
	double off = screen_off_seconds(d);
	if (d->machine.state != ST_ON || off <= 0.0)
		return;
	if (now >= d->last_activity + off) {
		bool blank = off < d->idle_seconds || d->idle_seconds <= 0.0;
		log_msg("idle: no input for %.0f s%s", now - d->last_activity, blank ? " (screen off)" : "");
		daemon_feed(d, EV_IDLE, false, 0.0);
		if (blank && d->machine.state == ST_GRACE)
			blank_grace(d, now);
	} else if (!d->has_dim && !d->fade.active &&
		   now >= d->last_activity + fmax(1.0, off - IDLE_DIM_AHEAD_SECONDS)) {
		dim(d);
	}
}

/* Seconds until the idle timer has something to do, or -1. */
static double idle_due(const struct daemon *d, double now)
{
	double off = screen_off_seconds(d);
	if (d->machine.state != ST_ON || off <= 0.0)
		return -1.0;
	double at = d->last_activity + off;
	if (!d->has_dim) {
		double dim_at = d->last_activity + fmax(1.0, off - IDLE_DIM_AHEAD_SECONDS);
		if (dim_at < at) at = dim_at;
	}
	return at > now ? at - now : 0.0;
}

static bool parse_ascii_digits(const char *s, int *out)
{
	if (!s || !*s)
		return false;
	for (const char *c = s; *c; c++) {
		if (*c < '0' || *c > '9')
			return false;
	}
	errno = 0;
	long v = strtol(s, NULL, 10);
	if (errno != 0 || v < 0 || v > INT_MAX)
		return false;
	*out = (int)v;
	return true;
}

static void handle_control(struct daemon *d, int server_fd)
{
	int conn = accept(server_fd, NULL, NULL);
	if (conn < 0)
		return;
	struct timeval tv = { .tv_sec = 0, .tv_usec = 200000 };
	setsockopt(conn, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
	setsockopt(conn, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

	char buf[128];
	ssize_t n = recv(conn, buf, sizeof(buf) - 1, 0);
	if (n <= 0) {
		close(conn);
		return;
	}
	buf[n] = '\0';
	char *req = trim_ws(buf);
	const char *reply = "unknown\n";
	char status_reply[96];

	if (strcmp(req, "input") == 0) {
		if (d->machine.state == ST_GRACE)
			daemon_feed(d, EV_WAKE, false, 0.0);
		reply = (d->machine.state == ST_ON) ? "lit\n" : "dark\n";
	} else if (strcmp(req, "unlocked") == 0) {
		usb_new_devices(d->usb_devices_dir, true);
		reply = "ok\n";
	} else if (strcmp(req, "status") == 0) {
		snprintf(status_reply, sizeof(status_reply), "%s\n", state_name(d->machine.state));
		reply = status_reply;
	} else if (strncmp(req, "brightness ", 11) == 0) {
		reply = "held\n";
		char copy[128];
		snprintf(copy, sizeof(copy), "%s", req);
		char *tok[5];
		int tc = 0;
		char *p = copy;
		while (*p && tc < 5) {
			while (*p && isspace((unsigned char)*p)) p++;
			if (!*p) break;
			tok[tc++] = p;
			while (*p && !isspace((unsigned char)*p)) p++;
			if (*p) *p++ = '\0';
		}
		char panel[PATH_MAX];
		int level = 0, expected = 0;
		if (tc == 4 && find_backlight(d, panel, sizeof(panel)) &&
		    parse_ascii_digits(tok[2], &level) &&
		    parse_ascii_digits(tok[3], &expected)) {
			const char *base = strrchr(panel, '/');
			const char *pname = base ? base + 1 : panel;
			int current = 0, maximum = 0;
			if (strcmp(tok[1], pname) == 0 &&
			    bl_read_int(panel, "brightness", &current) &&
			    bl_read_int(panel, "max_brightness", &maximum) &&
			    d->machine.state == ST_ON && !d->fade.active && !d->has_dim &&
			    current > 0 && current == expected &&
			    level >= 1 && level <= maximum) {
				bl_write_lit(panel, level);
				reply = "ok\n";
			}
		}
	} else if (strcmp(req, "als-state") == 0) {
		reply = (d->machine.state == ST_ON && !d->fade.active && !d->has_dim) ? "lit\n" : "dark\n";
	} else if (strcmp(req, "dim") == 0) {
		dim(d);
		reply = "ok\n";
	} else if (strcmp(req, "undim") == 0) {
		undim(d);
		reply = "ok\n";
	} else if (strncmp(req, "idle-config ", 12) == 0 || strcmp(req, "active") == 0 ||
		   strncmp(req, "active ", 7) == 0) {
		/* From the session's shell: `idle-config SECONDS [OFF]`, the
		 * user's idle lock (0: never, Stay Awake) and screen-off time
		 * (0 or absent: with the lock); `active [SECONDS [OFF]]`, an idle
		 * inhibitor holds the screen up (a video): activity, sent while
		 * it lasts. Should the shell stop sending (hung, gone), the timer
		 * runs on its own: the idle lock never depends on it. */
		bool active = req[0] == 'a';
		const char *num = active ? (req[6] ? req + 7 : NULL) : req + 12;
		char nums[64] = "";
		const char *off_num = NULL;
		if (num) {
			snprintf(nums, sizeof(nums), "%s", num);
			char *space = strchr(nums, ' ');
			if (space) {
				*space = '\0';
				off_num = space + 1;
			}
			num = nums;
		}
		int seconds = 0, off = 0;
		if (!num || (parse_ascii_digits(num, &seconds) &&
			     (!off_num || parse_ascii_digits(off_num, &off)))) {
			double now = monotonic_now();
			if (num && ((double)seconds != d->idle_seconds || (double)off != d->blank_seconds)) {
				log_msg("idle: %d s%s, screen off: %d s%s", seconds, seconds == 0 ? " (never)" : "",
					off, off == 0 ? " (with the lock)" : "");
				d->idle_seconds = seconds;
				d->blank_seconds = off;
				d->last_activity = now;
			}
			if (active)
				note_activity(d, now, false);
			reply = "ok\n";
		}
	} else if (strcmp(req, "wake") == 0 && d->machine.state != ST_ON &&
		   battery_empty(d->power_supplies_dir)) {
		reply = "ok\n";
	} else if (strcmp(req, "idle") == 0 || strcmp(req, "wake") == 0 || strcmp(req, "lock") == 0) {
		daemon_feed(d, parse_event(req), false, 0.0);
		reply = "ok\n";
	} else if (strcmp(req, "test-state") == 0) {
		snprintf(status_reply, sizeof(status_reply), "%s %d %d %d %d %.6f %d %d %d %d\n",
			 state_name(d->machine.state),
			 d->machine.inflight ? 1 : 0,
			 d->sleep_begun ? 1 : 0,
			 d->logind_asleep ? 1 : 0,
			 d->buttons.home_in_combo ? 1 : 0,
			 d->has_lit_at ? d->lit_at : 0.0,
			 d->input_blocked ? 1 : 0,
			 d->machine.locking ? 1 : 0,
			 d->machine.wake_due ? 1 : 0,
			 d->has_dim ? 1 : 0);
		reply = status_reply;
	}

	ssize_t r = send(conn, reply, strlen(reply), MSG_NOSIGNAL);
	(void)r;
	close(conn);
}

static int open_control_socket(const struct daemon *d)
{
	char staging[PATH_MAX + 16];
	snprintf(staging, sizeof(staging), "%s.new", d->socket_path);
	unlink(staging);

	struct sockaddr_un addr;
	memset(&addr, 0, sizeof(addr));
	addr.sun_family = AF_UNIX;
	if (strlen(staging) >= sizeof(addr.sun_path))
		return -1;
	memcpy(addr.sun_path, staging, strlen(staging) + 1);

	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
	if (fd < 0)
		return -1;
	if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
		close(fd);
		return -1;
	}
	if (!d->no_chown) {
		struct group *gr = getgrnam("video");
		if (gr) {
			if (chown(staging, 0, gr->gr_gid) != 0)
				log_msg("chown %s: %s", staging, strerror(errno));
		}
	}
	chmod(staging, 0660);
	if (listen(fd, 8) < 0) {
		close(fd);
		unlink(staging);
		return -1;
	}
	if (rename(staging, d->socket_path) < 0) {
		close(fd);
		unlink(staging);
		return -1;
	}
	return fd;
}

static void watch_kernel(struct daemon *d)
{
	if (!d->machine.inflight)
		return;
	int ok = 0, fail = 0;
	read_sleep_counters(d, &ok, &fail);
	if (ok == d->seen_ok && fail == d->seen_fail)
		return;
	if (fail != d->seen_fail) {
		char dev[128] = "?", err_s[64] = "?", step[64] = "?";
		char p[PATH_MAX + 32];
		snprintf(p, sizeof(p), "%s/last_failed_dev", d->stats_dir);
		if (read_text_file(p, dev, sizeof(dev))) trim_ws(dev);
		snprintf(p, sizeof(p), "%s/last_failed_errno", d->stats_dir);
		if (read_text_file(p, err_s, sizeof(err_s))) trim_ws(err_s);
		snprintf(p, sizeof(p), "%s/last_failed_step", d->stats_dir);
		if (read_text_file(p, step, sizeof(step))) trim_ws(step);
		log_msg("kernel attempt failed: suspend_stats (%d, %d) device %s errno %s step %s",
			ok, fail, dev[0] ? dev : "-", err_s, step);
		arm_wakeup(d);
	}
	d->seen_ok = ok;
	d->seen_fail = fail;
	pthread_mutex_lock(&d->lock);
	d->kernel_attempted_shared = true;
	pthread_mutex_unlock(&d->lock);
	sleep_began(d, "kernel");
}

static void count_awake(struct daemon *d, double now)
{
	double step = now - d->last_turn;
	d->last_turn = now;
	if (!d->machine.inflight)
		return;
	if (step < 0.0) step = 0.0;
	if (step > AWAKE_STEP_MAX) step = AWAKE_STEP_MAX;
	d->awake += step;
	if (!d->sleep_begun && d->awake > SUSPEND_AWAKE_SECONDS) {
		log_msg("suspend did not happen: not begun in %.1f s awake", d->awake);
		udc_rearm_wake(d);
		daemon_feed(d, EV_TIMEOUT, false, 0.0);
	} else if (d->sleep_begun && d->awake > SLEEP_END_AWAKE_SECONDS) {
		log_msg("no end of the sleep seen in %.1f s awake", d->awake);
		sleep_finished(d, "none");
	}
}

static void start_lit(struct daemon *d)
{
	if (access(d->socket_path, F_OK) != 0)
		restore_brightness(d);
	char panel[PATH_MAX];
	int current = 0;
	if (find_backlight(d, panel, sizeof(panel)) &&
	    ((bl_read_int(panel, "brightness", &current) && current == 0) ||
	     bl_is_blanked(panel))) {
		if (!d->has_saved || d->saved <= 0) {
			d->saved = remembered_level(d, panel);
			d->has_saved = true;
		}
		d->key_time = monotonic_now();
		do_light(d, ST_ON, d->key_time);
	}
}

static void handle_test_monitor_line(struct daemon *d, const char *line)
{
	if (strstr(line, "PrepareForSleep")) {
		if (strstr(line, "true"))
			handle_prepare_for_sleep(d, true);
		else if (strstr(line, "false"))
			handle_prepare_for_sleep(d, false);
	} else if (strstr(line, "NameOwnerChanged") && strstr(line, LOGIND_BUS)) {
		log_msg("logind started");
		d->logind_asleep = false;
		renew_inhibitor(d);
	}
}

static void read_test_monitor(struct daemon *d)
{
	char chunk[4096];
	ssize_t n = read(d->test_monitor_fd, chunk, sizeof(chunk));
	if (n <= 0)
		return;
	for (ssize_t i = 0; i < n; i++) {
		if (chunk[i] == '\n') {
			d->monitor_buf[d->monitor_buf_len] = '\0';
			handle_test_monitor_line(d, d->monitor_buf);
			d->monitor_buf_len = 0;
		} else if (d->monitor_buf_len + 1 < sizeof(d->monitor_buf)) {
			d->monitor_buf[d->monitor_buf_len++] = chunk[i];
		}
	}
}

static void daemon_run(struct daemon *d)
{
	g_sig_wake_fd = d->wake_write;
	struct sigaction sa_t, sa_i;
	memset(&sa_t, 0, sizeof(sa_t));
	sa_t.sa_handler = handle_sigterm;
	sigaction(SIGTERM, &sa_t, NULL);
	memset(&sa_i, 0, sizeof(sa_i));
	sa_i.sa_handler = handle_sigint;
	sigaction(SIGINT, &sa_i, NULL);

	/* Test overrides for key/monitor fds */
	const char *kfd_s = getenv("OMARCHY_POWERD_KEY_FD");
	if (kfd_s && *kfd_s) {
		int kfd = atoi(kfd_s);
		fcntl(kfd, F_SETFL, O_NONBLOCK);
		d->keys[d->key_count].fd = kfd;
		snprintf(d->keys[d->key_count].path, sizeof(d->keys[0].path), "fake");
		d->keys[d->key_count].partial_len = 0;
		d->keys[d->key_count].wake_key = true;
		d->key_count++;
	}
	const char *ifd_s = getenv("OMARCHY_POWERD_INPUT_FD");
	if (ifd_s && *ifd_s) {
		int ifd = atoi(ifd_s);
		fcntl(ifd, F_SETFL, O_NONBLOCK);
		add_input(d->inputs, &d->input_count, ifd, "fake-touch");
	}
	const char *cfd_s = getenv("OMARCHY_POWERD_COVER_FD");
	if (cfd_s && *cfd_s) {
		int cfd = atoi(cfd_s);
		fcntl(cfd, F_SETFL, O_NONBLOCK);
		add_input(d->covers, &d->cover_count, cfd, "fake-cover");
		cover_set_initial(&d->cover, cfd, false);
	}
	const char *mfd_s = getenv("OMARCHY_POWERD_MONITOR_FD");
	if (mfd_s && *mfd_s) {
		d->test_monitor_fd = atoi(mfd_s);
		fcntl(d->test_monitor_fd, F_SETFL, O_NONBLOCK);
	}

	start_lit(d);
	int server_fd = open_control_socket(d);
	if (server_fd < 0) {
		perror("open_control_socket");
		return;
	}
	start_dbus(d);
	take_inhibitor(d);
	start_uevents(d);

	pthread_t sess_tid, play_tid, vol_tid;
	if (pthread_create(&sess_tid, NULL, session_worker_thread, d) == 0)
		pthread_detach(sess_tid);
	else
		log_msg("cannot start the session worker: no lock can be asked for");
	/* A small stack: it holds a few paths and wpctl's one-line answer. */
	pthread_attr_t vol_attr;
	pthread_attr_init(&vol_attr);
	pthread_attr_setstacksize(&vol_attr, PTHREAD_STACK_MIN > 256 * 1024 ? PTHREAD_STACK_MIN : 256 * 1024);
	if (pthread_create(&vol_tid, &vol_attr, volume_worker_thread, d) == 0)
		pthread_detach(vol_tid);
	else
		log_msg("cannot start the volume worker");
	pthread_attr_destroy(&vol_attr);
	pthread_create(&play_tid, NULL, playback_worker_thread, d);
	pthread_detach(play_tid);

	log_msg("ready: ON");

	while (!g_sigterm && !g_sigint) {
		double now = monotonic_now();
		if (now >= d->next_scan) {
			scan_keys(d);
			d->next_scan = now + d->scan_seconds;
		}
		double delay = d->machine.inflight ? TICK_SECONDS : 1.0;
		if (d->fade.active) {
			double nf = next_frame(d, now);
			if (nf < delay) delay = nf;
		}
		if (d->has_settle_at) {
			double rem = d->settle_at - now;
			if (rem < 0.0) rem = 0.0;
			if (rem < delay) delay = rem;
		}
		if (d->has_grace_at) {
			double rem = d->grace_at - now;
			if (rem < 0.0) rem = 0.0;
			if (rem < delay) delay = rem;
		}
		{
			double rem = buttons_hold_due(&d->buttons, now);
			if (rem >= 0.0 && rem < delay) delay = rem;
		}
		{
			double rem = idle_due(d, now);
			if (rem >= 0.0 && rem < delay) delay = rem;
		}
		if (d->vol_hold.key != 0) {
			double rem = d->vol_hold.due - now;
			if (rem < 0.0) rem = 0.0;
			if (rem < delay) delay = rem;
		}

		struct pollfd pfds[MAX_INPUT_FDS * 3 + 5];
		int nfds = 0;
		int key_start = nfds;
		for (int i = 0; i < d->key_count; i++) {
			pfds[nfds].fd = d->keys[i].fd;
			pfds[nfds].events = POLLIN;
			nfds++;
		}
		int cover_start = nfds;
		for (int i = 0; i < d->cover_count; i++) {
			pfds[nfds].fd = d->covers[i].fd;
			pfds[nfds].events = POLLIN;
			nfds++;
		}
		/* The grace and the dim end on the first input, and a device held
		 * since the dim goes back when its touch ends: watched then. */
		int input_start = nfds;
		int input_watched = 0;
		if (d->machine.state == ST_GRACE || d->has_dim || dim_holding(d)) {
			for (int i = 0; i < d->input_count; i++) {
				pfds[nfds].fd = d->inputs[i].fd;
				pfds[nfds].events = POLLIN;
				nfds++;
			}
			input_watched = d->input_count;
		}
		int idx_server = nfds;
		pfds[nfds++] = (struct pollfd){ .fd = server_fd, .events = POLLIN };
		int idx_wake = nfds;
		pfds[nfds++] = (struct pollfd){ .fd = d->wake_read, .events = POLLIN };
		int idx_bus = -1;
#ifdef HAVE_SD_BUS
		if (d->bus) {
			idx_bus = nfds;
			pfds[nfds++] = (struct pollfd){ .fd = sd_bus_get_fd(d->bus), .events = POLLIN };
		}
#endif
		int idx_mon = -1;
		if (d->test_monitor_fd >= 0) {
			idx_mon = nfds;
			pfds[nfds++] = (struct pollfd){ .fd = d->test_monitor_fd, .events = POLLIN };
		}
		int idx_uev = -1;
		if (d->uevents_fd >= 0) {
			idx_uev = nfds;
			pfds[nfds++] = (struct pollfd){ .fd = d->uevents_fd, .events = POLLIN };
		}

		int timeout_ms = (int)(delay * 1000.0);
		if (timeout_ms < 0) timeout_ms = 0;
		if (delay > 0.0 && timeout_ms == 0) timeout_ms = 1;
		poll(pfds, (nfds_t)nfds, timeout_ms);

		if (g_sigterm || g_sigint)
			break;

		/* Power held long enough, still down: act now, not on release. */
		{
			double held_now = monotonic_now();
			if (buttons_hold(&d->buttons, held_now) == BTN_POWER_LONG)
				power_hold_action(held_now);
		}

		/* Keys first */
		bool woke_by_wakeup_key = false;
		for (int i = d->key_count - 1; i >= 0; i--) {
			short rev = pfds[key_start + i].revents;
			if (!(rev & (POLLIN | POLLHUP | POLLERR)))
				continue;
			struct input_event evs[INPUT_EVENT_BATCH];
			size_t count = 0;
			ssize_t n = input_events_read(&d->keys[i], evs, INPUT_EVENT_BATCH, &count);
			if (n <= 0) {
				if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR))
					continue;
				log_msg("keys lost: %s", strerror(errno));
				close(d->keys[i].fd);
				d->keys[i] = d->keys[--d->key_count];
				d->vol_hold.key = 0; /* its release will not come */
				continue;
			}
			for (size_t j = 0; j < count; j++) {
				if (evs[j].type == EV_SYN && evs[j].code == SYN_DROPPED) {
					d->keys[i].dropped = true;
					/* Cancel pending holds and chords: an edge may have been lost. */
					d->buttons = (struct buttons){0};
					d->vol_hold.key = 0;
				}
				if (d->keys[i].dropped) {
					if (evs[j].type == EV_SYN && evs[j].code == SYN_REPORT)
						d->keys[i].dropped = false;
					continue;
				}
				/* Volume and Mute, before buttons_edge sees the edge:
				 * Volume Down pressed while Power is held is the
				 * screenshot chord, not a step. */
				if (evs[j].type == EV_KEY &&
				    (evs[j].code == KEY_VOLUMEUP || evs[j].code == KEY_VOLUMEDOWN ||
				     evs[j].code == KEY_MUTE)) {
					volume_key(d, &d->keys[i], evs[j].code, evs[j].value);
					volume_hold_edge(&d->vol_hold, evs[j].code, evs[j].value, monotonic_now());
					if (evs[j].code != KEY_VOLUMEDOWN)
						continue;
				}
				if (evs[j].type != EV_KEY || (evs[j].value != 0 && evs[j].value != 1))
					continue;
				if (evs[j].code != KEY_POWER && evs[j].code != KEY_HOMEPAGE &&
				    evs[j].code != KEY_VOLUMEDOWN && evs[j].code != KEY_WAKEUP)
					continue;
				double when = (double)evs[j].time.tv_sec + (double)evs[j].time.tv_usec / 1e6;
				bool down = evs[j].value == 1;
				bool lit = d->machine.state == ST_ON;
				if (woke_by_wakeup_key && evs[j].code == KEY_POWER &&
				    down && when <= d->lit_at)
					continue;
				enum button_result br;
				if (evs[j].code == KEY_WAKEUP) {
					/* Wake like Power, without entering its toggle or hold logic. */
					if (!down || lit)
						continue;
					br = BTN_POWER;
				} else {
					br = buttons_edge(&d->buttons, evs[j].code, down, when, lit);
				}
				if (br == BTN_NONE)
					continue;
				if (br == BTN_SCREENSHOT) {
					log_msg("t=%.6f screenshot", when);
					daemon_push_job(d, JOB_SCREENSHOT);
					continue;
				}
				if (br == BTN_HOME_UP) {
					home_action(d, when);
					continue;
				}
				if (br == BTN_POWER_LONG) {
					power_hold_action(when);
					continue;
				}
				enum pevent pev = (br == BTN_POWER) ? EV_POWER : EV_HOME;
				if (d->machine.inflight && d->has_lit_at && when <= d->lit_at)
					log_msg("t=%.6f %s: consumed by the wake", when, EVENT_NAMES[pev]);
				else {
					daemon_feed(d, pev, true, when);
					if (evs[j].code == KEY_WAKEUP && d->machine.state == ST_ON)
						woke_by_wakeup_key = true;
				}
			}
		}

		/* After the keys, so a release that waited is seen first. */
		int held_key = volume_hold_repeat(&d->vol_hold, monotonic_now());
		if (held_key != 0)
			volume_queue(d, volume_key_steps(&d->buttons, held_key, 2), 0);

		/* Smart Cover switches */
		for (int i = d->cover_count - 1; i >= 0; i--) {
			short rev = pfds[cover_start + i].revents;
			if (!(rev & (POLLIN | POLLHUP | POLLERR)))
				continue;
			struct input_event evs[INPUT_EVENT_BATCH];
			size_t count = 0;
			ssize_t n = input_events_read(&d->covers[i], evs, INPUT_EVENT_BATCH, &count);
			if (n <= 0) {
				if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR))
					continue;
				log_msg("cover lost: %s", strerror(errno));
				cover_forget(&d->cover, d->covers[i].fd);
				close(d->covers[i].fd);
				d->covers[i] = d->covers[--d->cover_count];
				continue;
			}
			bool dropped = d->covers[i].dropped;
			bool resync = dropped;
			for (size_t j = 0; j < count; j++) {
				if (evs[j].type == EV_SYN && evs[j].code == SYN_DROPPED)
					dropped = resync = true;
				else if (evs[j].type == EV_SYN && evs[j].code == SYN_REPORT)
					dropped = false;
			}
			if (dropped) {
				d->covers[i].dropped = true;
				continue;
			}
			d->covers[i].dropped = false;
			if (resync) {
				bool closed = false;
				if (cover_is_closed(d->covers[i].fd, &closed)) {
					double when = monotonic_now();
					enum pevent pev = cover_change(&d->cover, d->covers[i].fd, closed);
					if (pev != EV_INVALID) {
						log_msg("t=%.6f cover %s", when, closed ? "closed" : "opened");
						daemon_feed(d, pev, true, when);
					}
				}
			} else {
				for (size_t j = 0; j < count; j++) {
					if (evs[j].type == EV_SW && evs[j].code == SW_MACHINE_COVER &&
					    (evs[j].value == 0 || evs[j].value == 1)) {
						bool closed = (evs[j].value == 1);
						double when = (double)evs[j].time.tv_sec +
							(double)evs[j].time.tv_usec / 1e6;
						enum pevent pev = cover_change(&d->cover, d->covers[i].fd, closed);
						if (pev != EV_INVALID) {
							log_msg("t=%.6f cover %s", when, closed ? "closed" : "opened");
							daemon_feed(d, pev, true, when);
						}
					}
				}
			}
		}

		/* Posted worker events */
		if (pfds[idx_wake].revents & POLLIN) {
			char drain[256];
			while (read(d->wake_read, drain, sizeof(drain)) > 0)
				;
			for (;;) {
				pthread_mutex_lock(&d->lock);
				if (d->ev_count == 0) {
					pthread_mutex_unlock(&d->lock);
					break;
				}
				struct event_item item = d->ev_q[d->ev_head];
				d->ev_head = (d->ev_head + 1) % MAX_EVENTS_Q;
				d->ev_count--;
				int cur_rec = d->sleep_record_shared;
				pthread_mutex_unlock(&d->lock);

				if (item.is_sleep_over) {
					if (item.sleep_record == cur_rec)
						sleep_finished(d, "unit");
				} else {
					daemon_feed(d, item.ev, false, 0.0);
				}
			}
		}

#ifdef HAVE_SD_BUS
		if (idx_bus >= 0 && (pfds[idx_bus].revents & POLLIN)) {
			while (sd_bus_process(d->bus, NULL) > 0)
				;
		}
#else
		(void)idx_bus;
#endif
		if (idx_mon >= 0 && (pfds[idx_mon].revents & POLLIN))
			read_test_monitor(d);
		if (pfds[idx_server].revents & POLLIN)
			handle_control(d, server_fd);

		/* Covers heard nothing while their device was held: read again
		 * before uevents check whether the cover is closed. */
		if (d->covers_resync) {
			d->covers_resync = false;
			for (int i = d->cover_count - 1; i >= 0; i--) {
				bool closed = false;
				if (!cover_is_closed(d->covers[i].fd, &closed))
					continue;
				enum pevent pev = cover_change(&d->cover, d->covers[i].fd, closed);
				if (pev != EV_INVALID) {
					log_msg("t=%.6f cover %s while input was blocked", monotonic_now(),
						closed ? "closed" : "opened");
					daemon_feed(d, pev, false, 0.0);
				}
			}
		}
		if (idx_uev >= 0 && (pfds[idx_uev].revents & POLLIN))
			read_uevents(d);

		bool inputs_ready = false;
		for (int i = 0; i < input_watched; i++)
			if (pfds[input_start + i].revents & (POLLIN | POLLHUP | POLLERR))
				inputs_ready = true;
		double tnow = monotonic_now();
		idle_tick(d, tnow, inputs_ready);
		tick_fade(d, tnow);
		watch_kernel(d);
		keep_inhibitor(d, tnow);
		if (d->has_grace_at && tnow >= d->grace_at) {
			d->has_grace_at = false;
			daemon_feed(d, EV_GRACE_ENDED, false, 0.0);
		}
		if (d->has_settle_at && tnow >= d->settle_at) {
			d->has_settle_at = false;
			daemon_feed(d, EV_SETTLE, false, 0.0);
		}
		count_awake(d, tnow);
	}

	pthread_mutex_lock(&d->lock);
	d->stopping = true;
	pthread_cond_broadcast(&d->dark_cv);
	pthread_cond_broadcast(&d->job_cv);
	pthread_cond_broadcast(&d->lock_cv);
	pthread_cond_broadcast(&d->volume_cv);
	/* The worker is detached: end its pw-dump here, not after we are gone. */
	if (d->playback_pid > 0)
		kill(d->playback_pid, SIGTERM);
	pthread_mutex_unlock(&d->lock);
	wake_playback_worker(d);

	if (g_sigterm)
		stop_brightness(d);
	udc_rearm_wake(d);
	release_inhibitor(d);
	close(server_fd);
#ifdef HAVE_SD_BUS
	if (d->bus) {
		sd_bus_slot_unref(d->slot_sleep);
		sd_bus_slot_unref(d->slot_owner);
		sd_bus_unref(d->bus);
	}
#endif
}

/* --------------------------------------------------------------------------
 * Unit-test harness (--test)
 * -------------------------------------------------------------------------- */

static int test_print_input_mask(int fd, unsigned long request, ...)
{
	if (request != EVIOCSMASK || fd != 42)
		return -1;
	va_list args;
	va_start(args, request);
	const struct input_mask *mask = va_arg(args, struct input_mask *);
	va_end(args);
	printf(" %u:", mask->type);
	const unsigned long *bits = (const unsigned long *)(uintptr_t)mask->codes_ptr;
	for (size_t bit = 0; bit < mask->codes_size * 8; bit++) {
		if (bits[bit / BITS_PER_WORD] & (1UL << (bit % BITS_PER_WORD)))
			printf("%zu,", bit);
	}
	return 0;
}

static int test_hex_digit(char c)
{
	if (c >= '0' && c <= '9') return c - '0';
	if (c >= 'a' && c <= 'f') return c - 'a' + 10;
	if (c >= 'A' && c <= 'F') return c - 'A' + 10;
	return -1;
}

static bool test_hex_bytes(const char *text, unsigned char *bytes, size_t capacity, size_t *length)
{
	size_t text_len = strlen(text);
	if (text_len % 2 != 0 || text_len / 2 > capacity)
		return false;
	for (size_t i = 0; i < text_len / 2; i++) {
		int high = test_hex_digit(text[i * 2]);
		int low = test_hex_digit(text[i * 2 + 1]);
		if (high < 0 || low < 0)
			return false;
		bytes[i] = (unsigned char)((high << 4) | low);
	}
	*length = text_len / 2;
	return true;
}

static int run_test_mode(void)
{
	struct machine m;
	machine_init(&m);
	struct buttons btns;
	memset(&btns, 0, sizeof(btns));
	struct cover_state cov;
	memset(&cov, 0, sizeof(cov));
	struct supply_map smap;
	memset(&smap, 0, sizeof(smap));
	static struct stream_table monitor_streams;
	struct daemon d;
	daemon_init(&d);
	struct input_dev idev;
	memset(&idev, 0, sizeof(idev));

	char line[4096];
	while (fgets(line, sizeof(line), stdin)) {
		size_t len = strlen(line);
		while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r'))
			line[--len] = '\0';

		if (strcmp(line, "i_reset") == 0) {
			memset(&idev, 0, sizeof(idev));
			printf("OK\n");
		} else if (strncmp(line, "i_feed ", 7) == 0) {
			unsigned char bytes[INPUT_EVENT_BATCH * sizeof(struct input_event)];
			struct input_event events[INPUT_EVENT_BATCH];
			size_t length = 0, count = 0;
			if (!test_hex_bytes(line + 7, bytes, sizeof(bytes), &length) ||
			    !input_events_feed(&idev, bytes, length, events, INPUT_EVENT_BATCH, &count)) {
				printf("ERR\n");
			} else {
				printf("I %zu %zu", count, idev.partial_len);
				for (size_t i = 0; i < count; i++)
					printf(" %u:%u:%d", events[i].type, events[i].code, events[i].value);
				putchar('\n');
			}
		} else if (strcmp(line, "i_finish") == 0) {
			printf("%s\n", input_events_finish(&idev) ? "OK" : "ERR");
		} else if (strcmp(line, "m_reset") == 0) {
			machine_init(&m);
			printf("OK\n");
		} else if (strncmp(line, "m_set ", 6) == 0) {
			char st[32];
			int lok, sdue, inf, pl, ns, hr, ab, emp, lck, wd;
			if (sscanf(line + 6, "%31s %d %d %d %d %d %d %d %d %d %d",
				   st, &lok, &sdue, &inf, &pl, &ns, &hr, &ab, &emp, &lck, &wd) == 11 &&
			    parse_state_name(st, &m.state)) {
				m.lock_ok = lok != 0;
				m.settle_due = sdue != 0;
				m.inflight = inf != 0;
				m.playing = pl != 0;
				m.no_suspend = ns != 0;
				m.hold_release = hr != 0;
				m.aborts = ab;
				m.empty = emp != 0;
				m.locking = lck != 0;
				m.wake_due = wd != 0;
				printf("OK\n");
			} else {
				printf("ERR\n");
			}
		} else if (strncmp(line, "m_handle ", 9) == 0) {
			enum pevent ev = parse_event(line + 9);
			if (ev == EV_INVALID) {
				printf("ERR\n");
			} else {
				struct action_list al = machine_handle(&m, ev);
				printf("M %s %d %d %d %d %d %d %d %d %d %d |",
				       state_name(m.state), m.lock_ok, m.settle_due,
				       m.inflight, m.playing, m.no_suspend,
				       m.hold_release, m.aborts, m.empty,
				       m.locking, m.wake_due);
				for (int i = 0; i < al.count; i++)
					printf(" %s", action_name(al.items[i]));
				putchar('\n');
			}
		} else if (strncmp(line, "b_hold ", 7) == 0) {
			double when = atof(line + 7);
			enum button_result r = buttons_hold(&btns, when);
			printf("B %s %d %d\n", r == BTN_POWER_LONG ? "power-long" : "none",
			       btns.home_in_combo ? 1 : 0, btns.home_woke ? 1 : 0);
		} else if (strcmp(line, "b_reset") == 0) {
			memset(&btns, 0, sizeof(btns));
			printf("OK\n");
		} else if (strncmp(line, "b_edge ", 7) == 0) {
			char name[32];
			int down = 0, lit = 0;
			double when = 0.0;
			if (sscanf(line + 7, "%31s %d %lf %d", name, &down, &when, &lit) == 4) {
				int code = strcmp(name, "power") == 0 ? KEY_POWER
					: strcmp(name, "home") == 0 ? KEY_HOMEPAGE : KEY_VOLUMEDOWN;
				enum button_result r = buttons_edge(&btns, code, down != 0, when, lit != 0);
				const char *rn = r == BTN_POWER ? "power"
					: r == BTN_HOME ? "home"
					: r == BTN_HOME_UP ? "home-up"
					: r == BTN_SCREENSHOT ? "screenshot"
					: r == BTN_POWER_LONG ? "power-long" : "none";
				printf("B %s %d %d\n", rn, btns.home_in_combo ? 1 : 0, btns.home_woke ? 1 : 0);
			} else {
				printf("ERR\n");
			}
		} else if (strcmp(line, "c_reset") == 0) {
			memset(&cov, 0, sizeof(cov));
			printf("OK\n");
		} else if (strncmp(line, "c_change ", 9) == 0) {
			int k = 0, cl = 0;
			sscanf(line + 9, "%d %d", &k, &cl);
			enum pevent ev = cover_change(&cov, k, cl != 0);
			printf("VAL %s\n", ev == EV_INVALID ? "none" : EVENT_NAMES[ev]);
		} else if (strncmp(line, "c_forget ", 9) == 0) {
			cover_forget(&cov, atoi(line + 9));
			printf("OK\n");
		} else if (strncmp(line, "reports_cover ", 14) == 0) {
			printf("VAL %d\n", reports_cover(line + 14) ? 1 : 0);
		} else if (strcmp(line, "reports_cover") == 0) {
			printf("VAL 0\n");
		} else if (strncmp(line, "reports_keys ", 13) == 0) {
			printf("VAL %d\n", reports_keys(line + 13) ? 1 : 0);
		} else if (strcmp(line, "reports_keys") == 0) {
			printf("VAL 0\n");
		} else if (strncmp(line, "reports_wake_key ", 17) == 0) {
			printf("VAL %d\n", reports_wake_key(line + 17) ? 1 : 0);
		} else if (strncmp(line, "gives_input ", 12) == 0) {
			/* EV|PROPERTIES */
			char *buf = line + 12;
			char *bar = strchr(buf, '|');
			const char *props = NULL;
			if (bar) {
				*bar = '\0';
				props = bar + 1;
			}
			printf("VAL %d\n", gives_input(buf, props) ? 1 : 0);
		} else if (strncmp(line, "v_keys ", 7) == 0) {
			char name[32];
			int value = 0;
			if (sscanf(line + 7, "%31s %d", name, &value) == 2) {
				int code = strcmp(name, "volume-up") == 0 ? KEY_VOLUMEUP
					: strcmp(name, "volume-down") == 0 ? KEY_VOLUMEDOWN
					: strcmp(name, "power") == 0 ? KEY_POWER : KEY_HOMEPAGE;
				printf("VAL %d\n", volume_key_steps(&btns, code, value));
			} else {
				printf("ERR\n");
			}
		} else if (strncmp(line, "v_step ", 7) == 0) {
			int percent = 0, steps = 0;
			if (sscanf(line + 7, "%d %d", &percent, &steps) == 2)
				printf("VAL %d\n", volume_step(percent, steps));
			else
				printf("ERR\n");
		} else if (strncmp(line, "v_parse ", 8) == 0) {
			int percent = 0;
			bool muted = false;
			if (parse_wpctl_volume(line + 8, &percent, &muted))
				printf("VAL %d %d\n", percent, muted ? 1 : 0);
			else
				printf("ERR\n");
		} else if (strncmp(line, "v_switch ", 9) == 0) {
			/* NAME|PHYS */
			char *buf = line + 9;
			char *bar = strchr(buf, '|');
			const char *phys = "";
			if (bar) {
				*bar = '\0';
				phys = bar + 1;
			}
			printf("VAL %d\n", mute_is_switch(buf, phys) ? 1 : 0);
		} else if (strcmp(line, "input_masks") == 0) {
			printf("MASK");
			mask_key_input(42, test_print_input_mask);
			putchar('\n');
		} else if (strncmp(line, "streams ", 8) == 0) {
			printf("VAL %d\n", streams_running(line + 8, strlen(line + 8)) ? 1 : 0);
		} else if (strcmp(line, "monitor_reset") == 0) {
			monitor_streams.count = 0;
			printf("OK\n");
		} else if (strncmp(line, "monitor ", 8) == 0) {
			if (stream_table_apply(&monitor_streams, line + 8, strlen(line + 8)))
				printf("VAL %d\n", stream_table_playing(&monitor_streams) ? 1 : 0);
			else
				printf("ERR\n");
		} else if (strncmp(line, "battery_empty ", 14) == 0) {
			printf("VAL %d\n", battery_empty(line + 14) ? 1 : 0);
		} else if (strncmp(line, "hold_battery_low ", 17) == 0) {
			printf("VAL %d\n", battery_too_low_for_holds(line + 17) ? 1 : 0);
		} else if (strncmp(line, "inhibit_check ", 14) == 0) {
			/* PROC|LOGIND_RUN|PACMAN_LOCK[|DEV] */
			char *p1 = line + 14;
			char *bar1 = strchr(p1, '|');
			char *bar2 = bar1 ? strchr(bar1 + 1, '|') : NULL;
			char *bar3 = bar2 ? strchr(bar2 + 1, '|') : NULL;
			if (bar1 && bar2) {
				*bar1 = '\0';
				*bar2 = '\0';
				if (bar3)
					*bar3 = '\0';
				const char *reason = sleep_inhibit_local(p1, bar1 + 1, bar2 + 1,
									 bar3 ? bar3 + 1 : DEFAULT_DEV,
									 time(NULL));
				printf("VAL %s\n", reason ? reason : "none");
			} else {
				printf("ERR\n");
			}
		} else if (strncmp(line, "usb ", 4) == 0) {
			int allow = 0;
			char path[PATH_MAX];
			if (sscanf(line + 4, "%d %4095s", &allow, path) == 2)
				usb_new_devices(path, allow != 0);
			printf("OK\n");
		} else if (strncmp(line, "uevent ", 7) == 0) {
			/* Escaped \0 as \x00 using '|' separator */
			char raw[1024];
			size_t rlen = strlen(line + 7);
			if (rlen >= sizeof(raw)) rlen = sizeof(raw) - 1;
			memcpy(raw, line + 7, rlen);
			raw[rlen] = '\0';
			for (size_t i = 0; i < rlen; i++)
				if (raw[i] == '|') raw[i] = '\0';
			char name[64];
			bool on = false;
			if (parse_supply_uevent(raw, rlen, name, sizeof(name), &on))
				printf("VAL %s %d\n", name, on ? 1 : 0);
			else
				printf("NONE\n");
		} else if (strcmp(line, "s_reset") == 0) {
			memset(&smap, 0, sizeof(smap));
			printf("OK\n");
		} else if (strncmp(line, "s_plug ", 7) == 0) {
			char name[64];
			int on = 0;
			sscanf(line + 7, "%63s %d", name, &on);
			printf("VAL %d\n", supply_plugged_in(&smap, name, on != 0) ? 1 : 0);
		} else if (strncmp(line, "bl_init ", 8) == 0) {
			static char bdir[PATH_MAX], bpath[PATH_MAX], spath[PATH_MAX];
			double fade = 0.0;
			sscanf(line + 8, "%4095s %4095s %4095s %lf", bdir, bpath, spath, &fade);
			daemon_init(&d);
			d.backlights_dir = bdir;
			d.brightness_path = bpath;
			d.socket_path = spath;
			d.fade_seconds = fade;
			g_quiet_log = true;
			printf("OK\n");
		} else if (strcmp(line, "bl_restore") == 0) {
			restore_brightness(&d);
			printf("OK\n");
		} else if (strncmp(line, "bl_dark ", 8) == 0) {
			do_dark(&d, strtod(line + 8, NULL));
			printf("OK\n");
		} else if (strncmp(line, "bl_light ", 9) == 0) {
			double t = strtod(line + 9, NULL);
			d.key_time = t;
			do_light(&d, ST_SETTLING, t);
			printf("OK\n");
		} else if (strncmp(line, "bl_tick ", 8) == 0) {
			tick_fade(&d, strtod(line + 8, NULL));
			printf("VAL %d %d\n", d.fade.active ? 1 : 0, d.saved);
		} else if (strcmp(line, "bl_finish_dark") == 0) {
			finish_dark_fade(&d);
			printf("VAL %d\n", d.fade.active ? 1 : 0);
		} else if (strcmp(line, "bl_stop") == 0) {
			stop_brightness(&d);
			printf("OK\n");
		} else if (strcmp(line, "bl_start_lit") == 0) {
			start_lit(&d);
			printf("OK\n");
		} else if (strncmp(line, "bl_set_dim ", 11) == 0) {
			sscanf(line + 11, "%d %d", &d.dim_saved, &d.dim_level);
			d.has_dim = true;
			printf("OK\n");
		} else {
			printf("ERR\n");
		}
		fflush(stdout);
	}
	return 0;
}

int main(int argc, char **argv)
{
	if (argc > 1 && strcmp(argv[1], "--test") == 0)
		return run_test_mode();

	/* Locked in memory: a press is never held up by paging the daemon back
	 * in. MCL_ONFAULT locks pages as they are used (about 1.5 MB), not the
	 * whole of every mapping. Only without a memlock limit (the service:
	 * LimitMEMLOCK=infinity): under one, the threads' stacks and later
	 * allocations would fail once it is reached. */
	struct rlimit memlock = { RLIM_INFINITY, RLIM_INFINITY };
	if (setrlimit(RLIMIT_MEMLOCK, &memlock) != 0)
		log_msg("not locked in memory: the memlock limit stays (%s)", strerror(errno));
	else if (mlockall(MCL_CURRENT | MCL_FUTURE | MCL_ONFAULT) != 0)
		log_msg("not locked in memory: %s", strerror(errno));

	struct daemon d;
	daemon_init(&d);
	daemon_run(&d);
	return 0;
}
