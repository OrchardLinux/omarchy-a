from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'desktop/configuration/automount.c'

HARNESS = r'''
#include "automount.c"

#include <assert.h>

static size_t build_udev_packet(char *dst, size_t dst_sz,
				const char *props, size_t props_len)
{
	struct udev_monitor_netlink_header hdr;

	assert(sizeof(hdr) + props_len <= dst_sz);
	memset(&hdr, 0, sizeof(hdr));
	memcpy(hdr.prefix, "libudev", 8);
	hdr.magic = htonl(UDEV_MONITOR_MAGIC);
	hdr.header_size = (uint32_t)sizeof(hdr);
	hdr.properties_off = (uint32_t)sizeof(hdr);
	hdr.properties_len = (uint32_t)props_len;
	memcpy(dst, &hdr, sizeof(hdr));
	memcpy(dst + sizeof(hdr), props, props_len);
	return sizeof(hdr) + props_len;
}

static void test_devname_validation(void)
{
	assert(is_safe_devname("sda1"));
	assert(is_safe_devname("sdb"));
	assert(is_safe_devname("usb_disk-1"));
	assert(!is_safe_devname(NULL));
	assert(!is_safe_devname(""));
	assert(!is_safe_devname("."));
	assert(!is_safe_devname(".."));
	assert(!is_safe_devname("../sda1"));
	assert(!is_safe_devname("sda1/foo"));
	assert(!is_safe_devname("sda1;rm"));
	assert(strcmp(strip_dev_prefix("/dev/sda1"), "sda1") == 0);
	assert(strcmp(strip_dev_prefix("sda1"), "sda1") == 0);
}

static void test_udev_packet_matching(void)
{
	char pkt[1024];
	char out[65];
	size_t n;

	/* Multi-partition USB stick: parent disk has partition table, no ID_FS_USAGE -> skip */
	const char usb_disk_ptable[] =
		"ACTION=add\0"
		"SUBSYSTEM=block\0"
		"DEVTYPE=disk\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda\0"
		"DEVNAME=/dev/sda\0"
		"ID_BUS=usb\0"
		"ID_PART_TABLE_TYPE=dos\0";
	n = build_udev_packet(pkt, sizeof(pkt), usb_disk_ptable, sizeof(usb_disk_ptable));
	assert(!should_mount_udev_packet(pkt, n, out, sizeof(out)));

	/* Multi-partition USB stick: partition 1 with filesystem -> mount */
	const char usb_part1[] =
		"ACTION=add\0"
		"SUBSYSTEM=block\0"
		"DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda1\0"
		"DEVNAME=/dev/sda1\0"
		"ID_BUS=usb\0"
		"ID_FS_USAGE=filesystem\0"
		"ID_FS_TYPE=vfat\0";
	n = build_udev_packet(pkt, sizeof(pkt), usb_part1, sizeof(usb_part1));
	assert(should_mount_udev_packet(pkt, n, out, sizeof(out)));
	assert(strcmp(out, "sda1") == 0);

	/* Multi-partition USB stick: partition 2 with filesystem -> mount */
	const char usb_part2[] =
		"ACTION=add\0"
		"SUBSYSTEM=block\0"
		"DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda2\0"
		"DEVNAME=/dev/sda2\0"
		"ID_BUS=usb\0"
		"ID_FS_USAGE=filesystem\0"
		"ID_FS_TYPE=ext4\0";
	n = build_udev_packet(pkt, sizeof(pkt), usb_part2, sizeof(usb_part2));
	assert(should_mount_udev_packet(pkt, n, out, sizeof(out)));
	assert(strcmp(out, "sda2") == 0);

	/* Unpartitioned (superfloppy) USB stick with direct filesystem -> mount */
	const char usb_superfloppy[] =
		"ACTION=add\0"
		"SUBSYSTEM=block\0"
		"DEVTYPE=disk\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sdb\0"
		"DEVNAME=/dev/sdb\0"
		"ID_BUS=usb\0"
		"ID_FS_USAGE=filesystem\0"
		"ID_FS_TYPE=vfat\0";
	n = build_udev_packet(pkt, sizeof(pkt), usb_superfloppy, sizeof(usb_superfloppy));
	assert(should_mount_udev_packet(pkt, n, out, sizeof(out)));
	assert(strcmp(out, "sdb") == 0);

	/* Card reader media insertion sends ACTION=change with ID_FS_USAGE=filesystem -> mount */
	const char usb_card_change[] =
		"ACTION=change\0"
		"SUBSYSTEM=block\0"
		"DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-2/block/sdc/sdc1\0"
		"DEVNAME=/dev/sdc1\0"
		"ID_BUS=usb\0"
		"ID_FS_USAGE=filesystem\0";
	n = build_udev_packet(pkt, sizeof(pkt), usb_card_change, sizeof(usb_card_change));
	assert(should_mount_udev_packet(pkt, n, out, sizeof(out)));
	assert(strcmp(out, "sdc1") == 0);

	/* Swap / non-filesystem partition -> skip */
	const char usb_swap[] =
		"ACTION=add\0"
		"SUBSYSTEM=block\0"
		"DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda3\0"
		"DEVNAME=/dev/sda3\0"
		"ID_BUS=usb\0"
		"ID_FS_USAGE=other\0"
		"ID_FS_TYPE=swap\0";
	n = build_udev_packet(pkt, sizeof(pkt), usb_swap, sizeof(usb_swap));
	assert(!should_mount_udev_packet(pkt, n, out, sizeof(out)));

	/* Respect UDISKS_IGNORE=1 and UDISKS_AUTO=0 */
	const char usb_ignored[] =
		"ACTION=add\0"
		"SUBSYSTEM=block\0"
		"DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda1\0"
		"DEVNAME=/dev/sda1\0"
		"ID_FS_USAGE=filesystem\0"
		"UDISKS_IGNORE=1\0";
	n = build_udev_packet(pkt, sizeof(pkt), usb_ignored, sizeof(usb_ignored));
	assert(!should_mount_udev_packet(pkt, n, out, sizeof(out)));

	const char usb_noauto[] =
		"ACTION=add\0"
		"SUBSYSTEM=block\0"
		"DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda1\0"
		"DEVNAME=/dev/sda1\0"
		"ID_FS_USAGE=filesystem\0"
		"UDISKS_AUTO=0\0";
	n = build_udev_packet(pkt, sizeof(pkt), usb_noauto, sizeof(usb_noauto));
	assert(!should_mount_udev_packet(pkt, n, out, sizeof(out)));

	/* Ignore remove events */
	const char usb_rm[] =
		"ACTION=remove\0SUBSYSTEM=block\0DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda1\0"
		"DEVNAME=/dev/sda1\0ID_FS_USAGE=filesystem\0";
	n = build_udev_packet(pkt, sizeof(pkt), usb_rm, sizeof(usb_rm));
	assert(!should_mount_udev_packet(pkt, n, out, sizeof(out)));

	/* Ignore internal NAND / non-USB block devices */
	const char nand_part[] =
		"ACTION=add\0SUBSYSTEM=block\0DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/soc/208040000.block/block/asp0n1/asp0n1p3\0"
		"DEVNAME=/dev/asp0n1p3\0ID_FS_USAGE=filesystem\0";
	n = build_udev_packet(pkt, sizeof(pkt), nand_part, sizeof(nand_part));
	assert(!should_mount_udev_packet(pkt, n, out, sizeof(out)));

	/* Ignore raw kernel uevent without libudev header */
	const char raw_kernel[] =
		"add@/devices/platform/usb1/1-1/block/sda/sda1\0"
		"ACTION=add\0SUBSYSTEM=block\0DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda1\0"
		"DEVNAME=sda1\0ID_FS_USAGE=filesystem\0";
	assert(!should_mount_udev_packet(raw_kernel, sizeof(raw_kernel), out, sizeof(out)));

	/* Reject unsafe DEVNAME */
	const char bad_name[] =
		"ACTION=add\0SUBSYSTEM=block\0DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda1\0"
		"DEVNAME=/dev/../evil\0ID_FS_USAGE=filesystem\0";
	n = build_udev_packet(pkt, sizeof(pkt), bad_name, sizeof(bad_name));
	assert(!should_mount_udev_packet(pkt, n, out, sizeof(out)));
}

int main(void)
{
	test_devname_validation();
	test_udev_packet_matching();
	return 0;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'cc is required')
class AutomountTests(unittest.TestCase):
    def test_c_udev_filter_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / 'test_automount.c'
            binary = Path(tmp) / 'test_automount'
            harness.write_text(HARNESS)
            subprocess.run(
                ['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-std=c99',
                 '-DAUTOMOUNT_TEST', '-I', str(SOURCE.parent),
                 str(harness), '-o', str(binary)],
                check=True,
            )
            subprocess.run([str(binary)], check=True)

    def test_c_binary_compiles_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'omarchy-automount'
            subprocess.run(
                ['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99',
                 str(SOURCE), '-o', str(binary)],
                check=True,
            )

    def test_package_installs_automount_and_autostart_uses_it(self):
        from package_tree import system_files
        files = system_files()
        self.assertEqual(files['usr/libexec/omarchy-automount'][1], 0o755)
        autostart = (PROJECT / 'desktop/shell/default/labwc/autostart').read_text()
        self.assertIn('/usr/libexec/omarchy-automount', autostart)
        self.assertNotIn('udiskie --no-notify', autostart)
