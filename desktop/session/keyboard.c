#include "session.h"
#include <ctype.h>
#include <fcntl.h>
#include <signal.h>
#include <sys/stat.h>

static struct {
    unsigned field, keyboards;
    double touched, tapped, hide_at;
    bool pressing, opened, hardware, held, hide_asked;
} policy;
static sd_event_source *pipe_source, *hide_timer;
static char partial[256];
static size_t used;
static bool overflow, replay, shown;
static const char *action;
static sd_event_source *startup;

static int started(sd_event_source *s, const siginfo_t *info, void *data)
{
    startup = sd_event_source_unref(startup);
    return 0;
}

static bool visible(void) { return replay ? shown : number(runtime, "omarchy-keyboard-visible", 0) == 1; }

static void display(bool show)
{
    if (replay) {
        shown = show;
        action = show ? "show" : "hide";
        return;
    }
    pid_t pid = number(runtime, "omarchy-keyboard.pid", 0);
    char exe[64], binary[PATH_MAX];
    struct stat expected, actual;
    snprintf(exe, sizeof exe, "/proc/%d/exe", pid);
    join(binary, sizeof binary, env_or("OMARCHY_PATH", "/usr/share/omarchy"),
         "trials/wvkbd-mobintl-v0.20-font18-special15-state");
    if (pid > 0 && !stat(binary, &expected) && !stat(exe, &actual) && expected.st_dev == actual.st_dev &&
        expected.st_ino == actual.st_ino) {
        if (kill(pid, show ? SIGUSR2 : SIGUSR1) == 0)
            return;
    }
    // Only the cold path needs theme loading and wvkbd's startup handshake.
    if (!show || startup)
        return;
    pid = fork();
    if (pid == 0) {
        sigset_t empty;
        sigemptyset(&empty);
        sigprocmask(SIG_SETMASK, &empty, NULL);
        execlp("omarchy-keyboard", "omarchy-keyboard", "policy-show", NULL);
        _exit(127);
    } else if (pid > 0)
        sd_event_add_child(loop, &startup, pid, WEXITED, started, NULL);
}

static void open_keyboard(void)
{
    policy.touched = policy.tapped = policy.hide_at = 0;
    policy.hide_asked = false;
    if (policy.hardware)
        return;
    policy.opened = true;
    if (!visible())
        display(true);
}

static bool digits(const char *s)
{
    if (!s || !*s)
        return false;
    for (; *s; s++)
        if (!isdigit((unsigned char)*s))
            return false;
    return true;
}

static void fact(char *line, double t)
{
    char *save = NULL, *word[4] = {0};
    unsigned n = 0;
    for (char *s = strtok_r(line, " \t\r\n", &save); s && n < 4; s = strtok_r(NULL, " \t\r\n", &save))
        word[n++] = s;
    if (!n)
        return;
    if (!strcmp(word[0], "field")) {
        if (n == 3 && !strcmp(word[1], "on") && digits(word[2])) {
            policy.field = strtoul(word[2], NULL, 10);
            policy.hide_at = 0;
            if ((policy.pressing && t < policy.touched) || (policy.field < 2 && t < policy.tapped))
                open_keyboard();
        } else if (n == 2 && !strcmp(word[1], "off")) {
            policy.field = 0;
            if (policy.opened && !policy.held)
                policy.hide_at = t + .25;
        }
    } else if (n == 1 && !strcmp(word[0], "show")) {
        if (t < policy.touched)
            open_keyboard();
    } else if (n == 1 && !strcmp(word[0], "hide")) {
        if (policy.opened) {
            policy.hide_at = t + .25;
            policy.hide_asked = true;
        }
    } else if (n == 1 && !strcmp(word[0], "press")) {
        policy.touched = t + .6;
        policy.pressing = true;
    } else if (n == 3 && !strcmp(word[0], "release") && digits(word[1]) && digits(word[2])) {
        policy.pressing = false;
        if (strtoul(word[1], NULL, 10) <= 350 && strtoul(word[2], NULL, 10) <= 12) {
            policy.touched = policy.tapped = t + .6;
            if (policy.field == 1)
                open_keyboard();
        } else
            policy.touched = policy.tapped = 0;
    } else if (n == 1 && !strcmp(word[0], "key") && policy.keyboards) {
        policy.hardware = true;
        policy.touched = policy.tapped = 0;
        policy.opened = false;
        if (visible())
            display(false);
    } else if (n == 2 && !strcmp(word[0], "keyboards") && digits(word[1])) {
        policy.keyboards = strtoul(word[1], NULL, 10);
        if (!policy.keyboards)
            policy.hardware = false;
    }
}

static void person(const char *s, double t)
{
    if (!strcmp(s, "hold")) {
        policy.held = true;
        policy.hide_asked = false;
        policy.hide_at = 0;
    } else if (!strcmp(s, "release")) {
        policy.held = false;
        if (policy.opened && !policy.field)
            policy.hide_at = t + .25;
    } else if (!strcmp(s, "quiet")) {
        policy.touched = policy.tapped = 0;
    } else if (!strcmp(s, "show") || !strcmp(s, "hide")) {
        policy.opened = false;
        policy.hide_at = 0;
        if (!strcmp(s, "show"))
            policy.hardware = false;
    }
}

static void tick(double t)
{
    if (!policy.hide_at || t < policy.hide_at)
        return;
    if (policy.opened && (policy.hide_asked || !policy.field)) {
        policy.opened = false;
        display(false);
    }
    policy.hide_at = 0;
    policy.hide_asked = false;
}

static int expire(sd_event_source *s, uint64_t usec, void *data)
{
    tick(now());
    return 0;
}

void keyboard_person(const char *line)
{
    if (!pipe_source)
        return;
    person(line, now());
    timer(&hide_timer, policy.hide_at, expire);
}

void keyboard_detach(void)
{
    pipe_source = sd_event_source_unref(pipe_source);
    hide_timer = sd_event_source_unref(hide_timer);
    memset(&policy, 0, sizeof policy);
    overflow = false;
    used = 0;
}

static int input(sd_event_source *s, int fd, uint32_t events, void *data)
{
    char buffer[4096];
    ssize_t n = read(fd, buffer, sizeof buffer);
    if (n <= 0) {
        keyboard_detach();
        return 0;
    }
    for (ssize_t i = 0; i < n; i++) {
        if (buffer[i] == '\n') {
            partial[used] = 0;
            if (!overflow)
                fact(partial, now());
            used = 0;
            overflow = false;
        } else if (used < sizeof partial - 1)
            partial[used++] = buffer[i];
        else
            overflow = true;
    }
    timer(&hide_timer, policy.hide_at, expire);
    return 0;
}

void keyboard_attach(int fd)
{
    keyboard_detach();
    if (sd_event_add_io(loop, &pipe_source, fd, EPOLLIN, input, NULL) < 0) {
        close(fd);
        return;
    }
    sd_event_source_set_io_fd_own(pipe_source, 1);
}

int replay_keyboard(void)
{
    char line[512];
    replay = true;
    while (fgets(line, sizeof line, stdin)) {
        double t;
        int offset, vis;
        if (sscanf(line, "%lf %d %n", &t, &vis, &offset) != 2)
            return 2;
        shown = vis;
        action = "-";
        char *cmd = line + offset;
        cmd[strcspn(cmd, "\n")] = 0;
        if (!strncmp(cmd, "person ", 7))
            person(cmd + 7, t);
        else if (!strcmp(cmd, "tick"))
            tick(t);
        else
            fact(cmd, t);
        printf("%s %d\n", action, policy.hardware);
        fflush(stdout);
    }
    return 0;
}
