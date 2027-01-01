"""USB storage is mounted by udev and systemd when it appears, with no program waiting for it.

udiskie (Python) and the udisksd it started held 46 MB a minute after boot on
an iPad mini 2, on every board with a USB host controller.
"""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / 'system/overlay/usr/lib/udev/rules.d/90-omarchy-usb-mount.rules'
UNIT = ROOT / 'system/overlay/usr/lib/systemd/user/omarchy-usb-mount@.service'
AUTOSTART = ROOT / 'desktop/shell/default/labwc/autostart'


class UsbMount(unittest.TestCase):
    def rule(self):
        lines = [line for line in RULES.read_text(encoding='utf-8').splitlines() if 'SYSTEMD_USER_WANTS' in line]
        self.assertEqual(len(lines), 1)
        return lines[0].split(', ')

    def test_only_a_file_system_on_a_usb_disk_is_mounted(self):
        rule = self.rule()
        for match in ('ACTION!="remove"', 'SUBSYSTEM=="block"', 'SUBSYSTEMS=="usb"',
                      'ENV{ID_FS_USAGE}=="filesystem"', 'ENV{UDISKS_IGNORE}!="1"', 'ENV{UDISKS_AUTO}!="0"'):
            self.assertIn(match, rule)

    def test_the_rule_starts_the_unit_that_ships(self):
        self.assertIn('ENV{SYSTEMD_USER_WANTS}+="omarchy-usb-mount@%k.service"', self.rule())
        self.assertIn('TAG+="systemd"', self.rule())
        self.assertTrue(UNIT.is_file())

    def test_the_rule_runs_after_the_file_system_is_probed(self):
        self.assertGreater(RULES.name, '80-udisks2.rules')

    def test_only_the_tablet_user_mounts(self):
        self.assertIn('ConditionUser=!@system', UNIT.read_text(encoding='utf-8').splitlines())

    def test_an_ejected_disk_is_not_mounted_again_until_it_is_plugged_in_again(self):
        unit = UNIT.read_text(encoding='utf-8').splitlines()
        self.assertIn('RemainAfterExit=yes', unit)
        self.assertIn('BindsTo=dev-%i.device', unit)

    def test_a_disk_from_before_the_login_is_asked_for(self):
        autostart = AUTOSTART.read_text(encoding='utf-8')
        self.assertIn('--property=SYSTEMD_USER_WANTS', autostart)
        self.assertIn('omarchy-usb-mount@*) systemctl --user start', autostart)

    def test_the_session_keeps_no_mounter_running(self):
        self.assertNotIn('udiskie', AUTOSTART.read_text(encoding='utf-8'))

    @unittest.skipUnless(shutil.which('udevadm'), 'udevadm is required')
    def test_udev_accepts_the_rule(self):
        done = subprocess.run(['udevadm', 'verify', '--no-style', str(RULES)], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == '__main__':
    unittest.main()
