#define _GNU_SOURCE
/*
 * omarchy-automount: mount removable USB storage on demand via udisksctl.
 *
 * Replaces Python udiskie in the labwc session. Listens on the processed
 * udev netlink group (NETLINK_KOBJECT_UEVENT, group 2 / UDEV_MONITOR_UDEV)
 * so udev has already finished probing partitions, labels, and filesystem
 * types before we invoke `udisksctl mount --no-user-interaction`. Keeps
 * Python and udisksd out of RAM while idle.
 *
 * Build:
 *   cc -O2 -Wall -Wextra -Werror -std=c99 automount.c -o omarchy-automount
 */

#include <arpa/inet.h>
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
#include <sys/sysmacros.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#define UDEV_MONITOR_MAGIC 0xfeedcafeU
#define UDEV_MONITOR_UDEV_GROUP 2U

/* Matches systemd/src/libudev/libudev-monitor.c ABI. */
struct udev_monitor_netlink_header {
	char prefix[8];
	uint32_t magic;
	uint32_t header_size;
	uint32_t properties_off;
	uint32_t properties_len;
	uint32_t filter_subsystem_hash;
	uint32_t filter_devtype_hash;
	uint32_t filter_tag_bloom_hi;
	uint32_t filter_tag_bloom_lo;
};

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

static const char *strip_dev_prefix(const char *devname)
{
	if (!devname)
		return NULL;
	if (strncmp(devname, "/dev/", 5) == 0)
		return devname + 5;
	return devname;
}

static bool is_usb_devpath(const char *devpath)
{
	if (!devpath || !devpath[0])
		return false;
	return strstr(devpath, "/usb") != NULL;
}

static bool parse_udev_packet(const char *buf, size_t len,
			      const char **props_out, size_t *props_len_out)
{
	struct udev_monitor_netlink_header hdr;

	if (!buf || len < sizeof(hdr))
		return false;
	memcpy(&hdr, buf, sizeof(hdr));
	if (memcmp(hdr.prefix, "libudev", 8) != 0)
		return false;
	if (hdr.magic != htonl(UDEV_MONITOR_MAGIC))
		return false;
	if (hdr.properties_off < sizeof(hdr) || hdr.properties_off > len)
		return false;
	if (hdr.properties_len > len - hdr.properties_off)
		return false;

	*props_out = buf + hdr.properties_off;
	*props_len_out = hdr.properties_len;
	return true;
}

static bool should_mount_udev_props(const char *buf, size_t len,
				    char *devname_out, size_t out_sz)
{
	const char *p = buf;
	const char *end = buf + len;
	const char *action = NULL;
	const char *subsystem = NULL;
	const char *devtype = NULL;
	const char *devpath = NULL;
	const char *devname = NULL;
	const char *id_bus = NULL;
	const char *id_fs_usage = NULL;
	const char *udisks_ignore = NULL;
	const char *udisks_auto = NULL;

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
			else if (strncmp(p, "ID_BUS=", 7) == 0)
				id_bus = p + 7;
			else if (strncmp(p, "ID_FS_USAGE=", 12) == 0)
				id_fs_usage = p + 12;
			else if (strncmp(p, "UDISKS_IGNORE=", 14) == 0)
				udisks_ignore = p + 14;
			else if (strncmp(p, "UDISKS_AUTO=", 12) == 0)
				udisks_auto = p + 12;
		}
		p += slen + 1;
	}

	if (!action || (strcmp(action, "add") != 0 && strcmp(action, "change") != 0))
		return false;
	if (!subsystem || strcmp(subsystem, "block") != 0)
		return false;
	if (!devtype || (strcmp(devtype, "partition") != 0 &&
			 strcmp(devtype, "disk") != 0))
		return false;
	if (!is_usb_devpath(devpath) && (!id_bus || strcmp(id_bus, "usb") != 0))
		return false;
	if (!id_fs_usage || strcmp(id_fs_usage, "filesystem") != 0)
		return false;
	if (udisks_ignore && strcmp(udisks_ignore, "1") == 0)
		return false;
	if (udisks_auto && strcmp(udisks_auto, "0") == 0)
		return false;

	devname = strip_dev_prefix(devname);
	if (!is_safe_devname(devname))
		return false;

	if (snprintf(devname_out, out_sz, "%s", devname) >= (int)out_sz)
		return false;
	return true;
}

static bool should_mount_udev_packet(const char *buf, size_t len,
				     char *devname_out, size_t out_sz)
{
	const char *props = NULL;
	size_t props_len = 0;

	if (!parse_udev_packet(buf, len, &props, &props_len))
		return false;
	return should_mount_udev_props(props, props_len, devname_out, out_sz);
}

#ifndef AUTOMOUNT_TEST
static void reap_children(void)
{
	while (waitpid(-1, NULL, WNOHANG) > 0)
		;
}

static bool is_device_mounted(const char *devnode)
{
	FILE *f = fopen("/proc/mounts", "r");
	char line[1024];
	size_t dlen;
	bool found = false;

	if (!f)
		return false;
	dlen = strlen(devnode);
	while (fgets(line, sizeof(line), f)) {
		if (strncmp(line, devnode, dlen) == 0 && line[dlen] == ' ') {
			found = true;
			break;
		}
	}
	fclose(f);
	return found;
}

static bool udev_db_wants_mount(const char *devnode)
{
	struct stat st;
	char db_path[128];
	FILE *f;
	char line[512];
	bool has_fs = false;

	if (stat(devnode, &st) != 0 || !S_ISBLK(st.st_mode))
		return false;
	if (snprintf(db_path, sizeof(db_path), "/run/udev/data/b%u:%u",
		     major(st.st_rdev), minor(st.st_rdev)) >= (int)sizeof(db_path))
		return false;
	f = fopen(db_path, "r");
	if (!f)
		return false;
	while (fgets(line, sizeof(line), f)) {
		if (strcmp(line, "E:ID_FS_USAGE=filesystem\n") == 0)
			has_fs = true;
		else if (strcmp(line, "E:UDISKS_IGNORE=1\n") == 0 ||
			 strcmp(line, "E:UDISKS_AUTO=0\n") == 0) {
			fclose(f);
			return false;
		}
	}
	fclose(f);
	return has_fs;
}

static void mount_device(const char *devname)
{
	char devnode[96];
	pid_t pid;

	if (!is_safe_devname(devname))
		return;
	if (snprintf(devnode, sizeof(devnode), "/dev/%s", devname) >= (int)sizeof(devnode))
		return;
	if (is_device_mounted(devnode))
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
		char link_path[PATH_MAX], target[PATH_MAX], devnode[96];
		ssize_t n;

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
		if (snprintf(devnode, sizeof(devnode), "/dev/%s",
			     de->d_name) >= (int)sizeof(devnode))
			continue;
		if (udev_db_wants_mount(devnode))
			mount_device(de->d_name);
	}
	closedir(dir);
}

int main(int argc, char **argv)
{
	pid_t parent_pid = 0;
	int sock, i, rcvbuf = 256 * 1024, on = 1;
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
	(void)setsockopt(sock, SOL_SOCKET, SO_RCVBUF, &rcvbuf, sizeof(rcvbuf));
	(void)setsockopt(sock, SOL_SOCKET, SO_PASSCRED, &on, sizeof(on));

	memset(&sa, 0, sizeof(sa));
	sa.nl_family = AF_NETLINK;
	sa.nl_pid = (uint32_t)getpid();
	sa.nl_groups = UDEV_MONITOR_UDEV_GROUP; /* processed udev events */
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
			char buf[16384];
			char cbuf[CMSG_SPACE(sizeof(struct ucred))];
			struct iovec iov = { .iov_base = buf, .iov_len = sizeof(buf) - 1 };
			struct msghdr msg;
			struct cmsghdr *cmsg;
			bool from_root = false;
			ssize_t n;

			memset(&msg, 0, sizeof(msg));
			msg.msg_iov = &iov;
			msg.msg_iovlen = 1;
			msg.msg_control = cbuf;
			msg.msg_controllen = sizeof(cbuf);

			n = recvmsg(sock, &msg, MSG_DONTWAIT);
			if (n <= 0)
				continue;
			for (cmsg = CMSG_FIRSTHDR(&msg); cmsg; cmsg = CMSG_NXTHDR(&msg, cmsg)) {
				if (cmsg->cmsg_level == SOL_SOCKET &&
				    cmsg->cmsg_type == SCM_CREDENTIALS &&
				    cmsg->cmsg_len >= CMSG_LEN(sizeof(struct ucred))) {
					struct ucred cred;

					memcpy(&cred, CMSG_DATA(cmsg), sizeof(cred));
					if (cred.uid == 0)
						from_root = true;
				}
			}
			if (!from_root)
				continue;

			buf[n] = '\0';
			{
				char devname[65];

				if (should_mount_udev_packet(buf, (size_t)n, devname, sizeof(devname)))
					mount_device(devname);
			}
		}
	}

	reap_children();
	close(sock);
	return 0;
}
#endif
