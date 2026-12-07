/*
 * omarchy-launcher-recent-files: list recently used files from GTK's
 * recently-used.xbel, newest first, with the default app from xdg-mime, as JSON.
 *
 * Usage: omarchy-launcher-recent-files [count]
 *
 * Build: cc -O2 -Wall -Wextra -Werror -std=c99 launcher-recent-files.c -o omarchy-launcher-recent-files
 */
#define _DEFAULT_SOURCE

#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

/* How long xdg-mime may take to name a default app. */
#define XDG_MIME_TIMEOUT_MS 3000L

struct recent_row {
	char *path;
	char *mime;
	double timestamp;
};

struct mime_cache_entry {
	char *mime;
	char *app;
};

static char *xstrdup(const char *s)
{
	size_t n = strlen(s) + 1;
	char *p = malloc(n);

	if (p)
		memcpy(p, s, n);
	return p;
}

static char *read_file_all(const char *path)
{
	FILE *fp = fopen(path, "rb");
	char *buf;
	long sz;
	size_t n;

	if (!fp)
		return NULL;
	if (fseek(fp, 0, SEEK_END) != 0 || (sz = ftell(fp)) < 0 || fseek(fp, 0, SEEK_SET) != 0) {
		fclose(fp);
		return NULL;
	}
	if (sz > 16 * 1024 * 1024) {
		fclose(fp);
		return NULL;
	}
	buf = malloc((size_t)sz + 1);
	if (!buf) {
		fclose(fp);
		return NULL;
	}
	n = fread(buf, 1, (size_t)sz, fp);
	fclose(fp);
	buf[n] = '\0';
	return buf;
}

/* Parse ISO-8601 timestamp (e.g. 2026-12-06T15:00:00Z or with .frac / +HH:MM) */
static double parse_iso8601(const char *s)
{
	int y, mon, d, h, m, sec;
	struct tm tm;
	const char *p;
	double frac = 0.0;
	int tz_off = 0;
	time_t t;

	if (!s || !*s)
		return 0.0;
	if (sscanf(s, "%d-%d-%dT%d:%d:%d", &y, &mon, &d, &h, &m, &sec) != 6)
		return 0.0;
	memset(&tm, 0, sizeof(tm));
	tm.tm_year = y - 1900;
	tm.tm_mon = mon - 1;
	tm.tm_mday = d;
	tm.tm_hour = h;
	tm.tm_min = m;
	tm.tm_sec = sec;

	p = strchr(s, 'T');
	if (!p)
		return 0.0;
	p++;
	while (*p && *p != '.' && *p != 'Z' && *p != '+' && *p != '-')
		p++;
	if (*p == '.') {
		double scale = 0.1;

		p++;
		while (isdigit((unsigned char)*p)) {
			frac += (*p - '0') * scale;
			scale *= 0.1;
			p++;
		}
	}
	if (*p == '+' || *p == '-') {
		int sign = (*p == '-') ? -1 : 1;
		int tzh = 0, tzm = 0;

		if (sscanf(p + 1, "%2d:%2d", &tzh, &tzm) >= 1)
			tz_off = sign * (tzh * 3600 + tzm * 60);
	}

	t = timegm(&tm);
	if (t == (time_t)-1)
		return 0.0;
	return (double)t - (double)tz_off + frac;
}

static int hex_val(char c)
{
	if (c >= '0' && c <= '9')
		return c - '0';
	if (c >= 'a' && c <= 'f')
		return 10 + (c - 'a');
	if (c >= 'A' && c <= 'F')
		return 10 + (c - 'A');
	return -1;
}

/* Decode XML entities in-place */
static void xml_unescape(char *s)
{
	char *r = s, *w = s;

	while (*r) {
		if (*r == '&') {
			if (strncmp(r, "&amp;", 5) == 0) {
				*w++ = '&';
				r += 5;
			} else if (strncmp(r, "&lt;", 4) == 0) {
				*w++ = '<';
				r += 4;
			} else if (strncmp(r, "&gt;", 4) == 0) {
				*w++ = '>';
				r += 4;
			} else if (strncmp(r, "&quot;", 6) == 0) {
				*w++ = '"';
				r += 6;
			} else if (strncmp(r, "&apos;", 6) == 0) {
				*w++ = '\'';
				r += 6;
			} else if (r[1] == '#') {
				char *semi = strchr(r, ';');

				if (semi && semi - r < 12) {
					unsigned long v = (r[2] == 'x' || r[2] == 'X') ?
						strtoul(r + 3, NULL, 16) : strtoul(r + 2, NULL, 10);
					if (v > 0 && v < 128)
						*w++ = (char)v;
					r = semi + 1;
				} else {
					*w++ = *r++;
				}
			} else {
				*w++ = *r++;
			}
		} else {
			*w++ = *r++;
		}
	}
	*w = '\0';
}

/* Percent-decode URL path in-place */
static void url_unquote(char *s)
{
	char *r = s, *w = s;

	while (*r) {
		if (*r == '%' && r[1] && r[2]) {
			int hi = hex_val(r[1]);
			int lo = hex_val(r[2]);

			if (hi >= 0 && lo >= 0) {
				*w++ = (char)((hi << 4) | lo);
				r += 3;
				continue;
			}
		}
		*w++ = *r++;
	}
	*w = '\0';
}

/* Extract attribute value from an XML tag [tag_start, tag_end) */
static bool get_xml_attr(const char *tag_start, const char *tag_end,
			 const char *attr, char *out, size_t out_sz)
{
	size_t alen = strlen(attr);
	const char *p = tag_start;

	while (p < tag_end) {
		while (p < tag_end && !isspace((unsigned char)*p))
			p++;
		while (p < tag_end && isspace((unsigned char)*p))
			p++;
		if (p + alen + 1 < tag_end && strncmp(p, attr, alen) == 0 && p[alen] == '=') {
			const char *v = p + alen + 1;
			char q = *v++;
			const char *end;
			size_t len;

			if (q != '"' && q != '\'')
				continue;
			end = memchr(v, q, (size_t)(tag_end - v));
			if (!end)
				return false;
			len = (size_t)(end - v);
			if (len >= out_sz)
				len = out_sz - 1;
			memcpy(out, v, len);
			out[len] = '\0';
			xml_unescape(out);
			return true;
		}
	}
	return false;
}

static int cmp_rows_desc(const void *a, const void *b)
{
	const struct recent_row *ra = a;
	const struct recent_row *rb = b;

	if (rb->timestamp > ra->timestamp)
		return 1;
	if (rb->timestamp < ra->timestamp)
		return -1;
	return 0;
}

static const char *query_default_app(const char *mime,
				     struct mime_cache_entry **cache,
				     size_t *cache_len)
{
	int pfd[2];
	pid_t pid;
	char buf[256];
	ssize_t n;
	size_t i, total = 0;
	struct mime_cache_entry *grown;

	if (!mime || !*mime)
		return "";

	for (i = 0; i < *cache_len; i++) {
		if (strcmp((*cache)[i].mime, mime) == 0)
			return (*cache)[i].app;
	}

	buf[0] = '\0';
	if (pipe(pfd) == 0) {
		pid = fork();
		if (pid == 0) {
			/* Its own process group, so a timeout reaches xdg-mime's children too. */
			setpgid(0, 0);
			close(pfd[0]);
			dup2(pfd[1], STDOUT_FILENO);
			close(pfd[1]);
			execlp("xdg-mime", "xdg-mime", "query", "default", mime, (char *)NULL);
			_exit(127);
		}
		close(pfd[1]);
		if (pid > 0) {
			struct timespec start, now;
			bool timed_out = false;

			setpgid(pid, pid);
			/* Give up after XDG_MIME_TIMEOUT_MS, as the Python helper did (3 s). */
			clock_gettime(CLOCK_MONOTONIC, &start);
			for (;;) {
				struct pollfd pfd_read = { .fd = pfd[0], .events = POLLIN };
				long elapsed;
				int ready;

				clock_gettime(CLOCK_MONOTONIC, &now);
				elapsed = (now.tv_sec - start.tv_sec) * 1000L +
					  (now.tv_nsec - start.tv_nsec) / 1000000L;
				if (elapsed >= XDG_MIME_TIMEOUT_MS) {
					timed_out = true;
					break;
				}
				ready = poll(&pfd_read, 1, (int)(XDG_MIME_TIMEOUT_MS - elapsed));
				if (ready < 0 && errno == EINTR)
					continue;
				if (ready <= 0) {
					timed_out = true;
					break;
				}
				n = read(pfd[0], buf + total, sizeof(buf) - 1 - total);
				if (n < 0 && errno == EINTR)
					continue;
				if (n <= 0)
					break;
				total += (size_t)n;
				if (total == sizeof(buf) - 1) {
					/* An answer this long is no desktop entry name. */
					timed_out = true;
					break;
				}
			}
			if (timed_out) {
				kill(-pid, SIGKILL);
				kill(pid, SIGKILL);
				total = 0;
			}
			buf[total] = '\0';
			while (waitpid(pid, NULL, 0) < 0 && errno == EINTR)
				;
		}
		close(pfd[0]);
	}
	while (total > 0 && isspace((unsigned char)buf[total - 1]))
		buf[--total] = '\0';

	grown = realloc(*cache, (*cache_len + 1) * sizeof(*grown));
	if (!grown)
		return "";
	*cache = grown;
	(*cache)[*cache_len].mime = xstrdup(mime);
	(*cache)[*cache_len].app = xstrdup(buf);
	(*cache_len)++;
	return (*cache)[*cache_len - 1].app;
}

/* A JSON number with the fewest digits that read back as the same double. */
static void print_json_number(double value)
{
	char text[40];
	int precision;

	for (precision = 1; precision <= 17; precision++) {
		snprintf(text, sizeof(text), "%.*g", precision, value);
		if (strtod(text, NULL) == value)
			break;
	}
	fputs(text, stdout);
}

static void print_json_str(const char *s)
{
	putchar('"');
	for (; *s; s++) {
		unsigned char c = (unsigned char)*s;

		if (c == '"' || c == '\\') {
			putchar('\\');
			putchar(c);
		} else if (c == '\n') {
			fputs("\\n", stdout);
		} else if (c == '\r') {
			fputs("\\r", stdout);
		} else if (c == '\t') {
			fputs("\\t", stdout);
		} else if (c < 0x20) {
			printf("\\u%04x", c);
		} else {
			putchar(c);
		}
	}
	putchar('"');
}

int main(int argc, char **argv)
{
	long count = (argc > 1) ? strtol(argv[1], NULL, 10) : 8;
	const char *xdg_data = getenv("XDG_DATA_HOME");
	const char *home = getenv("HOME");
	char xbel_path[PATH_MAX];
	char *xml, *p;
	struct recent_row *rows = NULL;
	size_t n_rows = 0, cap_rows = 0, i, limit;
	struct mime_cache_entry *cache = NULL;
	size_t cache_len = 0;

	if (count < 0)
		count = 0;
	if (!home)
		home = "";

	if (xdg_data && *xdg_data)
		snprintf(xbel_path, sizeof(xbel_path), "%s/recently-used.xbel", xdg_data);
	else
		snprintf(xbel_path, sizeof(xbel_path), "%s/.local/share/recently-used.xbel", home);

	xml = read_file_all(xbel_path);
	if (!xml) {
		puts("[]");
		return 0;
	}

	p = xml;
	while ((p = strstr(p, "<bookmark")) != NULL) {
		const char *tag_end, *close_bm, *mime_tag, *mime_end;
		char href[PATH_MAX], ts_buf[64], mime_buf[256];
		char *path_start;
		struct stat st;
		double best = 0.0, t;

		if (!isspace((unsigned char)p[9]) && p[9] != '>') {
			p += 9;
			continue;
		}
		tag_end = strchr(p, '>');
		if (!tag_end)
			break;
		close_bm = strstr(tag_end, "</bookmark>");
		if (!close_bm)
			close_bm = tag_end;

		if (get_xml_attr(p, tag_end, "href", href, sizeof(href)) &&
		    strncmp(href, "file://", 7) == 0) {
			path_start = href + 7;
			/* Strip optional host before leading slash (file://localhost/...) */
			if (*path_start != '/') {
				char *slash = strchr(path_start, '/');

				path_start = slash ? slash : path_start;
			}
			url_unquote(path_start);
			if (stat(path_start, &st) == 0 && S_ISREG(st.st_mode)) {
				if (get_xml_attr(p, tag_end, "added", ts_buf, sizeof(ts_buf))) {
					t = parse_iso8601(ts_buf);
					if (t > best)
						best = t;
				}
				if (get_xml_attr(p, tag_end, "modified", ts_buf, sizeof(ts_buf))) {
					t = parse_iso8601(ts_buf);
					if (t > best)
						best = t;
				}
				if (get_xml_attr(p, tag_end, "visited", ts_buf, sizeof(ts_buf))) {
					t = parse_iso8601(ts_buf);
					if (t > best)
						best = t;
				}

				mime_buf[0] = '\0';
				mime_tag = strstr(tag_end, "mime-type");
				if (mime_tag && mime_tag < close_bm) {
					mime_end = strchr(mime_tag, '>');
					if (mime_end && mime_end <= close_bm)
						get_xml_attr(mime_tag, mime_end, "type",
							     mime_buf, sizeof(mime_buf));
				}

				if (n_rows == cap_rows) {
					size_t ncap = cap_rows ? cap_rows * 2 : 32;
					struct recent_row *nr = realloc(rows, ncap * sizeof(*nr));

					if (!nr)
						break;
					rows = nr;
					cap_rows = ncap;
				}
				rows[n_rows].path = xstrdup(path_start);
				rows[n_rows].mime = xstrdup(mime_buf);
				rows[n_rows].timestamp = best;
				n_rows++;
			}
		}
		p = (char *)(close_bm > tag_end ? close_bm + 11 : tag_end + 1);
	}

	if (n_rows > 1)
		qsort(rows, n_rows, sizeof(*rows), cmp_rows_desc);

	limit = ((size_t)count < n_rows) ? (size_t)count : n_rows;
	putchar('[');
	for (i = 0; i < limit; i++) {
		const char *path = rows[i].path;
		const char *slash = strrchr(path, '/');
		const char *base = slash ? slash + 1 : path;
		char folder[PATH_MAX];
		size_t hlen = strlen(home);
		const char *app;

		if (slash == path) {
			strcpy(folder, "/");
		} else if (slash) {
			size_t dlen = (size_t)(slash - path);

			if (dlen >= sizeof(folder))
				dlen = sizeof(folder) - 1;
			memcpy(folder, path, dlen);
			folder[dlen] = '\0';
		} else {
			strcpy(folder, ".");
		}

		if (hlen > 0 && strncmp(folder, home, hlen) == 0 &&
		    (folder[hlen] == '\0' || folder[hlen] == '/')) {
			char short_folder[PATH_MAX];

			snprintf(short_folder, sizeof(short_folder), "~%s", folder + hlen);
			strcpy(folder, short_folder);
		}

		app = query_default_app(rows[i].mime, &cache, &cache_len);
		if (i > 0)
			fputs(", ", stdout);
		fputs("{\"path\": ", stdout);
		print_json_str(path);
		fputs(", \"name\": ", stdout);
		print_json_str(base);
		fputs(", \"folder\": ", stdout);
		print_json_str(folder);
		fputs(", \"time\": ", stdout);
		print_json_number(rows[i].timestamp);
		fputs(", \"app\": ", stdout);
		print_json_str(app);
		putchar('}');
	}
	puts("]");

	for (i = 0; i < n_rows; i++) {
		free(rows[i].path);
		free(rows[i].mime);
	}
	free(rows);
	for (i = 0; i < cache_len; i++) {
		free(cache[i].mime);
		free(cache[i].app);
	}
	free(cache);
	free(xml);
	return 0;
}
