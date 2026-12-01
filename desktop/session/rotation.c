#include "session.h"
#include <ctype.h>
#include <glob.h>
#include <signal.h>
#include <systemd/sd-device.h>
#include <sys/wait.h>

enum pose { UNKNOWN, NORMAL, BOTTOM, LEFT, RIGHT };
static const char *names[] = {"undefined", "normal", "bottom-up", "left-up", "right-up"};
static const char *transforms[] = {"", "normal", "180", "90", "270"};
static enum pose pending, applied, facing, requested;
static double since, last_apply = -INFINITY, retry_at, settle = .4, cooldown = .75;
static char accel[PATH_MAX], lockfile[PATH_MAX], speaker[PATH_MAX];
static double matrix[3][3] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
static struct sample {
    double time, angle;
} history[8];
static int samples, disagreements;
static sd_event_source *deadline, *child;

static enum pose pose(const char *s)
{
    for (int i = NORMAL; s && i <= RIGHT; i++)
        if (!strcmp(names[i], s))
            return i;
    return UNKNOWN;
}

static void observe(enum pose p, double t)
{
    if (pending != p) {
        pending = p;
        since = t;
        retry_at = 0;
    }
}

static bool ready(double t, bool locked, bool moving, enum pose gravity)
{
    if (locked || !pending || pending == applied || t < since + settle || t < last_apply + cooldown)
        return false;
    if (moving && t < since + settle + .6)
        return false;
    return !gravity || gravity == pending || t >= since + settle + 1.2;
}

static void sample(double x, double y, double z, double t)
{
    double length = hypot(hypot(x, y), z);
    if (!isfinite(length) || !length || hypot(x, y) < .25 * length) {
        samples = 0;
        facing = UNKNOWN;
        return;
    }
    double across = matrix[0][0] * x + matrix[0][1] * y + matrix[0][2] * z;
    double along = matrix[1][0] * x + matrix[1][1] * y + matrix[1][2] * z;
    facing = fabs(along) >= fabs(across) ? (along < 0 ? NORMAL : BOTTOM) : (across < 0 ? RIGHT : LEFT);
    while (samples && (t - history[0].time > .25 || samples == 8)) {
        samples--;
        memmove(history, history + 1, samples * sizeof *history);
    }
    history[samples++] = (struct sample){t, atan2(y, x) * 180 / M_PI};
}

static bool turning(void)
{
    if (samples < 2)
        return false;
    struct sample last = history[samples - 1];
    double dt = last.time - history[0].time;
    return dt >= .1 && fabs(remainder(last.angle - history[0].angle, 360)) > 40 * dt;
}

static bool parse_matrix(const char *s)
{
    double m[3][3];
    for (int r = 0; r < 3; r++) {
        for (int c = 0; c < 3; c++) {
            char *end;
            m[r][c] = strtod(s, &end);
            if (end == s || !isfinite(m[r][c]))
                return false;
            while (isspace((unsigned char)*end))
                end++;
            if (c < 2 || r < 2) {
                if (*end++ != (c < 2 ? ',' : ';'))
                    return false;
            } else if (*end)
                return false;
            s = end;
        }
        if (!m[r][0] && !m[r][1] && !m[r][2])
            return false;
    }
    memcpy(matrix, m, sizeof matrix);
    return true;
}

static void discover_accel(void)
{
    char pattern[PATH_MAX], resolved[PATH_MAX];
    glob_t files = {0};
    join(pattern, sizeof pattern, env_or("ROTATE_ACCEL", "/sys/bus/iio/devices/iio:device*"),
         "in_accel_x_raw");
    if (glob(pattern, 0, NULL, &files) == 0) {
        snprintf(accel, sizeof accel, "%s", files.gl_pathv[0]);
        *strrchr(accel, '/') = 0;
    }
    globfree(&files);
    if (!*accel)
        return;
    sd_device *dev = NULL;
    const char *value;
    if (realpath(accel, resolved))
        sd_device_new_from_syspath(&dev, resolved);
    bool found =
        dev && sd_device_get_property_value(dev, "ACCEL_MOUNT_MATRIX", &value) >= 0 && parse_matrix(value);
    sd_device_unref(dev);
    const char *attrs[] = {"mount_matrix", "in_accel_mount_matrix", "in_mount_matrix"};
    for (int i = 0; !found && i < 3; i++) {
        char path[PATH_MAX], buf[256];
        join(path, sizeof path, accel, attrs[i]);
        FILE *f = fopen(path, "re");
        if (f) {
            found = fgets(buf, sizeof buf, f) && parse_matrix(buf);
            fclose(f);
        }
    }
}

struct output {
    char name[256], transform[32];
    bool enabled;
};
static bool internal(const char *s)
{
    return !strncmp(s, "eDP-", 4) || !strncmp(s, "DSI-", 4) || !strncmp(s, "LVDS-", 5);
}

// This runs in a short-lived child. A slow compositor cannot stall input or light.
static int apply(enum pose orientation)
{
    FILE *p = popen("timeout 3 wlr-randr", "r");
    if (!p)
        return 1;
    struct output current = {0}, selected = {0};
    char line[1024];
    int count = 0;
    for (;;) {
        bool end = !fgets(line, sizeof line, p);
        if (end || !isspace((unsigned char)line[0])) {
            if (current.name[0] && (orientation || current.enabled)) {
                if (!count || (!internal(selected.name) && internal(current.name)))
                    selected = current;
                count++;
            }
            if (end)
                break;
            current = (struct output){0};
            sscanf(line, "%255s", current.name);
        } else {
            char value[32];
            if (sscanf(line, " Enabled: %31s", value) == 1)
                current.enabled = !strcmp(value, "yes");
            if (sscanf(line, " Transform: %31s", value) == 1)
                snprintf(current.transform, sizeof current.transform, "%s", value);
        }
    }
    if (pclose(p) || !count || (count > 1 && !internal(selected.name)))
        return 1;
    const char *transform = orientation ? transforms[orientation] : selected.transform;
    if (orientation) {
        pid_t pid = fork();
        if (pid == 0) {
            execlp("timeout", "timeout", "4", "wlr-randr", "--output", selected.name, "--transform",
                   transform, NULL);
            _exit(127);
        }
        int status;
        if (pid < 0 || waitpid(pid, &status, 0) < 0 || status)
            return 1;
    }
    if (speaker[0]) {
        for (int i = NORMAL; i <= RIGHT; i++)
            if (!strcmp(transform, transforms[i])) {
                char text[64];
                snprintf(text, sizeof text, "%s\n", transform);
                atomic_text(speaker, text);
            }
    }
    return 0;
}

static int finished(sd_event_source *s, const siginfo_t *info, void *data)
{
    child = sd_event_source_unref(child);
    if (requested) {
        if (info->si_code == CLD_EXITED && !info->si_status) {
            applied = requested;
            last_apply = now();
            if (facing)
                disagreements = facing == applied ? 0 : disagreements + 1;
        } else
            retry_at = now() + 2;
    }
    rotation_update();
    return 0;
}

static void start_request(enum pose p)
{
    pid_t pid = fork();
    if (!pid) {
        sigset_t empty;
        sigemptyset(&empty);
        sigprocmask(SIG_SETMASK, &empty, NULL);
        _exit(apply(p));
    }
    if (pid > 0 && sd_event_add_child(loop, &child, pid, WEXITED, finished, NULL) >= 0) {
        requested = p;
        sd_event_source_set_child_process_own(child, 1);
    } else
        retry_at = now() + 2;
}

static int expire(sd_event_source *s, uint64_t usec, void *data)
{
    rotation_update();
    return 0;
}

void rotation_update(void)
{
    double t = now(), next = 0;
    if (!pending || applied == pending || access(lockfile, F_OK) == 0 || child) {
        samples = 0;
        facing = UNKNOWN;
    } else if (t < retry_at)
        next = retry_at;
    else {
        if (*accel)
            sample(number(accel, "in_accel_x_raw", NAN), number(accel, "in_accel_y_raw", NAN),
                   number(accel, "in_accel_z_raw", NAN), t);
        if (ready(t, false, turning(), disagreements < 3 ? facing : UNKNOWN)) {
            start_request(pending);
            if (!child)
                next = retry_at;
        } else
            next = *accel ? t + .1 : fmax(since + settle, last_apply + cooldown);
    }
    timer(&deadline, next, expire);
}

void rotation_observe(const char *value)
{
    enum pose p = pose(value);
    if (p && !pending && !*accel)
        discover_accel();
    observe(p, now());
    rotation_update();
}

void rotation_lost(void)
{
    rotation_observe(NULL);
    *accel = 0;
    disagreements = 0;
}

void rotation_init(void)
{
    settle = atof(env_or("ROTATE_SETTLE", ".4"));
    cooldown = atof(env_or("ROTATE_COOLDOWN", ".75"));
    join(lockfile, sizeof lockfile, config, "rotation-lock");
    if (!access("/sys/firmware/devicetree/base/sound-speaker-transport", F_OK)) {
        join(speaker, sizeof speaker, runtime, "omarchy-j120-speaker-transform");
        start_request(UNKNOWN);
    }
}

int replay_rotation(void)
{
    char buf[512], cmd[32], value[128];
    double t, x, y, z;
    int locked, moving;
    while (fgets(buf, sizeof buf, stdin)) {
        const char *out = "-";
        if (sscanf(buf, "%31s", cmd) != 1)
            return 2;
        if (!strcmp(cmd, "observe") && sscanf(buf, "%*s %lf %127s", &t, value) == 2)
            observe(pose(value), t);
        else if (!strcmp(cmd, "commit") && sscanf(buf, "%*s %lf %127s", &t, value) == 2) {
            applied = pose(value);
            last_apply = t;
        } else if (!strcmp(cmd, "ready") &&
                   sscanf(buf, "%*s %lf %d %d %127s", &t, &locked, &moving, value) == 4)
            out = ready(t, locked, moving, pose(value)) ? names[pending] : "-";
        else if (!strcmp(cmd, "matrix"))
            parse_matrix(buf + 7);
        else if (!strcmp(cmd, "sample") && sscanf(buf, "%*s %lf %lf %lf %lf", &t, &x, &y, &z) == 4)
            sample(x, y, z, t);
        else if (!strcmp(cmd, "judged") && sscanf(buf, "%*s %127s", value) == 1 && facing)
            disagreements = facing == pose(value) ? 0 : disagreements + 1;
        else if (!strcmp(cmd, "facing"))
            out = disagreements < 3 && facing ? names[facing] : "-";
        else if (!strcmp(cmd, "turning"))
            out = turning() ? "1" : "0";
        puts(out);
        fflush(stdout);
    }
    return 0;
}
