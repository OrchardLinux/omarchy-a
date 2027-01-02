"""The removable storage mounter starts only where the kernel can drive a USB disk.

On an iPad mini 1 the session started udiskie because the board has a USB
host controller, but that controller only carries the internal Wi-Fi and the
32-bit kernel has no USB storage driver: udiskie and udisksd held 21 MB of RAM
and 14 MB of compressed swap and could mount nothing. omarchy-usb-disks says
whether the kernel has the driver, built in or as a module.
"""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
USB_DISKS = ROOT / 'desktop/shell/bin/omarchy-usb-disks'
AUTOSTART = ROOT / 'desktop/shell/default/labwc/autostart'

# What the iPad mini 1 has: the host controller's drivers, no storage driver.
MINI_DRIVERS = ('brcmfmac', 'hub', 'usb', 'usbfs', 'usbhid')


@unittest.skipUnless(shutil.which('bash'), 'omarchy-usb-disks is bash')
class UsbDisks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.drivers = self.tmp / 'sys/bus/usb/drivers'
        self.modules = self.tmp / 'modules'
        self.modules.mkdir()
        for name in MINI_DRIVERS:
            (self.drivers / name).mkdir(parents=True)
        (self.modules / 'modules.dep').write_text('kernel/fs/squashfs/squashfs.ko.zst:\n')
        (self.modules / 'modules.builtin').write_text('kernel/drivers/usb/core/usbcore.ko\n')

    def can(self):
        env = dict(os.environ, OMARCHY_USB_DISKS_SYSFS=str(self.tmp / 'sys'),
                   OMARCHY_USB_DISKS_MODULES=str(self.modules))
        return subprocess.run(['bash', str(USB_DISKS)], env=env, timeout=10).returncode == 0

    def test_a_kernel_without_a_storage_driver_cannot(self):
        self.assertFalse(self.can())

    def test_missing_module_lists_are_not_a_driver(self):
        shutil.rmtree(self.modules)
        self.assertFalse(self.can())

    def test_a_registered_driver_can(self):
        for name in ('usb-storage', 'uas'):
            with self.subTest(name):
                (self.drivers / name).mkdir()
                self.assertTrue(self.can())
                (self.drivers / name).rmdir()

    def test_a_loadable_module_can(self):
        for line in ('kernel/drivers/usb/storage/usb-storage.ko.zst: kernel/drivers/scsi/scsi_mod.ko.zst\n',
                     'kernel/drivers/usb/storage/usb_storage.ko:\n',
                     'kernel/drivers/usb/storage/uas.ko.xz:\n'):
            with self.subTest(line):
                (self.modules / 'modules.dep').write_text('kernel/fs/squashfs/squashfs.ko.zst:\n' + line)
                self.assertTrue(self.can())

    def test_a_built_in_driver_can(self):
        (self.modules / 'modules.builtin').write_text('kernel/drivers/usb/storage/usb-storage.ko\n')
        self.assertTrue(self.can())

    def test_a_module_that_only_resembles_the_name_is_not_a_driver(self):
        (self.modules / 'modules.dep').write_text('kernel/drivers/x/not-usb-storage.ko:\nkernel/drivers/x/uas-extra.ko:\n')
        self.assertFalse(self.can())


    def test_internal_a7_wifi_only_host_cannot(self):
        (self.modules / 'modules.dep').write_text('kernel/drivers/usb/storage/usb-storage.ko.zst:\n')
        devs = self.tmp / 'sys/bus/usb/devices'
        devs.mkdir(parents=True)
        wifi_hub = self.tmp / 'sys/devices/platform/apple-a7-wlan/usb1'
        wifi_hub.mkdir(parents=True)
        (devs / 'usb1').symlink_to(wifi_hub)
        self.assertFalse(self.can())

    def test_external_host_alongside_a7_wifi_can(self):
        (self.modules / 'modules.dep').write_text('kernel/drivers/usb/storage/usb-storage.ko.zst:\n')
        devs = self.tmp / 'sys/bus/usb/devices'
        devs.mkdir(parents=True)
        wifi_hub = self.tmp / 'sys/devices/platform/apple-a7-wlan/usb1'
        ext_hub = self.tmp / 'sys/devices/platform/xhci/usb2'
        wifi_hub.mkdir(parents=True)
        ext_hub.mkdir(parents=True)
        (devs / 'usb1').symlink_to(wifi_hub)
        (devs / 'usb2').symlink_to(ext_hub)
        self.assertTrue(self.can())

    def test_the_session_asks_before_it_starts_udiskie(self):
        autostart = AUTOSTART.read_text(encoding='utf-8')
        ask = autostart.index('"$OMARCHY_PATH/bin/omarchy-usb-disks"')
        self.assertLess(ask, autostart.index('udiskie --no-notify --no-tray'))
        # The USB host check stays: a peripheral-only board still skips it.
        self.assertIn('/sys/bus/usb/devices/usb*', autostart)


if __name__ == '__main__':
    unittest.main()
