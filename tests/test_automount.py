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
}

static void test_uevent_matching(void)
{
	char out[65];

	/* Valid USB partition add */
	const char usb_part[] =
		"add@/devices/platform/usb1/1-1/block/sda/sda1\0"
		"ACTION=add\0"
		"SUBSYSTEM=block\0"
		"DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda1\0"
		"DEVNAME=sda1\0";
	assert(should_mount_uevent(usb_part, sizeof(usb_part), out, sizeof(out)));
	assert(strcmp(out, "sda1") == 0);

	/* Valid USB whole-disk add */
	const char usb_disk[] =
		"ACTION=add\0SUBSYSTEM=block\0DEVTYPE=disk\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda\0DEVNAME=sda\0";
	assert(should_mount_uevent(usb_disk, sizeof(usb_disk), out, sizeof(out)));
	assert(strcmp(out, "sda") == 0);

	/* Ignore remove events */
	const char usb_rm[] =
		"ACTION=remove\0SUBSYSTEM=block\0DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda1\0DEVNAME=sda1\0";
	assert(!should_mount_uevent(usb_rm, sizeof(usb_rm), out, sizeof(out)));

	/* Ignore internal NAND / non-USB block devices */
	const char nand_part[] =
		"ACTION=add\0SUBSYSTEM=block\0DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/soc/208040000.block/block/asp0n1/asp0n1p3\0DEVNAME=asp0n1p3\0";
	assert(!should_mount_uevent(nand_part, sizeof(nand_part), out, sizeof(out)));

	/* Ignore non-block USB devices (e.g. cellular modem / HID) */
	const char usb_modem[] =
		"ACTION=add\0SUBSYSTEM=usb\0DEVTYPE=usb_device\0"
		"DEVPATH=/devices/platform/soc/20c900000.bus/20c500000.usb-ehci/usb1/1-1\0DEVNAME=bus/usb/001/002\0";
	assert(!should_mount_uevent(usb_modem, sizeof(usb_modem), out, sizeof(out)));

	/* Reject unsafe DEVNAME */
	const char bad_name[] =
		"ACTION=add\0SUBSYSTEM=block\0DEVTYPE=partition\0"
		"DEVPATH=/devices/platform/usb1/1-1/block/sda/sda1\0DEVNAME=../evil\0";
	assert(!should_mount_uevent(bad_name, sizeof(bad_name), out, sizeof(out)));
}

int main(void)
{
	test_devname_validation();
	test_uevent_matching();
	return 0;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'cc is required')
class AutomountTests(unittest.TestCase):
    def test_c_uevent_filter_and_validation(self):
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

    def test_package_installs_automount_and_autostart_uses_it(self):
        from package_tree import system_files
        files = system_files()
        self.assertEqual(files['usr/libexec/omarchy-automount'][1], 0o755)
        autostart = (PROJECT / 'desktop/shell/default/labwc/autostart').read_text()
        self.assertIn('/usr/libexec/omarchy-automount', autostart)
        self.assertNotIn('udiskie --no-notify', autostart)
