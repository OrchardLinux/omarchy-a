/*
 * omarchy-mute-switch: follow the hardware ring/silent switch (KEY_MUTE on
 * gpio-keys or Apple SMC input) and forward Mute keys from external keyboards.
 *
 * The kernel reports the side switch as KEY_MUTE, held down on silent and
 * released on ring. While this helper follows a switch,
 * $XDG_RUNTIME_DIR/omarchy-mute-switch holds its PID so omarchy-volume mute-key
 * leaves the mute alone and external keyboards' Mute keys are toggled here
 * instead. Without a switch it exits 0 at once.
 *
 * Build: cc -O2 -Wall -Wextra -std=c99 mute-switch.c -o omarchy-mute-switch
 */
#define _POSIX_C_SOURCE 200809L

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/input.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define KEY_BYTES     ((KEY_MAX / 8) + 1)
#define MAX_DEVICES   32
#define SETTLE_MS     300
#define RETRY_MS      2000
#define MAX_RETRY_MS  60000
#define KEYS_SCAN_MS  10000
#define IDLE_WAIT_MS  5000
#define CMD_TIMEOUT_MS 10000

static volatile sig_atomic_t g_running = 1;
static char g_last_err[512];

static void handle_signal(int sig) {
    (void)sig;
    g_running = 0;
}

static void log_msg(const char *fmt, ...) {
    va_list ap;
    fputs("omarchy-mute-switch: ", stderr);
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fputc('\n', stderr);
    fflush(stderr);
}

static int64_t monotonic_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static bool read_text(const char *path, char *buf, size_t size) {
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return false;
    ssize_t n = read(fd, buf, size - 1);
    close(fd);
    if (n < 0)
        return false;
    buf[n] = '\0';
    while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r' ||
                     buf[n - 1] == ' '  || buf[n - 1] == '\t')) {
        buf[--n] = '\0';
    }
    return true;
}

/*
 * Check whether a sysfs capabilities/key bitmap (space-separated hex words of
 * kernel unsigned long width, most-significant word first) has bit `code`.
 */
static bool has_key_bit(const char *caps, unsigned int code) {
    const unsigned int word_bits = (unsigned int)(sizeof(unsigned long) * 8);
    unsigned long words[64];
    size_t nwords = 0;

    const char *p = caps;
    while (*p && nwords < sizeof(words) / sizeof(words[0])) {
        while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r')
            p++;
        if (!*p)
            break;
        char *end = NULL;
        errno = 0;
        unsigned long val = strtoul(p, &end, 16);
        if (end == p || errno != 0)
            return false;
        words[nwords++] = val;
        p = end;
    }
    if (nwords == 0)
        return false;

    size_t word_from_lsb = code / word_bits;
    unsigned int bit = code % word_bits;
    if (word_from_lsb >= nwords)
        return false;
    size_t idx = nwords - 1 - word_from_lsb;
    return ((words[idx] >> bit) & 1UL) != 0;
}

struct dev_entry {
    int fd;
    char path[128];
};

static int cmp_event_name(const void *a, const void *b) {
    const char *sa = *(const char *const *)a;
    const char *sb = *(const char *const *)b;
    size_t la = strlen(sa), lb = strlen(sb);
    if (la != lb)
        return (la < lb) ? -1 : 1;
    return strcmp(sa, sb);
}

static void scan_input_devices(const char *input_root,
                               char switches[][128], size_t *nswitches,
                               char keys[][128], size_t *nkeys) {
    *nswitches = 0;
    *nkeys = 0;

    DIR *dir = opendir(input_root);
    if (!dir)
        return;

    char *names[256];
    size_t nnames = 0;
    struct dirent *ent;
    while ((ent = readdir(dir)) != NULL && nnames < 256) {
        if (strncmp(ent->d_name, "event", 5) == 0) {
            names[nnames++] = strdup(ent->d_name);
        }
    }
    closedir(dir);

    qsort(names, nnames, sizeof(names[0]), cmp_event_name);

    for (size_t i = 0; i < nnames; i++) {
        char p_name[PATH_MAX], p_caps[PATH_MAX], p_phys[PATH_MAX];
        char name[256], caps[1024], phys[256];

        snprintf(p_name, sizeof(p_name), "%s/%s/device/name", input_root, names[i]);
        snprintf(p_caps, sizeof(p_caps), "%s/%s/device/capabilities/key", input_root, names[i]);
        snprintf(p_phys, sizeof(p_phys), "%s/%s/device/phys", input_root, names[i]);

        if (read_text(p_name, name, sizeof(name)) &&
            read_text(p_caps, caps, sizeof(caps)) &&
            has_key_bit(caps, KEY_MUTE)) {
            if (!read_text(p_phys, phys, sizeof(phys)))
                phys[0] = '\0';
            /* A11+ iPhones report the side switch via the SMC, using the
             * same held KEY_MUTE convention as gpio-keys. */
            bool is_sw = (strcmp(name, "gpio-keys") == 0) ||
                         (strncmp(phys, "gpio-keys/", 10) == 0) ||
                         (strcmp(name, "Apple SMC power/lid events") == 0) ||
                         (strncmp(phys, "macsmc-input", 12) == 0);
            if (is_sw && *nswitches < MAX_DEVICES) {
                snprintf(switches[*nswitches], 128, "/dev/input/%s", names[i]);
                (*nswitches)++;
            } else if (!is_sw && *nkeys < MAX_DEVICES) {
                snprintf(keys[*nkeys], 128, "/dev/input/%s", names[i]);
                (*nkeys)++;
            }
        }
        free(names[i]);
    }
}

static bool is_key_down(int fd, bool *out_down) {
    unsigned char bits[KEY_BYTES];
    memset(bits, 0, sizeof(bits));
    if (ioctl(fd, EVIOCGKEY(sizeof(bits)), bits) < 0)
        return false;
    *out_down = ((bits[KEY_MUTE / 8] >> (KEY_MUTE % 8)) & 1) != 0;
    return true;
}

static int run_cmd(char *const argv[], char *err_buf, size_t err_size) {
    int errpipe[2] = {-1, -1};
    if (err_buf && err_size > 0) {
        err_buf[0] = '\0';
        if (pipe(errpipe) < 0) {
            errpipe[0] = errpipe[1] = -1;
        }
    }

    pid_t pid = fork();
    if (pid < 0) {
        if (errpipe[0] >= 0) { close(errpipe[0]); close(errpipe[1]); }
        return -1;
    }
    if (pid == 0) {
        int devnull = open("/dev/null", O_RDWR);
        if (devnull >= 0) {
            dup2(devnull, STDIN_FILENO);
            dup2(devnull, STDOUT_FILENO);
            if (errpipe[1] < 0)
                dup2(devnull, STDERR_FILENO);
            if (devnull > STDERR_FILENO)
                close(devnull);
        }
        if (errpipe[1] >= 0) {
            dup2(errpipe[1], STDERR_FILENO);
            close(errpipe[0]);
            close(errpipe[1]);
        }
        execvp(argv[0], argv);
        _exit(127);
    }

    if (errpipe[1] >= 0)
        close(errpipe[1]);

    size_t err_len = 0;
    int64_t deadline = monotonic_ms() + CMD_TIMEOUT_MS;
    int status = 0;
    bool exited = false;

    if (errpipe[0] >= 0) {
        int fl = fcntl(errpipe[0], F_GETFL, 0);
        if (fl >= 0)
            fcntl(errpipe[0], F_SETFL, fl | O_NONBLOCK);
    }

    while (!exited) {
        if (errpipe[0] >= 0) {
            char tmp[256];
            ssize_t n;
            while ((n = read(errpipe[0], tmp, sizeof(tmp))) > 0) {
                if (err_len + 1 < err_size) {
                    size_t copy = (size_t)n;
                    if (err_len + copy >= err_size)
                        copy = err_size - 1 - err_len;
                    memcpy(err_buf + err_len, tmp, copy);
                    err_len += copy;
                    err_buf[err_len] = '\0';
                }
            }
        }
        pid_t w = waitpid(pid, &status, WNOHANG);
        if (w == pid) {
            exited = true;
            break;
        }
        if (w < 0 && errno != EINTR)
            break;
        if (monotonic_ms() >= deadline) {
            kill(pid, SIGKILL);
            waitpid(pid, &status, 0);
            exited = true;
            status = -1;
            break;
        }
        struct timespec ts = {0, 20000000}; /* 20 ms */
        nanosleep(&ts, NULL);
    }

    if (errpipe[0] >= 0) {
        char tmp[256];
        ssize_t n;
        while ((n = read(errpipe[0], tmp, sizeof(tmp))) > 0) {
            if (err_len + 1 < err_size) {
                size_t copy = (size_t)n;
                if (err_len + copy >= err_size)
                    copy = err_size - 1 - err_len;
                memcpy(err_buf + err_len, tmp, copy);
                err_len += copy;
                err_buf[err_len] = '\0';
            }
        }
        close(errpipe[0]);
        while (err_len > 0 && (err_buf[err_len - 1] == '\n' || err_buf[err_len - 1] == '\r'))
            err_buf[--err_len] = '\0';
    }

    if (!exited || status < 0)
        return -1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}

static bool set_mute(bool muted, bool quiet) {
    char *osd_argv[]   = {"omarchy-volume", muted ? "mute-on" : "mute-off", NULL};
    char *plain_argv[] = {"wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", muted ? "1" : "0", NULL};
    char *const *tries[2];
    int ntries = 0;

    if (!quiet)
        tries[ntries++] = osd_argv;
    tries[ntries++] = plain_argv;

    char err[512] = "";
    char last_err[512] = "";
    for (int i = 0; i < ntries; i++) {
        if (run_cmd(tries[i], err, sizeof(err)) == 0) {
            g_last_err[0] = '\0';
            return true;
        }
        if (err[0]) {
            snprintf(last_err, sizeof(last_err), "%s: %s", tries[i][0], err);
        }
    }
    if (last_err[0] && strcmp(last_err, g_last_err) != 0) {
        log_msg("%s", last_err);
        snprintf(g_last_err, sizeof(g_last_err), "%s", last_err);
    }
    return false;
}

static bool toggle_mute(void) {
    char *osd_argv[]   = {"omarchy-volume", "mute-toggle", NULL};
    char *plain_argv[] = {"wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle", NULL};
    char err[256] = "";
    if (run_cmd(osd_argv, err, sizeof(err)) == 0)
        return true;
    return run_cmd(plain_argv, err, sizeof(err)) == 0;
}

static bool flag_paths(char *flag, size_t fsz, char *tmp, size_t tsz) {
    const char *rt = getenv("XDG_RUNTIME_DIR");
    if (!rt || !*rt)
        return false;
    snprintf(flag, fsz, "%s/omarchy-mute-switch", rt);
    snprintf(tmp, tsz, "%s/omarchy-mute-switch.new", rt);
    return true;
}

static void raise_flag(void) {
    char flag[PATH_MAX], tmp[PATH_MAX];
    if (!flag_paths(flag, sizeof(flag), tmp, sizeof(tmp)))
        return;
    int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
    if (fd < 0)
        return;
    char buf[32];
    int n = snprintf(buf, sizeof(buf), "%ld\n", (long)getpid());
    if (n > 0) {
        ssize_t w = write(fd, buf, (size_t)n);
        (void)w;
    }
    close(fd);
    if (rename(tmp, flag) < 0)
        unlink(tmp);
}

static void lower_flag(void) {
    char flag[PATH_MAX], tmp[PATH_MAX], buf[32];
    if (!flag_paths(flag, sizeof(flag), tmp, sizeof(tmp)))
        return;
    if (read_text(flag, buf, sizeof(buf))) {
        char self[32];
        snprintf(self, sizeof(self), "%ld", (long)getpid());
        if (strcmp(buf, self) == 0)
            unlink(flag);
    }
}

static bool compositor_alive(pid_t pid) {
    if (pid <= 0)
        return true;
    if (kill(pid, 0) == 0)
        return true;
    return errno != ESRCH;
}

static void close_list(struct dev_entry *list, size_t *count) {
    for (size_t i = 0; i < *count; i++)
        close(list[i].fd);
    *count = 0;
}

int main(void) {
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = handle_signal;
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);

    const char *input_root = getenv("OMARCHY_INPUT_ROOT");
    if (!input_root || !*input_root)
        input_root = "/sys/class/input";

    const char *pid_env = getenv("LABWC_PID");
    pid_t compositor = (pid_env && *pid_env) ? (pid_t)strtol(pid_env, NULL, 10) : 0;

    struct dev_entry switches[MAX_DEVICES], keyboards[MAX_DEVICES];
    size_t nswitches = 0, nkeyboards = 0;

    bool found_once = false;
    int applied = -1; /* -1 = none yet, 0 = ring, 1 = silent */
    int64_t due = -1; /* -1 = not scheduled */
    unsigned int failures = 0;
    int64_t next_scan = 0, next_keys = 0;

    while (g_running && compositor_alive(compositor)) {
        int64_t now = monotonic_ms();

        if (nswitches == 0 && now >= next_scan) {
            char sw_paths[MAX_DEVICES][128], kb_paths[MAX_DEVICES][128];
            size_t nsw = 0, nkb = 0;
            scan_input_devices(input_root, sw_paths, &nsw, kb_paths, &nkb);
            for (size_t i = 0; i < nsw && nswitches < MAX_DEVICES; i++) {
                /* Leave evdev ungrabbed so other readers get power and volume keys. */
                int fd = open(sw_paths[i], O_RDONLY | O_NONBLOCK | O_CLOEXEC);
                if (fd >= 0) {
                    switches[nswitches].fd = fd;
                    memcpy(switches[nswitches].path, sw_paths[i], sizeof(switches[nswitches].path));
                    nswitches++;
                } else {
                    log_msg("%s: %s", sw_paths[i], strerror(errno));
                }
            }
            if (nswitches > 0) {
                log_msg("following %s", switches[0].path);
                found_once = true;
                raise_flag();
                due = now;
            } else if (!found_once) {
                log_msg("no hardware mute switch");
                return 0;
            } else {
                next_scan = now + RETRY_MS;
            }
        }

        if (nswitches > 0 && now >= next_keys) {
            char sw_paths[MAX_DEVICES][128], kb_paths[MAX_DEVICES][128];
            size_t nsw = 0, nkb = 0;
            scan_input_devices(input_root, sw_paths, &nsw, kb_paths, &nkb);
            for (size_t i = 0; i < nkb && nkeyboards < MAX_DEVICES; i++) {
                bool known = false;
                for (size_t j = 0; j < nkeyboards; j++) {
                    if (strcmp(keyboards[j].path, kb_paths[i]) == 0) {
                        known = true;
                        break;
                    }
                }
                if (!known) {
                    int fd = open(kb_paths[i], O_RDONLY | O_NONBLOCK | O_CLOEXEC);
                    if (fd >= 0) {
                        keyboards[nkeyboards].fd = fd;
                        memcpy(keyboards[nkeyboards].path, kb_paths[i], sizeof(keyboards[nkeyboards].path));
                        log_msg("Mute key of %s", kb_paths[i]);
                        nkeyboards++;
                    }
                }
            }
            next_keys = now + KEYS_SCAN_MS;
        }

        int timeout = IDLE_WAIT_MS;
        if (nswitches > 0 && due >= 0) {
            int64_t rem = due - now;
            if (rem < 0) rem = 0;
            if (rem < timeout) timeout = (int)rem;
        }

        if (nswitches == 0) {
            struct timespec ts = {timeout / 1000, (timeout % 1000) * 1000000L};
            nanosleep(&ts, NULL);
            continue;
        }

        struct pollfd pfds[MAX_DEVICES * 2];
        size_t npfds = 0;
        for (size_t i = 0; i < nswitches; i++) {
            pfds[npfds].fd = switches[i].fd;
            pfds[npfds].events = POLLIN;
            pfds[npfds].revents = 0;
            npfds++;
        }
        for (size_t i = 0; i < nkeyboards; i++) {
            pfds[npfds].fd = keyboards[i].fd;
            pfds[npfds].events = POLLIN;
            pfds[npfds].revents = 0;
            npfds++;
        }

        int ready = poll(pfds, (nfds_t)npfds, timeout);
        bool lost = false;

        if (ready > 0) {
            for (size_t i = 0; i < nswitches; i++) {
                if (!(pfds[i].revents & (POLLIN | POLLERR | POLLHUP)))
                    continue;
                struct input_event evs[64];
                ssize_t n = read(switches[i].fd, evs, sizeof(evs));
                if (n < 0) {
                    if (errno == EAGAIN || errno == EWOULDBLOCK)
                        continue;
                    log_msg("%s: %s", switches[i].path, strerror(errno));
                    lost = true;
                    break;
                }
                if (n == 0) {
                    lost = true;
                    break;
                }
                size_t count = (size_t)n / sizeof(evs[0]);
                int64_t t = monotonic_ms();
                for (size_t k = 0; k < count; k++) {
                    if ((evs[k].type == EV_KEY && evs[k].code == KEY_MUTE &&
                         (evs[k].value == 0 || evs[k].value == 1)) ||
                        (evs[k].type == EV_SYN && evs[k].code == SYN_DROPPED)) {
                        due = t + SETTLE_MS;
                        failures = 0;
                    }
                }
            }

            for (size_t i = 0; i < nkeyboards; ) {
                short rev = pfds[nswitches + i].revents;
                if (!(rev & (POLLIN | POLLERR | POLLHUP))) {
                    i++;
                    continue;
                }
                struct input_event evs[64];
                ssize_t n = read(keyboards[i].fd, evs, sizeof(evs));
                if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
                    i++;
                    continue;
                }
                if (n <= 0) {
                    log_msg("gone: %s", keyboards[i].path);
                    close(keyboards[i].fd);
                    keyboards[i] = keyboards[--nkeyboards];
                    pfds[nswitches + i] = pfds[nswitches + nkeyboards];
                    continue;
                }
                size_t count = (size_t)n / sizeof(evs[0]);
                for (size_t k = 0; k < count; k++) {
                    if (evs[k].type == EV_KEY && evs[k].code == KEY_MUTE && evs[k].value == 1)
                        toggle_mute();
                }
                i++;
            }
        }

        now = monotonic_ms();
        if (!lost && due >= 0 && now >= due) {
            due = -1;
            bool muted = false;
            for (size_t i = 0; i < nswitches; i++) {
                bool d = false;
                if (!is_key_down(switches[i].fd, &d)) {
                    log_msg("reading the switch: %s", strerror(errno));
                    lost = true;
                    break;
                }
                if (d)
                    muted = true;
            }
            if (!lost && (int)muted != applied) {
                bool quiet = (applied < 0);
                if (set_mute(muted, quiet)) {
                    applied = muted ? 1 : 0;
                    failures = 0;
                    log_msg("%s", muted ? "silent: muted" : "ring: unmuted");
                } else {
                    unsigned int shift = failures < 6 ? failures : 6;
                    int64_t delay = (int64_t)RETRY_MS << shift;
                    if (delay > MAX_RETRY_MS)
                        delay = MAX_RETRY_MS;
                    failures++;
                    due = now + delay;
                }
            }
        }

        if (lost) {
            close_list(switches, &nswitches);
            lower_flag();
            next_scan = monotonic_ms() + RETRY_MS;
        }
    }

    close_list(switches, &nswitches);
    close_list(keyboards, &nkeyboards);
    lower_flag();
    return 0;
}
