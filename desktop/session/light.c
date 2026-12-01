#include "session.h"
#include <ctype.h>
#include <fcntl.h>
#include <glob.h>
#include <stddef.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>

struct point {
    double lux, pct;
};
static const struct point defaults[] = {{0, 15},   {5, 25},   {20, 38},   {80, 58},
                                        {250, 78}, {700, 94}, {1500, 100}};
static struct point *curve;
static size_t points;
static const struct light_profile *profile;
static bool custom_timing;
static struct settings {
    double min_pct, max_pct, lux_scale, smooth_secs, smooth_up_secs, hysteresis, min_pct_step;
    double min_interval, min_interval_up, ramp_pct_per_s, override_secs, poll_hz;
    char backlight[256];
    bool enabled;
} cfg;
static char panel[256], panel_dir[PATH_MAX], sensor[PATH_MAX], status_file[PATH_MAX];
static int maximum, goal, last_written, ramp_from, moves;
static double ramp_start, ramp_secs, override_until, settle_until, next_iio, next_sample;
static double policy_due = INFINITY;
static double readings[8], level = NAN, latest = NAN, ref = NAN, fed, moved = -INFINITY;
static unsigned count;
static double ramp_from_nits, ramp_to_nits, fast_until;
static bool has_light, claimed, need_level, was_held, enabled;
static const char *hold, *source;
static sd_event_source *deadline;
static char last_status[1024];

static char *trim(char *s)
{
    while (isspace((unsigned char)*s))
        s++;
    size_t n = strlen(s);
    while (n && isspace((unsigned char)s[n - 1]))
        s[--n] = 0;
    return s;
}

static int compare_point(const void *a, const void *b)
{
    double x = ((const struct point *)a)->lux, y = ((const struct point *)b)->lux;
    return (x > y) - (x < y);
}

static void parse_curve(char *line)
{
    struct point *p = NULL;
    size_t n = 0;
    for (char *s; (s = strsep(&line, ",;"));) {
        char extra;
        double x, y;
        if (!*trim(s))
            continue;
        if (sscanf(s, " %lf : %lf %c", &x, &y, &extra) != 2 || !isfinite(x) || x < 0 || !isfinite(y))
            goto invalid;
        void *larger = realloc(p, (n + 1) * sizeof *p);
        if (!larger)
            goto invalid;
        p = larger;
        p[n++] = (struct point){x, y};
    }
    if (n < 2)
        goto invalid;
    qsort(p, n, sizeof *p, compare_point);
    for (size_t i = 1; i < n; i++)
        if (p[i].lux == p[i - 1].lux)
            goto invalid;
    free(curve);
    curve = p;
    points = n;
    return;
invalid:
    free(p);
}

static void setting(char *key, char *value)
{
    if (!strcmp(key, "enabled")) {
        cfg.enabled = !strcasecmp(value, "on") || !strcasecmp(value, "yes") || !strcasecmp(value, "true") ||
                      !strcmp(value, "1");
    } else if (!strcmp(key, "backlight"))
        snprintf(cfg.backlight, sizeof cfg.backlight, "%s", value);
    else if (!strcmp(key, "curve"))
        parse_curve(value);
    else {
        struct {
            const char *name;
            double *slot;
            bool timing;
        } keys[] = {
#define KEY(name) {#name, &cfg.name, false}
#define TIMING(name) {#name, &cfg.name, true}
            KEY(min_pct),
            KEY(max_pct),
            KEY(lux_scale),
            TIMING(smooth_secs),
            TIMING(smooth_up_secs),
            TIMING(hysteresis),
            TIMING(min_pct_step),
            TIMING(min_interval),
            TIMING(min_interval_up),
            TIMING(ramp_pct_per_s),
            KEY(override_secs),
            TIMING(poll_hz)
#undef TIMING
#undef KEY
        };
        char *end;
        double x = strtod(value, &end);
        if (*end || end == value || !isfinite(x))
            return;
        for (size_t i = 0; i < sizeof keys / sizeof *keys; i++)
            if (!strcmp(key, keys[i].name)) {
                *keys[i].slot = x;
                custom_timing |= keys[i].timing;
                return;
            }
    }
}

static void read_settings(const char *dir, const char *name, bool prefs)
{
    char path[PATH_MAX], *line = NULL;
    size_t capacity = 0;
    join(path, sizeof path, dir, name);
    FILE *f = fopen(path, "re");
    if (!f)
        return;
    while (getline(&line, &capacity, f) >= 0) {
        line[strcspn(line, "#")] = 0;
        char *eq = strchr(line, '=');
        if (!eq)
            continue;
        *eq++ = 0;
        char *key = trim(line), *value = trim(eq);
        if (!prefs)
            setting(key, value);
        else if (!strcmp(key, "auto_brightness")) {
            if (!strcmp(value, "on"))
                enabled = true;
            if (!strcmp(value, "off"))
                enabled = false;
        }
    }
    free(line);
    fclose(f);
}

void light_config(void)
{
    cfg = (struct settings){.min_pct = 5,
                            .max_pct = 100,
                            .lux_scale = 1,
                            .smooth_secs = 3,
                            .smooth_up_secs = .4,
                            .hysteresis = .20,
                            .min_pct_step = 2,
                            .min_interval = 2,
                            .min_interval_up = .25,
                            .ramp_pct_per_s = 40,
                            .override_secs = 30,
                            .poll_hz = 4};
    custom_timing = false;
    free(curve);
    curve = NULL;
    points = 0;
    read_settings(config, "als-brightness.conf", false);
    cfg.min_pct = fmin(100, fmax(0, cfg.min_pct));
    cfg.max_pct = fmin(100, fmax(cfg.min_pct, cfg.max_pct));
    enabled = cfg.enabled;
    read_settings(state, "display", true);
    enabled |= probe_light;
    if (profile) {
        count = 0;
        level = NAN;
        goal = 0;
        fast_until = 0;
    }
    ref = NAN;
    next_sample = 0;
}

static bool find_attr(char *out, size_t size, const char *dir, const char *pattern)
{
    char path[PATH_MAX];
    glob_t files = {0};
    join(path, sizeof path, dir, pattern);
    bool found = glob(path, 0, NULL, &files) == 0;
    if (found) {
        snprintf(out, size, "%s", files.gl_pathv[0]);
        *strrchr(out, '/') = 0;
    }
    globfree(&files);
    return found;
}

static void discover(void)
{
    const char *root = env_or("IPAD_ALS_BACKLIGHT_ROOT", "/sys/class/backlight");
    char dir[PATH_MAX] = "";
    if (cfg.backlight[0])
        join(dir, sizeof dir, root, cfg.backlight);
    else
        find_attr(dir, sizeof dir, root, "*/max_brightness");
    bool changed = strcmp(dir, panel_dir) != 0;
    if (changed) {
        snprintf(panel_dir, sizeof panel_dir, "%s", dir);
        snprintf(panel, sizeof panel, "%s", *dir ? strrchr(dir, '/') + 1 : "");
        last_written = goal = 0;
        ref = NAN;
    }
    static const struct light_profile *detected;
    int new_maximum = *dir ? number(dir, "max_brightness", 0) : 0;
    if (changed || new_maximum != maximum)
        detected = light_profile_find(panel, new_maximum);
    maximum = new_maximum;
    const struct light_profile *selected = curve ? NULL : detected;
    if (selected != profile) {
        fast_until = 0;
        profile = selected;
        count = 0;
        level = ref = NAN;
        last_written = goal = 0;
    }
    const char *iio = env_or("IPAD_ALS_IIO_ROOT", "/sys/bus/iio/devices");
    sensor[0] = 0;
    if (!find_attr(sensor, sizeof sensor, iio, "iio:device*/in_illuminance_input"))
        find_attr(sensor, sizeof sensor, iio, "iio:device*/in_illuminance_raw");
}

static double iio_lux(void)
{
    double x = number(sensor, "in_illuminance_input", NAN);
    if (isfinite(x))
        return x;
    return (number(sensor, "in_illuminance_raw", NAN) + number(sensor, "in_illuminance_offset", 0)) *
           number(sensor, "in_illuminance_scale", 1);
}

// Read only new bytes. Keep an incomplete FIFO line for the next arrival.
static double mock_lux(void)
{
    static int fd = -1;
    static char line[128];
    static size_t n;
    static bool overflow;
    struct stat st;
    if (fd < 0) {
        if (stat(mock_file, &st) < 0 && mkfifo(mock_file, 0600) < 0)
            return NAN;
        if (stat(mock_file, &st) < 0)
            return NAN;
        fd = open(mock_file, (S_ISFIFO(st.st_mode) ? O_RDWR : O_RDONLY) | O_NONBLOCK | O_CLOEXEC);
    }
    if (fd < 0 || fstat(fd, &st) < 0)
        return NAN;
    if (S_ISREG(st.st_mode) && lseek(fd, 0, SEEK_CUR) > st.st_size) {
        lseek(fd, 0, SEEK_SET);
        n = 0;
    }
    double result = latest;
    char data[4096];
    ssize_t got;
    while ((got = read(fd, data, sizeof data)) > 0) {
        for (ssize_t i = 0; i < got; i++) {
            if (data[i] == '\n') {
                line[n] = 0;
                line[strcspn(line, "#")] = 0;
                char *end;
                double x = strtod(line, &end);
                if (!overflow && end != line && !*trim(end) && isfinite(x))
                    result = x;
                n = 0;
                overflow = false;
            } else if (n < sizeof line - 1)
                line[n++] = data[i];
            else
                overflow = true;
        }
    }
    return result;
}

static bool power(const char *request, const char *want)
{
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    const char *path = env_or("IPAD_ALS_POWER_SOCKET", "/run/omarchy-powerd.sock");
    if (strlen(path) >= sizeof addr.sun_path)
        return false;
    strcpy(addr.sun_path, path);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return false;
    struct timeval limit = {.tv_usec = 500000};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof limit);
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &limit, sizeof limit);
    char reply[64] = {0};
    bool ok = connect(fd, (struct sockaddr *)&addr, sizeof addr) == 0 &&
              send(fd, request, strlen(request), MSG_NOSIGNAL) == (ssize_t)strlen(request);
    if (ok) {
        size_t used = 0;
        while (used < sizeof reply - 1 && !strchr(reply, '\n')) {
            ssize_t n = recv(fd, reply + used, sizeof reply - used - 1, 0);
            if (n <= 0)
                break;
            used += n;
        }
        ok = !strcmp(trim(reply), want);
    }
    close(fd);
    return ok;
}

static double target_pct(double lux)
{
    if (profile) {
        double pct = 100. * light_profile_target(profile, lux) / profile->maximum;
        return fmax(cfg.min_pct, fmin(cfg.max_pct, pct));
    }
    const struct point *p = curve ? curve : defaults;
    size_t n = curve ? points : sizeof defaults / sizeof *defaults;
    double pct = p[n - 1].pct;
    if (lux <= p[0].lux)
        pct = p[0].pct;
    else
        for (size_t i = 1; i < n; i++)
            if (lux <= p[i].lux) {
                double a = log1p(p[i - 1].lux), b = log1p(p[i].lux);
                pct = p[i - 1].pct + (p[i].pct - p[i - 1].pct) * (log1p(lux) - a) / (b - a);
                break;
            }
    return fmax(cfg.min_pct, fmin(cfg.max_pct, pct));
}

static bool panel_timing(void) { return profile && !custom_timing; }

static unsigned sample_window(void)
{
    if (!panel_timing())
        return 3;
    return fast_until ? 1 : profile->samples;
}

static double panel_interval(void) { return fast_until ? profile->fast_interval : profile->interval; }

static int compare_reading(const void *a, const void *b)
{
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

static bool needs_samples(double target)
{
    if (count < sample_window())
        return true;
    for (unsigned i = 0; i < count; i++)
        if (readings[i] != target)
            return true;
    return !panel_timing() && fabs(log1p(target) - level) > .001;
}

static void feed(double lux, double t)
{
    if (count >= sample_window()) {
        memmove(readings, readings + 1, (count - 1) * sizeof *readings);
        count--;
    }
    readings[count++] = fmax(0, lux);
    if (panel_timing()) {
        double sorted[sizeof readings / sizeof *readings];
        memcpy(sorted, readings, count * sizeof *readings);
        qsort(sorted, count, sizeof *sorted, compare_reading);
        level = log1p(sorted[count / 2]);
        return;
    }
    double a = readings[0], b = readings[1], c = readings[2];
    double med = count == 1 ? a : count == 2 ? (a + b) / 2 : fmax(fmin(a, b), fmin(fmax(a, b), c));
    double target = log1p(med), tau = target > level ? cfg.smooth_up_secs : cfg.smooth_secs;
    if (!isfinite(level) || tau <= 0)
        level = target;
    else
        level += (-expm1(-fmax(0, t - fed) / tau)) * (target - level);
    fed = t;
}

static double perceptual_delta(int from, int to)
{
    double a = light_profile_nits(profile, from), b = light_profile_nits(profile, to);
    return log(b / a) / log(profile->max_nits / profile->min_nits);
}

static double decide(double pct, double t, double *next)
{
    double goal_pct = target_pct(expm1(level));
    if (panel_timing()) {
        int raw = lrint(pct * maximum / 100), target = lrint(goal_pct * maximum / 100);
        int previous = goal ? goal : raw;
        if (!isnan(ref)) {
            if (level == ref || target == previous)
                return NAN;
            // CoreBrightness tests the previous accepted target, including during a fade.
            double delta = perceptual_delta(previous, target);
            bool near_max = delta > 0 && light_profile_nits(profile, target) >=
                profile->max_nits * pow(profile->max_nits / profile->min_nits, -.03);
            if (!near_max) {
                double up = fast_until ? profile->fast_threshold : profile->up_threshold;
                if (delta <= up && (fast_until || delta >= -profile->down_threshold))
                    return NAN;
                double lux = expm1(level), old_lux = expm1(ref);
                if (goal && lux > .85 * old_lux && lux < 1.15 * old_lux)
                    return NAN;
            }
        }
        ref = level;
        return target == raw && !goal ? NAN : goal_pct;
    }
    if (isnan(ref)) {
        if (fabs(goal_pct - pct) < 1) {
            ref = level;
            return NAN;
        }
    } else {
        if (fabs(level - ref) < log1p(cfg.hysteresis) || fabs(goal_pct - pct) < cfg.min_pct_step)
            return NAN;
        double due = moved + (goal_pct > pct ? cfg.min_interval_up : cfg.min_interval);
        if (t < due) {
            *next = fmin(*next, due);
            return NAN;
        }
    }
    ref = level;
    moved = t;
    return goal_pct;
}

static double perceived(int raw) { return pow((double)raw / maximum, 1. / 2.2); }

static void start_ramp(int raw, int target, double t)
{
    goal = target;
    ramp_from = raw;
    ramp_start = t;
    if (panel_timing()) {
        ramp_from_nits = light_profile_nits(profile, raw);
        ramp_to_nits = light_profile_nits(profile, target);
        double delta = log(ramp_to_nits / ramp_from_nits) / log(profile->max_nits / profile->min_nits);
        ramp_secs = light_profile_duration(profile, delta);
        if (fast_until)
            ramp_secs = delta >= profile->fast_large_delta ? profile->fast_secs : ramp_secs / 5;
        return;
    }
    ramp_secs = fmin(3, fmax(.3, 100 * fabs(perceived(goal) - perceived(raw)) / fmax(1, cfg.ramp_pct_per_s)));
}

static int ramp_value(double t)
{
    double f = fmax(0, (t - ramp_start) / ramp_secs);
    if (f >= 1)
        return goal;
    if (panel_timing()) {
        double nits = ramp_from_nits * pow(ramp_to_nits / ramp_from_nits, f);
        return light_profile_dac(profile, nits);
    }
    double p = perceived(ramp_from) + (perceived(goal) - perceived(ramp_from)) * f * f * (3 - 2 * f);
    return fmax(1, lrint(maximum * pow(p, 2.2)));
}

static void release_light(void)
{
    if (claimed)
        claim("ReleaseLight");
    claimed = false;
    need_level = true;
    latest = NAN;
}

void light_proxy(bool available)
{
    if (!available)
        release_light();
    has_light = available;
}

void light_changed(void)
{
    if (claimed)
        need_level = true;
}

static const char *json_number(double x, char buf[64])
{
    if (!isfinite(x))
        return "null";
    snprintf(buf, 64, "%.10g", x);
    return buf;
}

static void status(int raw, double t)
{
    char data[1024], text[1200], pct[64], lux[64], smoothed[64];
    // Kernel device names are used as one powerd protocol token and one JSON string.
    if (strpbrk(panel, "\"\\\r\n\t "))
        return;
    snprintf(data, sizeof data,
             "\"pid\":%d,\"source\":\"%s\",\"enabled\":%s,\"backlight\":\"%s\","
             "\"brightness_pct\":%s,\"lux\":%s,\"smoothed_lux\":%s,\"hold\":[%s],\"override_secs_left\":%.1f,"
             "\"moves\":%d",
             getpid(), source, enabled ? "true" : "false", panel,
             json_number(raw >= 0 && maximum > 0 ? nearbyint(1000. * raw / maximum) / 10 : NAN, pct),
             json_number(latest, lux), json_number(nearbyint(expm1(level) * 10) / 10, smoothed),
             hold ? hold : "", fmax(0, override_until - t), moves);
    if (strcmp(data, last_status)) {
        snprintf(text, sizeof text, "{%s,\"time\":%lld}\n", data, (long long)time(NULL));
        atomic_text(status_file, text);
        strcpy(last_status, data);
    }
}

static int expire(sd_event_source *s, uint64_t usec, void *data)
{
    light_update();
    return 0;
}

void light_update(void)
{
    double t = now(), next = INFINITY;
    // Discovery reads device metadata only. Every lux read below follows the live power check.
    if (!maximum)
        discover();
    int raw = maximum > 0 ? number(panel_dir, "brightness", -1) : -1;
    source = has_light && strcmp(light_source, "iio") ? "proxy" : "iio";
    hold = NULL;
    if (enabled && !(dry_light && (mock_file || getenv("IPAD_ALS_IIO_ROOT"))) && !power("als-state\n", "lit"))
        hold = "\"powerd\"";
    else if (enabled && raw <= 0)
        hold = "\"backlight\"";
    if (was_held && !hold && enabled) {
        settle_until = t + 1;
        if (panel_timing())
            fast_until = settle_until + profile->fast_window;
    }
    if (fast_until && t >= fast_until) {
        fast_until = 0;
        count = 0;
    }
    was_held = hold != NULL;
    if (!enabled || hold || t < settle_until) {
        release_light();
        if (panel_timing()) {
            count = 0;
            level = NAN;
            next_sample = next_iio = 0;
        }
        ref = NAN;
        goal = last_written = 0;
        if (enabled && !hold && t < settle_until)
            next = settle_until;
        goto done;
    }
    // A stable proxy sends no events. Refill the normal median when fast mode ends.
    if (fast_until)
        next = fast_until;
    if (last_written && abs(raw - last_written) > fmax(2, nearbyint(maximum * .01))) {
        override_until = t + cfg.override_secs;
        goal = 0;
        ref = NAN;
    }
    last_written = raw;
    if (!mock_file && !strcmp(source, "proxy")) {
        if (!claimed) {
            claimed = claim("ClaimLight");
            need_level = true;
            if (!claimed)
                next = t + 3; // A transient failure while the owner is present.
        }
        if (claimed && need_level) {
            char *unit = get_string("LightLevelUnit");
            double x;
            if (unit && !strcmp(unit, "lux") &&
                sd_bus_get_property_trivial(bus, PROXY, SENSOR_PATH, PROXY, "LightLevel", NULL, 'd', &x) >= 0)
                latest = isfinite(x) ? x : NAN;
            else
                latest = NAN;
            need_level = false;
            free(unit);
        }
    }
    if (mock_file) {
        source = "mock";
        latest = mock_lux();
        next = fmin(next, t + .2);
    } else if (!claimed && strcmp(light_source, "proxy") && sensor[0]) {
        source = "iio";
        if (t >= next_iio) {
            latest = iio_lux();
            next_iio = t + (panel_timing() ? panel_interval() : fmax(2, cfg.poll_hz > 0 ? 1 / cfg.poll_hz : 2));
        }
        next = fmin(next, next_iio);
    }
    if (t < override_until) {
        next = fmin(next, fmin(t + 1, override_until));
        goto done;
    }
    if (isfinite(latest)) {
        double target = fmax(0, latest * cfg.lux_scale);
        if (t >= next_sample) {
            bool first = panel_timing() && isnan(level);
            next_sample = t + (panel_timing() ? panel_interval() : 1 / fmax(.5, cfg.poll_hz));
            feed(target, t);
            policy_due = INFINITY;
            double pct = decide(100. * raw / maximum, t, &policy_due);
            if (isfinite(pct)) {
                start_ramp(raw, fmax(1, fmin(maximum, lrint(pct * maximum / 100))), t);
                if (first)
                    ramp_start = t - ramp_secs; // The first valid iOS sample applies immediately.
            }
            if (debug_light)
                fprintf(stderr, "lux %.1f smoothed %.1f target %.1f\n", latest, expm1(level), pct);
        }
        if (isfinite(policy_due))
            next = fmin(next, fmax(policy_due, next_sample));
        if (needs_samples(target))
            next = fmin(next, next_sample);
    }
    if (goal) {
        int value = ramp_value(t);
        if (value != raw) {
            char request[384];
            snprintf(request, sizeof request, "brightness %s %d %d\n", panel, value, raw);
            if (dry_light) {
                fprintf(stderr, "would set brightness %d of %d (dry run)\n", value, maximum);
                goal = 0;
            } else if (number(panel_dir, "brightness", -1) == raw && power(request, "ok")) {
                raw = last_written = value;
                moves++;
            } else
                goal = 0;
        }
        if (goal == raw)
            goal = 0;
        if (goal)
            next = fmin(next, t + 1. / 30);
    }
done:
    if (!light_only)
        status(raw, t);
    timer(&deadline, isfinite(next) ? next : 0, expire);
}

void light_init(void)
{
    join(status_file, sizeof status_file, runtime, "omarchy-auto-brightness.json");
    light_config();
    discover();
}

void light_rediscover(void)
{
    discover();
    light_update();
}

void light_cleanup(void)
{
    release_light();
    if (!light_only)
        unlink(status_file);
}

int replay_light(void)
{
    char buf[128];
    double x, t;
    light_config();
    discover();
    while (fgets(buf, sizeof buf, stdin)) {
        int raw, target;
        double result = NAN;
        if (sscanf(buf, "feed %lf %lf", &t, &x) == 2) {
            feed(x, t);
            result = expm1(level);
        } else if (sscanf(buf, "curve %lf", &x) == 1)
            result = target_pct(x);
        else if (sscanf(buf, "ref %lf %lf", &ref, &moved) == 2)
            result = ref;
        else if (sscanf(buf, "decide %lf %lf %lf", &t, &level, &x) == 3) {
            double next = INFINITY;
            result = decide(x, t, &next);
        } else if (sscanf(buf, "ramp %d %d %d", &maximum, &raw, &target) == 3) {
            start_ramp(raw, target, 0);
            result = ramp_secs;
        } else if (sscanf(buf, "step %lf", &t) == 1)
            result = ramp_value(t);
        printf("%.15g\n", result);
        fflush(stdout);
    }
    return 0;
}

bool light_listening(void) { return claimed; }
bool light_available(void)
{
    return maximum > 0 && (mock_file || (has_light && strcmp(light_source, "iio")) ||
                           (sensor[0] && strcmp(light_source, "proxy")));
}

void light_select_source(void)
{
    release_light();
    light_rediscover();
}

void light_owner_lost(void)
{
    // Claims went away with the D-Bus unique name.
    claimed = has_light = false;
    release_light();
}
