#include "session.h"
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <systemd/sd-device.h>
#include <sys/file.h>
#include <sys/inotify.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/un.h>
#include <sys/wait.h>

sd_event *loop;
sd_bus *bus;
char runtime[PATH_MAX], config[PATH_MAX], state[PATH_MAX];
const char *light_source;
bool debug_light, light_only, dry_light, probe_light;
const char *mock_file;
static bool accel_claimed;
static sd_event_source *bus_retry, *accel_retry;
static sd_device_monitor *devices;

const char *env_or(const char *key, const char *fallback)
{
    const char *s = getenv(key);
    return s && *s ? s : fallback;
}

void join(char *out, size_t size, const char *dir, const char *name)
{
    if (snprintf(out, size, "%s/%s", dir, name) >= (int)size) {
        fputs("session helper: path too long\n", stderr);
        exit(1);
    }
}

double now(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

void timer(sd_event_source **slot, double when, sd_event_time_handler_t callback)
{
    if (!when) {
        if (*slot)
            sd_event_source_set_enabled(*slot, SD_EVENT_OFF);
        return;
    }
    uint64_t usec = (uint64_t)ceil(when * 1e6);
    if (!*slot)
        sd_event_add_time(loop, slot, CLOCK_MONOTONIC, usec, 1000, callback, NULL);
    else {
        sd_event_source_set_time(*slot, usec);
        sd_event_source_set_enabled(*slot, SD_EVENT_ONESHOT);
    }
}

double number(const char *dir, const char *name, double fallback)
{
    char path[PATH_MAX];
    double x;
    join(path, sizeof path, dir, name);
    FILE *f = fopen(path, "re");
    if (!f)
        return fallback;
    bool ok = fscanf(f, "%lf", &x) == 1 && isfinite(x);
    fclose(f);
    return ok ? x : fallback;
}

void atomic_text(const char *path, const char *text)
{
    char tmp[PATH_MAX];
    if (snprintf(tmp, sizeof tmp, "%s.XXXXXX", path) >= (int)sizeof tmp)
        return;
    int fd = mkostemp(tmp, O_CLOEXEC);
    if (fd < 0)
        return;
    bool ok = write(fd, text, strlen(text)) == (ssize_t)strlen(text);
    if (close(fd) == 0 && ok && rename(tmp, path) == 0)
        return;
    unlink(tmp);
}

bool claim(const char *method)
{
    return bus && sd_bus_call_method(bus, PROXY, SENSOR_PATH, PROXY, method, NULL, NULL, "") >= 0;
}

bool get_bool(const char *name)
{
    int yes = 0;
    return bus && sd_bus_get_property_trivial(bus, PROXY, SENSOR_PATH, PROXY, name, NULL, 'b', &yes) >= 0 &&
           yes;
}

char *get_string(const char *name)
{
    char *value = NULL;
    if (bus)
        sd_bus_get_property_string(bus, PROXY, SENSOR_PATH, PROXY, name, NULL, &value);
    return value;
}

static void orientation(void)
{
    char *value = get_string("AccelerometerOrientation");
    rotation_observe(value);
    free(value);
}

static int refresh_accel(sd_event_source *s, uint64_t t, void *data)
{
    bool available = get_bool("HasAccelerometer");
    if (!available) {
        if (accel_claimed)
            claim("ReleaseAccelerometer");
        accel_claimed = false;
        rotation_lost();
    } else {
        if (!accel_claimed)
            accel_claimed = claim("ClaimAccelerometer");
        if (accel_claimed)
            orientation();
    }
    timer(&accel_retry, available && !accel_claimed ? now() + 3 : 0, refresh_accel);
    return 0;
}

static void proxy_ready(void)
{
    if (!light_only)
        refresh_accel(NULL, 0, NULL);
    light_proxy(get_bool("HasAmbientLight"));
    light_changed();
    light_update();
}

static void proxy_lost(void)
{
    accel_claimed = false;
    timer(&accel_retry, 0, refresh_accel);
    rotation_lost();
    light_owner_lost();
    light_update();
}

static int owner_changed(sd_bus_message *m, void *unused, sd_bus_error *error)
{
    const char *name, *old, *current;
    if (sd_bus_message_read(m, "sss", &name, &old, &current) < 0)
        return 0;
    if (*old)
        proxy_lost();
    if (*current)
        proxy_ready();
    return 0;
}

enum property { LIGHT_VALUE = 1, LIGHT_DEVICE = 2, POSE = 4, ACCEL_DEVICE = 8 };
static int property(const char *s)
{
    if (!strcmp(s, "LightLevel") || !strcmp(s, "LightLevelUnit"))
        return LIGHT_VALUE;
    if (!strcmp(s, "HasAmbientLight"))
        return LIGHT_DEVICE;
    if (!strcmp(s, "AccelerometerOrientation"))
        return POSE;
    if (!strcmp(s, "HasAccelerometer"))
        return ACCEL_DEVICE;
    return 0;
}

static int changed(sd_bus_message *m, void *unused, sd_bus_error *error)
{
    const char *name;
    int flags = 0;
    if (sd_bus_message_read(m, "s", &name) < 0 || strcmp(name, PROXY))
        return 0;
    if (sd_bus_message_enter_container(m, 'a', "{sv}") < 0)
        return 0;
    while (sd_bus_message_enter_container(m, 'e', "sv") > 0) {
        if (sd_bus_message_read(m, "s", &name) < 0)
            return 0;
        flags |= property(name);
        if (sd_bus_message_skip(m, "v") < 0 || sd_bus_message_exit_container(m) < 0)
            return 0;
    }
    if (sd_bus_message_exit_container(m) < 0 || sd_bus_message_enter_container(m, 'a', "s") < 0)
        return 0;
    while (sd_bus_message_read(m, "s", &name) > 0)
        flags |= property(name);
    if (!light_only && (flags & ACCEL_DEVICE))
        refresh_accel(NULL, 0, NULL);
    else if ((flags & POSE) && accel_claimed)
        orientation();
    if (flags & LIGHT_DEVICE)
        light_proxy(get_bool("HasAmbientLight"));
    if ((flags & LIGHT_DEVICE) || ((flags & LIGHT_VALUE) && light_listening())) {
        light_changed();
        light_update();
    }
    return 0;
}

static int connect_bus(sd_event_source *s, uint64_t usec, void *data);
static int disconnected(sd_bus_message *m, void *unused, sd_bus_error *error)
{
    timer(&bus_retry, now() + 1, connect_bus);
    proxy_lost();
    return 0;
}

static int connect_bus(sd_event_source *s, uint64_t usec, void *data)
{
    bus = sd_bus_flush_close_unref(bus);
    int rc = sd_bus_open_system(&bus);
    if (rc >= 0) {
        sd_bus_set_method_call_timeout(bus, 750000);
        sd_bus_set_exit_on_disconnect(bus, 0);
        rc = sd_bus_add_match(bus, NULL,
                              "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',"
                              "member='NameOwnerChanged',arg0='" PROXY "'",
                              owner_changed, NULL);
    }
    if (rc >= 0)
        rc = sd_bus_match_signal(bus, NULL, PROXY, SENSOR_PATH, "org.freedesktop.DBus.Properties",
                                 "PropertiesChanged", changed, NULL);
    if (rc >= 0)
        rc = sd_bus_match_signal(bus, NULL, NULL, "/org/freedesktop/DBus/Local", "org.freedesktop.DBus.Local",
                                 "Disconnected", disconnected, NULL);
    if (rc >= 0)
        rc = sd_bus_attach_event(bus, loop, 0);
    if (rc < 0) {
        timer(&bus_retry, now() + 3, connect_bus);
        light_update();
    } else
        proxy_ready();
    return 0;
}

static int uevent(sd_device_monitor *monitor, sd_device *dev, void *data)
{
    const char *subsystem;
    sd_device_action_t action;
    if (sd_device_get_subsystem(dev, &subsystem) >= 0 && !strcmp(subsystem, "backlight") &&
        sd_device_get_action(dev, &action) >= 0 && action == SD_DEVICE_CHANGE)
        light_update();
    else
        light_rediscover();
    return 0;
}

static int fs_event(sd_event_source *s, const struct inotify_event *e, void *data)
{
    const char *name = data;
    if (!e->len || strcmp(e->name, name))
        return 0;
    if (!strcmp(name, "rotation-lock"))
        rotation_update();
    else {
        if (!strcmp(name, "display") || !strcmp(name, "als-brightness.conf"))
            light_config();
        light_rediscover();
    }
    return 0;
}

static void watch(const char *dir, const char *name)
{
    int r = sd_event_add_inotify(
        loop, NULL, dir, IN_CREATE | IN_MOVED_TO | IN_DELETE | IN_MOVED_FROM | IN_CLOSE_WRITE | IN_ATTRIB,
        fs_event, (void *)name);
    if (r < 0)
        fprintf(stderr, "session helper: cannot watch %s: %s\n", dir, strerror(-r));
}

static int finish(void)
{
    light_cleanup();
    if (accel_claimed)
        claim("ReleaseAccelerometer");
    accel_claimed = false;
    return sd_event_exit(loop, 0);
}

static int stop(sd_event_source *s, const struct signalfd_siginfo *si, void *data)
{
    if (si->ssi_signo == SIGHUP) {
        light_config();
        light_rediscover();
        return 0;
    }
    return finish();
}

static int compositor_gone(sd_event_source *s, int fd, uint32_t events, void *data) { return finish(); }

static void directories(void)
{
    char base[PATH_MAX];
    const char *home = env_or("HOME", "/tmp");
    snprintf(runtime, sizeof runtime, "%s", env_or("XDG_RUNTIME_DIR", "/tmp"));
    join(base, sizeof base, home, ".config");
    join(config, sizeof config, env_or("XDG_CONFIG_HOME", base), "omarchy");
    join(base, sizeof base, home, ".local/state");
    join(state, sizeof state, env_or("XDG_STATE_HOME", base), "omarchy");
}

static void mkdirs(const char *path)
{
    char copy[PATH_MAX];
    snprintf(copy, sizeof copy, "%s", path);
    for (char *p = copy + 1; *p; p++)
        if (*p == '/') {
            *p = 0;
            mkdir(copy, 0700);
            *p = '/';
        }
    mkdir(copy, 0700);
}

static int send_pipe(int fd)
{
    union {
        struct cmsghdr align;
        char bytes[CMSG_SPACE(sizeof(int))];
    } control = {0};
    struct iovec iov = {.iov_base = "listen", .iov_len = 6};
    struct msghdr m = {
        .msg_iov = &iov, .msg_iovlen = 1, .msg_control = &control, .msg_controllen = sizeof control};
    struct cmsghdr *c = CMSG_FIRSTHDR(&m);
    c->cmsg_level = SOL_SOCKET;
    c->cmsg_type = SCM_RIGHTS;
    c->cmsg_len = CMSG_LEN(sizeof(int));
    int input = STDIN_FILENO;
    memcpy(CMSG_DATA(c), &input, sizeof input);
    return sendmsg(fd, &m, MSG_NOSIGNAL) == 6 ? 0 : -1;
}

static int command(sd_event_source *s, int fd, uint32_t events, void *data)
{
    char buf[64];
    union {
        struct cmsghdr align;
        char bytes[CMSG_SPACE(sizeof(int) * 8)];
    } control;
    struct iovec iov = {.iov_base = buf, .iov_len = sizeof buf - 1};
    struct msghdr m = {
        .msg_iov = &iov, .msg_iovlen = 1, .msg_control = &control, .msg_controllen = sizeof control};
    ssize_t n = recvmsg(fd, &m, MSG_CMSG_CLOEXEC);
    if (n < 0)
        return 0;
    buf[n] = 0;
    bool attach = !strcmp(buf, "listen") && !(m.msg_flags & (MSG_TRUNC | MSG_CTRUNC));
    for (struct cmsghdr *c = CMSG_FIRSTHDR(&m); c; c = CMSG_NXTHDR(&m, c)) {
        if (c->cmsg_level != SOL_SOCKET || c->cmsg_type != SCM_RIGHTS)
            continue;
        int *fds = (int *)CMSG_DATA(c);
        size_t count = (c->cmsg_len - CMSG_LEN(0)) / sizeof(int);
        for (size_t i = 0; i < count; i++) {
            struct stat st;
            if (attach && count == 1 && fstat(fds[i], &st) == 0 && S_ISFIFO(st.st_mode))
                keyboard_attach(fds[i]);
            else
                close(fds[i]);
        }
    }
    if (!strncmp(buf, "source ", 7)) {
        const char *sources[] = {"auto", "proxy", "iio"};
        for (unsigned i = 0; i < 3; i++)
            if (!strcmp(buf + 7, sources[i])) {
                light_source = sources[i];
                light_select_source();
            }
    } else if (!strcmp(buf, "debug"))
        debug_light = true;
    else if (!attach)
        keyboard_person(buf);
    return 0;
}

static bool watch_compositor(void)
{
    pid_t pid = atoi(env_or("LABWC_PID", "0"));
    int fd = -1;
    if (pid > 0)
        fd = syscall(SYS_pidfd_open, pid, 0);
    bool pidfd = fd >= 0;
    if (fd < 0) {
        // labwc may spawn its listener before exporting LABWC_PID. An idle client
        // connection observes compositor shutdown even when the facts pipe is replaced.
        const char *display = getenv("WAYLAND_DISPLAY");
        if (!display)
            return pid <= 0;
        char path[PATH_MAX];
        struct sockaddr_un addr = {.sun_family = AF_UNIX};
        if (*display == '/')
            snprintf(path, sizeof path, "%s", display);
        else
            join(path, sizeof path, runtime, display);
        if (strlen(path) >= sizeof addr.sun_path)
            return false;
        strcpy(addr.sun_path, path);
        fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
        if (fd < 0 || connect(fd, (struct sockaddr *)&addr, sizeof addr) < 0)
            return false;
    }
    return sd_event_add_io(loop, NULL, fd, (pidfd ? EPOLLIN : 0) | EPOLLHUP | EPOLLERR | EPOLLRDHUP,
                           compositor_gone, NULL) >= 0 &&
           (pid <= 0 || kill(pid, 0) == 0);
}

static int owner_socket(char *socket_path, bool listen, bool explicit_source)
{
    char lock_path[PATH_MAX];
    struct stat rt;
    if (stat(runtime, &rt) || rt.st_uid != getuid() || (rt.st_mode & 0022)) {
        fputs("session helper needs a private XDG_RUNTIME_DIR\n", stderr);
        return -1;
    }
    join(lock_path, sizeof lock_path, runtime, "omarchy-session.lock");
    join(socket_path, PATH_MAX, runtime, "omarchy-keyboard.sock");
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    if (strlen(socket_path) >= sizeof addr.sun_path)
        return -1;
    strcpy(addr.sun_path, socket_path);
    // Serialize discovery, bind and stale-socket replacement, including a listener-first login.
    int lock = open(lock_path, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (lock < 0 || flock(lock, LOCK_EX) < 0)
        return -1;
    int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return -1;
    if (connect(fd, (struct sockaddr *)&addr, sizeof addr) == 0) {
        if (listen && send_pipe(fd) < 0)
            return -1;
        if (explicit_source) {
            char request[32];
            snprintf(request, sizeof request, "source %s", light_source);
            if (send(fd, request, strlen(request), 0) < 0)
                return -1;
        }
        if (debug_light && send(fd, "debug", 5, 0) < 0)
            return -1;
        exit(0);
    }
    if (errno != ENOENT && errno != ECONNREFUSED)
        return -1;
    unlink(socket_path);
    umask(0077);
    if (bind(fd, (struct sockaddr *)&addr, sizeof addr) < 0)
        return -1;
    if (listen) {
        pid_t pid = fork();
        if (pid < 0)
            return -1;
        if (pid > 0)
            exit(0);
        setsid();
    }
    close(lock);
    return fd;
}

static int end_probe(sd_event_source *s, uint64_t t, void *data) { return finish(); }

int main(int argc, char **argv)
{
    directories();
    if (argc == 2 && !strcmp(argv[1], "replay-keyboard"))
        return replay_keyboard();
    if (argc == 2 && !strcmp(argv[1], "replay-rotation"))
        return replay_rotation();
    if (argc == 2 && !strcmp(argv[1], "replay-light"))
        return replay_light();
    bool listen = false, explicit_source = false;
    double seconds = 0;
    light_source = env_or("IPAD_ALS_SOURCE", "auto");
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "listen"))
            listen = true;
        else if (!strcmp(argv[i], "--debug"))
            debug_light = true;
        else if (!strcmp(argv[i], "--dry-run"))
            dry_light = light_only = true;
        else if (!strcmp(argv[i], "--probe")) {
            seconds = i + 1 < argc && argv[i + 1][0] != '-' ? atof(argv[++i]) : 20;
            if (!(seconds > 0))
                return 2;
            probe_light = dry_light = light_only = debug_light = true;
        } else if (!strcmp(argv[i], "--mock") && i + 1 < argc) {
            mock_file = argv[++i];
            light_only = true;
        } else if (!strcmp(argv[i], "--mock-iio") && i + 1 < argc) {
            setenv("IPAD_ALS_IIO_ROOT", argv[++i], 1);
            light_source = "iio";
            light_only = true;
        } else if (!strcmp(argv[i], "--source") && i + 1 < argc) {
            light_source = argv[++i];
            explicit_source = true;
        } else if (strcmp(argv[i], "daemon"))
            return 2;
    }
    char socket_path[PATH_MAX] = "";
    int fd = -1;
    if (!light_only && (fd = owner_socket(socket_path, listen, explicit_source)) < 0) {
        perror("omarchy-session-helper");
        return 1;
    }
    if (sd_event_default(&loop) < 0)
        return 1;
    sigset_t signals;
    sigemptyset(&signals);
    int watched[] = {SIGTERM, SIGINT, SIGHUP, SIGCHLD};
    for (int i = 0; i < 4; i++)
        sigaddset(&signals, watched[i]);
    sigprocmask(SIG_BLOCK, &signals, NULL);
    for (int i = 0; i < 3; i++)
        sd_event_add_signal(loop, NULL, watched[i], stop, NULL);
    if (!watch_compositor()) {
        unlink(socket_path);
        return 0;
    }
    if (fd >= 0 && sd_event_add_io(loop, NULL, fd, EPOLLIN, command, NULL) < 0)
        return 1;
    if (listen) {
        keyboard_attach(fcntl(STDIN_FILENO, F_DUPFD_CLOEXEC, 3));
        int null = open("/dev/null", O_RDONLY);
        if (null >= 0) {
            dup2(null, STDIN_FILENO);
            close(null);
        }
    }
    mkdirs(config);
    mkdirs(state);
    watch(config, "rotation-lock");
    watch(config, "als-brightness.conf");
    watch(state, "display");
    char power_dir[PATH_MAX];
    snprintf(power_dir, sizeof power_dir, "%s", env_or("IPAD_ALS_POWER_SOCKET", "/run/omarchy-powerd.sock"));
    char *base = strrchr(power_dir, '/');
    if (base) {
        *base++ = 0;
        watch(*power_dir ? power_dir : "/", base);
    }
    if (!light_only)
        rotation_init();
    light_init();
    if (sd_device_monitor_new(&devices) >= 0) {
        sd_device_monitor_filter_add_match_subsystem_devtype(devices, "backlight", NULL);
        sd_device_monitor_filter_add_match_subsystem_devtype(devices, "iio", NULL);
        sd_device_monitor_attach_event(devices, loop);
        sd_device_monitor_start(devices, uevent, NULL);
    }
    connect_bus(NULL, 0, NULL);
    sd_event_source *end = NULL;
    if (probe_light)
        timer(&end, now() + seconds, end_probe);
    int rc = probe_light && !light_available() ? -ENODEV : sd_event_loop(loop);
    if (rc == -ENODEV)
        fputs("no backlight or ambient light sensor\n", stderr);
    light_cleanup();
    if (accel_claimed)
        claim("ReleaseAccelerometer");
    keyboard_detach();
    unlink(socket_path);
    if (fd >= 0)
        close(fd);
    sd_device_monitor_unref(devices);
    sd_bus_flush_close_unref(bus);
    sd_event_unref(loop);
    return rc < 0;
}
