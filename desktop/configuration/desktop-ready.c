/*
 * omarchy-desktop-ready: record Wayland session readiness for the installer
 * and desktop session.
 *
 * Without an argument, writes $XDG_RUNTIME_DIR/omarchy-desktop-ready.json.
 * With "pin-screen", writes /run/omarchy-session/ready.json.
 *
 * Build: cc -O2 -Wall -Wextra -Werror -std=c99 desktop-ready.c -o omarchy-desktop-ready
 */
#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pwd.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void die(const char *msg)
{
	fprintf(stderr, "%s\n", msg);
	exit(1);
}

static void write_json_str(FILE *fp, const char *s)
{
	fputc('"', fp);
	for (; *s; s++) {
		unsigned char c = (unsigned char)*s;

		if (c == '"' || c == '\\') {
			fputc('\\', fp);
			fputc(c, fp);
		} else if (c < 0x20) {
			fprintf(fp, "\\u%04x", c);
		} else {
			fputc(c, fp);
		}
	}
	fputc('"', fp);
}

int main(int argc, char **argv)
{
	struct passwd *pw;
	bool pin_screen = false;
	const char *xdg_runtime, *wayland_display, *target, *name;
	char sock_path[PATH_MAX], tmp_path[PATH_MAX], final_path[PATH_MAX];
	char boot_id[128];
	struct stat st_sock, st_target;
	FILE *fp;
	size_t n;
	int fd;

	pw = getpwuid(getuid());
	if (!pw || strcmp(pw->pw_name, "tablet") != 0)
		die("Readiness comes from the tablet session");

	if (argc == 2 && strcmp(argv[1], "pin-screen") == 0)
		pin_screen = true;
	else if (argc != 1)
		die("Usage: omarchy-desktop-ready [pin-screen]");

	xdg_runtime = getenv("XDG_RUNTIME_DIR");
	wayland_display = getenv("WAYLAND_DISPLAY");
	if (!xdg_runtime || !*xdg_runtime || !wayland_display || !*wayland_display)
		die("No owned Wayland session");

	target = pin_screen ? "/run/omarchy-session" : xdg_runtime;
	if (snprintf(sock_path, sizeof(sock_path), "%s/%s",
		     xdg_runtime, wayland_display) >= (int)sizeof(sock_path))
		die("No owned Wayland session");

	if (stat(sock_path, &st_sock) != 0 || !S_ISSOCK(st_sock.st_mode) ||
	    stat(target, &st_target) != 0 || st_target.st_uid != getuid())
		die("No owned Wayland session");

	fp = fopen("/proc/sys/kernel/random/boot_id", "r");
	if (!fp)
		die("Failed to read boot_id");
	n = fread(boot_id, 1, sizeof(boot_id) - 1, fp);
	fclose(fp);
	boot_id[n] = '\0';
	while (n > 0 && (boot_id[n - 1] == '\n' || boot_id[n - 1] == '\r' ||
			 boot_id[n - 1] == ' ' || boot_id[n - 1] == '\t'))
		boot_id[--n] = '\0';

	name = pin_screen ? "ready.json" : "omarchy-desktop-ready.json";
	if (snprintf(tmp_path, sizeof(tmp_path), "%s/%s.pending",
		     target, name) >= (int)sizeof(tmp_path) ||
	    snprintf(final_path, sizeof(final_path), "%s/%s",
		     target, name) >= (int)sizeof(final_path))
		die("Path too long");

	fd = open(tmp_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
	if (fd < 0)
		die(strerror(errno));
	fp = fdopen(fd, "w");
	if (!fp) {
		close(fd);
		die(strerror(errno));
	}

	fputs("{\"boot_id\": ", fp);
	write_json_str(fp, boot_id);
	fprintf(fp, ", \"shell_pid\": %ld, \"wayland_socket\": ", (long)getppid());
	write_json_str(fp, sock_path);
	fputs("}", fp);

	if (fflush(fp) != 0 || fchmod(fd, 0644) != 0 || fclose(fp) != 0)
		die(strerror(errno));
	if (rename(tmp_path, final_path) != 0)
		die(strerror(errno));

	return 0;
}
