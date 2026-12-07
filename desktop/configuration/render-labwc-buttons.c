/*
 * omarchy-render-labwc-buttons: render crisp, theme-coloured labwc SVG
 * titlebar controls.
 *
 * Usage: omarchy-render-labwc-buttons <colors.toml> <theme-dir>
 *
 * Build: cc -O2 -Wall -Wextra -Werror -std=c99 render-labwc-buttons.c -o omarchy-render-labwc-buttons
 */
#define _POSIX_C_SOURCE 200809L

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static bool is_ident_char(unsigned char c)
{
	return isalnum(c) || c == '_' || c == '-';
}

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

static int mkdir_p(const char *dir)
{
	char buf[PATH_MAX];
	size_t len = strlen(dir);
	char *p;

	if (len == 0 || len >= sizeof(buf))
		return -1;
	memcpy(buf, dir, len + 1);
	for (p = buf + 1; *p; p++) {
		if (*p == '/') {
			*p = '\0';
			if (mkdir(buf, 0755) != 0 && errno != EEXIST)
				return -1;
			*p = '/';
		}
	}
	if (mkdir(buf, 0755) != 0 && errno != EEXIST)
		return -1;
	return 0;
}

int main(int argc, char **argv)
{
	static const struct {
		const char *name;
		const char *shape;
	} shapes[] = {
		{ "iconify", "<path d=\"M9 12H15\"/>" },
		{ "max", "<rect x=\"9\" y=\"9\" width=\"6\" height=\"6\"/>" },
		{ "max_toggled", "<path d=\"M8 13V8H14V10M10 10H16V16H10Z\"/>" },
		{ "close", "<path d=\"M9 9L15 15M15 9L9 15\"/>" },
	};
	char fg[8] = "", dark_fg[8] = "";
	char line[1024];
	FILE *fp;
	const char *states[2] = { "active", "inactive" };
	const char *state_colors[2];
	size_t s, i;

	if (argc != 3) {
		fprintf(stderr, "Usage: omarchy-render-labwc-buttons <colors.toml> <theme-dir>\n");
		return 1;
	}

	fp = fopen(argv[1], "r");
	if (!fp) {
		fprintf(stderr, "Cannot open %s: %s\n", argv[1], strerror(errno));
		return 1;
	}
	while (fgets(line, sizeof(line), fp)) {
		char *p = line, *kstart, *kend, *vstart, *vend, *rest;
		size_t klen, vlen;

		while (*p && isspace((unsigned char)*p))
			p++;
		kstart = p;
		while (*p && is_ident_char((unsigned char)*p))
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
		rest = vend + 1;
		while (*rest && isspace((unsigned char)*rest))
			rest++;
		if (*rest != '\0' && *rest != '#')
			continue;
		vlen = (size_t)(vend - vstart);
		if (!is_hex6(vstart, vlen))
			continue;

		if (klen == 10 && strncmp(kstart, "foreground", 10) == 0) {
			memcpy(fg, vstart, 7);
			fg[7] = '\0';
		} else if (klen == 15 && strncmp(kstart, "dark_foreground", 15) == 0) {
			memcpy(dark_fg, vstart, 7);
			dark_fg[7] = '\0';
		}
	}
	fclose(fp);

	if (!fg[0] || !dark_fg[0]) {
		fprintf(stderr, "Missing foreground or dark_foreground in %s\n", argv[1]);
		return 1;
	}

	if (mkdir_p(argv[2]) != 0) {
		fprintf(stderr, "Cannot create %s: %s\n", argv[2], strerror(errno));
		return 1;
	}

	state_colors[0] = fg;
	state_colors[1] = dark_fg;

	for (s = 0; s < 2; s++) {
		for (i = 0; i < sizeof(shapes) / sizeof(shapes[0]); i++) {
			char final_path[PATH_MAX], tmp_path[PATH_MAX], hover_path[PATH_MAX];
			int fd;
			FILE *out;

			if (snprintf(final_path, sizeof(final_path), "%s/%s-%s.svg",
				     argv[2], shapes[i].name, states[s]) >= (int)sizeof(final_path) ||
			    snprintf(tmp_path, sizeof(tmp_path), "%s.next",
				     final_path) >= (int)sizeof(tmp_path) ||
			    snprintf(hover_path, sizeof(hover_path), "%s/%s_hover-%s.svg",
				     argv[2], shapes[i].name, states[s]) >= (int)sizeof(hover_path)) {
				fprintf(stderr, "Path too long\n");
				return 1;
			}

			fd = open(tmp_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
			if (fd < 0) {
				fprintf(stderr, "%s: %s\n", tmp_path, strerror(errno));
				return 1;
			}
			out = fdopen(fd, "w");
			if (!out) {
				close(fd);
				return 1;
			}
			fprintf(out,
				"<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"24\" height=\"24\" viewBox=\"0 0 24 24\">"
				"<g fill=\"none\" stroke=\"%s\" stroke-width=\"1\" stroke-linecap=\"square\">"
				"%s</g></svg>\n",
				state_colors[s], shapes[i].shape);
			if (fflush(out) != 0 || fchmod(fd, 0644) != 0 || fclose(out) != 0) {
				fprintf(stderr, "%s: %s\n", tmp_path, strerror(errno));
				return 1;
			}
			if (rename(tmp_path, final_path) != 0) {
				fprintf(stderr, "%s: %s\n", final_path, strerror(errno));
				return 1;
			}
			/* Labwc draws its hover background only without a dedicated hover icon. */
			unlink(hover_path);
		}
	}
	return 0;
}
