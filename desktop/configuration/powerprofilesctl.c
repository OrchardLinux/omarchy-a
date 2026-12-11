/* Minimal powerprofilesctl client for Omarchy A.
 *
 * Talks directly to org.freedesktop.UPower.PowerProfiles via libsystemd's
 * sd-bus: no Python interpreter startup and no PyGObject/GLib threading race.
 * Output format matches upstream powerprofilesctl so omarchy-powerprofiles-list,
 * omarchy-powerprofiles-set, the shell power panel, and scripts work as-is.
 */

#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE

#include <errno.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <systemd/sd-bus.h>

#define UPOWER_BUS   "org.freedesktop.UPower.PowerProfiles"
#define UPOWER_PATH  "/org/freedesktop/UPower/PowerProfiles"
#define UPOWER_IFACE "org.freedesktop.UPower.PowerProfiles"

#define OMARCHY_PATH  "/org/omarchy/PowerProfiles"
#define OMARCHY_IFACE "org.omarchy.PowerProfiles"

#define MAX_PROFILES 16

struct profile_entry {
	char name[64];
	char driver[64];
};

static int open_bus(sd_bus **bus, bool session)
{
	const char *env = getenv("OMARCHY_POWERPROFILES_BUS");
	if (session || (env && strcmp(env, "session") == 0))
		return sd_bus_open_user(bus);
	return sd_bus_open_system(bus);
}

static int cmd_get(sd_bus *bus)
{
	sd_bus_error err = SD_BUS_ERROR_NULL;
	char *active = NULL;
	int r = sd_bus_get_property_string(bus, UPOWER_BUS, UPOWER_PATH, UPOWER_IFACE,
					   "ActiveProfile", &err, &active);
	if (r < 0) {
		fprintf(stderr, "powerprofilesctl: %s\n",
			err.message ? err.message : strerror(-r));
		sd_bus_error_free(&err);
		return 1;
	}
	printf("%s\n", active);
	free(active);
	sd_bus_error_free(&err);
	return 0;
}

static int cmd_version(sd_bus *bus)
{
	sd_bus_error err = SD_BUS_ERROR_NULL;
	char *version = NULL;
	int r = sd_bus_get_property_string(bus, UPOWER_BUS, UPOWER_PATH, UPOWER_IFACE,
					   "Version", &err, &version);
	if (r < 0) {
		fprintf(stderr, "powerprofilesctl: %s\n",
			err.message ? err.message : strerror(-r));
		sd_bus_error_free(&err);
		return 1;
	}
	printf("%s\n", version);
	free(version);
	sd_bus_error_free(&err);
	return 0;
}

static int cmd_set(sd_bus *bus, const char *profile)
{
	sd_bus_error err = SD_BUS_ERROR_NULL;
	int r = sd_bus_set_property(bus, UPOWER_BUS, UPOWER_PATH, UPOWER_IFACE,
				    "ActiveProfile", &err, "s", profile);
	if (r < 0) {
		fprintf(stderr, "powerprofilesctl: %s\n",
			err.message ? err.message : strerror(-r));
		sd_bus_error_free(&err);
		return 1;
	}
	sd_bus_error_free(&err);
	return 0;
}

static int cmd_list(sd_bus *bus)
{
	sd_bus_error err = SD_BUS_ERROR_NULL;
	sd_bus_message *reply = NULL;
	char *active = NULL;
	char *degraded = NULL;
	struct profile_entry entries[MAX_PROFILES];
	int count = 0;
	int r;

	r = sd_bus_get_property_string(bus, UPOWER_BUS, UPOWER_PATH, UPOWER_IFACE,
				       "ActiveProfile", &err, &active);
	if (r < 0)
		goto fail;

	sd_bus_error_free(&err);
	r = sd_bus_get_property_string(bus, UPOWER_BUS, UPOWER_PATH, UPOWER_IFACE,
				       "PerformanceDegraded", &err, &degraded);
	if (r < 0) {
		sd_bus_error_free(&err);
		degraded = strdup("");
	}

	r = sd_bus_get_property(bus, UPOWER_BUS, UPOWER_PATH, UPOWER_IFACE,
				"Profiles", &err, &reply, "aa{sv}");
	if (r < 0)
		goto fail;

	r = sd_bus_message_enter_container(reply, 'a', "a{sv}");
	if (r < 0)
		goto fail;

	while (count < MAX_PROFILES &&
	       (r = sd_bus_message_enter_container(reply, 'a', "{sv}")) > 0) {
		struct profile_entry *e = &entries[count];
		memset(e, 0, sizeof(*e));

		while ((r = sd_bus_message_enter_container(reply, 'e', "sv")) > 0) {
			const char *key = NULL;
			r = sd_bus_message_read(reply, "s", &key);
			if (r < 0)
				goto fail;
			const char *vtype = NULL;
			r = sd_bus_message_peek_type(reply, NULL, &vtype);
			if (r < 0)
				goto fail;
			if (vtype && strcmp(vtype, "s") == 0) {
				const char *val = NULL;
				r = sd_bus_message_enter_container(reply, 'v', "s");
				if (r < 0)
					goto fail;
				r = sd_bus_message_read(reply, "s", &val);
				if (r < 0)
					goto fail;
				r = sd_bus_message_exit_container(reply);
				if (r < 0)
					goto fail;
				if (strcmp(key, "Profile") == 0 && val)
					snprintf(e->name, sizeof(e->name), "%s", val);
				else if ((strcmp(key, "CpuDriver") == 0 || strcmp(key, "Driver") == 0) &&
					 val && !e->driver[0])
					snprintf(e->driver, sizeof(e->driver), "%s", val);
			} else {
				r = sd_bus_message_skip(reply, "v");
				if (r < 0)
					goto fail;
			}
			r = sd_bus_message_exit_container(reply);
			if (r < 0)
				goto fail;
		}
		if (r < 0)
			goto fail;
		r = sd_bus_message_exit_container(reply);
		if (r < 0)
			goto fail;
		if (e->name[0])
			count++;
	}
	if (r < 0)
		goto fail;
	sd_bus_message_exit_container(reply);

	/* Match upstream powerprofilesctl list ordering (performance -> balanced -> power-saver). */
	for (int i = count - 1; i >= 0; i--) {
		bool is_active = active && strcmp(entries[i].name, active) == 0;
		printf("%c %s:\n", is_active ? '*' : ' ', entries[i].name);
		if (entries[i].driver[0])
			printf("    CpuDriver:  %s\n", entries[i].driver);
		if (strcmp(entries[i].name, "performance") == 0)
			printf("    Degraded:   %s\n", (degraded && degraded[0]) ? degraded : "no");
		if (i > 0)
			printf("\n");
	}

	sd_bus_message_unref(reply);
	free(active);
	free(degraded);
	sd_bus_error_free(&err);
	return 0;

fail:
	fprintf(stderr, "powerprofilesctl: %s\n",
		err.message ? err.message : strerror(-r));
	sd_bus_message_unref(reply);
	free(active);
	free(degraded);
	sd_bus_error_free(&err);
	return 1;
}

static int cmd_config(sd_bus *bus)
{
	sd_bus_error err = SD_BUS_ERROR_NULL;
	sd_bus_message *reply = NULL;
	const char *json = NULL;

	int r = sd_bus_call_method(bus, UPOWER_BUS, OMARCHY_PATH, OMARCHY_IFACE,
				   "GetConfig", &err, &reply, "");
	if (r < 0)
		goto fail;
	r = sd_bus_message_read(reply, "s", &json);
	if (r < 0)
		goto fail;
	printf("%s\n", json ? json : "{}");
	sd_bus_message_unref(reply);
	sd_bus_error_free(&err);
	return 0;

fail:
	fprintf(stderr, "powerprofilesctl: %s\n",
		err.message ? err.message : strerror(-r));
	sd_bus_message_unref(reply);
	sd_bus_error_free(&err);
	return 1;
}

static int cmd_set_knob(sd_bus *bus, const char *profile, const char *key, const char *value)
{
	sd_bus_error err = SD_BUS_ERROR_NULL;
	sd_bus_message *reply = NULL;

	int r = sd_bus_call_method(bus, UPOWER_BUS, OMARCHY_PATH, OMARCHY_IFACE,
				   "SetKnob", &err, &reply, "sss", profile, key, value);
	if (r < 0) {
		fprintf(stderr, "powerprofilesctl: %s\n",
			err.message ? err.message : strerror(-r));
		sd_bus_error_free(&err);
		return 1;
	}
	sd_bus_message_unref(reply);
	sd_bus_error_free(&err);
	return 0;
}

static int cmd_reset(sd_bus *bus, const char *profile)
{
	sd_bus_error err = SD_BUS_ERROR_NULL;
	sd_bus_message *reply = NULL;

	int r = sd_bus_call_method(bus, UPOWER_BUS, OMARCHY_PATH, OMARCHY_IFACE,
				   "ResetProfile", &err, &reply, "s", profile);
	if (r < 0) {
		fprintf(stderr, "powerprofilesctl: %s\n",
			err.message ? err.message : strerror(-r));
		sd_bus_error_free(&err);
		return 1;
	}
	sd_bus_message_unref(reply);
	sd_bus_error_free(&err);
	return 0;
}

static volatile sig_atomic_t watch_stop = 0;

static void on_watch_signal(int sig)
{
	(void)sig;
	watch_stop = 1;
}

static int on_config_changed(sd_bus_message *m, void *userdata, sd_bus_error *err)
{
	(void)m;
	(void)userdata;
	(void)err;
	if (printf("changed\n") < 0 || fflush(stdout) != 0)
		watch_stop = 1;
	return 0;
}

static int cmd_watch(sd_bus *bus)
{
	sd_bus_slot *slot = NULL;
	struct sigaction sa;
	int r;

	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = on_watch_signal;
	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGTERM, &sa, NULL);
	signal(SIGPIPE, SIG_IGN);

	r = sd_bus_add_match(bus, &slot,
			     "type='signal',interface='" OMARCHY_IFACE "',"
			     "path='" OMARCHY_PATH "',member='ConfigChanged'",
			     on_config_changed, NULL);
	if (r < 0) {
		fprintf(stderr, "powerprofilesctl: watch failed: %s\n", strerror(-r));
		return 1;
	}

	while (!watch_stop) {
		r = sd_bus_process(bus, NULL);
		if (r < 0) {
			if (r == -EINTR)
				continue;
			sd_bus_slot_unref(slot);
			return 1;
		}
		if (r > 0)
			continue;
		r = sd_bus_wait(bus, UINT64_MAX);
		if (r < 0 && r != -EINTR) {
			sd_bus_slot_unref(slot);
			return 1;
		}
	}

	sd_bus_slot_unref(slot);
	return 0;
}

static void usage(void)
{
	fprintf(stderr,
		"Usage: powerprofilesctl [--session] "
		"[get|set PROFILE|list|version|config|set-knob PROFILE KEY VALUE|reset PROFILE|watch]\n");
}

int main(int argc, char **argv)
{
	bool session = false;
	int argi = 1;

	while (argi < argc && argv[argi][0] == '-') {
		if (strcmp(argv[argi], "--session") == 0) {
			session = true;
			argi++;
		} else if (strcmp(argv[argi], "-h") == 0 || strcmp(argv[argi], "--help") == 0) {
			usage();
			return 0;
		} else {
			usage();
			return 2;
		}
	}

	const char *cmd = (argi < argc) ? argv[argi] : "get";
	sd_bus *bus = NULL;
	int r = open_bus(&bus, session);
	if (r < 0) {
		fprintf(stderr, "powerprofilesctl: cannot connect to D-Bus: %s\n", strerror(-r));
		return 1;
	}

	int rc;
	if (strcmp(cmd, "get") == 0 && argi + 1 >= argc) {
		rc = cmd_get(bus);
	} else if (strcmp(cmd, "list") == 0 && argi + 1 >= argc) {
		rc = cmd_list(bus);
	} else if (strcmp(cmd, "version") == 0 && argi + 1 >= argc) {
		rc = cmd_version(bus);
	} else if (strcmp(cmd, "set") == 0 && argi + 2 == argc) {
		rc = cmd_set(bus, argv[argi + 1]);
	} else if (strcmp(cmd, "config") == 0 && argi + 1 >= argc) {
		rc = cmd_config(bus);
	} else if (strcmp(cmd, "set-knob") == 0 && argi + 4 == argc) {
		rc = cmd_set_knob(bus, argv[argi + 1], argv[argi + 2], argv[argi + 3]);
	} else if (strcmp(cmd, "reset") == 0 && argi + 2 == argc) {
		rc = cmd_reset(bus, argv[argi + 1]);
	} else if (strcmp(cmd, "watch") == 0 && argi + 1 >= argc) {
		rc = cmd_watch(bus);
	} else {
		usage();
		rc = 2;
	}

	sd_bus_unref(bus);
	return rc;
}
