/* Power profiles daemon for Omarchy A.
 *
 * Implements the freedesktop PowerProfiles D-Bus API on both
 * org.freedesktop.UPower.PowerProfiles and net.hadess.PowerProfiles so the
 * Omarchy shell (Quickshell PowerProfiles, power panel, battery service,
 * powerprofilesctl) and standard Linux applications work without GLib or
 * Python.
 *
 * Each profile is modeled as a table of named runtime kernel knobs so custom
 * profiles can reuse the same apply path. Every knob is probed dynamically
 * and skipped cleanly when absent on a given board or kernel.
 */

#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE

#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/signalfd.h>
#include <sys/stat.h>
#include <systemd/sd-bus.h>
#include <time.h>
#include <unistd.h>

#define UPOWER_BUS   "org.freedesktop.UPower.PowerProfiles"
#define UPOWER_PATH  "/org/freedesktop/UPower/PowerProfiles"
#define UPOWER_IFACE "org.freedesktop.UPower.PowerProfiles"

#define HADESS_BUS   "net.hadess.PowerProfiles"
#define HADESS_PATH  "/net/hadess/PowerProfiles"
#define HADESS_IFACE "net.hadess.PowerProfiles"

#define OMARCHY_PATH  "/org/omarchy/PowerProfiles"
#define OMARCHY_IFACE "org.omarchy.PowerProfiles"

#define DAEMON_VERSION       "0.2"
#define DEFAULT_STATE_FILE   "/var/lib/omarchy-powerprofilesd/profile"
#define DEFAULT_CONFIG_FILE  "/var/lib/omarchy-powerprofilesd/overrides.conf"
#define DEFAULT_RUNTIME_FILE "/run/omarchy-powerprofilesd/gpu_autosuspend_initial_ms"
#define MAX_GPU_PM_DEVS      8
#define MAX_HOLDS            32
#define MAX_HOLDS_PER_SENDER 4
#define MAX_HOLD_STR         256
#define MAX_ASPM_POLICIES    8

enum profile_id {
	PROFILE_POWER_SAVER = 0,
	PROFILE_BALANCED    = 1,
	PROFILE_PERFORMANCE = 2,
	PROFILE_COUNT       = 3,
};

struct profile_knobs {
	const char *name;
	char pcie_aspm[32];
	unsigned int cpu_rate_limit_us;
	unsigned int rt_uclamp_min;
	unsigned int gpu_poll_ms;
	unsigned int gpu_upthreshold;
	unsigned int gpu_downdifferential;
	unsigned int gpu_autosuspend_ms; /* 0 = boot default ceiling when !gpu_autosuspend_custom */
	bool gpu_autosuspend_custom;
	char accel_hz[16];
	bool media_refresh_30hz;
};

static const struct profile_knobs DEFAULT_PROFILES[PROFILE_COUNT] = {
	[PROFILE_POWER_SAVER] = {
		.name                 = "power-saver",
		.pcie_aspm            = "powersupersave",
		.cpu_rate_limit_us    = 10000,
		.rt_uclamp_min        = 0,
		.gpu_poll_ms          = 100,
		.gpu_upthreshold      = 85,
		.gpu_downdifferential = 20,
		.gpu_autosuspend_ms   = 2000,
		.accel_hz             = "2",
		.media_refresh_30hz   = true,
	},
	[PROFILE_BALANCED] = {
		.name                 = "balanced",
		.pcie_aspm            = "powersave",
		.cpu_rate_limit_us    = 4000,
		.rt_uclamp_min        = 1024,
		.gpu_poll_ms          = 50,
		.gpu_upthreshold      = 75,
		.gpu_downdifferential = 15,
		.gpu_autosuspend_ms   = 3000,
		.accel_hz             = "10",
		.media_refresh_30hz   = false,
	},
	[PROFILE_PERFORMANCE] = {
		.name                 = "performance",
		.pcie_aspm            = "default",
		.cpu_rate_limit_us    = 500,
		.rt_uclamp_min        = 1024,
		.gpu_poll_ms          = 20,
		.gpu_upthreshold      = 40,
		.gpu_downdifferential = 10,
		.gpu_autosuspend_ms   = 0,
		.accel_hz             = "10",
		.media_refresh_30hz   = false,
	},
};

struct profile_hold {
	bool active;
	uint32_t cookie;
	enum profile_id profile;
	char *reason;
	char *app_id;
	char *sender;
};

struct gpu_pm_ceiling {
	char key[PATH_MAX];
	unsigned int initial_ms;
};

struct daemon {
	sd_bus *bus;
	sd_bus_slot *slot_upower;
	sd_bus_slot *slot_hadess;
	sd_bus_slot *slot_omarchy;
	sd_bus_slot *slot_owner;
	const char *sysroot;
	const char *state_file;
	const char *config_file;
	const char *runtime_file;
	bool gpu_pm_loaded;
	bool gpu_autosuspend_has_live;
	unsigned int gpu_autosuspend_initial_ms;
	bool initialized;
	struct gpu_pm_ceiling gpu_pm_ceilings[MAX_GPU_PM_DEVS];
	size_t gpu_pm_ceiling_count;
	enum profile_id user_profile;
	enum profile_id effective_profile;
	struct profile_knobs profiles[PROFILE_COUNT];
	char aspm_policies[MAX_ASPM_POLICIES][32];
	size_t aspm_count;
	struct profile_hold holds[MAX_HOLDS];
	uint32_t next_cookie;
};

static int parse_profile_name(const char *name, enum profile_id *out)
{
	if (!name)
		return -EINVAL;
	for (int i = 0; i < PROFILE_COUNT; i++) {
		if (strcmp(name, DEFAULT_PROFILES[i].name) == 0) {
			*out = (enum profile_id)i;
			return 0;
		}
	}
	return -EINVAL;
}

static int write_sys_value(const char *path, const char *value)
{
	int fd = open(path, O_WRONLY | O_TRUNC | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0)
		return -errno;

	size_t len = strlen(value);
	ssize_t n = write(fd, value, len);
	int err = (n < 0) ? -errno : ((size_t)n == len ? 0 : -EIO);
	close(fd);
	return err;
}

static void write_sys_optional(const char *path, const char *value)
{
	int r = write_sys_value(path, value);
	if (r == 0 || r == -ENOENT || r == -ENOTDIR || r == -EROFS ||
	    r == -EPERM || r == -EACCES || r == -ENODEV || r == -EINVAL)
		return;
	fprintf(stderr, "omarchy-powerprofilesd: write %s=%s failed: %s\n",
		path, value, strerror(-r));
}

static int read_small_file(const char *path, char *buf, size_t cap)
{
	if (cap == 0)
		return -EINVAL;
	int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0)
		return -errno;
	ssize_t n = read(fd, buf, cap - 1);
	int err = (n < 0) ? (errno ? -errno : -EIO) : 0;
	close(fd);
	if (n < 0)
		return err;
	buf[n] = '\0';
	while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r' ||
			 buf[n - 1] == ' ' || buf[n - 1] == '\t'))
		buf[--n] = '\0';
	return 0;
}

static void apply_devfreq_thresholds(const char *dir,
				     unsigned int upthreshold,
				     unsigned int downdifferential)
{
	char up_path[PATH_MAX], down_path[PATH_MAX];
	char up_val[32], down_val[32];

	if (snprintf(up_path, sizeof(up_path), "%s/upthreshold", dir) >= (int)sizeof(up_path) ||
	    snprintf(down_path, sizeof(down_path), "%s/downdifferential", dir) >= (int)sizeof(down_path))
		return;
	snprintf(up_val, sizeof(up_val), "%u\n", upthreshold);
	snprintf(down_val, sizeof(down_val), "%u\n", downdifferential);

	/* When lowering upthreshold below the current downdifferential, the
	 * kernel requires downdifferential to be lowered first; when raising
	 * downdifferential above the current upthreshold, upthreshold goes first.
	 */
	int r = write_sys_value(up_path, up_val);
	if (r == -EINVAL) {
		write_sys_optional(down_path, down_val);
		write_sys_optional(up_path, up_val);
	} else if (r == 0) {
		write_sys_optional(down_path, down_val);
	}
}

static bool is_gpu_devfreq(const char *dir)
{
	char drm_pat[PATH_MAX];
	glob_t g;

	/* Require a DRM render node (renderD*) so display-only KMS cards are skipped. */
	if (snprintf(drm_pat, sizeof(drm_pat), "%s/device/drm/renderD*", dir) < (int)sizeof(drm_pat)) {
		memset(&g, 0, sizeof(g));
		bool has_render = (glob(drm_pat, GLOB_NOSORT, NULL, &g) == 0 && g.gl_pathc > 0);
		globfree(&g);
		if (has_render)
			return true;
	}

	const char *base = strrchr(dir, '/');
	base = base ? base + 1 : dir;

	static const char *const gpu_tokens[] = {
		"gpu", "pvr", "agx", "mali", "kgsl", "g3d", "sgx", NULL
	};
	char lower[128];
	size_t i;
	for (i = 0; i < sizeof(lower) - 1 && base[i]; i++) {
		unsigned char c = (unsigned char)base[i];
		lower[i] = (c >= 'A' && c <= 'Z') ? (char)(c + ('a' - 'A')) : (char)c;
	}
	lower[i] = '\0';

	for (size_t t = 0; gpu_tokens[t]; t++) {
		if (strstr(lower, gpu_tokens[t]) != NULL)
			return true;
	}
	return false;
}

static void save_profile(const struct daemon *d, enum profile_id id)
{
	if (!d->state_file || !d->state_file[0])
		return;

	char tmp_path[PATH_MAX];
	if (snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", d->state_file) >= (int)sizeof(tmp_path))
		return;

	int fd = open(tmp_path, O_CREAT | O_WRONLY | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0644);
	if (fd < 0)
		return;

	char val[32];
	int len = snprintf(val, sizeof(val), "%s\n", DEFAULT_PROFILES[id].name);
	ssize_t n = (len > 0) ? write(fd, val, (size_t)len) : -1;
	int close_rc = close(fd);
	if (n == len && close_rc == 0) {
		if (rename(tmp_path, d->state_file) < 0)
			unlink(tmp_path);
	} else {
		unlink(tmp_path);
	}
}

static bool load_saved_profile(const struct daemon *d, enum profile_id *out)
{
	if (!d->state_file || !d->state_file[0])
		return false;

	char buf[64];
	if (read_small_file(d->state_file, buf, sizeof(buf)) < 0)
		return false;
	return parse_profile_name(buf, out) == 0;
}

static bool parse_nonneg_ms(const char *s, unsigned int *out)
{
	if (!s || !s[0] || s[0] == '-' || s[0] == '+')
		return false;
	char *end = NULL;
	errno = 0;
	unsigned long v = strtoul(s, &end, 10);
	if (errno != 0 || !end || *end != '\0' || v > 3600000UL)
		return false;
	*out = (unsigned int)v;
	return true;
}

static size_t find_gpu_autosuspend_paths(const struct daemon *d,
					 char paths[][PATH_MAX], size_t max_paths)
{
	const char *root = d->sysroot ? d->sysroot : "";
	dev_t seen_dev[MAX_GPU_PM_DEVS];
	ino_t seen_ino[MAX_GPU_PM_DEVS];
	size_t count = 0;
	char pat[PATH_MAX];
	glob_t g;

	if (max_paths > MAX_GPU_PM_DEVS)
		max_paths = MAX_GPU_PM_DEVS;

	/* 1. Render-capable DRM nodes (skips display-only KMS cards). */
	if (snprintf(pat, sizeof(pat), "%s/sys/class/drm/renderD*/device/power/autosuspend_delay_ms",
		     root) < (int)sizeof(pat)) {
		memset(&g, 0, sizeof(g));
		if (glob(pat, GLOB_NOSORT, NULL, &g) == 0) {
			for (size_t i = 0; i < g.gl_pathc && count < max_paths; i++) {
				struct stat st;
				if (stat(g.gl_pathv[i], &st) != 0 || !S_ISREG(st.st_mode))
					continue;
				bool dup = false;
				for (size_t j = 0; j < count; j++) {
					if (seen_dev[j] == st.st_dev && seen_ino[j] == st.st_ino) {
						dup = true;
						break;
					}
				}
				if (dup)
					continue;
				if (snprintf(paths[count], PATH_MAX, "%s", g.gl_pathv[i]) >= PATH_MAX)
					continue;
				seen_dev[count] = st.st_dev;
				seen_ino[count] = st.st_ino;
				count++;
			}
		}
		globfree(&g);
	}

	/* 2. GPU devfreq devices (deduplicated against renderD* via dev/ino). */
	if (count < max_paths &&
	    snprintf(pat, sizeof(pat), "%s/sys/class/devfreq/*", root) < (int)sizeof(pat)) {
		memset(&g, 0, sizeof(g));
		if (glob(pat, GLOB_NOSORT, NULL, &g) == 0) {
			for (size_t i = 0; i < g.gl_pathc && count < max_paths; i++) {
				if (!is_gpu_devfreq(g.gl_pathv[i]))
					continue;
				char cand[PATH_MAX];
				if (snprintf(cand, sizeof(cand), "%s/device/power/autosuspend_delay_ms",
					     g.gl_pathv[i]) >= (int)sizeof(cand))
					continue;
				struct stat st;
				if (stat(cand, &st) != 0 || !S_ISREG(st.st_mode))
					continue;
				bool dup = false;
				for (size_t j = 0; j < count; j++) {
					if (seen_dev[j] == st.st_dev && seen_ino[j] == st.st_ino) {
						dup = true;
						break;
					}
				}
				if (dup)
					continue;
				snprintf(paths[count], PATH_MAX, "%s", cand);
				seen_dev[count] = st.st_dev;
				seen_ino[count] = st.st_ino;
				count++;
			}
		}
		globfree(&g);
	}

	return count;
}

static void gpu_pm_device_key(const char *path, char *key, size_t cap)
{
	char resolved[PATH_MAX];
	const char *src = (realpath(path, resolved) != NULL) ? resolved : path;
	size_t n = strnlen(src, cap - 1);
	memcpy(key, src, n);
	key[n] = '\0';
}

static void load_gpu_pm_ceilings(struct daemon *d)
{
	if (d->gpu_pm_loaded)
		return;
	d->gpu_pm_loaded = true;
	if (!d->runtime_file || !d->runtime_file[0])
		return;

	int fd = open(d->runtime_file, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0)
		return;
	FILE *f = fdopen(fd, "r");
	if (!f) {
		close(fd);
		return;
	}

	char line[PATH_MAX + 32];
	while (d->gpu_pm_ceiling_count < MAX_GPU_PM_DEVS && fgets(line, sizeof(line), f)) {
		size_t len = strlen(line);
		while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r'))
			line[--len] = '\0';
		char *eq = strrchr(line, '=');
		if (!eq || eq == line)
			continue;
		*eq = '\0';
		unsigned int ms = 0;
		if (!parse_nonneg_ms(eq + 1, &ms))
			continue;
		struct gpu_pm_ceiling *c = &d->gpu_pm_ceilings[d->gpu_pm_ceiling_count];
		if (snprintf(c->key, sizeof(c->key), "%s", line) >= (int)sizeof(c->key))
			continue;
		c->initial_ms = ms;
		d->gpu_pm_ceiling_count++;
	}
	fclose(f);
}

static bool save_gpu_pm_ceilings(const struct daemon *d)
{
	if (!d->runtime_file || !d->runtime_file[0])
		return true;

	char tmp_path[PATH_MAX];
	if (snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", d->runtime_file) >= (int)sizeof(tmp_path))
		return false;

	int fd = open(tmp_path, O_CREAT | O_WRONLY | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0644);
	if (fd < 0)
		return false;
	FILE *f = fdopen(fd, "w");
	if (!f) {
		close(fd);
		unlink(tmp_path);
		return false;
	}

	bool ok = true;
	for (size_t i = 0; i < d->gpu_pm_ceiling_count; i++) {
		if (fprintf(f, "%s=%u\n", d->gpu_pm_ceilings[i].key,
			    d->gpu_pm_ceilings[i].initial_ms) < 0)
			ok = false;
	}
	if (fclose(f) != 0)
		ok = false;
	if (!ok || rename(tmp_path, d->runtime_file) < 0) {
		unlink(tmp_path);
		return false;
	}
	return true;
}

static bool ensure_gpu_pm_ceiling(struct daemon *d, const char *path,
				  unsigned int *initial_out, bool *is_new_out)
{
	load_gpu_pm_ceilings(d);
	if (is_new_out)
		*is_new_out = false;

	char key[PATH_MAX];
	gpu_pm_device_key(path, key, sizeof(key));

	for (size_t i = 0; i < d->gpu_pm_ceiling_count; i++) {
		if (strcmp(d->gpu_pm_ceilings[i].key, key) == 0) {
			*initial_out = d->gpu_pm_ceilings[i].initial_ms;
			return true;
		}
	}

	if (d->gpu_pm_ceiling_count >= MAX_GPU_PM_DEVS)
		return false;

	char buf[64];
	unsigned int val = 0;
	if (read_small_file(path, buf, sizeof(buf)) != 0 || !parse_nonneg_ms(buf, &val))
		return false;

	struct gpu_pm_ceiling *c = &d->gpu_pm_ceilings[d->gpu_pm_ceiling_count];
	snprintf(c->key, sizeof(c->key), "%s", key);
	c->initial_ms = val;
	d->gpu_pm_ceiling_count++;

	/* Do not lower a GPU's delay unless its boot ceiling was safely recorded. */
	if (!save_gpu_pm_ceilings(d)) {
		d->gpu_pm_ceiling_count--;
		return false;
	}

	*initial_out = val;
	if (is_new_out)
		*is_new_out = true;
	return true;
}

static unsigned int default_gpu_autosuspend_ms(const struct daemon *d, enum profile_id id)
{
	if (!d->gpu_autosuspend_has_live)
		return 0;
	unsigned int initial = d->gpu_autosuspend_initial_ms;
	unsigned int cap = DEFAULT_PROFILES[id].gpu_autosuspend_ms;
	return (cap == 0 || cap > initial) ? initial : cap;
}

static unsigned int effective_gpu_autosuspend_ms(const struct daemon *d, enum profile_id id)
{
	if (!d->gpu_autosuspend_has_live)
		return 0;
	if (d->profiles[id].gpu_autosuspend_custom)
		return d->profiles[id].gpu_autosuspend_ms;
	return default_gpu_autosuspend_ms(d, id);
}

static void apply_gpu_autosuspend(struct daemon *d, const struct profile_knobs *k)
{
	char paths[MAX_GPU_PM_DEVS][PATH_MAX];
	size_t n = find_gpu_autosuspend_paths(d, paths, MAX_GPU_PM_DEVS);
	char cur[64], val[32];
	for (size_t i = 0; i < n; i++) {
		unsigned int cur_ms = 0, dev_initial = 0;
		/* Never enable autosuspend on a device whose driver disabled it (-1). */
		if (read_small_file(paths[i], cur, sizeof(cur)) != 0 ||
		    !parse_nonneg_ms(cur, &cur_ms))
			continue;
		if (!ensure_gpu_pm_ceiling(d, paths[i], &dev_initial, NULL))
			continue;
		unsigned int target = k->gpu_autosuspend_custom
			? k->gpu_autosuspend_ms
			: ((k->gpu_autosuspend_ms == 0 || k->gpu_autosuspend_ms > dev_initial)
			   ? dev_initial : k->gpu_autosuspend_ms);
		snprintf(val, sizeof(val), "%u\n", target);
		write_sys_optional(paths[i], val);
	}
}

static void apply_pcie_aspm(const struct daemon *d, const struct profile_knobs *k)
{
	char path[PATH_MAX], val[64];
	const char *root = d->sysroot ? d->sysroot : "";

	if (k->pcie_aspm[0] &&
	    snprintf(path, sizeof(path), "%s/sys/module/pcie_aspm/parameters/policy", root) < (int)sizeof(path)) {
		snprintf(val, sizeof(val), "%s\n", k->pcie_aspm);
		write_sys_optional(path, val);
	}
}

static void apply_rt_uclamp(const struct daemon *d, const struct profile_knobs *k)
{
	char path[PATH_MAX], val[64];
	const char *root = d->sysroot ? d->sysroot : "";

	if (snprintf(path, sizeof(path), "%s/proc/sys/kernel/sched_util_clamp_min_rt_default", root) < (int)sizeof(path)) {
		snprintf(val, sizeof(val), "%u\n", k->rt_uclamp_min);
		write_sys_optional(path, val);
	}
}

static void apply_cpu_rate_limit(const struct daemon *d, const struct profile_knobs *k)
{
	char path[PATH_MAX], val[64];
	const char *root = d->sysroot ? d->sysroot : "";
	glob_t g;

	if (snprintf(path, sizeof(path), "%s/sys/devices/system/cpu/cpufreq/policy*/schedutil/rate_limit_us", root) < (int)sizeof(path)) {
		memset(&g, 0, sizeof(g));
		if (glob(path, GLOB_NOSORT, NULL, &g) == 0) {
			snprintf(val, sizeof(val), "%u\n", k->cpu_rate_limit_us);
			for (size_t i = 0; i < g.gl_pathc; i++)
				write_sys_optional(g.gl_pathv[i], val);
		}
		globfree(&g);
	}
}

static void apply_gpu_devfreq(const struct daemon *d, const struct profile_knobs *k,
			      bool write_poll, bool write_thresholds)
{
	char path[PATH_MAX], val[64];
	const char *root = d->sysroot ? d->sysroot : "";
	glob_t g;

	if (snprintf(path, sizeof(path), "%s/sys/class/devfreq/*", root) < (int)sizeof(path)) {
		memset(&g, 0, sizeof(g));
		if (glob(path, GLOB_NOSORT, NULL, &g) == 0) {
			for (size_t i = 0; i < g.gl_pathc; i++) {
				if (!is_gpu_devfreq(g.gl_pathv[i]))
					continue;
				if (write_poll) {
					char poll_path[PATH_MAX];
					if (snprintf(poll_path, sizeof(poll_path), "%s/polling_interval",
						     g.gl_pathv[i]) < (int)sizeof(poll_path)) {
						snprintf(val, sizeof(val), "%u\n", k->gpu_poll_ms);
						write_sys_optional(poll_path, val);
					}
				}
				if (write_thresholds) {
					apply_devfreq_thresholds(g.gl_pathv[i],
								 k->gpu_upthreshold,
								 k->gpu_downdifferential);
				}
			}
		}
		globfree(&g);
	}
}

static void apply_accel_hz(const struct daemon *d, const struct profile_knobs *k)
{
	char path[PATH_MAX], val[64];
	const char *root = d->sysroot ? d->sysroot : "";
	glob_t g;

	if (k->accel_hz[0] &&
	    snprintf(path, sizeof(path), "%s/sys/bus/iio/devices/iio:device*", root) < (int)sizeof(path)) {
		memset(&g, 0, sizeof(g));
		if (glob(path, GLOB_NOSORT, NULL, &g) == 0) {
			for (size_t i = 0; i < g.gl_pathc; i++) {
				char name_path[PATH_MAX], freq_path[PATH_MAX], name[64];
				if (snprintf(name_path, sizeof(name_path), "%s/name", g.gl_pathv[i]) >= (int)sizeof(name_path))
					continue;
				if (read_small_file(name_path, name, sizeof(name)) < 0)
					continue;
				size_t nlen = strlen(name);
				bool is_accel = (strcmp(name, "apple-aop-accel") == 0) ||
						(nlen >= 6 && strcmp(name + nlen - 6, "-accel") == 0);
				if (!is_accel)
					continue;
				if (snprintf(freq_path, sizeof(freq_path), "%s/sampling_frequency",
					     g.gl_pathv[i]) < (int)sizeof(freq_path)) {
					snprintf(val, sizeof(val), "%s\n", k->accel_hz);
					write_sys_optional(freq_path, val);
				}
			}
		}
		globfree(&g);
	}
}

static void apply_knobs(struct daemon *d, const struct profile_knobs *k)
{
	apply_pcie_aspm(d, k);
	apply_rt_uclamp(d, k);
	apply_cpu_rate_limit(d, k);
	apply_gpu_devfreq(d, k, true, true);
	apply_gpu_autosuspend(d, k);
	apply_accel_hz(d, k);
}

static void apply_single_knob(struct daemon *d, const struct profile_knobs *k, const char *key)
{
	if (strcmp(key, "pcie_aspm") == 0)
		apply_pcie_aspm(d, k);
	else if (strcmp(key, "rt_uclamp_min") == 0)
		apply_rt_uclamp(d, k);
	else if (strcmp(key, "cpu_rate_limit_us") == 0)
		apply_cpu_rate_limit(d, k);
	else if (strcmp(key, "gpu_poll_ms") == 0)
		apply_gpu_devfreq(d, k, true, false);
	else if (strcmp(key, "gpu_upthreshold") == 0 || strcmp(key, "gpu_downdifferential") == 0)
		apply_gpu_devfreq(d, k, false, true);
	else if (strcmp(key, "gpu_autosuspend_ms") == 0)
		apply_gpu_autosuspend(d, k);
	else if (strcmp(key, "accel_hz") == 0)
		apply_accel_hz(d, k);
}

static enum profile_id compute_effective_profile(const struct daemon *d)
{
	bool has_saver = false;
	bool has_perf = false;

	for (int i = 0; i < MAX_HOLDS; i++) {
		if (!d->holds[i].active)
			continue;
		if (d->holds[i].profile == PROFILE_POWER_SAVER)
			has_saver = true;
		else if (d->holds[i].profile == PROFILE_PERFORMANCE)
			has_perf = true;
	}
	if (has_saver)
		return PROFILE_POWER_SAVER;
	if (has_perf)
		return PROFILE_PERFORMANCE;
	return d->user_profile;
}

static void emit_props_changed(struct daemon *d, bool profile_changed, bool holds_changed)
{
	if (!d->bus)
		return;
	if (profile_changed && holds_changed) {
		sd_bus_emit_properties_changed(d->bus, UPOWER_PATH, UPOWER_IFACE,
					       "ActiveProfile", "ActiveProfileHolds", NULL);
		sd_bus_emit_properties_changed(d->bus, HADESS_PATH, HADESS_IFACE,
					       "ActiveProfile", "ActiveProfileHolds", NULL);
	} else if (profile_changed) {
		sd_bus_emit_properties_changed(d->bus, UPOWER_PATH, UPOWER_IFACE,
					       "ActiveProfile", NULL);
		sd_bus_emit_properties_changed(d->bus, HADESS_PATH, HADESS_IFACE,
					       "ActiveProfile", NULL);
	} else if (holds_changed) {
		sd_bus_emit_properties_changed(d->bus, UPOWER_PATH, UPOWER_IFACE,
					       "ActiveProfileHolds", NULL);
		sd_bus_emit_properties_changed(d->bus, HADESS_PATH, HADESS_IFACE,
					       "ActiveProfileHolds", NULL);
	}
}

static void clear_hold_slot(struct profile_hold *h)
{
	free(h->reason);
	free(h->app_id);
	free(h->sender);
	memset(h, 0, sizeof(*h));
}

static void release_all_holds(struct daemon *d, bool emit_signals)
{
	for (int i = 0; i < MAX_HOLDS; i++) {
		if (!d->holds[i].active)
			continue;
		uint32_t cookie = d->holds[i].cookie;
		clear_hold_slot(&d->holds[i]);
		if (emit_signals && d->bus) {
			sd_bus_emit_signal(d->bus, UPOWER_PATH, UPOWER_IFACE,
					   "ProfileReleased", "u", cookie);
			sd_bus_emit_signal(d->bus, HADESS_PATH, HADESS_IFACE,
					   "ProfileReleased", "u", cookie);
		}
	}
}

static void sync_profile(struct daemon *d, bool holds_changed)
{
	enum profile_id next = compute_effective_profile(d);
	bool profile_changed = (next != d->effective_profile);

	if (profile_changed) {
		d->effective_profile = next;
		apply_knobs(d, &d->profiles[next]);
	}
	emit_props_changed(d, profile_changed, holds_changed);
}

/* ---- D-Bus properties ---- */

static int prop_get_active_profile(sd_bus *bus, const char *path, const char *iface,
				   const char *prop, sd_bus_message *reply,
				   void *userdata, sd_bus_error *err)
{
	struct daemon *d = userdata;
	(void)bus; (void)path; (void)iface; (void)prop; (void)err;
	return sd_bus_message_append(reply, "s", DEFAULT_PROFILES[d->effective_profile].name);
}

static int prop_set_active_profile(sd_bus *bus, const char *path, const char *iface,
				   const char *prop, sd_bus_message *value,
				   void *userdata, sd_bus_error *err)
{
	struct daemon *d = userdata;
	const char *name = NULL;
	enum profile_id id;
	int r;
	(void)bus; (void)path; (void)iface; (void)prop;

	r = sd_bus_message_read(value, "s", &name);
	if (r < 0)
		return r;
	if (parse_profile_name(name, &id) < 0)
		return sd_bus_error_setf(err, SD_BUS_ERROR_INVALID_ARGS,
					 "Invalid profile: %s", name ? name : "");

	bool had_holds = false;
	for (int i = 0; i < MAX_HOLDS; i++) {
		if (d->holds[i].active) {
			had_holds = true;
			break;
		}
	}
	if (had_holds)
		release_all_holds(d, true);

	d->user_profile = id;
	enum profile_id prev = d->effective_profile;
	d->effective_profile = id;
	save_profile(d, id);
	apply_knobs(d, &d->profiles[id]);
	emit_props_changed(d, prev != id, had_holds);
	return 0;
}

static int prop_get_empty_str(sd_bus *bus, const char *path, const char *iface,
			      const char *prop, sd_bus_message *reply,
			      void *userdata, sd_bus_error *err)
{
	(void)bus; (void)path; (void)iface; (void)prop; (void)userdata; (void)err;
	return sd_bus_message_append(reply, "s", "");
}

static int prop_get_version(sd_bus *bus, const char *path, const char *iface,
			    const char *prop, sd_bus_message *reply,
			    void *userdata, sd_bus_error *err)
{
	(void)bus; (void)path; (void)iface; (void)prop; (void)userdata; (void)err;
	return sd_bus_message_append(reply, "s", DAEMON_VERSION);
}

static int prop_get_actions(sd_bus *bus, const char *path, const char *iface,
			    const char *prop, sd_bus_message *reply,
			    void *userdata, sd_bus_error *err)
{
	(void)bus; (void)path; (void)iface; (void)prop; (void)userdata; (void)err;
	return sd_bus_message_append(reply, "as", 0);
}

static int append_dict_str(sd_bus_message *m, const char *key, const char *val)
{
	int r = sd_bus_message_open_container(m, 'e', "sv");
	if (r < 0)
		return r;
	r = sd_bus_message_append(m, "s", key);
	if (r < 0)
		return r;
	r = sd_bus_message_open_container(m, 'v', "s");
	if (r < 0)
		return r;
	r = sd_bus_message_append(m, "s", val);
	if (r < 0)
		return r;
	r = sd_bus_message_close_container(m);
	if (r < 0)
		return r;
	return sd_bus_message_close_container(m);
}

static int prop_get_profiles(sd_bus *bus, const char *path, const char *iface,
			     const char *prop, sd_bus_message *reply,
			     void *userdata, sd_bus_error *err)
{
	int r;
	(void)bus; (void)path; (void)iface; (void)prop; (void)userdata; (void)err;

	r = sd_bus_message_open_container(reply, 'a', "a{sv}");
	if (r < 0)
		return r;
	for (int i = 0; i < PROFILE_COUNT; i++) {
		r = sd_bus_message_open_container(reply, 'a', "{sv}");
		if (r < 0)
			return r;
		r = append_dict_str(reply, "Profile", DEFAULT_PROFILES[i].name);
		if (r < 0)
			return r;
		r = append_dict_str(reply, "Driver", "omarchy");
		if (r < 0)
			return r;
		r = append_dict_str(reply, "CpuDriver", "omarchy");
		if (r < 0)
			return r;
		r = sd_bus_message_close_container(reply);
		if (r < 0)
			return r;
	}
	return sd_bus_message_close_container(reply);
}

static int prop_get_holds(sd_bus *bus, const char *path, const char *iface,
			  const char *prop, sd_bus_message *reply,
			  void *userdata, sd_bus_error *err)
{
	struct daemon *d = userdata;
	int r;
	(void)bus; (void)path; (void)iface; (void)prop; (void)err;

	r = sd_bus_message_open_container(reply, 'a', "a{sv}");
	if (r < 0)
		return r;
	for (int i = 0; i < MAX_HOLDS; i++) {
		if (!d->holds[i].active)
			continue;
		r = sd_bus_message_open_container(reply, 'a', "{sv}");
		if (r < 0)
			return r;
		r = append_dict_str(reply, "ApplicationId", d->holds[i].app_id);
		if (r < 0)
			return r;
		r = append_dict_str(reply, "Profile", DEFAULT_PROFILES[d->holds[i].profile].name);
		if (r < 0)
			return r;
		r = append_dict_str(reply, "Reason", d->holds[i].reason);
		if (r < 0)
			return r;
		r = sd_bus_message_close_container(reply);
		if (r < 0)
			return r;
	}
	return sd_bus_message_close_container(reply);
}

/* ---- D-Bus methods ---- */

static int method_hold_profile(sd_bus_message *m, void *userdata, sd_bus_error *err)
{
	struct daemon *d = userdata;
	const char *profile = NULL, *reason = NULL, *app_id = NULL;
	const char *sender = sd_bus_message_get_sender(m);
	enum profile_id id;
	int r;

	r = sd_bus_message_read(m, "sss", &profile, &reason, &app_id);
	if (r < 0)
		return r;
	if (parse_profile_name(profile, &id) < 0 || id == PROFILE_BALANCED)
		return sd_bus_error_setf(err, SD_BUS_ERROR_INVALID_ARGS,
					 "Only 'power-saver' and 'performance' can be held");

	if ((reason && strlen(reason) > MAX_HOLD_STR) ||
	    (app_id && strlen(app_id) > MAX_HOLD_STR))
		return sd_bus_error_setf(err, SD_BUS_ERROR_INVALID_ARGS,
					 "Hold reason and application_id must be <= %d bytes",
					 MAX_HOLD_STR);

	int slot = -1;
	int sender_holds = 0;
	for (int i = 0; i < MAX_HOLDS; i++) {
		if (!d->holds[i].active) {
			if (slot < 0)
				slot = i;
		} else if (sender && d->holds[i].sender &&
			   strcmp(sender, d->holds[i].sender) == 0) {
			sender_holds++;
		}
	}
	if (sender_holds >= MAX_HOLDS_PER_SENDER)
		return sd_bus_error_setf(err, SD_BUS_ERROR_LIMITS_EXCEEDED,
					 "Too many active profile holds for sender");
	if (slot < 0)
		return sd_bus_error_setf(err, SD_BUS_ERROR_LIMITS_EXCEEDED,
					 "Too many active profile holds");

	uint32_t cookie = ++d->next_cookie;
	if (cookie == 0)
		cookie = ++d->next_cookie;

	struct profile_hold *h = &d->holds[slot];
	h->reason = strdup(reason ? reason : "");
	h->app_id = strdup(app_id ? app_id : "");
	h->sender = strdup(sender ? sender : "");
	if (!h->reason || !h->app_id || !h->sender) {
		clear_hold_slot(h);
		return -ENOMEM;
	}
	h->active = true;
	h->cookie = cookie;
	h->profile = id;

	sync_profile(d, true);
	return sd_bus_reply_method_return(m, "u", cookie);
}

static int method_release_profile(sd_bus_message *m, void *userdata, sd_bus_error *err)
{
	struct daemon *d = userdata;
	uint32_t cookie = 0;
	const char *sender = sd_bus_message_get_sender(m);
	int r;

	r = sd_bus_message_read(m, "u", &cookie);
	if (r < 0)
		return r;

	for (int i = 0; i < MAX_HOLDS; i++) {
		if (d->holds[i].active && d->holds[i].cookie == cookie) {
			if (sender && d->holds[i].sender[0] &&
			    strcmp(sender, d->holds[i].sender) != 0)
				return sd_bus_error_setf(err, SD_BUS_ERROR_ACCESS_DENIED,
							 "Hold cookie belongs to another client");
			clear_hold_slot(&d->holds[i]);
			sync_profile(d, true);
			return sd_bus_reply_method_return(m, "");
		}
	}
	return sd_bus_error_setf(err, SD_BUS_ERROR_INVALID_ARGS,
				 "No active hold with cookie %u", cookie);
}

static int on_name_owner_changed(sd_bus_message *m, void *userdata, sd_bus_error *err)
{
	struct daemon *d = userdata;
	const char *name = NULL, *old_owner = NULL, *new_owner = NULL;
	(void)err;

	if (sd_bus_message_read(m, "sss", &name, &old_owner, &new_owner) < 0)
		return 0;
	if (!old_owner || !old_owner[0] || (new_owner && new_owner[0]))
		return 0;

	bool released = false;
	for (int i = 0; i < MAX_HOLDS; i++) {
		if (d->holds[i].active && strcmp(d->holds[i].sender, old_owner) == 0) {
			clear_hold_slot(&d->holds[i]);
			released = true;
		}
	}
	if (released)
		sync_profile(d, true);
	return 0;
}

static const sd_bus_vtable power_profiles_vtable[] = {
	SD_BUS_VTABLE_START(0),
	SD_BUS_METHOD("HoldProfile", "sss", "u", method_hold_profile, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("ReleaseProfile", "u", "", method_release_profile, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_SIGNAL("ProfileReleased", "u", 0),
	SD_BUS_WRITABLE_PROPERTY("ActiveProfile", "s", prop_get_active_profile,
				 prop_set_active_profile, 0,
				 SD_BUS_VTABLE_UNPRIVILEGED | SD_BUS_VTABLE_PROPERTY_EMITS_CHANGE),
	SD_BUS_PROPERTY("PerformanceInhibited", "s", prop_get_empty_str, 0,
			SD_BUS_VTABLE_PROPERTY_CONST),
	SD_BUS_PROPERTY("PerformanceDegraded", "s", prop_get_empty_str, 0,
			SD_BUS_VTABLE_PROPERTY_EMITS_CHANGE),
	SD_BUS_PROPERTY("Profiles", "aa{sv}", prop_get_profiles, 0,
			SD_BUS_VTABLE_PROPERTY_CONST),
	SD_BUS_PROPERTY("Actions", "as", prop_get_actions, 0,
			SD_BUS_VTABLE_PROPERTY_CONST),
	SD_BUS_PROPERTY("ActiveProfileHolds", "aa{sv}", prop_get_holds, 0,
			SD_BUS_VTABLE_PROPERTY_EMITS_CHANGE),
	SD_BUS_PROPERTY("Version", "s", prop_get_version, 0,
			SD_BUS_VTABLE_PROPERTY_CONST),
	SD_BUS_VTABLE_END
};

/* ---- Custom per-profile configuration (org.omarchy.PowerProfiles) ---- */

struct hw_caps {
	char aspm_policies[MAX_ASPM_POLICIES][32];
	size_t aspm_count;
	bool rt_uclamp_min;
	bool cpu_rate_limit_us;
	bool gpu_poll_ms;
	bool gpu_thresholds;
	bool gpu_autosuspend_ms;
	unsigned int gpu_autosuspend_max_ms;
	bool accel_hz;
};

static bool is_safe_token(const char *s)
{
	if (!s || !s[0])
		return false;
	for (const char *p = s; *p; p++) {
		char c = *p;
		if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-'))
			return false;
	}
	return true;
}

static void probe_capabilities(struct daemon *d, struct hw_caps *caps)
{
	char path[PATH_MAX];
	const char *root = d->sysroot ? d->sysroot : "";
	glob_t g;

	memset(caps, 0, sizeof(*caps));

	/* 1. PCIe ASPM policies */
	if (snprintf(path, sizeof(path), "%s/sys/module/pcie_aspm/parameters/policy", root) < (int)sizeof(path)) {
		char buf[256];
		if (read_small_file(path, buf, sizeof(buf)) == 0) {
			char *p = buf;
			while (*p && caps->aspm_count < MAX_ASPM_POLICIES) {
				while (*p == ' ' || *p == '\t')
					p++;
				if (!*p)
					break;
				char *start = p;
				while (*p && *p != ' ' && *p != '\t')
					p++;
				if (*p)
					*p++ = '\0';
				if (*start == '[')
					start++;
				size_t len = strlen(start);
				if (len > 0 && start[len - 1] == ']')
					start[--len] = '\0';
				if (len > 0 && len < sizeof(caps->aspm_policies[0]) && is_safe_token(start)) {
					memcpy(caps->aspm_policies[caps->aspm_count], start, len + 1);
					caps->aspm_count++;
				}
			}
		}
	}

	/* 2. RT uclamp min default */
	if (snprintf(path, sizeof(path), "%s/proc/sys/kernel/sched_util_clamp_min_rt_default", root) < (int)sizeof(path) &&
	    access(path, F_OK) == 0)
		caps->rt_uclamp_min = true;

	/* 3. CPU schedutil rate_limit_us */
	if (snprintf(path, sizeof(path), "%s/sys/devices/system/cpu/cpufreq/policy*/schedutil/rate_limit_us", root) < (int)sizeof(path)) {
		memset(&g, 0, sizeof(g));
		if (glob(path, GLOB_NOSORT, NULL, &g) == 0 && g.gl_pathc > 0)
			caps->cpu_rate_limit_us = true;
		globfree(&g);
	}

	/* 4. GPU devfreq polling + simple_ondemand thresholds */
	if (snprintf(path, sizeof(path), "%s/sys/class/devfreq/*", root) < (int)sizeof(path)) {
		memset(&g, 0, sizeof(g));
		if (glob(path, GLOB_NOSORT, NULL, &g) == 0) {
			for (size_t i = 0; i < g.gl_pathc; i++) {
				if (!is_gpu_devfreq(g.gl_pathv[i]))
					continue;
				char sub[PATH_MAX], sub2[PATH_MAX];
				if (snprintf(sub, sizeof(sub), "%s/polling_interval", g.gl_pathv[i]) < (int)sizeof(sub) &&
				    access(sub, F_OK) == 0)
					caps->gpu_poll_ms = true;
				if (snprintf(sub, sizeof(sub), "%s/upthreshold", g.gl_pathv[i]) < (int)sizeof(sub) &&
				    snprintf(sub2, sizeof(sub2), "%s/downdifferential", g.gl_pathv[i]) < (int)sizeof(sub2) &&
				    access(sub, F_OK) == 0 && access(sub2, F_OK) == 0)
					caps->gpu_thresholds = true;
			}
		}
		globfree(&g);
	}

	/* 5. GPU runtime PM autosuspend delay (live scan; auto-apply to late GPUs) */
	{
		char paths[MAX_GPU_PM_DEVS][PATH_MAX];
		size_t n = find_gpu_autosuspend_paths(d, paths, MAX_GPU_PM_DEVS);
		bool any_live = false, any_new = false;
		unsigned int max_initial = 0;
		for (size_t i = 0; i < n; i++) {
			char cur[64];
			unsigned int cur_ms = 0, dev_initial = 0;
			bool is_new = false;
			if (read_small_file(paths[i], cur, sizeof(cur)) != 0 ||
			    !parse_nonneg_ms(cur, &cur_ms))
				continue;
			if (!ensure_gpu_pm_ceiling(d, paths[i], &dev_initial, &is_new))
				continue;
			if (!any_live || dev_initial > max_initial)
				max_initial = dev_initial;
			any_live = true;
			if (is_new)
				any_new = true;
		}
		d->gpu_autosuspend_has_live = any_live;
		d->gpu_autosuspend_initial_ms = any_live ? max_initial : 0;
		caps->gpu_autosuspend_ms = any_live;
		caps->gpu_autosuspend_max_ms = any_live ? max_initial : 0;
		if (any_new && d->initialized)
			apply_gpu_autosuspend(d, &d->profiles[d->effective_profile]);
	}

	/* 6. Accelerometer IIO sampling_frequency */
	if (snprintf(path, sizeof(path), "%s/sys/bus/iio/devices/iio:device*", root) < (int)sizeof(path)) {
		memset(&g, 0, sizeof(g));
		if (glob(path, GLOB_NOSORT, NULL, &g) == 0) {
			for (size_t i = 0; i < g.gl_pathc; i++) {
				char name_path[PATH_MAX], freq_path[PATH_MAX], name[64];
				if (snprintf(name_path, sizeof(name_path), "%s/name", g.gl_pathv[i]) >= (int)sizeof(name_path))
					continue;
				if (read_small_file(name_path, name, sizeof(name)) < 0)
					continue;
				size_t nlen = strlen(name);
				bool is_accel = (strcmp(name, "apple-aop-accel") == 0) ||
						(nlen >= 6 && strcmp(name + nlen - 6, "-accel") == 0);
				if (is_accel &&
				    snprintf(freq_path, sizeof(freq_path), "%s/sampling_frequency", g.gl_pathv[i]) < (int)sizeof(freq_path) &&
				    access(freq_path, F_OK) == 0) {
					caps->accel_hz = true;
					break;
				}
			}
		}
		globfree(&g);
	}
}

static int parse_uint_range(const char *s, unsigned int min_v, unsigned int max_v, unsigned int *out)
{
	if (!s || !s[0] || s[0] == '-' || s[0] == '+')
		return -EINVAL;
	char *end = NULL;
	errno = 0;
	unsigned long v = strtoul(s, &end, 10);
	if (errno != 0 || !end || *end != '\0' || v < min_v || v > max_v)
		return -EINVAL;
	*out = (unsigned int)v;
	return 0;
}

static bool aspm_policy_allowed(const struct daemon *d, const char *value)
{
	if (!is_safe_token(value) || strlen(value) >= 32)
		return false;
	if (d->aspm_count > 0) {
		for (size_t i = 0; i < d->aspm_count; i++) {
			if (strcmp(d->aspm_policies[i], value) == 0)
				return true;
		}
		return false;
	}
	return strcmp(value, "default") == 0 ||
	       strcmp(value, "performance") == 0 ||
	       strcmp(value, "powersave") == 0 ||
	       strcmp(value, "powersupersave") == 0;
}

static int apply_knob_setting(const struct daemon *d, enum profile_id id,
			      struct profile_knobs *k,
			      const char *key, const char *value)
{
	unsigned int v;

	if (!key || !value)
		return -EINVAL;

	if (strcmp(key, "pcie_aspm") == 0) {
		if (!aspm_policy_allowed(d, value))
			return -EINVAL;
		snprintf(k->pcie_aspm, sizeof(k->pcie_aspm), "%s", value);
		return 0;
	}
	if (strcmp(key, "cpu_rate_limit_us") == 0) {
		if (parse_uint_range(value, 100, 100000, &v) < 0)
			return -EINVAL;
		k->cpu_rate_limit_us = v;
		return 0;
	}
	if (strcmp(key, "rt_uclamp_min") == 0) {
		if (parse_uint_range(value, 0, 1024, &v) < 0)
			return -EINVAL;
		k->rt_uclamp_min = v;
		return 0;
	}
	if (strcmp(key, "gpu_poll_ms") == 0) {
		if (parse_uint_range(value, 10, 500, &v) < 0)
			return -EINVAL;
		k->gpu_poll_ms = v;
		return 0;
	}
	if (strcmp(key, "gpu_upthreshold") == 0) {
		if (parse_uint_range(value, 1, 100, &v) < 0)
			return -EINVAL;
		k->gpu_upthreshold = v;
		if (k->gpu_downdifferential > k->gpu_upthreshold)
			k->gpu_downdifferential = k->gpu_upthreshold;
		return 0;
	}
	if (strcmp(key, "gpu_downdifferential") == 0) {
		if (parse_uint_range(value, 1, 100, &v) < 0)
			return -EINVAL;
		k->gpu_downdifferential = v;
		if (k->gpu_upthreshold < k->gpu_downdifferential)
			k->gpu_upthreshold = k->gpu_downdifferential;
		return 0;
	}
	if (strcmp(key, "gpu_autosuspend_ms") == 0) {
		if (parse_uint_range(value, 0, 30000, &v) < 0)
			return -EINVAL;
		if (d->gpu_autosuspend_has_live && v == default_gpu_autosuspend_ms(d, id)) {
			k->gpu_autosuspend_custom = false;
			k->gpu_autosuspend_ms = DEFAULT_PROFILES[id].gpu_autosuspend_ms;
		} else {
			k->gpu_autosuspend_custom = true;
			k->gpu_autosuspend_ms = v;
		}
		return 0;
	}
	if (strcmp(key, "accel_hz") == 0) {
		if (parse_uint_range(value, 1, 100, &v) < 0)
			return -EINVAL;
		snprintf(k->accel_hz, sizeof(k->accel_hz), "%u", v);
		return 0;
	}
	if (strcmp(key, "media_refresh_30hz") == 0) {
		if (strcmp(value, "1") == 0 || strcmp(value, "true") == 0) {
			k->media_refresh_30hz = true;
			return 0;
		}
		if (strcmp(value, "0") == 0 || strcmp(value, "false") == 0) {
			k->media_refresh_30hz = false;
			return 0;
		}
		return -EINVAL;
	}
	return -ENOENT;
}

static bool gpu_autosuspend_differs(const struct daemon *d, enum profile_id id)
{
	const struct profile_knobs *cur = &d->profiles[id];
	if (!cur->gpu_autosuspend_custom)
		return false;
	if (!d->gpu_autosuspend_has_live)
		return true;
	return cur->gpu_autosuspend_ms != default_gpu_autosuspend_ms(d, id);
}

static bool profile_differs(const struct daemon *d, enum profile_id id)
{
	const struct profile_knobs *a = &d->profiles[id];
	const struct profile_knobs *b = &DEFAULT_PROFILES[id];
	return strcmp(a->pcie_aspm, b->pcie_aspm) != 0 ||
	       a->cpu_rate_limit_us != b->cpu_rate_limit_us ||
	       a->rt_uclamp_min != b->rt_uclamp_min ||
	       a->gpu_poll_ms != b->gpu_poll_ms ||
	       a->gpu_upthreshold != b->gpu_upthreshold ||
	       a->gpu_downdifferential != b->gpu_downdifferential ||
	       gpu_autosuspend_differs(d, id) ||
	       strcmp(a->accel_hz, b->accel_hz) != 0 ||
	       a->media_refresh_30hz != b->media_refresh_30hz;
}

static int save_config(const struct daemon *d)
{
	if (!d->config_file || !d->config_file[0])
		return 0;

	char tmp_path[PATH_MAX];
	if (snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", d->config_file) >= (int)sizeof(tmp_path))
		return -ENAMETOOLONG;

	int fd = open(tmp_path, O_CREAT | O_WRONLY | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0644);
	if (fd < 0)
		return -errno;

	FILE *f = fdopen(fd, "w");
	if (!f) {
		int err = errno ? -errno : -ENOMEM;
		close(fd);
		unlink(tmp_path);
		return err;
	}

	bool ok = true;
	int err = 0;
	for (int i = 0; i < PROFILE_COUNT; i++) {
		const struct profile_knobs *cur = &d->profiles[i];
		const struct profile_knobs *def = &DEFAULT_PROFILES[i];
		if (!profile_differs(d, (enum profile_id)i))
			continue;
		if (fprintf(f, "[%s]\n", cur->name) < 0)
			ok = false;
		if (strcmp(cur->pcie_aspm, def->pcie_aspm) != 0 &&
		    fprintf(f, "pcie_aspm=%s\n", cur->pcie_aspm) < 0)
			ok = false;
		if (cur->cpu_rate_limit_us != def->cpu_rate_limit_us &&
		    fprintf(f, "cpu_rate_limit_us=%u\n", cur->cpu_rate_limit_us) < 0)
			ok = false;
		if (cur->rt_uclamp_min != def->rt_uclamp_min &&
		    fprintf(f, "rt_uclamp_min=%u\n", cur->rt_uclamp_min) < 0)
			ok = false;
		if (cur->gpu_poll_ms != def->gpu_poll_ms &&
		    fprintf(f, "gpu_poll_ms=%u\n", cur->gpu_poll_ms) < 0)
			ok = false;
		if (cur->gpu_upthreshold != def->gpu_upthreshold &&
		    fprintf(f, "gpu_upthreshold=%u\n", cur->gpu_upthreshold) < 0)
			ok = false;
		if (cur->gpu_downdifferential != def->gpu_downdifferential &&
		    fprintf(f, "gpu_downdifferential=%u\n", cur->gpu_downdifferential) < 0)
			ok = false;
		if (gpu_autosuspend_differs(d, (enum profile_id)i) &&
		    fprintf(f, "gpu_autosuspend_ms=%u\n", cur->gpu_autosuspend_ms) < 0)
			ok = false;
		if (strcmp(cur->accel_hz, def->accel_hz) != 0 &&
		    fprintf(f, "accel_hz=%s\n", cur->accel_hz) < 0)
			ok = false;
		if (cur->media_refresh_30hz != def->media_refresh_30hz &&
		    fprintf(f, "media_refresh_30hz=%d\n", cur->media_refresh_30hz ? 1 : 0) < 0)
			ok = false;
	}

	if (!ok)
		err = errno ? -errno : -EIO;
	if (fclose(f) != 0) {
		if (ok)
			err = errno ? -errno : -EIO;
		ok = false;
	}
	if (ok) {
		if (rename(tmp_path, d->config_file) < 0) {
			err = errno ? -errno : -EIO;
			unlink(tmp_path);
			return err;
		}
		return 0;
	}
	unlink(tmp_path);
	return err ? err : -EIO;
}

static void load_config(struct daemon *d)
{
	if (!d->config_file || !d->config_file[0])
		return;

	int fd = open(d->config_file, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0)
		return;
	FILE *f = fdopen(fd, "r");
	if (!f) {
		close(fd);
		return;
	}

	char line[256];
	int cur = -1;
	while (fgets(line, sizeof(line), f)) {
		size_t len = strlen(line);
		while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r' ||
				   line[len - 1] == ' ' || line[len - 1] == '\t'))
			line[--len] = '\0';
		char *p = line;
		while (*p == ' ' || *p == '\t')
			p++;
		if (!*p || *p == '#')
			continue;
		if (*p == '[') {
			char *end = strchr(p + 1, ']');
			if (!end) {
				cur = -1;
				continue;
			}
			*end = '\0';
			enum profile_id id;
			cur = (parse_profile_name(p + 1, &id) == 0) ? (int)id : -1;
			continue;
		}
		if (cur < 0)
			continue;
		char *eq = strchr(p, '=');
		if (!eq)
			continue;
		*eq = '\0';
		(void)apply_knob_setting(d, (enum profile_id)cur, &d->profiles[cur], p, eq + 1);
	}
	fclose(f);
}

static int append_profile_json(char *buf, size_t cap, size_t *pos,
			       const struct profile_knobs *k,
			       unsigned int gpu_autosuspend_ms)
{
	int n = snprintf(buf + *pos, cap - *pos,
			 "{\"pcie_aspm\":\"%s\",\"cpu_rate_limit_us\":%u,\"rt_uclamp_min\":%u,"
			 "\"gpu_poll_ms\":%u,\"gpu_upthreshold\":%u,\"gpu_downdifferential\":%u,"
			 "\"gpu_autosuspend_ms\":%u,\"accel_hz\":%s,\"media_refresh_30hz\":%s}",
			 k->pcie_aspm, k->cpu_rate_limit_us, k->rt_uclamp_min,
			 k->gpu_poll_ms, k->gpu_upthreshold, k->gpu_downdifferential,
			 gpu_autosuspend_ms,
			 k->accel_hz[0] ? k->accel_hz : "0",
			 k->media_refresh_30hz ? "true" : "false");
	if (n < 0 || (size_t)n >= cap - *pos)
		return -ENOSPC;
	*pos += (size_t)n;
	return 0;
}

static int format_config_json(struct daemon *d, char *buf, size_t cap)
{
	struct hw_caps caps;
	probe_capabilities(d, &caps);

	size_t pos = 0;
	int n = snprintf(buf + pos, cap - pos,
			 "{\"active\":\"%s\",\"available\":{\"pcie_aspm\":[",
			 DEFAULT_PROFILES[d->effective_profile].name);
	if (n < 0 || (size_t)n >= cap - pos)
		return -ENOSPC;
	pos += (size_t)n;

	size_t aspm_n = d->aspm_count > 0 ? d->aspm_count : caps.aspm_count;
	for (size_t i = 0; i < aspm_n; i++) {
		const char *pol = d->aspm_count > 0 ? d->aspm_policies[i] : caps.aspm_policies[i];
		n = snprintf(buf + pos, cap - pos, "%s\"%s\"", i ? "," : "", pol);
		if (n < 0 || (size_t)n >= cap - pos)
			return -ENOSPC;
		pos += (size_t)n;
	}

	n = snprintf(buf + pos, cap - pos,
		     "],\"rt_uclamp_min\":%s,\"cpu_rate_limit_us\":%s,"
		     "\"gpu_poll_ms\":%s,\"gpu_thresholds\":%s,"
		     "\"gpu_autosuspend_ms\":%s,\"gpu_autosuspend_max_ms\":%u,"
		     "\"accel_hz\":%s},\"defaults\":{",
		     caps.rt_uclamp_min ? "true" : "false",
		     caps.cpu_rate_limit_us ? "true" : "false",
		     caps.gpu_poll_ms ? "true" : "false",
		     caps.gpu_thresholds ? "true" : "false",
		     caps.gpu_autosuspend_ms ? "true" : "false",
		     caps.gpu_autosuspend_max_ms,
		     caps.accel_hz ? "true" : "false");
	if (n < 0 || (size_t)n >= cap - pos)
		return -ENOSPC;
	pos += (size_t)n;

	for (int i = 0; i < PROFILE_COUNT; i++) {
		n = snprintf(buf + pos, cap - pos, "%s\"%s\":",
			     i ? "," : "", DEFAULT_PROFILES[i].name);
		if (n < 0 || (size_t)n >= cap - pos)
			return -ENOSPC;
		pos += (size_t)n;
		if (append_profile_json(buf, cap, &pos, &DEFAULT_PROFILES[i],
					default_gpu_autosuspend_ms(d, (enum profile_id)i)) < 0)
			return -ENOSPC;
	}

	n = snprintf(buf + pos, cap - pos, "},\"profiles\":{");
	if (n < 0 || (size_t)n >= cap - pos)
		return -ENOSPC;
	pos += (size_t)n;

	for (int i = 0; i < PROFILE_COUNT; i++) {
		n = snprintf(buf + pos, cap - pos, "%s\"%s\":",
			     i ? "," : "", d->profiles[i].name);
		if (n < 0 || (size_t)n >= cap - pos)
			return -ENOSPC;
		pos += (size_t)n;
		if (append_profile_json(buf, cap, &pos, &d->profiles[i],
					effective_gpu_autosuspend_ms(d, (enum profile_id)i)) < 0)
			return -ENOSPC;
	}

	n = snprintf(buf + pos, cap - pos, "}}");
	if (n < 0 || (size_t)n >= cap - pos)
		return -ENOSPC;
	return 0;
}

static int method_get_config(sd_bus_message *m, void *userdata, sd_bus_error *err)
{
	struct daemon *d = userdata;
	char json[8192];

	if (format_config_json(d, json, sizeof(json)) < 0)
		return sd_bus_error_setf(err, SD_BUS_ERROR_FAILED,
					 "Failed to serialize power profile config");
	return sd_bus_reply_method_return(m, "s", json);
}

static int method_set_knob(sd_bus_message *m, void *userdata, sd_bus_error *err)
{
	struct daemon *d = userdata;
	const char *profile = NULL, *key = NULL, *value = NULL;
	enum profile_id id;
	int r;

	r = sd_bus_message_read(m, "sss", &profile, &key, &value);
	if (r < 0)
		return r;
	if (parse_profile_name(profile, &id) < 0)
		return sd_bus_error_setf(err, SD_BUS_ERROR_INVALID_ARGS,
					 "Invalid profile: %s", profile ? profile : "");

	struct profile_knobs prev = d->profiles[id];
	r = apply_knob_setting(d, id, &d->profiles[id], key, value);
	if (r == -ENOENT) {
		d->profiles[id] = prev;
		return sd_bus_error_setf(err, SD_BUS_ERROR_INVALID_ARGS,
					 "Unknown knob: %s", key ? key : "");
	}
	if (r < 0) {
		d->profiles[id] = prev;
		return sd_bus_error_setf(err, SD_BUS_ERROR_INVALID_ARGS,
					 "Invalid value '%s' for knob '%s'",
					 value ? value : "", key ? key : "");
	}

	r = save_config(d);
	if (r < 0) {
		d->profiles[id] = prev;
		return sd_bus_error_set_errnof(err, r, "Failed to save power profile config: %m");
	}
	if (id == d->effective_profile)
		apply_single_knob(d, &d->profiles[id], key);
	if (d->bus)
		sd_bus_emit_signal(d->bus, OMARCHY_PATH, OMARCHY_IFACE, "ConfigChanged", "");
	return sd_bus_reply_method_return(m, "");
}

static int method_reset_profile(sd_bus_message *m, void *userdata, sd_bus_error *err)
{
	struct daemon *d = userdata;
	const char *profile = NULL;
	enum profile_id id;
	int r;

	r = sd_bus_message_read(m, "s", &profile);
	if (r < 0)
		return r;
	if (parse_profile_name(profile, &id) < 0)
		return sd_bus_error_setf(err, SD_BUS_ERROR_INVALID_ARGS,
					 "Invalid profile: %s", profile ? profile : "");

	struct profile_knobs prev = d->profiles[id];
	d->profiles[id] = DEFAULT_PROFILES[id];
	r = save_config(d);
	if (r < 0) {
		d->profiles[id] = prev;
		return sd_bus_error_set_errnof(err, r, "Failed to save power profile config: %m");
	}
	if (id == d->effective_profile)
		apply_knobs(d, &d->profiles[id]);
	if (d->bus)
		sd_bus_emit_signal(d->bus, OMARCHY_PATH, OMARCHY_IFACE, "ConfigChanged", "");
	return sd_bus_reply_method_return(m, "");
}

/* System-bus policy (org.freedesktop.UPower.PowerProfiles.conf) restricts
 * SetKnob and ResetProfile to root and group wheel; SD_BUS_VTABLE_UNPRIVILEGED
 * is required so sd-bus does not reject non-root wheel callers before policy
 * already authorized them. */
static const sd_bus_vtable omarchy_power_profiles_vtable[] = {
	SD_BUS_VTABLE_START(0),
	SD_BUS_METHOD("GetConfig", "", "s", method_get_config, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("SetKnob", "sss", "", method_set_knob, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("ResetProfile", "s", "", method_reset_profile, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_SIGNAL("ConfigChanged", "", 0),
	SD_BUS_VTABLE_END
};

int main(int argc, char **argv)
{
	struct daemon d = {
		.user_profile      = PROFILE_BALANCED,
		.effective_profile = PROFILE_BALANCED,
	};
	bool use_session = false;
	bool profile_explicit = false;
	int sig_fd = -1;

	memcpy(d.profiles, DEFAULT_PROFILES, sizeof(d.profiles));

	for (int i = 1; i < argc; i++) {
		if (strcmp(argv[i], "--session") == 0) {
			use_session = true;
		} else if (strcmp(argv[i], "--sysroot") == 0 && i + 1 < argc) {
			d.sysroot = argv[++i];
		} else if (strcmp(argv[i], "--state-file") == 0 && i + 1 < argc) {
			d.state_file = argv[++i];
		} else if (strcmp(argv[i], "--config-file") == 0 && i + 1 < argc) {
			d.config_file = argv[++i];
		} else if (strcmp(argv[i], "--runtime-file") == 0 && i + 1 < argc) {
			d.runtime_file = argv[++i];
		} else if (strcmp(argv[i], "--profile") == 0 && i + 1 < argc) {
			enum profile_id id;
			if (parse_profile_name(argv[++i], &id) < 0) {
				fprintf(stderr, "omarchy-powerprofilesd: invalid profile '%s'\n", argv[i]);
				return 2;
			}
			d.user_profile = id;
			d.effective_profile = id;
			profile_explicit = true;
		} else {
			fprintf(stderr, "Usage: omarchy-powerprofilesd [--session] [--sysroot DIR] [--state-file PATH] [--config-file PATH] [--runtime-file PATH] [--profile NAME]\n");
			return 2;
		}
	}

	if (!d.state_file && !d.sysroot)
		d.state_file = DEFAULT_STATE_FILE;
	if (!d.config_file && !d.sysroot)
		d.config_file = DEFAULT_CONFIG_FILE;
	if (!d.runtime_file && !d.sysroot)
		d.runtime_file = DEFAULT_RUNTIME_FILE;

	{
		struct hw_caps init_caps;
		probe_capabilities(&d, &init_caps);
		d.aspm_count = init_caps.aspm_count;
		memcpy(d.aspm_policies, init_caps.aspm_policies, sizeof(d.aspm_policies));
	}

	load_config(&d);

	if (!profile_explicit) {
		enum profile_id saved;
		if (load_saved_profile(&d, &saved)) {
			d.user_profile = saved;
			d.effective_profile = saved;
		}
	}

	signal(SIGPIPE, SIG_IGN);
	sigset_t mask;
	sigemptyset(&mask);
	sigaddset(&mask, SIGTERM);
	sigaddset(&mask, SIGINT);
	if (sigprocmask(SIG_BLOCK, &mask, NULL) < 0) {
		fprintf(stderr, "omarchy-powerprofilesd: sigprocmask failed: %s\n", strerror(errno));
		return 1;
	}
	sig_fd = signalfd(-1, &mask, SFD_NONBLOCK | SFD_CLOEXEC);
	if (sig_fd < 0) {
		fprintf(stderr, "omarchy-powerprofilesd: signalfd failed: %s\n", strerror(errno));
		return 1;
	}

	apply_knobs(&d, &d.profiles[d.effective_profile]);
	d.initialized = true;

	int r = use_session ? sd_bus_open_user(&d.bus) : sd_bus_open_system(&d.bus);
	if (r < 0) {
		fprintf(stderr, "omarchy-powerprofilesd: cannot connect to D-Bus: %s\n", strerror(-r));
		close(sig_fd);
		return 1;
	}

	r = sd_bus_add_object_vtable(d.bus, &d.slot_upower, UPOWER_PATH, UPOWER_IFACE,
				     power_profiles_vtable, &d);
	if (r < 0) {
		fprintf(stderr, "omarchy-powerprofilesd: add UPower vtable failed: %s\n", strerror(-r));
		goto out;
	}

	r = sd_bus_add_object_vtable(d.bus, &d.slot_hadess, HADESS_PATH, HADESS_IFACE,
				     power_profiles_vtable, &d);
	if (r < 0) {
		fprintf(stderr, "omarchy-powerprofilesd: add hadess vtable failed: %s\n", strerror(-r));
		goto out;
	}

	r = sd_bus_add_object_vtable(d.bus, &d.slot_omarchy, OMARCHY_PATH, OMARCHY_IFACE,
				     omarchy_power_profiles_vtable, &d);
	if (r < 0) {
		fprintf(stderr, "omarchy-powerprofilesd: add omarchy vtable failed: %s\n", strerror(-r));
		goto out;
	}

	r = sd_bus_add_match(d.bus, &d.slot_owner,
			     "type='signal',sender='org.freedesktop.DBus',"
			     "interface='org.freedesktop.DBus',member='NameOwnerChanged'",
			     on_name_owner_changed, &d);
	if (r < 0) {
		fprintf(stderr, "omarchy-powerprofilesd: NameOwnerChanged match failed: %s\n", strerror(-r));
		goto out;
	}

	r = sd_bus_request_name(d.bus, HADESS_BUS, 0);
	if (r < 0) {
		fprintf(stderr, "omarchy-powerprofilesd: request %s failed: %s\n",
			HADESS_BUS, strerror(-r));
		goto out;
	}

	r = sd_bus_request_name(d.bus, UPOWER_BUS, 0);
	if (r < 0) {
		fprintf(stderr, "omarchy-powerprofilesd: request %s failed: %s\n",
			UPOWER_BUS, strerror(-r));
		goto out;
	}

	for (;;) {
		r = sd_bus_process(d.bus, NULL);
		if (r < 0) {
			fprintf(stderr, "omarchy-powerprofilesd: bus process failed: %s\n", strerror(-r));
			break;
		}
		if (r > 0)
			continue;

		int fd = sd_bus_get_fd(d.bus);
		int events = sd_bus_get_events(d.bus);
		uint64_t timeout_us = 0;
		int tr = sd_bus_get_timeout(d.bus, &timeout_us);
		int timeout_ms = -1;
		if (tr > 0 && timeout_us != UINT64_MAX) {
			struct timespec ts;
			if (clock_gettime(CLOCK_MONOTONIC, &ts) == 0) {
				uint64_t now_us = (uint64_t)ts.tv_sec * 1000000ULL +
						  (uint64_t)ts.tv_nsec / 1000ULL;
				if (timeout_us <= now_us) {
					timeout_ms = 0;
				} else {
					uint64_t rem_ms = (timeout_us - now_us + 999ULL) / 1000ULL;
					timeout_ms = rem_ms > INT_MAX ? INT_MAX : (int)rem_ms;
				}
			}
		}

		struct pollfd pfds[2] = {
			{ .fd = fd,     .events = (short)events },
			{ .fd = sig_fd, .events = POLLIN },
		};
		int pr = poll(pfds, 2, timeout_ms);
		if (pr < 0) {
			if (errno == EINTR)
				continue;
			fprintf(stderr, "omarchy-powerprofilesd: poll failed: %s\n", strerror(errno));
			r = -errno;
			break;
		}
		if (pfds[1].revents & POLLIN) {
			struct signalfd_siginfo info;
			ssize_t sn = read(sig_fd, &info, sizeof(info));
			(void)sn;
			r = 0;
			break;
		}
	}

out:
	if (sig_fd >= 0)
		close(sig_fd);
	release_all_holds(&d, false);
	sd_bus_slot_unref(d.slot_owner);
	sd_bus_slot_unref(d.slot_omarchy);
	sd_bus_slot_unref(d.slot_hadess);
	sd_bus_slot_unref(d.slot_upower);
	sd_bus_flush_close_unref(d.bus);
	return r < 0 ? 1 : 0;
}
