/*
 * omarchy-render-labwc-theme: map an Omarchy colors.toml and shell.toml palette
 * to labwc's Openbox-style themerc on stdout.
 *
 * Usage: omarchy-render-labwc-theme <colors.toml> <shell.toml>
 *
 * Build: cc -O2 -Wall -Wextra -Werror -std=c99 render-labwc-theme.c -o omarchy-render-labwc-theme
 */
#define _POSIX_C_SOURCE 200809L

#include <ctype.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_KV 256

struct kv {
	char key[64];
	char val[128];
};

static bool is_ident_char(unsigned char c)
{
	return isalnum(c) || c == '_' || c == '-';
}

static bool is_hex_color(const char *s, size_t len)
{
	size_t i;

	/* As the Python renderer read them: # and 6 to 8 hex digits. */
	if (len < 7 || len > 9)
		return false;
	if (s[0] != '#')
		return false;
	for (i = 1; i < len; i++) {
		if (!isxdigit((unsigned char)s[i]))
			return false;
	}
	return true;
}

static int parse_toml_values(const char *path, const char *want_section,
			     struct kv *out, int max_kv)
{
	FILE *fp = fopen(path, "r");
	char line[1024];
	char current_section[128] = "";
	int count = 0;

	if (!fp) {
		fprintf(stderr, "Cannot open %s\n", path);
		return -1;
	}

	while (fgets(line, sizeof(line), fp)) {
		char *p = line;
		char *end;

		while (*p && isspace((unsigned char)*p))
			p++;
		end = p + strlen(p);
		while (end > p && isspace((unsigned char)end[-1]))
			end--;
		*end = '\0';

		if (*p == '\0' || *p == '#')
			continue;

		/* Section header: [name] */
		if (*p == '[' && end > p + 2 && end[-1] == ']') {
			size_t slen = (size_t)(end - p - 2);

			if (!memchr(p + 1, ']', slen) && slen < sizeof(current_section)) {
				memcpy(current_section, p + 1, slen);
				current_section[slen] = '\0';
			}
			continue;
		}

		if (want_section && strcmp(current_section, want_section) != 0)
			continue;

		/* key = "value" [# comment] */
		{
			char *kstart = p;
			char *kend, *vstart, *vend, *rest;
			size_t klen, vlen;

			while (*p && is_ident_char((unsigned char)*p))
				p++;
			kend = p;
			klen = (size_t)(kend - kstart);
			if (klen == 0 || klen >= sizeof(out[0].key))
				continue;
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
			if (vlen >= sizeof(out[0].val))
				continue;

			/*
			 * Only colour values count, in both files: a Hyprland gradient
			 * in shell.toml is not a colour, so the border falls back to
			 * the palette's accent, as it always has.
			 */
			if (!is_hex_color(vstart, vlen))
				continue;

			if (count < max_kv) {
				memcpy(out[count].key, kstart, klen);
				out[count].key[klen] = '\0';
				memcpy(out[count].val, vstart, vlen);
				out[count].val[vlen] = '\0';
				count++;
			}
		}
	}

	fclose(fp);
	return count;
}

static const char *kv_get(const struct kv *kvs, int count, const char *key)
{
	int i;

	for (i = count - 1; i >= 0; i--) {
		if (strcmp(kvs[i].key, key) == 0)
			return kvs[i].val;
	}
	return NULL;
}

static bool extract_active_hex(const char *border, char out[8])
{
	const char *p;

	for (p = border; *p; p++) {
		if (*p == '#') {
			int i;

			for (i = 1; i <= 6 && isxdigit((unsigned char)p[i]); i++)
				;
			if (i == 7) {
				out[0] = '#';
				memcpy(out + 1, p + 1, 6);
				out[7] = '\0';
				return true;
			}
		} else if (strncmp(p, "rgba(", 5) == 0) {
			int i;

			for (i = 0; i < 6 && isxdigit((unsigned char)p[5 + i]); i++)
				;
			if (i == 6 &&
			    (p[11] == ')' ||
			     (isxdigit((unsigned char)p[11]) &&
			      isxdigit((unsigned char)p[12]) && p[13] == ')'))) {
				out[0] = '#';
				memcpy(out + 1, p + 5, 6);
				out[7] = '\0';
				return true;
			}
		}
	}
	return false;
}

static void parent_dir_name(const char *path, char *out, size_t out_sz)
{
	const char *slash = strrchr(path, '/');
	const char *p, *start;
	size_t len;

	if (!slash || slash == path) {
		snprintf(out, out_sz, ".");
		return;
	}
	p = slash;
	while (p > path && p[-1] == '/')
		p--;
	start = p;
	while (start > path && start[-1] != '/')
		start--;
	len = (size_t)(p - start);
	if (len == 0) {
		snprintf(out, out_sz, ".");
		return;
	}
	if (len >= out_sz)
		len = out_sz - 1;
	memcpy(out, start, len);
	out[len] = '\0';
}

int main(int argc, char **argv)
{
	static const char *const required[] = {
		"accent", "background", "dark_background", "dark_foreground",
		"foreground", "lighter_background", "selection"
	};
	struct kv colors[MAX_KV], hyprland[MAX_KV];
	int n_colors, n_hypr;
	const char *border, *yellow;
	char active[8], theme_name[128];
	size_t i;

	if (argc != 3) {
		fprintf(stderr, "Usage: omarchy-render-labwc-theme <colors.toml> <shell.toml>\n");
		return 1;
	}

	n_colors = parse_toml_values(argv[1], NULL, colors, MAX_KV);
	if (n_colors < 0)
		return 1;
	n_hypr = parse_toml_values(argv[2], "hyprland", hyprland, MAX_KV);
	if (n_hypr < 0)
		return 1;

	/* required[] is sorted, so the message lists the keys in order. */
	{
		bool missing = false;

		for (i = 0; i < sizeof(required) / sizeof(required[0]); i++) {
			if (!kv_get(colors, n_colors, required[i])) {
				fprintf(stderr, "%s%s", missing ? ", " : "Missing palette keys: ", required[i]);
				missing = true;
			}
		}
		if (missing) {
			fputc('\n', stderr);
			return 1;
		}
	}

	border = kv_get(hyprland, n_hypr, "active-border");
	if (!border)
		border = kv_get(colors, n_colors, "accent");
	if (!extract_active_hex(border, active)) {
		fprintf(stderr, "Unsupported active border: %s\n", border);
		return 1;
	}

	parent_dir_name(argv[1], theme_name, sizeof(theme_name));
	yellow = kv_get(colors, n_colors, "yellow");
	if (!yellow)
		yellow = "#e0af68";

	printf("# Generated from Omarchy %s colors.toml and shell.toml.\n"
	       "# Hyprland default/looknfeel.lua: 2px border, inactive #595959aa,\n"
	       "# rounding 0, shadow off, blur off. labwc keeps functional titlebar buttons.\n"
	       "border.width: 2\n"
	       "window.active.border.color: %s\n"
	       "window.inactive.border.color: #595959aa\n"
	       "window.active.title.bg: Solid\n"
	       "window.active.title.bg.color: %s\n"
	       "window.inactive.title.bg: Solid\n"
	       "window.inactive.title.bg.color: %s\n"
	       "window.active.label.text.color: %s\n"
	       "window.inactive.label.text.color: %s\n"
	       "window.label.text.justify: Left\n"
	       "window.titlebar.padding.width: 10\n"
	       "window.titlebar.padding.height: 2\n"
	       "window.button.width: 24\n"
	       "window.button.height: 26\n"
	       "window.button.spacing: 2\n"
	       "window.active.button.unpressed.image.color: %s\n"
	       "window.inactive.button.unpressed.image.color: %s\n"
	       "window.button.hover.bg.color: %s33\n"
	       "window.button.hover.bg.corner-radius: 0\n"
	       "menu.items.bg.color: %s\n"
	       "menu.items.text.color: %s\n"
	       "menu.items.active.bg.color: %s\n"
	       "menu.items.active.text.color: %s\n"
	       "menu.border.color: %s\n"
	       "menu.border.width: 2\n"
	       "osd.bg.color: %s\n"
	       "osd.label.text.color: %s\n"
	       "osd.border.color: %s\n"
	       "osd.border.width: 2\n"
	       "# Pixman uses an outline for snapping. Match Omarchy's focused border and\n"
	       "# background rather than labwc's unrelated default OSD preview colours.\n"
	       "snapping.overlay.edge.bg.enabled: no\n"
	       "snapping.overlay.region.bg.enabled: no\n"
	       "snapping.overlay.edge.border.enabled: yes\n"
	       "snapping.overlay.region.border.enabled: yes\n"
	       "snapping.overlay.edge.border.width: 2\n"
	       "snapping.overlay.region.border.width: 2\n"
	       "snapping.overlay.edge.border.color: %s,%s\n"
	       "snapping.overlay.region.border.color: %s,%s\n"
	       "overview.attention.color: %s\n\n",
	       theme_name,
	       active,
	       kv_get(colors, n_colors, "lighter_background"),
	       kv_get(colors, n_colors, "dark_background"),
	       kv_get(colors, n_colors, "foreground"),
	       kv_get(colors, n_colors, "dark_foreground"),
	       kv_get(colors, n_colors, "foreground"),
	       kv_get(colors, n_colors, "dark_foreground"),
	       active,
	       kv_get(colors, n_colors, "background"),
	       kv_get(colors, n_colors, "foreground"),
	       kv_get(colors, n_colors, "selection"),
	       kv_get(colors, n_colors, "foreground"),
	       active,
	       kv_get(colors, n_colors, "background"),
	       kv_get(colors, n_colors, "foreground"),
	       active,
	       active, kv_get(colors, n_colors, "background"),
	       active, kv_get(colors, n_colors, "background"),
	       yellow);
	return 0;
}
