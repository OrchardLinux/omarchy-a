/*
 * omarchy-bluetooth-pair: one explicit pairing transaction with a
 * selected-device-only BlueZ Agent1 over sd-bus + sd-event.
 *
 * JSON lines go directly to the dedicated pairing UI on stdout, never the
 * shell log. The agent and its D-Bus connection live until bonding and
 * connection finish or the user cancels. No default-agent takeover and no
 * automatic authentication approval.
 *
 * Build:
 *   cc -O2 -Wall -Wextra -Werror -std=c99 desktop/configuration/bluetooth-pair.c \
 *       $(pkg-config --cflags --libs libsystemd) -o omarchy-bluetooth-pair
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <syslog.h>
#include <unistd.h>

#include <systemd/sd-bus.h>
#include <systemd/sd-event.h>
#include <systemd/sd-journal.h>

#define AGENT_PATH "/org/omarchy/BluetoothPairing"
#define BLUEZ_BUS  "org.bluez"
#define PROPS_IF   "org.freedesktop.DBus.Properties"
#define OBJMAN_IF  "org.freedesktop.DBus.ObjectManager"
#define ADAPTER_IF "org.bluez.Adapter1"
#define DEVICE_IF  "org.bluez.Device1"
#define AGENTMGR_IF "org.bluez.AgentManager1"
#define AGENT_IF   "org.bluez.Agent1"

#define TOTAL_TIMEOUT_USEC  (195ULL * 1000000ULL)
#define PROMPT_TIMEOUT_USEC (90ULL * 1000000ULL)
#define PAIR_TIMEOUT_USEC   (150ULL * 1000000ULL)
#define CONN_TIMEOUT_USEC   (30ULL * 1000000ULL)
#define CALL_TIMEOUT_USEC   (8ULL * 1000000ULL)
#define SHORT_TIMEOUT_USEC  (3ULL * 1000000ULL)
#define CONNECT_POLL_USEC   250000ULL
#define CONNECT_POLL_MAX    48 /* 48 polls (47 x 250 ms = 11.75 s nominal window) */

/*
 * sd_bus_call_method() and its async form wait sd-bus's default 25 s. Every
 * call here names its own limit instead: Pair waits on the person (a PIN or
 * passkey prompt allows 90 s), cleanup must not hold up exit.
 */
static int bus_new_call(sd_bus *bus, sd_bus_message **m, const char *dest,
			const char *path, const char *iface, const char *member,
			const char *types, va_list ap)
{
	int r = sd_bus_message_new_method_call(bus, m, dest, path, iface, member);

	if (r < 0)
		return r;
	if (types && *types) {
		r = sd_bus_message_appendv(*m, types, ap);
		if (r < 0) {
			*m = sd_bus_message_unref(*m);
			return r;
		}
	}
	return 0;
}

static int bus_call(uint64_t usec, sd_bus *bus, const char *dest, const char *path,
		    const char *iface, const char *member, sd_bus_error *err,
		    sd_bus_message **reply, const char *types, ...)
{
	sd_bus_message *m = NULL;
	va_list ap;
	int r;

	va_start(ap, types);
	r = bus_new_call(bus, &m, dest, path, iface, member, types, ap);
	va_end(ap);
	if (r < 0)
		return r;
	r = sd_bus_call(bus, m, usec, err, reply);
	sd_bus_message_unref(m);
	return r;
}

static int bus_call_async(uint64_t usec, sd_bus *bus, sd_bus_slot **slot,
			  const char *dest, const char *path, const char *iface,
			  const char *member, sd_bus_message_handler_t callback,
			  void *userdata, const char *types, ...)
{
	sd_bus_message *m = NULL;
	va_list ap;
	int r;

	va_start(ap, types);
	r = bus_new_call(bus, &m, dest, path, iface, member, types, ap);
	va_end(ap);
	if (r < 0)
		return r;
	r = sd_bus_call_async(bus, slot, m, callback, userdata, usec);
	sd_bus_message_unref(m);
	return r;
}

enum prompt_kind {
	PROMPT_NONE = 0,
	PROMPT_PIN,
	PROMPT_PASSKEY,
	PROMPT_CONFIRM,
	PROMPT_AUTHORIZE,
	PROMPT_REPAIR,
};

enum pair_phase {
	PHASE_INIT = 0,
	PHASE_WAIT_REPAIR_PROMPT,
	PHASE_REDISCOVER,
	PHASE_PAIRING,
	PHASE_CONNECTING,
	PHASE_POLL_CONNECTED,
	PHASE_DONE,
};

struct dev_props {
	char adapter[256];
	char alias[256];
	char name[256];
	bool bonded;
	bool paired;
	bool trusted;
	bool connected;
	bool services_resolved;
};

struct session {
	sd_event *event;
	sd_bus *bus;
	sd_bus_slot *vtable_slot;
	sd_bus_slot *call_slot;
	sd_event_source *stdin_src;
	sd_event_source *total_timer;
	sd_event_source *prompt_timer;
	sd_event_source *poll_timer;
	sd_event_source *sigint_src;
	sd_event_source *sigterm_src;

	char address[18]; /* AA:BB:CC:DD:EE:FF */
	char owner[128];
	char device[256];
	char adapter[256];

	bool registered;
	bool restore_pairable;
	bool discovering;
	bool pair_in_flight;
	bool finished;
	int exit_code;

	enum pair_phase phase;
	int poll_attempts;

	/* Pending prompt state (at most one active at a time) */
	enum prompt_kind prompt_kind;
	char prompt_id[33];
	sd_bus_message *pending_call; /* non-NULL for Agent1 D-Bus prompts */

	/* stdin line buffer */
	char in_buf[4096];
	size_t in_len;
};

/* ---- JSON helpers ---- */

static void write_json_str(FILE *fp, const char *s)
{
	fputc('"', fp);
	for (; s && *s; s++) {
		unsigned char c = (unsigned char)*s;

		if (c == '"' || c == '\\') {
			fputc('\\', fp);
			fputc(c, fp);
		} else if (c == '\n') {
			fputs("\\n", fp);
		} else if (c == '\r') {
			fputs("\\r", fp);
		} else if (c == '\t') {
			fputs("\\t", fp);
		} else if (c < 0x20 || c >= 0x7f) {
			/* ensure_ascii=True parity: escape non-ASCII / control */
			unsigned int cp = 0;
			int len = 0, i;

			if (c >= 0xc2 && c <= 0xdf) {
				cp = c & 0x1f;
				len = 2;
			} else if (c >= 0xe0 && c <= 0xef) {
				cp = c & 0x0f;
				len = 3;
			} else if (c >= 0xf0 && c <= 0xf4) {
				cp = c & 0x07;
				len = 4;
			}
			for (i = 1; i < len; i++) {
				unsigned char next = (unsigned char)s[i];

				if ((next & 0xc0) != 0x80)
					break;
				cp = (cp << 6) | (next & 0x3f);
			}
			if (c < 0x20 || c == 0x7f) {
				fprintf(fp, "\\u%04x", c);
			} else if (len == 0 || i < len || (len == 3 && cp < 0x800) ||
				   (cp >= 0xd800 && cp <= 0xdfff) ||
				   (len == 4 && (cp < 0x10000 || cp > 0x10ffff))) {
				/* Not UTF-8 (or cut short by truncation): the replacement character. */
				fputs("\\ufffd", fp);
			} else if (cp > 0xffff) {
				/* Beyond the BMP (emoji): a UTF-16 surrogate pair, as JSON wants. */
				cp -= 0x10000;
				fprintf(fp, "\\u%04x\\u%04x", 0xd800 + (cp >> 10), 0xdc00 + (cp & 0x3ff));
				s += len - 1;
			} else {
				fprintf(fp, "\\u%04x", cp);
				s += len - 1;
			}
		} else {
			fputc(c, fp);
		}
	}
	fputc('"', fp);
}

static void emit_simple(const char *event)
{
	fputs("{\"event\": ", stdout);
	write_json_str(stdout, event);
	fputs("}\n", stdout);
	fflush(stdout);
}

static void emit_msg(const char *event, const char *field, const char *val)
{
	fputs("{\"event\": ", stdout);
	write_json_str(stdout, event);
	fprintf(stdout, ", \"%s\": ", field);
	write_json_str(stdout, val);
	fputs("}\n", stdout);
	fflush(stdout);
}

/* ---- Policy validation (mirrors policy.py) ---- */

static bool needs_repair(const struct dev_props *p)
{
	return !p->bonded && (p->paired || p->trusted);
}

static bool validate_passkey(const char *val, uint32_t *out)
{
	size_t len, i;
	unsigned long v;

	if (!val)
		return false;
	len = strlen(val);
	if (len < 1 || len > 6)
		return false;
	for (i = 0; i < len; i++) {
		if (val[i] < '0' || val[i] > '9')
			return false;
	}
	v = strtoul(val, NULL, 10);
	if (out)
		*out = (uint32_t)v;
	return true;
}

static bool validate_pin(const char *val)
{
	size_t len, i;

	if (!val)
		return false;
	len = strlen(val);
	if (len < 1 || len > 16)
		return false;
	for (i = 0; i < len; i++) {
		unsigned char c = (unsigned char)val[i];

		if (c < 0x20 || c > 0x7e)
			return false;
	}
	return true;
}

static bool is_valid_mac(const char *s)
{
	int i;

	if (!s || strlen(s) != 17)
		return false;
	for (i = 0; i < 17; i++) {
		if (i % 3 == 2) {
			if (s[i] != ':')
				return false;
		} else {
			if (!isxdigit((unsigned char)s[i]))
				return false;
		}
	}
	return true;
}

static void generate_request_id(char out[33])
{
	static const char hex[] = "0123456789abcdef";
	unsigned char rnd[16];
	ssize_t r = getrandom(rnd, sizeof(rnd), 0);
	int i;

	if (r != (ssize_t)sizeof(rnd)) {
		int fd = open("/dev/urandom", O_RDONLY);

		if (fd >= 0) {
			if (read(fd, rnd, sizeof(rnd)) != (ssize_t)sizeof(rnd))
				memset(rnd, 0x5a, sizeof(rnd));
			close(fd);
		}
	}
	for (i = 0; i < 16; i++) {
		out[i * 2] = hex[rnd[i] >> 4];
		out[i * 2 + 1] = hex[rnd[i] & 0x0f];
	}
	out[32] = '\0';
}

/* ---- Minimal flat JSON object parser for stdin replies ---- */

static const char *skip_ws(const char *p)
{
	while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n')
		p++;
	return p;
}

/* Parse a JSON string starting at '"', unescaping into out. Returns ptr past '"', or NULL. */
static const char *parse_json_str(const char *p, char *out, size_t out_sz)
{
	size_t n = 0;

	if (*p != '"')
		return NULL;
	p++;
	while (*p && *p != '"') {
		unsigned char c = (unsigned char)*p++;

		if (c == '\\') {
			char esc = *p++;

			if (!esc)
				return NULL;
			switch (esc) {
			case '"': case '\\': case '/': c = (unsigned char)esc; break;
			case 'b': c = '\b'; break;
			case 'f': c = '\f'; break;
			case 'n': c = '\n'; break;
			case 'r': c = '\r'; break;
			case 't': c = '\t'; break;
			case 'u': {
				unsigned int cp = 0;
				int i;

				for (i = 0; i < 4; i++) {
					char h = *p++;

					if (!isxdigit((unsigned char)h))
						return NULL;
					cp <<= 4;
					if (h >= '0' && h <= '9') cp |= (unsigned int)(h - '0');
					else if (h >= 'a' && h <= 'f') cp |= (unsigned int)(10 + h - 'a');
					else cp |= (unsigned int)(10 + h - 'A');
				}
				/* Preserve non-ASCII as 0x80 so PIN/passkey validation rejects it */
				c = (cp < 0x80) ? (unsigned char)cp : 0x80;
				break;
			}
			default:
				return NULL;
			}
		} else if (c < 0x20) {
			return NULL;
		}
		if (n + 1 < out_sz)
			out[n++] = (char)c;
	}
	if (*p != '"')
		return NULL;
	out[n] = '\0';
	return p + 1;
}

struct stdin_msg {
	char action[64];
	char id[64];
	bool has_accept;
	bool accept;
	bool has_value_str;
	char value[64];
};

static bool parse_stdin_json(const char *line, struct stdin_msg *m)
{
	const char *p = skip_ws(line);

	memset(m, 0, sizeof(*m));
	if (*p != '{')
		return false;
	p = skip_ws(p + 1);
	if (*p == '}')
		return true;

	while (*p) {
		char key[32];

		p = parse_json_str(p, key, sizeof(key));
		if (!p)
			return false;
		p = skip_ws(p);
		if (*p != ':')
			return false;
		p = skip_ws(p + 1);

		if (*p == '"') {
			char val[64];

			p = parse_json_str(p, val, sizeof(val));
			if (!p)
				return false;
			if (strcmp(key, "action") == 0) {
				snprintf(m->action, sizeof(m->action), "%s", val);
			} else if (strcmp(key, "id") == 0) {
				snprintf(m->id, sizeof(m->id), "%s", val);
			} else if (strcmp(key, "value") == 0) {
				m->has_value_str = true;
				snprintf(m->value, sizeof(m->value), "%s", val);
			}
		} else if (strncmp(p, "true", 4) == 0) {
			if (strcmp(key, "accept") == 0) {
				m->has_accept = true;
				m->accept = true;
			}
			p += 4;
		} else if (strncmp(p, "false", 5) == 0) {
			if (strcmp(key, "accept") == 0) {
				m->has_accept = true;
				m->accept = false;
			}
			p += 5;
		} else if (strncmp(p, "null", 4) == 0) {
			p += 4;
		} else if (*p == '-' || isdigit((unsigned char)*p)) {
			while (*p && (isdigit((unsigned char)*p) || *p == '-' ||
				      *p == '+' || *p == '.' || *p == 'e' || *p == 'E'))
				p++;
		} else {
			return false;
		}

		p = skip_ws(p);
		if (*p == ',') {
			p = skip_ws(p + 1);
			continue;
		}
		if (*p == '}')
			return true;
		return false;
	}
	return false;
}

/* ---- Theme emission ---- */

static bool is_hex6(const char *s, size_t len)
{
	size_t i;

	if (len != 7 || s[0] != '#')
		return false;
	for (i = 1; i < 7; i++) {
		if (!isxdigit((unsigned char)s[i]))
			return false;
	}
	return true;
}

static void emit_theme(void)
{
	char bg[8] = "#121212", fg[8] = "#eeeeee", accent[8] = "#a0c980";
	const char *home = getenv("HOME");
	char path[PATH_MAX], line[512];
	FILE *fp;

	if (home && *home &&
	    snprintf(path, sizeof(path),
		     "%s/.local/state/omarchy/current/theme/colors.toml", home) < (int)sizeof(path)) {
		fp = fopen(path, "r");
		if (fp) {
			while (fgets(line, sizeof(line), fp)) {
				char *p = line, *kstart, *kend, *vstart, *vend;
				size_t klen, vlen;

				while (*p && isspace((unsigned char)*p))
					p++;
				kstart = p;
				while (*p && (isalnum((unsigned char)*p) || *p == '_' || *p == '-'))
					p++;
				kend = p;
				klen = (size_t)(kend - kstart);
				while (*p && isspace((unsigned char)*p))
					p++;
				if (*p != '=')
					continue;
				p++;
				while (*p && isspace((unsigned char)*p))
					p++;
				if (*p != '"')
					continue;
				vstart = p + 1;
				vend = strchr(vstart, '"');
				if (!vend)
					continue;
				vlen = (size_t)(vend - vstart);
				if (!is_hex6(vstart, vlen))
					continue;
				if (klen == 10 && strncmp(kstart, "background", 10) == 0)
					memcpy(bg, vstart, 7);
				else if (klen == 10 && strncmp(kstart, "foreground", 10) == 0)
					memcpy(fg, vstart, 7);
				else if (klen == 6 && strncmp(kstart, "accent", 6) == 0)
					memcpy(accent, vstart, 7);
			}
			fclose(fp);
		}
	}

	printf("{\"event\": \"theme\", \"background\": \"%s\", \"foreground\": \"%s\", \"accent\": \"%s\"}\n",
	       bg, fg, accent);
	fflush(stdout);
}

/* ---- Session termination & cleanup ---- */

static void clear_prompt(struct session *s, bool reject_pending)
{
	if (s->prompt_timer) {
		sd_event_source_unref(s->prompt_timer);
		s->prompt_timer = NULL;
	}
	if (s->pending_call) {
		if (reject_pending)
			sd_bus_reply_method_errorf(s->pending_call,
						   "org.bluez.Error.Rejected",
						   "Pairing rejected or cancelled");
		sd_bus_message_unref(s->pending_call);
		s->pending_call = NULL;
	}
	if (s->prompt_kind != PROMPT_NONE) {
		s->prompt_kind = PROMPT_NONE;
		s->prompt_id[0] = '\0';
		emit_simple("clear");
	}
}

/*
 * Hand BlueZ back what the session took: a pending pairing, discovery, the
 * adapter's pairable state and the agent. It runs before the event loop
 * exits: sd-bus closes a bus attached to an event loop on that loop's exit,
 * so calls made after it fail with ENOTCONN and never reach BlueZ.
 */
static void release_bluez(struct session *s)
{
	if (!s->bus || !s->owner[0])
		return;
	if (s->pair_in_flight && s->device[0])
		bus_call(SHORT_TIMEOUT_USEC, s->bus, s->owner, s->device, DEVICE_IF,
			 "CancelPairing", NULL, NULL, "");
	s->pair_in_flight = false;
	if (s->discovering && s->adapter[0])
		bus_call(SHORT_TIMEOUT_USEC, s->bus, s->owner, s->adapter, ADAPTER_IF,
			 "StopDiscovery", NULL, NULL, "");
	s->discovering = false;
	if (s->restore_pairable && s->adapter[0])
		bus_call(SHORT_TIMEOUT_USEC, s->bus, s->owner, s->adapter, PROPS_IF,
			 "Set", NULL, NULL, "ssv", ADAPTER_IF, "Pairable", "b", 0);
	s->restore_pairable = false;
	if (s->registered)
		bus_call(SHORT_TIMEOUT_USEC, s->bus, s->owner, "/org/bluez", AGENTMGR_IF,
			 "UnregisterAgent", NULL, NULL, "o", AGENT_PATH);
	s->registered = false;
}

static void finish_session(struct session *s, int code, const char *err_msg)
{
	if (s->finished)
		return;
	s->finished = true;
	s->exit_code = code;
	sd_journal_print(code == 1 ? LOG_WARNING : LOG_INFO,
			 "pairing %s finished: %s%s%s", s->device[0] ? s->device : "(none)",
			 code == 0 ? "connected" : code == 2 ? "cancelled" : "failed",
			 err_msg ? ": " : "", err_msg ? err_msg : "");

	clear_prompt(s, true);

	if (code == 0)
		emit_simple("complete");
	else if (code == 2)
		emit_simple("cancelled");
	else
		emit_msg("error", "message",
			 err_msg ? err_msg : "Bluetooth pairing failed. Cancel and try again.");

	if (s->call_slot) {
		sd_bus_slot_unref(s->call_slot);
		s->call_slot = NULL;
	}
	release_bluez(s);
	if (s->event)
		sd_event_exit(s->event, code);
}

static void cleanup_session(struct session *s)
{
	clear_prompt(s, true);

	if (s->call_slot) {
		sd_bus_slot_unref(s->call_slot);
		s->call_slot = NULL;
	}
	if (s->poll_timer) {
		sd_event_source_unref(s->poll_timer);
		s->poll_timer = NULL;
	}
	if (s->total_timer) {
		sd_event_source_unref(s->total_timer);
		s->total_timer = NULL;
	}
	if (s->stdin_src) {
		sd_event_source_unref(s->stdin_src);
		s->stdin_src = NULL;
	}
	if (s->sigint_src) {
		sd_event_source_unref(s->sigint_src);
		s->sigint_src = NULL;
	}
	if (s->sigterm_src) {
		sd_event_source_unref(s->sigterm_src);
		s->sigterm_src = NULL;
	}

	release_bluez(s);

	if (s->vtable_slot) {
		sd_bus_slot_unref(s->vtable_slot);
		s->vtable_slot = NULL;
	}
	if (s->bus) {
		sd_bus_unref(s->bus);
		s->bus = NULL;
	}
	if (s->event) {
		sd_event_unref(s->event);
		s->event = NULL;
	}
}

/* ---- BlueZ D-Bus synchronous helpers ---- */

static int parse_device_props_dict(sd_bus_message *m, struct dev_props *p)
{
	int r;

	memset(p, 0, sizeof(*p));
	r = sd_bus_message_enter_container(m, 'a', "{sv}");
	if (r < 0)
		return r;
	while ((r = sd_bus_message_enter_container(m, 'e', "sv")) > 0) {
		const char *key = NULL;

		r = sd_bus_message_read(m, "s", &key);
		if (r < 0)
			return r;
		if (strcmp(key, "Adapter") == 0) {
			const char *v = NULL;

			if (sd_bus_message_read(m, "v", "o", &v) >= 0 && v)
				snprintf(p->adapter, sizeof(p->adapter), "%s", v);
		} else if (strcmp(key, "Alias") == 0) {
			const char *v = NULL;

			if (sd_bus_message_read(m, "v", "s", &v) >= 0 && v)
				snprintf(p->alias, sizeof(p->alias), "%s", v);
		} else if (strcmp(key, "Name") == 0) {
			const char *v = NULL;

			if (sd_bus_message_read(m, "v", "s", &v) >= 0 && v)
				snprintf(p->name, sizeof(p->name), "%s", v);
		} else if (strcmp(key, "Bonded") == 0) {
			int b = 0;

			if (sd_bus_message_read(m, "v", "b", &b) >= 0)
				p->bonded = !!b;
		} else if (strcmp(key, "Paired") == 0) {
			int b = 0;

			if (sd_bus_message_read(m, "v", "b", &b) >= 0)
				p->paired = !!b;
		} else if (strcmp(key, "Trusted") == 0) {
			int b = 0;

			if (sd_bus_message_read(m, "v", "b", &b) >= 0)
				p->trusted = !!b;
		} else if (strcmp(key, "Connected") == 0) {
			int b = 0;

			if (sd_bus_message_read(m, "v", "b", &b) >= 0)
				p->connected = !!b;
		} else if (strcmp(key, "ServicesResolved") == 0) {
			int b = 0;

			if (sd_bus_message_read(m, "v", "b", &b) >= 0)
				p->services_resolved = !!b;
		} else {
			r = sd_bus_message_skip(m, "v");
			if (r < 0)
				return r;
		}
		r = sd_bus_message_exit_container(m);
		if (r < 0)
			return r;
	}
	if (r < 0)
		return r;
	r = sd_bus_message_exit_container(m);
	return r < 0 ? r : 0;
}

static int get_device_props(struct session *s, const char *path, struct dev_props *p)
{
	sd_bus_message *reply = NULL;
	int r;

	r = bus_call(CALL_TIMEOUT_USEC, s->bus, s->owner, path, PROPS_IF, "GetAll",
			       NULL, &reply, "s", DEVICE_IF);
	if (r < 0)
		return r;
	r = parse_device_props_dict(reply, p);
	sd_bus_message_unref(reply);
	return r;
}

static int get_adapter_flags(struct session *s, const char *path,
			     bool *powered, bool *pairable)
{
	sd_bus_message *reply = NULL;
	int r;

	*powered = false;
	*pairable = false;
	r = bus_call(CALL_TIMEOUT_USEC, s->bus, s->owner, path, PROPS_IF, "GetAll",
			       NULL, &reply, "s", ADAPTER_IF);
	if (r < 0)
		return r;
	r = sd_bus_message_enter_container(reply, 'a', "{sv}");
	if (r < 0)
		goto out;
	while ((r = sd_bus_message_enter_container(reply, 'e', "sv")) > 0) {
		const char *key = NULL;

		r = sd_bus_message_read(reply, "s", &key);
		if (r < 0)
			goto out;
		if (strcmp(key, "Powered") == 0) {
			int b = 0;

			if (sd_bus_message_read(reply, "v", "b", &b) >= 0)
				*powered = !!b;
		} else if (strcmp(key, "Pairable") == 0) {
			int b = 0;

			if (sd_bus_message_read(reply, "v", "b", &b) >= 0)
				*pairable = !!b;
		} else {
			r = sd_bus_message_skip(reply, "v");
			if (r < 0)
				goto out;
		}
		r = sd_bus_message_exit_container(reply);
		if (r < 0)
			goto out;
	}
	if (r >= 0)
		r = sd_bus_message_exit_container(reply);
out:
	sd_bus_message_unref(reply);
	return r;
}

static int find_device(struct session *s, char *out_path, size_t out_sz,
		       struct dev_props *out_props)
{
	sd_bus_message *reply = NULL;
	bool found = false;
	int r;

	out_path[0] = '\0';
	memset(out_props, 0, sizeof(*out_props));
	r = bus_call(CALL_TIMEOUT_USEC, s->bus, s->owner, "/", OBJMAN_IF,
			       "GetManagedObjects", NULL, &reply, "");
	if (r < 0)
		return r;

	r = sd_bus_message_enter_container(reply, 'a', "{oa{sa{sv}}}");
	if (r < 0)
		goto out;
	while (!found && (r = sd_bus_message_enter_container(reply, 'e', "oa{sa{sv}}")) > 0) {
		const char *obj_path = NULL;

		r = sd_bus_message_read(reply, "o", &obj_path);
		if (r < 0)
			goto out;
		r = sd_bus_message_enter_container(reply, 'a', "{sa{sv}}");
		if (r < 0)
			goto out;
		while (!found && (r = sd_bus_message_enter_container(reply, 'e', "sa{sv}")) > 0) {
			const char *iface = NULL;

			r = sd_bus_message_read(reply, "s", &iface);
			if (r < 0)
				goto out;
			if (strcmp(iface, DEVICE_IF) == 0) {
				struct dev_props tmp;
				char addr_up[32] = "";
				int rr;

				memset(&tmp, 0, sizeof(tmp));
				rr = sd_bus_message_enter_container(reply, 'a', "{sv}");
				while (rr >= 0 && (rr = sd_bus_message_enter_container(reply, 'e', "sv")) > 0) {
					const char *k = NULL;

					rr = sd_bus_message_read(reply, "s", &k);
					if (rr < 0)
						break;
					if (strcmp(k, "Address") == 0) {
						const char *v = NULL;

						if (sd_bus_message_read(reply, "v", "s", &v) >= 0 && v) {
							size_t i;

							for (i = 0; v[i] && i + 1 < sizeof(addr_up); i++)
								addr_up[i] = (char)toupper((unsigned char)v[i]);
							addr_up[i] = '\0';
						}
					} else if (strcmp(k, "Adapter") == 0) {
						const char *v = NULL;

						if (sd_bus_message_read(reply, "v", "o", &v) >= 0 && v)
							snprintf(tmp.adapter, sizeof(tmp.adapter), "%s", v);
					} else if (strcmp(k, "Alias") == 0) {
						const char *v = NULL;

						if (sd_bus_message_read(reply, "v", "s", &v) >= 0 && v)
							snprintf(tmp.alias, sizeof(tmp.alias), "%s", v);
					} else if (strcmp(k, "Name") == 0) {
						const char *v = NULL;

						if (sd_bus_message_read(reply, "v", "s", &v) >= 0 && v)
							snprintf(tmp.name, sizeof(tmp.name), "%s", v);
					} else if (strcmp(k, "Bonded") == 0) {
						int b = 0;

						if (sd_bus_message_read(reply, "v", "b", &b) >= 0)
							tmp.bonded = !!b;
					} else if (strcmp(k, "Paired") == 0) {
						int b = 0;

						if (sd_bus_message_read(reply, "v", "b", &b) >= 0)
							tmp.paired = !!b;
					} else if (strcmp(k, "Trusted") == 0) {
						int b = 0;

						if (sd_bus_message_read(reply, "v", "b", &b) >= 0)
							tmp.trusted = !!b;
					} else if (strcmp(k, "Connected") == 0) {
						int b = 0;

						if (sd_bus_message_read(reply, "v", "b", &b) >= 0)
							tmp.connected = !!b;
					} else if (strcmp(k, "ServicesResolved") == 0) {
						int b = 0;

						if (sd_bus_message_read(reply, "v", "b", &b) >= 0)
							tmp.services_resolved = !!b;
					} else {
						rr = sd_bus_message_skip(reply, "v");
					}
					if (rr >= 0)
						rr = sd_bus_message_exit_container(reply);
				}
				if (rr >= 0)
					sd_bus_message_exit_container(reply);
				if (strcmp(addr_up, s->address) == 0) {
					snprintf(out_path, out_sz, "%s", obj_path);
					*out_props = tmp;
					found = true;
				}
			} else {
				r = sd_bus_message_skip(reply, "a{sv}");
				if (r < 0)
					goto out;
			}
			if (!found) {
				r = sd_bus_message_exit_container(reply);
				if (r < 0)
					goto out;
			}
		}
		if (!found) {
			if (r < 0)
				goto out;
			r = sd_bus_message_exit_container(reply);
			if (r < 0)
				goto out;
			r = sd_bus_message_exit_container(reply);
			if (r < 0)
				goto out;
		}
	}
out:
	sd_bus_message_unref(reply);
	return found ? 1 : (r < 0 ? r : 0);
}

/* ---- Forward declarations for state machine ---- */

static void start_pair_or_connect(struct session *s, const struct dev_props *props);
static void start_connect_step(struct session *s);

/* ---- Prompt broker ---- */

static int on_prompt_timeout(sd_event_source *src, uint64_t usec, void *userdata)
{
	struct session *s = userdata;
	enum prompt_kind kind = s->prompt_kind;

	(void)src;
	(void)usec;
	clear_prompt(s, true);
	if (kind == PROMPT_REPAIR)
		finish_session(s, 2, NULL);
	return 0;
}

static int begin_prompt(struct session *s, enum prompt_kind kind,
			sd_bus_message *call, const char *extra_key,
			const char *extra_val)
{
	static const char *const kind_names[] = {
		"", "pin", "passkey", "confirm", "authorize", "repair"
	};
	int r;

	if (s->prompt_kind != PROMPT_NONE)
		return -EBUSY;

	s->prompt_kind = kind;
	generate_request_id(s->prompt_id);
	s->pending_call = call ? sd_bus_message_ref(call) : NULL;

	fputs("{\"event\": \"prompt\", \"id\": ", stdout);
	write_json_str(stdout, s->prompt_id);
	fputs(", \"kind\": ", stdout);
	write_json_str(stdout, kind_names[kind]);
	if (extra_key && extra_val) {
		fprintf(stdout, ", \"%s\": ", extra_key);
		write_json_str(stdout, extra_val);
	}
	fputs("}\n", stdout);
	fflush(stdout);

	r = sd_event_add_time_relative(s->event, &s->prompt_timer, CLOCK_MONOTONIC,
				       PROMPT_TIMEOUT_USEC, 0, on_prompt_timeout, s);
	if (r < 0) {
		clear_prompt(s, false);
		return r;
	}
	return 0;
}

/* ---- BlueZ org.bluez.Agent1 vtable ---- */

static int check_caller_and_device(struct session *s, sd_bus_message *m,
				   const char *device, sd_bus_error *ret_err)
{
	const char *sender = sd_bus_message_get_sender(m);

	if (!sender || strcmp(sender, s->owner) != 0)
		return sd_bus_error_set(ret_err, "org.bluez.Error.Rejected",
					"Only BlueZ may call this agent");
	if (device && strcmp(device, s->device) != 0)
		return sd_bus_error_set(ret_err, "org.bluez.Error.Rejected",
					"Unrequested device");
	return 0;
}

static int agent_release(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;
	int r = check_caller_and_device(s, m, NULL, ret_err);

	if (r < 0)
		return r;
	finish_session(s, 2, NULL);
	return sd_bus_reply_method_return(m, "");
}

static int agent_cancel(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;
	int r = check_caller_and_device(s, m, NULL, ret_err);

	if (r < 0)
		return r;
	finish_session(s, 2, NULL);
	return sd_bus_reply_method_return(m, "");
}

static int agent_request_pin(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;
	const char *device = NULL;
	int r;

	r = sd_bus_message_read(m, "o", &device);
	if (r < 0)
		return r;
	r = check_caller_and_device(s, m, device, ret_err);
	if (r < 0)
		return r;
	if (begin_prompt(s, PROMPT_PIN, m, NULL, NULL) < 0)
		return sd_bus_error_set(ret_err, "org.bluez.Error.Rejected",
					"Pairing rejected or cancelled");
	return 1; /* reply deferred */
}

static int agent_request_passkey(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;
	const char *device = NULL;
	int r;

	r = sd_bus_message_read(m, "o", &device);
	if (r < 0)
		return r;
	r = check_caller_and_device(s, m, device, ret_err);
	if (r < 0)
		return r;
	if (begin_prompt(s, PROMPT_PASSKEY, m, NULL, NULL) < 0)
		return sd_bus_error_set(ret_err, "org.bluez.Error.Rejected",
					"Pairing rejected or cancelled");
	return 1;
}

static int agent_request_confirmation(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;
	const char *device = NULL;
	uint32_t passkey = 0;
	char code[16];
	int r;

	r = sd_bus_message_read(m, "ou", &device, &passkey);
	if (r < 0)
		return r;
	r = check_caller_and_device(s, m, device, ret_err);
	if (r < 0)
		return r;
	snprintf(code, sizeof(code), "%06u", passkey);
	if (begin_prompt(s, PROMPT_CONFIRM, m, "code", code) < 0)
		return sd_bus_error_set(ret_err, "org.bluez.Error.Rejected",
					"Pairing rejected or cancelled");
	return 1;
}

static int agent_request_authorization(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;
	const char *device = NULL;
	int r;

	r = sd_bus_message_read(m, "o", &device);
	if (r < 0)
		return r;
	r = check_caller_and_device(s, m, device, ret_err);
	if (r < 0)
		return r;
	if (begin_prompt(s, PROMPT_AUTHORIZE, m, NULL, NULL) < 0)
		return sd_bus_error_set(ret_err, "org.bluez.Error.Rejected",
					"Pairing rejected or cancelled");
	return 1;
}

static int agent_authorize_service(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;
	const char *device = NULL, *uuid = NULL;
	int r;

	r = sd_bus_message_read(m, "os", &device, &uuid);
	if (r < 0)
		return r;
	r = check_caller_and_device(s, m, device, ret_err);
	if (r < 0)
		return r;
	if (begin_prompt(s, PROMPT_AUTHORIZE, m, "service", uuid) < 0)
		return sd_bus_error_set(ret_err, "org.bluez.Error.Rejected",
					"Pairing rejected or cancelled");
	return 1;
}

static int agent_display_pin(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;
	const char *device = NULL, *pin = NULL;
	char truncated[17];
	int r;

	r = sd_bus_message_read(m, "os", &device, &pin);
	if (r < 0)
		return r;
	r = check_caller_and_device(s, m, device, ret_err);
	if (r < 0)
		return r;
	snprintf(truncated, sizeof(truncated), "%.16s", pin ? pin : "");
	fputs("{\"event\": \"display\", \"kind\": \"pin\", \"code\": ", stdout);
	write_json_str(stdout, truncated);
	fputs("}\n", stdout);
	fflush(stdout);
	return sd_bus_reply_method_return(m, "");
}

static int agent_display_passkey(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;
	const char *device = NULL;
	uint32_t passkey = 0;
	uint16_t entered = 0;
	int r;

	r = sd_bus_message_read(m, "ouq", &device, &passkey, &entered);
	if (r < 0)
		return r;
	r = check_caller_and_device(s, m, device, ret_err);
	if (r < 0)
		return r;
	printf("{\"event\": \"display\", \"kind\": \"passkey\", \"code\": \"%06u\", \"entered\": %u}\n",
	       passkey, (unsigned int)entered);
	fflush(stdout);
	return sd_bus_reply_method_return(m, "");
}

static const sd_bus_vtable agent_vtable[] = {
	SD_BUS_VTABLE_START(0),
	SD_BUS_METHOD("Release", "", "", agent_release, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("Cancel", "", "", agent_cancel, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("RequestPinCode", "o", "s", agent_request_pin, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("RequestPasskey", "o", "u", agent_request_passkey, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("RequestConfirmation", "ou", "", agent_request_confirmation, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("RequestAuthorization", "o", "", agent_request_authorization, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("AuthorizeService", "os", "", agent_authorize_service, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("DisplayPinCode", "os", "", agent_display_pin, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("DisplayPasskey", "ouq", "", agent_display_passkey, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_VTABLE_END
};

/* ---- Asynchronous pairing & connection state machine ---- */

enum connect_poll_result {
	CONNECT_POLL_RETRY = 0,
	CONNECT_POLL_DONE = 1,
	CONNECT_POLL_FAILED = 2,
};

static enum connect_poll_result evaluate_connect_poll(bool props_ok,
						      const struct dev_props *props,
						      int next_attempts)
{
	if (props_ok && props->bonded && props->connected && props->services_resolved)
		return CONNECT_POLL_DONE;
	if (next_attempts >= CONNECT_POLL_MAX) {
		/*
		 * Multi-profile phones (e.g. iOS with 14+ BR/EDR + GATT services)
		 * can stay Connected with active audio while an optional GATT
		 * service delays ServicesResolved. Treat a live bonded link as
		 * connected rather than reporting a false failure.
		 */
		if (props_ok && props->bonded && props->connected)
			return CONNECT_POLL_DONE;
		return CONNECT_POLL_FAILED;
	}
	return CONNECT_POLL_RETRY;
}

static int on_poll_connected(sd_event_source *src, uint64_t usec, void *userdata)
{
	struct session *s = userdata;
	struct dev_props props;
	bool props_ok;
	enum connect_poll_result res;

	(void)src;
	(void)usec;
	if (s->finished)
		return 0;

	props_ok = get_device_props(s, s->device, &props) >= 0;
	s->poll_attempts++;
	res = evaluate_connect_poll(props_ok, &props, s->poll_attempts);
	if (res == CONNECT_POLL_DONE) {
		finish_session(s, 0, NULL);
		return 0;
	}
	if (res == CONNECT_POLL_FAILED) {
		finish_session(s, 1,
			       "Bond saved, but the connection did not finish; try Connect again");
		return 0;
	}
	sd_event_source_unref(s->poll_timer);
	s->poll_timer = NULL;
	sd_event_add_time_relative(s->event, &s->poll_timer, CLOCK_MONOTONIC,
				   CONNECT_POLL_USEC, 0, on_poll_connected, s);
	return 0;
}

static int on_connect_reply(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;
	struct dev_props props;

	(void)ret_err;
	if (s->finished)
		return 0;
	if (sd_bus_message_is_method_error(m, NULL)) {
		const sd_bus_error *e = sd_bus_message_get_error(m);

		sd_journal_print(LOG_WARNING, "pairing %s: Device1.Connect failed: %s: %s", s->device,
				 e && e->name ? e->name : "?", e && e->message ? e->message : "");
		/*
		 * Multi-profile devices (e.g. A2DP + HFP + vendor UUIDs) can have
		 * an optional profile fail inside Device1.Connect even while the
		 * primary link is already bonded and connected.
		 */
		if (get_device_props(s, s->device, &props) >= 0 &&
		    props.bonded && props.connected) {
			s->phase = PHASE_POLL_CONNECTED;
			s->poll_attempts = 0;
			on_poll_connected(NULL, 0, s);
			return 0;
		}
		finish_session(s, 1, "Bluetooth pairing failed. Cancel and try again.");
		return 0;
	}
	sd_journal_print(LOG_INFO, "pairing %s: Device1.Connect done", s->device);
	s->phase = PHASE_POLL_CONNECTED;
	s->poll_attempts = 0;
	on_poll_connected(NULL, 0, s);
	return 0;
}

static void start_connect_step(struct session *s)
{
	struct dev_props props;
	int r;

	if (get_device_props(s, s->device, &props) < 0 || !props.bonded) {
		finish_session(s, 1, "No saved bond was created; pairing was not completed");
		return;
	}
	r = bus_call(CALL_TIMEOUT_USEC, s->bus, s->owner, s->device, PROPS_IF, "Set",
			       NULL, NULL, "ssv", DEVICE_IF, "Trusted", "b", 1);
	if (r < 0) {
		finish_session(s, 1, "Bluetooth pairing failed. Cancel and try again.");
		return;
	}
	/*
	 * Always connect, even when the link pairing brought up is still there
	 * and its services are read: that link carries no profile yet. An
	 * input device (Magic Mouse, Magic Keyboard) only works once
	 * Device1.Connect has connected its HID profile.
	 */
	sd_journal_print(LOG_INFO, "pairing %s: bonded (link %s), Device1.Connect", s->device,
			 props.connected ? "up" : "down");
	emit_msg("progress", "message", "Bond saved. Connecting\xe2\x80\xa6");
	s->phase = PHASE_CONNECTING;
	r = bus_call_async(CONN_TIMEOUT_USEC, s->bus, &s->call_slot, s->owner, s->device,
				     DEVICE_IF, "Connect", on_connect_reply, s, "");
	if (r < 0)
		finish_session(s, 1, "Bluetooth pairing failed. Cancel and try again.");
}

static int on_pair_reply(sd_bus_message *m, void *userdata, sd_bus_error *ret_err)
{
	struct session *s = userdata;

	(void)ret_err;
	s->pair_in_flight = false;
	if (s->finished)
		return 0;
	if (sd_bus_message_is_method_error(m, NULL)) {
		const sd_bus_error *e = sd_bus_message_get_error(m);

		sd_journal_print(LOG_WARNING, "pairing %s: Device1.Pair failed: %s: %s", s->device,
				 e && e->name ? e->name : "?", e && e->message ? e->message : "");
		finish_session(s, 1, "Bluetooth pairing failed. Cancel and try again.");
		return 0;
	}
	sd_journal_print(LOG_INFO, "pairing %s: Device1.Pair done", s->device);
	start_connect_step(s);
	return 0;
}

static void start_pair_or_connect(struct session *s, const struct dev_props *props)
{
	if (!props->bonded) {
		int r;

		emit_msg("progress", "message", "Pairing\xe2\x80\xa6 Keep the accessory nearby.");
		s->pair_in_flight = true;
		s->phase = PHASE_PAIRING;
		r = bus_call_async(PAIR_TIMEOUT_USEC, s->bus, &s->call_slot, s->owner, s->device,
					     DEVICE_IF, "Pair", on_pair_reply, s, "");
		if (r < 0) {
			s->pair_in_flight = false;
			finish_session(s, 1, "Bluetooth pairing failed. Cancel and try again.");
		}
	} else {
		start_connect_step(s);
	}
}

static int on_poll_rediscover(sd_event_source *src, uint64_t usec, void *userdata)
{
	struct session *s = userdata;
	struct dev_props props;
	int found;

	(void)src;
	(void)usec;
	if (s->finished)
		return 0;

	found = find_device(s, s->device, sizeof(s->device), &props);
	if (found > 0 && s->device[0]) {
		start_pair_or_connect(s, &props);
		return 0;
	}
	s->poll_attempts++;
	if (s->poll_attempts >= 120) {
		finish_session(s, 1,
			       "Accessory not rediscovered; switch it off/on and try again");
		return 0;
	}
	sd_event_source_unref(s->poll_timer);
	s->poll_timer = NULL;
	sd_event_add_time_relative(s->event, &s->poll_timer, CLOCK_MONOTONIC,
				   500000ULL, 0, on_poll_rediscover, s);
	return 0;
}

static void handle_repair_accepted(struct session *s)
{
	int r;

	r = bus_call(CALL_TIMEOUT_USEC, s->bus, s->owner, s->adapter, ADAPTER_IF,
			       "RemoveDevice", NULL, NULL, "o", s->device);
	if (r < 0) {
		finish_session(s, 1, "Bluetooth pairing failed. Cancel and try again.");
		return;
	}
	s->device[0] = '\0';
	r = bus_call(CALL_TIMEOUT_USEC, s->bus, s->owner, s->adapter, ADAPTER_IF,
			       "StartDiscovery", NULL, NULL, "");
	if (r < 0) {
		finish_session(s, 1, "Bluetooth pairing failed. Cancel and try again.");
		return;
	}
	s->discovering = true;
	emit_msg("progress", "message",
		 "Switch the accessory off and on again. Waiting for discovery\xe2\x80\xa6");
	s->phase = PHASE_REDISCOVER;
	s->poll_attempts = 0;
	on_poll_rediscover(NULL, 0, s);
}

/* ---- stdin JSON line handler ---- */

static void handle_reply(struct session *s, const struct stdin_msg *m)
{
	enum prompt_kind kind = s->prompt_kind;
	sd_bus_message *call = s->pending_call;

	if (kind == PROMPT_NONE || strcmp(m->id, s->prompt_id) != 0)
		return;

	if (!m->has_accept || !m->accept) {
		clear_prompt(s, true);
		if (kind == PROMPT_REPAIR)
			finish_session(s, 2, NULL);
		return;
	}

	if (kind == PROMPT_PASSKEY) {
		uint32_t pk = 0;

		if (!m->has_value_str) {
			emit_msg("validation_error", "message", "Enter a valid pairing code");
			return;
		}
		if (!validate_passkey(m->value, &pk)) {
			emit_msg("validation_error", "message", "Enter up to six digits");
			return;
		}
		s->pending_call = NULL;
		clear_prompt(s, false);
		if (call) {
			sd_bus_reply_method_return(call, "u", pk);
			sd_bus_message_unref(call);
		}
	} else if (kind == PROMPT_PIN) {
		if (!m->has_value_str) {
			emit_msg("validation_error", "message", "Enter a valid pairing code");
			return;
		}
		if (!validate_pin(m->value)) {
			emit_msg("validation_error", "message",
				 "Enter a PIN of 1\xe2\x80\x93" "16 printable characters");
			return;
		}
		s->pending_call = NULL;
		clear_prompt(s, false);
		if (call) {
			sd_bus_reply_method_return(call, "s", m->value);
			sd_bus_message_unref(call);
		}
	} else if (kind == PROMPT_CONFIRM || kind == PROMPT_AUTHORIZE) {
		s->pending_call = NULL;
		clear_prompt(s, false);
		if (call) {
			sd_bus_reply_method_return(call, "");
			sd_bus_message_unref(call);
		}
	} else if (kind == PROMPT_REPAIR) {
		clear_prompt(s, false);
		handle_repair_accepted(s);
	}
}

static int on_stdin(sd_event_source *src, int fd, uint32_t revents, void *userdata)
{
	struct session *s = userdata;
	ssize_t n;

	(void)src;
	if (revents & (EPOLLHUP | EPOLLERR)) {
		finish_session(s, 2, NULL);
		return 0;
	}

	n = read(fd, s->in_buf + s->in_len, sizeof(s->in_buf) - 1 - s->in_len);
	if (n <= 0) {
		if (n < 0 && (errno == EAGAIN || errno == EINTR))
			return 0;
		finish_session(s, 2, NULL);
		return 0;
	}
	s->in_len += (size_t)n;
	s->in_buf[s->in_len] = '\0';

	while (true) {
		char *nl = memchr(s->in_buf, '\n', s->in_len);
		struct stdin_msg msg;
		size_t line_len;

		if (!nl)
			break;
		*nl = '\0';
		line_len = (size_t)(nl - s->in_buf) + 1;

		if (!parse_stdin_json(s->in_buf, &msg) || strcmp(msg.action, "cancel") == 0) {
			finish_session(s, 2, NULL);
			return 0;
		}
		if (strcmp(msg.action, "reply") == 0)
			handle_reply(s, &msg);

		memmove(s->in_buf, s->in_buf + line_len, s->in_len - line_len);
		s->in_len -= line_len;
		s->in_buf[s->in_len] = '\0';
	}

	if (s->in_len >= sizeof(s->in_buf) - 1) {
		finish_session(s, 2, NULL);
		return 0;
	}
	return 0;
}

static int on_signal(sd_event_source *src, const struct signalfd_siginfo *si, void *userdata)
{
	struct session *s = userdata;

	(void)src;
	(void)si;
	finish_session(s, 2, NULL);
	return 0;
}

static int on_total_timeout(sd_event_source *src, uint64_t usec, void *userdata)
{
	struct session *s = userdata;

	(void)src;
	(void)usec;
	finish_session(s, 1, "Bluetooth service disconnected or pairing timed out");
	return 0;
}

#ifndef BLUETOOTH_PAIR_TEST
/* ---- Result recording (mirrors record_result) ---- */

static void record_result(int code)
{
	const char *value = getenv("OMARCHY_PAIR_RESULT");
	const char *runtime = getenv("XDG_RUNTIME_DIR");
	const char *slash;
	size_t rlen;
	int fd;
	struct stat st;
	char buf[32];
	int len;

	if (!value || !*value || !runtime || !*runtime)
		return;
	slash = strrchr(value, '/');
	rlen = strlen(runtime);
	if (!slash || (size_t)(slash - value) != rlen || strncmp(value, runtime, rlen) != 0)
		return;

	fd = open(value, O_WRONLY | O_NOFOLLOW);
	if (fd < 0)
		return;
	if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode) &&
	    st.st_uid == getuid() && (st.st_mode & 0077) == 0 &&
	    ftruncate(fd, 0) == 0) {
		len = snprintf(buf, sizeof(buf), "%d\n", code);
		if (len > 0) {
			ssize_t unused = write(fd, buf, (size_t)len);
			(void)unused;
		}
	}
	close(fd);
}

/* ---- Main ---- */

static int run_pairing(const char *address)
{
	struct session s;
	struct dev_props props;
	sd_bus_message *reply = NULL;
	const char *owner = NULL;
	const char *display_name;
	char name_trunc[129];
	bool powered = false, pairable = false;
	sigset_t ss;
	int r, flags;

	memset(&s, 0, sizeof(s));
	snprintf(s.address, sizeof(s.address), "%s", address);
	s.exit_code = 1;

	emit_theme();

	r = sd_event_default(&s.event);
	if (r < 0)
		goto err_generic;
	r = sd_bus_open_system(&s.bus);
	if (r < 0) {
		finish_session(&s, 1, "Bluetooth service is unavailable");
		goto out;
	}
	r = sd_bus_attach_event(s.bus, s.event, SD_EVENT_PRIORITY_NORMAL);
	if (r < 0)
		goto err_generic;

	sigemptyset(&ss);
	sigaddset(&ss, SIGINT);
	sigaddset(&ss, SIGTERM);
	sigprocmask(SIG_BLOCK, &ss, NULL);
	sd_event_add_signal(s.event, &s.sigint_src, SIGINT, on_signal, &s);
	sd_event_add_signal(s.event, &s.sigterm_src, SIGTERM, on_signal, &s);

	flags = fcntl(STDIN_FILENO, F_GETFL, 0);
	if (flags >= 0)
		fcntl(STDIN_FILENO, F_SETFL, flags | O_NONBLOCK);
	sd_event_add_io(s.event, &s.stdin_src, STDIN_FILENO, EPOLLIN, on_stdin, &s);
	sd_event_add_time_relative(s.event, &s.total_timer, CLOCK_MONOTONIC,
				   TOTAL_TIMEOUT_USEC, 0, on_total_timeout, &s);

	/* Resolve org.bluez unique name */
	r = bus_call(CALL_TIMEOUT_USEC, s.bus, "org.freedesktop.DBus", "/org/freedesktop/DBus",
			       "org.freedesktop.DBus", "GetNameOwner",
			       NULL, &reply, "s", BLUEZ_BUS);
	if (r < 0 || sd_bus_message_read(reply, "s", &owner) < 0 || !owner || !*owner) {
		sd_bus_message_unref(reply);
		finish_session(&s, 1, "Bluetooth service is unavailable");
		goto out;
	}
	snprintf(s.owner, sizeof(s.owner), "%s", owner);
	sd_bus_message_unref(reply);

	if (find_device(&s, s.device, sizeof(s.device), &props) <= 0 || !s.device[0]) {
		finish_session(&s, 1, "Device unavailable; rescan and try again");
		goto out;
	}
	snprintf(s.adapter, sizeof(s.adapter), "%s", props.adapter);
	display_name = props.alias[0] ? props.alias : (props.name[0] ? props.name : s.address);
	snprintf(name_trunc, sizeof(name_trunc), "%.128s", display_name);
	emit_msg("device", "name", name_trunc);

	if (get_adapter_flags(&s, s.adapter, &powered, &pairable) < 0)
		goto err_generic;
	if (!powered) {
		finish_session(&s, 1, "Bluetooth is off");
		goto out;
	}

	s.restore_pairable = !pairable;
	r = sd_bus_add_object_vtable(s.bus, &s.vtable_slot, AGENT_PATH,
				     AGENT_IF, agent_vtable, &s);
	if (r < 0)
		goto err_generic;

	r = bus_call(CALL_TIMEOUT_USEC, s.bus, s.owner, "/org/bluez", AGENTMGR_IF,
			       "RegisterAgent", NULL, NULL, "os", AGENT_PATH, "KeyboardDisplay");
	if (r < 0)
		goto err_generic;
	s.registered = true;

	if (s.restore_pairable) {
		r = bus_call(CALL_TIMEOUT_USEC, s.bus, s.owner, s.adapter, PROPS_IF, "Set",
				       NULL, NULL, "ssv", ADAPTER_IF, "Pairable", "b", 1);
		if (r < 0)
			goto err_generic;
	}

	if (needs_repair(&props)) {
		s.phase = PHASE_WAIT_REPAIR_PROMPT;
		if (begin_prompt(&s, PROMPT_REPAIR, NULL, NULL, NULL) < 0)
			goto err_generic;
	} else {
		start_pair_or_connect(&s, &props);
	}

	if (!s.finished)
		sd_event_loop(s.event);
	goto out;

err_generic:
	finish_session(&s, 1, "Bluetooth pairing failed. Cancel and try again.");
out:
	cleanup_session(&s);
	return s.exit_code;
}

int main(int argc, char **argv)
{
	const char *runtime;
	char lock_path[PATH_MAX], addr_up[18];
	struct stat st;
	int lock_fd, i, code = 1;

	if (argc != 2 || !is_valid_mac(argv[1])) {
		emit_msg("error", "message",
			 "Cannot start pairing; another request may be active.");
		record_result(1);
		return 1;
	}
	for (i = 0; i < 17; i++)
		addr_up[i] = (char)toupper((unsigned char)argv[1][i]);
	addr_up[17] = '\0';

	runtime = getenv("XDG_RUNTIME_DIR");
	if (!runtime || !*runtime || lstat(runtime, &st) != 0 ||
	    !S_ISDIR(st.st_mode) || st.st_uid != getuid() || (st.st_mode & 0077) != 0 ||
	    snprintf(lock_path, sizeof(lock_path), "%s/omarchy-bluetooth-pair.lock", runtime) >= (int)sizeof(lock_path)) {
		emit_msg("error", "message",
			 "Cannot start pairing; another request may be active.");
		record_result(1);
		return 1;
	}

	lock_fd = open(lock_path, O_WRONLY | O_CREAT | O_NOFOLLOW, 0600);
	if (lock_fd < 0 || flock(lock_fd, LOCK_EX | LOCK_NB) != 0) {
		if (lock_fd >= 0)
			close(lock_fd);
		emit_msg("error", "message",
			 "Cannot start pairing; another request may be active.");
		record_result(1);
		return 1;
	}

	code = run_pairing(addr_up);
	close(lock_fd);
	record_result(code);
	return code;
}
#endif
