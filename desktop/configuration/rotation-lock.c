/*
 * omarchy-rotation-lock: persistent rotation lock shared by the Display panel
 * and the rotation daemon.
 *
 * Usage: omarchy-rotation-lock [status|on|off]
 * Prints {"locked": true} or {"locked": false}.
 *
 * Build: cc -O2 -Wall -Wextra -Werror -std=c99 rotation-lock.c -o omarchy-rotation-lock
 */
#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int mkdir_p(const char *dir)
{
	char buf[PATH_MAX];
	size_t len;
	char *p;

	len = strlen(dir);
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
	const char *xdg = getenv("XDG_CONFIG_HOME");
	const char *home = getenv("HOME");
	const char *mode = (argc > 1) ? argv[1] : "status";
	char dir[PATH_MAX], path[PATH_MAX];
	int n;

	if (xdg && *xdg) {
		n = snprintf(dir, sizeof(dir), "%s/omarchy", xdg);
	} else if (home && *home) {
		n = snprintf(dir, sizeof(dir), "%s/.config/omarchy", home);
	} else {
		fprintf(stderr, "Neither XDG_CONFIG_HOME nor HOME is set\n");
		return 1;
	}
	if (n < 0 || (size_t)n >= sizeof(dir) ||
	    snprintf(path, sizeof(path), "%s/rotation-lock", dir) >= (int)sizeof(path)) {
		fprintf(stderr, "Path too long\n");
		return 1;
	}

	if (strcmp(mode, "on") == 0) {
		int fd;

		if (mkdir_p(dir) != 0) {
			fprintf(stderr, "%s: %s\n", dir, strerror(errno));
			return 1;
		}
		fd = open(path, O_WRONLY | O_CREAT, 0644);
		if (fd < 0) {
			fprintf(stderr, "%s: %s\n", path, strerror(errno));
			return 1;
		}
		close(fd);
	} else if (strcmp(mode, "off") == 0) {
		if (unlink(path) != 0 && errno != ENOENT) {
			fprintf(stderr, "%s: %s\n", path, strerror(errno));
			return 1;
		}
	} else if (strcmp(mode, "status") != 0) {
		fprintf(stderr, "Usage: omarchy-rotation-lock [status|on|off]\n");
		return 1;
	}

	printf("{\"locked\": %s}\n", access(path, F_OK) == 0 ? "true" : "false");
	return 0;
}
