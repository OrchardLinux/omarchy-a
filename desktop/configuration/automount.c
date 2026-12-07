#define _GNU_SOURCE
/*
 * omarchy-automount: mount removable USB storage on demand via udisksctl.
 *
 * Replaces Python udiskie in the labwc session. Listens directly on the
 * kernel NETLINK_KOBJECT_UEVENT socket for USB block devices and invokes
 * `udisksctl mount --no-user-interaction` only when a USB block device
 * actually appears, keeping both Python and udisksd out of RAM while idle.
 *
 * Build:
 *   cc -O2 -Wall -Wextra -Werror -std=c99 automount.c -o omarchy-automount
 */

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <linux/netlink.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

static volatile sig_atomic_t g_stop = 0;

static void on_signal(int sig)
{
	(void)sig;
	g_stop = 1;
}

static bool is_safe_devname(const char *name)
{
	size_t i;

	if (!name || !name[0] || strlen(name) > 64)
		return false;
	if (name[0] == '.')
		return false;
	for (i = 0; name[i]; i++) {
		unsigned char c = (unsigned char)name[i];

		if (!isalnum(c) && c != '_' && c != '-')
			return false;
	}
	return true;
}

static bool is_usb_devpath(const char *devpath)
{
	if (!devpath || !devpath[0])
		return false;
	return strstr(devpath, "/usb") != NULL;
}

static bool should_mount_uevent(const char *buf, size_t len,
				char *devname_out, size_t out_sz)
{
	const char *p = buf;
	const char *end = buf + len;
	const char *action = NULL;
	const char *subsystem = NULL;
	const char *devtype = NULL;
	const char *devpath = NULL;
	const char *devname = NULL;

	while (p < end) {
		size_t slen = strnlen(p, (size_t)(end - p));

		if (slen > 0) {
			if (strncmp(p, "ACTION=", 7) == 0)
				action = p + 7;
			else if (strncmp(p, "SUBSYSTEM=", 10) == 0)
				subsystem = p + 10;
			else if (strncmp(p, "DEVTYPE=", 8) == 0)
				devtype = p + 8;
			else if (strncmp(p, "DEVPATH=", 8) == 0)
				devpath = p + 8;
			else if (strncmp(p, "DEVNAME=", 8) == 0)
				devname = p + 8;
		}
		p += slen + 1;
	}

	if (!action || strcmp(action, "add") != 0)
		return false;
	if (!subsystem || strcmp(subsystem, "block") != 0)
		return false;
	if (!devtype || (strcmp(devtype, "partition") != 0 &&
			 strcmp(devtype, "disk") != 0))
		return false;
	if (!is_usb_devpath(devpath))
		return false;
	if (!is_safe_devname(devname))
		return false;

	if (snprintf(devname_out, out_sz, "%s", devname) >= (int)out_sz)
		return false;
	return true;
}

#ifndef AUTOMOUNT_TEST
static void reap_children(void)
{
	while (waitpid(-1, NULL, WNOHANG) > 0)
		;
}

static void mount_device(const char *devname)
{
	char devnode[96];
	pid_t pid;

	if (!is_safe_devname(devname))
		return;
	if (snprintf(devnode, sizeof(devnode), "/dev/%s", devname) >= (int)sizeof(devnode))
		return;

	pid = fork();
	if (pid == 0) {
		execlp("udisksctl", "udisksctl", "mount", "-b", devnode,
		       "--no-user-interaction", (char *)NULL);
		_exit(127);
	}
}

static void scan_existing_usb_blocks(void)
{
	DIR *dir = opendir("/sys/class/block");
	struct dirent *de;

	if (!dir)
		return;
	while ((de = readdir(dir)) != NULL) {
		char link_path[PATH_MAX], target[PATH_MAX], part_path[PATH_MAX];
		ssize_t n;
		struct stat st;

		if (!is_safe_devname(de->d_name))
			continue;
		if (snprintf(link_path, sizeof(link_path), "/sys/class/block/%s",
			     de->d_name) >= (int)sizeof(link_path))
			continue;
		n = readlink(link_path, target, sizeof(target) - 1);
		if (n <= 0)
			continue;
		target[n] = '\0';
		if (!is_usb_devpath(target))
			continue;
		/* Prefer partitions; mount whole disk only if no partitions exist */
		if (snprintf(part_path, sizeof(part_path), "/sys/class/block/%s/partition",
			     de->d_name) < (int)sizeof(part_path) &&
		    stat(part_path, &st) == 0) {
			mount_device(de->d_name);
		}
	}
	closedir(dir);
}

int main(int argc, char **argv)
{
	pid_t parent_pid = 0;
	int sock, i;
	struct sockaddr_nl sa;
	struct sigaction act;

	for (i = 1; i < argc; i++) {
		if (strcmp(argv[i], "--parent-pid") == 0 && i + 1 < argc) {
			long v = strtol(argv[++i], NULL, 10);

			if (v > 1)
				parent_pid = (pid_t)v;
		}
	}

	memset(&act, 0, sizeof(act));
	act.sa_handler = on_signal;
	sigaction(SIGINT, &act, NULL);
	sigaction(SIGTERM, &act, NULL);

	sock = socket(AF_NETLINK, SOCK_DGRAM | SOCK_CLOEXEC, NETLINK_KOBJECT_UEVENT);
	if (sock < 0) {
		perror("omarchy-automount: netlink socket");
		return 1;
	}

	memset(&sa, 0, sizeof(sa));
	sa.nl_family = AF_NETLINK;
	sa.nl_pid = (uint32_t)getpid();
	sa.nl_groups = 1; /* kernel uevents */
	if (bind(sock, (struct sockaddr *)&sa, sizeof(sa)) < 0) {
		perror("omarchy-automount: netlink bind");
		close(sock);
		return 1;
	}

	scan_existing_usb_blocks();

	while (!g_stop) {
		struct pollfd pfd = { .fd = sock, .events = POLLIN };
		int r = poll(&pfd, 1, 2000);

		reap_children();
		if (parent_pid > 1 && kill(parent_pid, 0) != 0 && errno == ESRCH)
			break;
		if (r <= 0)
			continue;
		if (pfd.revents & POLLIN) {
			char buf[8192];
			char devname[65];
			ssize_t n = recv(sock, buf, sizeof(buf) - 1, MSG_DONTWAIT);

			if (n > 0) {
				buf[n] = '\0';
				if (should_mount_uevent(buf, (size_t)n, devname, sizeof(devname)))
					mount_device(devname);
			}
		}
	}

	reap_children();
	close(sock);
	return 0;
}
#endif
