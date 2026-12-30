/* Launch immediately; systemd moves the running app into its scope in parallel. */
#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/random.h>
#include <sys/wait.h>
#include <systemd/sd-bus.h>
#include <unistd.h>
#ifdef __linux__
#include <linux/sched.h>
#include <linux/sched/types.h>
#include <sys/syscall.h>
#endif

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

static int usage(void)
{
    fputs("Usage: uwsm-app [-a <app-id>] -- <command> [args...]\n", stderr);
    return 2;
}

static int launch(char **command)
{
    reset_uclamp();
    execvp(command[0], command);
    int status = errno == ENOENT ? 127 : 126;
    perror(command[0]);
    return status;
}

/* Same byte escaping and 200-byte input limit as uwsm-app's escape_unit. */
static void escape_unit(const char *id, char *out)
{
    for (size_t i = 0; i < 200 && id[i]; ++i) {
        unsigned char c = id[i];
        if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
            (c >= '0' && c <= '9') || c == ':' || c == '_' || (i && c == '.')) {
            *out++ = c;
        } else {
            sprintf(out, "\\x%02x", c);
            out += 4;
        }
    }
    *out = '\0';
}

int main(int argc, char **argv)
{
    const char *id = NULL;
    int i = 1;
    while (i < argc) {
        if (!strcmp(argv[i], "--")) {
            ++i;
            break;
        }
        if (!strcmp(argv[i], "-a") && i + 1 < argc) {
            id = argv[i + 1];
            i += 2;
        } else if (argv[i][0] == '-') {
            return usage();
        } else {
            break;
        }
    }
    if (i == argc)
        return usage();
    if (!id || !*id) {
        const char *slash = strrchr(argv[i], '/');
        id = slash ? slash + 1 : argv[i];
    }

    if (getenv("WLR_RENDERER") && !strcmp(getenv("WLR_RENDERER"), "gles2"))
        unsetenv("QT_QUICK_BACKEND");

    /* The shell runs without the session's Qt platform theme to save memory
     * (omarchy-launch-shell); the apps it starts take it back. */
    const char *app_theme = getenv("OMARCHY_APP_QT_QPA_PLATFORMTHEME");
    if (app_theme && *app_theme)
        setenv("QT_QPA_PLATFORMTHEME", app_theme, 1);
    unsetenv("OMARCHY_APP_QT_QPA_PLATFORMTHEME");

    sd_bus *bus = NULL;
    const char *runtime = getenv("XDG_RUNTIME_DIR");
    uint32_t nonce;
    if (!runtime || !*runtime || getrandom(&nonce, sizeof(nonce), 0) != sizeof(nonce) ||
        sd_bus_open_user(&bus) < 0)
        return launch(argv + i);

    pid_t child = fork();
    if (child == 0) {
        setpgid(0, 0);
        signal(SIGINT, SIG_DFL);
        signal(SIGQUIT, SIG_DFL);
        _exit(launch(argv + i));
    }
    if (child < 0) {
        sd_bus_unref(bus);
        return launch(argv + i);
    }

    char escaped[200 * 4 + 1], unit[sizeof(escaped) + 32];
    escape_unit(id, escaped);
    snprintf(unit, sizeof(unit), "app-%s-%08x.scope", escaped, nonce);
    int result = sd_bus_call_method(bus, "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                                    "org.freedesktop.systemd1.Manager", "StartTransientUnit",
                                    NULL, NULL, "ssa(sv)a(sa(sv))", unit, "fail", 3,
                                    "PIDs", "au", 1, (uint32_t)child,
                                    "Slice", "s", "app.slice",
                                    "CollectMode", "s", "inactive-or-failed", 0);
    sd_bus_unref(bus);
    if (result >= 0)
        return 0;

    /* With no scope, propagate the app's status like the script's final exec.
     * The child already started: never run the command a second time. */
    int status;
    while (waitpid(child, &status, 0) < 0)
        if (errno != EINTR)
            return 1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}
