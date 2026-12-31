/*
 * omarchy-wifi-wake: after sleep, look for a known Wi-Fi on the channels it
 * was last joined on before every channel is searched.
 *
 * NetworkManager always asks wpa_supplicant to search every channel, and with
 * 40 of them, 16 of which may only be listened on, that takes seconds.
 * wpa_supplicant runs one search at a time and refuses a second one, so the
 * short search has to come first. This asks for it the moment wpa_supplicant
 * has the interface again, and repeats it until NetworkManager has asked for
 * its own: one that came after the short search would run in full.
 * NetworkManager has set the address to search with by then, and it alone
 * decides what to join: a network that was disconnected by hand stays
 * disconnected.
 *
 * Nothing found there: every channel is searched at once.
 *
 * On the air this sends no more than before: the same nameless probes, from the
 * same address, on fewer channels. On disk it keeps channel numbers and
 * no network names.
 *
 * omarchy-wifi-wake.service starts it before each sleep, and it ends once the
 * Wi-Fi is joined.
 *
 *   cc -O2 -Wall -Wextra -Werror -std=c99 desktop/configuration/wifi-wake.c \
 *       $(pkg-config --cflags --libs libsystemd) -o omarchy-wifi-wake
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE

#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#include <systemd/sd-bus.h>
#include <systemd/sd-daemon.h>

#define WPA        "fi.w1.wpa_supplicant1"
#define WPA_PATH   "/fi/w1/wpa_supplicant1"
#define NM         "org.freedesktop.NetworkManager"
#define NM_PATH    "/org/freedesktop/NetworkManager"
#define DISCONNECTED 30
#define ACTIVATED  100
#define WIFI       2
#define ASKED_MS   30            /* from that state to the search it asks for */
#define MAX_REPEATS 10
#define MAX_CHANNELS 4
#define MAX_KNOWN  64
#define CALL_USEC  (3 * 1000000ULL)
#define AWAKE_SEC  45

struct ssid {
	uint8_t bytes[32];
	size_t len;
};

struct state {
	sd_bus *bus;
	uint32_t channels[MAX_CHANNELS];
	size_t n_channels;
	struct ssid known[MAX_KNOWN];
	size_t n_known;
	bool hidden;            /* a saved network that only NetworkManager's search finds */
	char iface[256];        /* wpa_supplicant's object for the interface */
	char device[256];       /* NetworkManager's */
	bool found, everywhere, done, ready;
	int repeats;
	struct timespec start, ready_at;
};

static void log_msg(const char *fmt, ...)
{
	va_list ap;

	va_start(ap, fmt);
	vfprintf(stderr, fmt, ap);
	va_end(ap);
	fputc('\n', stderr);
}

static long since_ms(const struct timespec *start)
{
	struct timespec now;

	clock_gettime(CLOCK_MONOTONIC, &now);
	return (now.tv_sec - start->tv_sec) * 1000 +
	       (now.tv_nsec - start->tv_nsec) / 1000000;
}

static const char *notes_path(void)
{
	const char *p = getenv("WIFI_WAKE_NOTES");

	return p ? p : "/var/lib/omarchy-wifi-wake/channels";
}

static void read_notes(struct state *s)
{
	FILE *f = fopen(notes_path(), "re");
	unsigned int freq;

	if (!f)
		return;
	while (s->n_channels < MAX_CHANNELS && fscanf(f, "%u", &freq) == 1)
		if (freq >= 2000 && freq <= 8000)
			s->channels[s->n_channels++] = freq;
	fclose(f);
}

/* The channel in use now goes to the front. */
static void write_notes(const struct state *s, uint32_t now)
{
	char tmp[512];
	size_t kept = 1;
	bool ok;
	int fd;
	FILE *f;

	if (s->n_channels && s->channels[0] == now)
		return;
	snprintf(tmp, sizeof(tmp), "%s.new", notes_path());
	fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0600);
	f = fd < 0 ? NULL : fdopen(fd, "w");
	if (!f) {
		log_msg("%s: %s", tmp, strerror(errno));
		if (fd >= 0)
			close(fd);
		return;
	}
	fprintf(f, "%u\n", now);
	for (size_t i = 0; i < s->n_channels && kept < MAX_CHANNELS; i++)
		if (s->channels[i] != now) {
			fprintf(f, "%u\n", s->channels[i]);
			kept++;
		}
	ok = !ferror(f);
	if (fclose(f) || !ok || rename(tmp, notes_path()))
		log_msg("%s: %s", notes_path(), strerror(errno));
}

/* One a{sv} of a saved profile: the settings this cares about. */
static int read_group(sd_bus_message *m, struct ssid *ssid, bool *hidden, bool *join)
{
	const char *key, *type;
	const void *data;
	size_t len;
	int r, b;

	r = sd_bus_message_enter_container(m, 'a', "{sv}");
	while (r >= 0 && (r = sd_bus_message_enter_container(m, 'e', "sv")) > 0) {
		if ((r = sd_bus_message_read(m, "s", &key)) < 0 ||
		    (r = sd_bus_message_peek_type(m, NULL, &type)) < 0)
			return r;
		if (!strcmp(key, "ssid") && !strcmp(type, "ay")) {
			if ((r = sd_bus_message_enter_container(m, 'v', "ay")) < 0 ||
			    (r = sd_bus_message_read_array(m, 'y', &data, &len)) < 0)
				return r;
			if (len && len <= sizeof(ssid->bytes)) {
				memcpy(ssid->bytes, data, len);
				ssid->len = len;
			}
			r = sd_bus_message_exit_container(m);
		} else if ((!strcmp(key, "hidden") || !strcmp(key, "autoconnect")) &&
			   !strcmp(type, "b")) {
			if ((r = sd_bus_message_read(m, "v", "b", &b)) < 0)
				return r;
			*(key[0] == 'h' ? hidden : join) = b;
		} else {
			r = sd_bus_message_skip(m, "v");
		}
		if (r >= 0)
			r = sd_bus_message_exit_container(m);
	}
	return r < 0 ? r : sd_bus_message_exit_container(m);
}

static int read_profile(struct state *s, const char *path)
{
	sd_bus_message *m = NULL;
	struct ssid ssid = { .len = 0 };
	bool hidden = false, join = true;
	const char *group;
	int r;

	r = sd_bus_call_method(s->bus, NM, path, NM ".Settings.Connection",
			       "GetSettings", NULL, &m, "");
	if (r >= 0)
		r = sd_bus_message_enter_container(m, 'a', "{sa{sv}}");
	while (r >= 0 && (r = sd_bus_message_enter_container(m, 'e', "sa{sv}")) > 0) {
		if ((r = sd_bus_message_read(m, "s", &group)) < 0)
			break;
		if (!strcmp(group, "connection") || !strcmp(group, "802-11-wireless"))
			r = read_group(m, &ssid, &hidden, &join);
		else
			r = sd_bus_message_skip(m, "a{sv}");
		if (r >= 0)
			r = sd_bus_message_exit_container(m);
	}
	sd_bus_message_unref(m);
	if (r < 0)
		return r;
	if (ssid.len && join) {
		if (hidden)
			s->hidden = true;
		else if (s->n_known < MAX_KNOWN)
			s->known[s->n_known++] = ssid;
	}
	return 0;
}

/* The networks that NetworkManager would join by itself. */
static int read_profiles(struct state *s)
{
	sd_bus_message *m = NULL;
	const char *path;
	int r;

	r = sd_bus_call_method(s->bus, NM, NM_PATH "/Settings", NM ".Settings",
			       "ListConnections", NULL, &m, "");
	if (r >= 0)
		r = sd_bus_message_enter_container(m, 'a', "o");
	while (r >= 0 && (r = sd_bus_message_read(m, "o", &path)) > 0)
		if (read_profile(s, path) < 0)
			log_msg("a saved network could not be read");
	sd_bus_message_unref(m);
	return r;
}

/* NetworkManager's Wi-Fi device; it keeps its path over a sleep. */
static int find_device(struct state *s)
{
	sd_bus_message *m = NULL;
	const char *path;
	uint32_t type;
	int r;

	r = sd_bus_call_method(s->bus, NM, NM_PATH, NM, "GetDevices", NULL, &m, "");
	if (r >= 0)
		r = sd_bus_message_enter_container(m, 'a', "o");
	while (r >= 0 && (r = sd_bus_message_read(m, "o", &path)) > 0)
		if (!s->device[0] &&
		    sd_bus_get_property_trivial(s->bus, NM, path, NM ".Device",
						"DeviceType", NULL, 'u', &type) >= 0 &&
		    type == WIFI)
			snprintf(s->device, sizeof(s->device), "%s", path);
	sd_bus_message_unref(m);
	return r < 0 ? r : s->device[0] != 0;
}

static int scan_answer(sd_bus_message *m, void *data, sd_bus_error *e)
{
	struct state *s = data;
	const sd_bus_error *err = sd_bus_message_get_error(m);

	(void)e;
	if (err)
		log_msg("%ld ms: search refused: %s", since_ms(&s->start),
			err->message ? err->message : err->name);
	return 0;
}

/* No SSIDs in the request: the probes name no network. */
static int scan(struct state *s, bool everywhere)
{
	sd_bus_message *m = NULL;
	int r;

	r = sd_bus_message_new_method_call(s->bus, &m, WPA, s->iface,
					   WPA ".Interface", "Scan");
	if (r >= 0)
		r = sd_bus_message_open_container(m, 'a', "{sv}");
	if (r >= 0)
		r = sd_bus_message_append(m, "{sv}", "Type", "s", "active");
	if (r >= 0 && !everywhere) {
		r = sd_bus_message_open_container(m, 'e', "sv");
		if (r >= 0)
			r = sd_bus_message_append(m, "s", "Channels");
		if (r >= 0)
			r = sd_bus_message_open_container(m, 'v', "a(uu)");
		if (r >= 0)
			r = sd_bus_message_open_container(m, 'a', "(uu)");
		for (size_t i = 0; r >= 0 && i < s->n_channels; i++)
			r = sd_bus_message_append(m, "(uu)", s->channels[i], 20);
		for (int i = 0; r >= 0 && i < 3; i++)
			r = sd_bus_message_close_container(m);
	}
	if (r >= 0)
		r = sd_bus_message_close_container(m);
	if (r >= 0)
		r = sd_bus_call_async(s->bus, NULL, m, scan_answer, s, CALL_USEC);
	if (r >= 0)
		r = sd_bus_flush(s->bus);
	sd_bus_message_unref(m);
	if (r < 0)
		log_msg("search not sent: %s", strerror(-r));
	return r;
}

/* wpa_supplicant has an interface again: ask before NetworkManager does. */
static int on_interface(sd_bus_message *m, void *data, sd_bus_error *e)
{
	struct state *s = data;
	const char *path;

	(void)e;
	if (sd_bus_message_read(m, "o", &path) < 0)
		return 0;
	clock_gettime(CLOCK_MONOTONIC, &s->start);
	snprintf(s->iface, sizeof(s->iface), "%s", path);
	s->found = s->everywhere = s->ready = false;
	s->repeats = 0;
	if (s->n_channels && s->n_known) {
		scan(s, false);
		log_msg("looking on %zu channel(s)", s->n_channels);
	}
	return 0;
}

/* The SSID of a network that was seen; true when it is a saved one. */
static bool is_known(const struct state *s, sd_bus_message *m)
{
	const char *key;
	const void *bytes;
	size_t len;

	if (sd_bus_message_skip(m, "o") < 0 ||
	    sd_bus_message_enter_container(m, 'a', "{sv}") < 0)
		return false;
	while (sd_bus_message_enter_container(m, 'e', "sv") > 0) {
		if (sd_bus_message_read(m, "s", &key) < 0)
			return false;
		if (!strcmp(key, "SSID")) {
			if (sd_bus_message_enter_container(m, 'v', "ay") < 0 ||
			    sd_bus_message_read_array(m, 'y', &bytes, &len) < 0)
				return false;
			for (size_t i = 0; i < s->n_known; i++)
				if (s->known[i].len == len &&
				    !memcmp(s->known[i].bytes, bytes, len))
					return true;
			return false;
		}
		if (sd_bus_message_skip(m, "v") < 0 ||
		    sd_bus_message_exit_container(m) < 0)
			return false;
	}
	return false;
}

static int on_network(sd_bus_message *m, void *data, sd_bus_error *e)
{
	struct state *s = data;

	(void)e;
	if (!s->found && !strcmp(sd_bus_message_get_path(m), s->iface))
		s->found = is_known(s, m);
	return 0;
}

static int on_scan_done(sd_bus_message *m, void *data, sd_bus_error *e)
{
	struct state *s = data;

	(void)e;
	if (strcmp(sd_bus_message_get_path(m), s->iface) || s->everywhere ||
	    !s->n_channels || !s->n_known)
		return 0;
	if (s->found && (!s->ready || since_ms(&s->ready_at) < ASKED_MS) &&
	    s->repeats++ < MAX_REPEATS) {
		scan(s, false);
		return 0;
	}
	s->everywhere = true;
	log_msg("%ld ms: %s, %d more search(es)", since_ms(&s->start),
		s->found ? "found" : "not there", s->repeats);
	/* NetworkManager would only search again 1.5 s after it was refused.
	 * With a hidden network saved it has to be its own search. */
	if (!s->found && !s->hidden)
		scan(s, true);
	return 0;
}

static int on_state(sd_bus_message *m, void *data, sd_bus_error *e)
{
	struct state *s = data;
	const char *device = sd_bus_message_get_path(m), *ap;
	sd_bus_message *reply = NULL;
	uint32_t now, freq = 0;

	(void)e;
	if (!s->iface[0] || strcmp(device, s->device) ||
	    sd_bus_message_read(m, "u", &now) < 0)
		return 0;
	if (now == DISCONNECTED && !s->ready) {
		s->ready = true;
		clock_gettime(CLOCK_MONOTONIC, &s->ready_at);
	}
	if (now != ACTIVATED)
		return 0;
	if (sd_bus_get_property(s->bus, NM, device, NM ".Device.Wireless",
				"ActiveAccessPoint", NULL, &reply, "o") < 0)
		return 0;
	if (sd_bus_message_read(reply, "o", &ap) > 0 && strcmp(ap, "/") &&
	    sd_bus_get_property_trivial(s->bus, NM, ap, NM ".AccessPoint",
					"Frequency", NULL, 'u', &freq) >= 0 && freq) {
		log_msg("%ld ms: joined on %u MHz", since_ms(&s->start), freq);
		write_notes(s, freq);
		s->done = true;
	}
	sd_bus_message_unref(reply);
	return 0;
}

int main(void)
{
	static struct state s;
	struct timespec begin;
	int r;

	r = sd_bus_open_system(&s.bus);
	if (r < 0) {
		log_msg("no system bus: %s", strerror(-r));
		return 1;
	}
	sd_bus_set_method_call_timeout(s.bus, CALL_USEC);
	read_notes(&s);
	if (read_profiles(&s) < 0 || find_device(&s) <= 0) {
		log_msg("NetworkManager has no Wi-Fi to look after");
		sd_bus_unref(s.bus);
		return 0;
	}
	if ((r = sd_bus_match_signal(s.bus, NULL, WPA, WPA_PATH, WPA,
				     "InterfaceAdded", on_interface, &s)) < 0 ||
	    (r = sd_bus_match_signal(s.bus, NULL, WPA, NULL, WPA ".Interface",
				     "BSSAdded", on_network, &s)) < 0 ||
	    (r = sd_bus_match_signal(s.bus, NULL, WPA, NULL, WPA ".Interface",
				     "ScanDone", on_scan_done, &s)) < 0 ||
	    (r = sd_bus_match_signal(s.bus, NULL, NM, NULL, NM ".Device",
				     "StateChanged", on_state, &s)) < 0) {
		log_msg("no signals: %s", strerror(-r));
		sd_bus_unref(s.bus);
		return 1;
	}
	/* Everything wakes at once: nothing here may wait for the disk. */
	if (mlockall(MCL_CURRENT | MCL_FUTURE))
		log_msg("mlockall: %s", strerror(errno));
	sd_notify(0, "READY=1");

	/* CLOCK_MONOTONIC stands still while the device sleeps. */
	clock_gettime(CLOCK_MONOTONIC, &begin);
	while (!s.done && since_ms(&begin) < AWAKE_SEC * 1000L) {
		r = sd_bus_process(s.bus, NULL);
		if (r == 0)
			r = sd_bus_wait(s.bus, 1000000);
		if (r < 0 && r != -EINTR) {
			log_msg("system bus: %s", strerror(-r));
			break;
		}
	}
	sd_bus_flush_close_unref(s.bus);
	return 0;
}
