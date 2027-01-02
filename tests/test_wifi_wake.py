"""After sleep the Wi-Fi is looked for on its last channels first (omarchy-wifi-wake)."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'desktop/configuration/wifi-wake.c'
UNIT = PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-wifi-wake.service'
CASES = {'same-place', 'channel-changed', 'first-time', 'hidden-network-saved', 'disconnected-by-hand',
         'other-device-first', 'networkmanager-late', 'no-wifi'}


def wire_test_missing():
    """What the test on a private bus lacks here, or None. CI has all of it
    (OMARCHY_TEST_REQUIRE_SD_BUS), so there it never skips unnoticed."""
    if not shutil.which('cc') or not shutil.which('pkg-config') or subprocess.run(
            ['pkg-config', '--exists', 'libsystemd']).returncode:
        return 'cc and libsystemd development headers'
    if not shutil.which('dbus-daemon'):
        return 'dbus-daemon'
    if importlib.util.find_spec('dbus_next') is None:
        return 'the dbus-next module'
    return None


class WifiWake(unittest.TestCase):
    def test_it_is_enabled_on_new_tablets(self):
        # Installed tablets: test_package.
        unit = UNIT.read_text()
        self.assertIn('Before=sleep.target', unit)
        self.assertIn('WantedBy=sleep.target', unit)
        self.assertIn('StateDirectoryMode=0700', unit)
        self.assertIn("'sleep.target.wants/omarchy-wifi-wake.service'",
                      (PROJECT / 'release/public_root.py').read_text())

    @unittest.skipUnless(shutil.which('bash'), 'bash runs desktop/install-tree')
    def test_the_package_has_the_helper_and_its_unit(self):
        from package_tree import system_files
        files = system_files()
        self.assertEqual(files['usr/libexec/omarchy-wifi-wake'][1], 0o755)
        self.assertEqual(files['usr/lib/systemd/system/omarchy-wifi-wake.service'][1], 0o644)

    def test_what_it_asks_for_after_a_wake(self):
        missing = wire_test_missing()
        if missing:
            if os.environ.get('OMARCHY_TEST_REQUIRE_SD_BUS'):
                self.fail('The wire test needs ' + missing)
            self.skipTest(missing + ' missing')
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'libsystemd'], text=True).split()
        with tempfile.TemporaryDirectory() as temporary:
            program = Path(temporary) / 'omarchy-wifi-wake'
            subprocess.run(['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99', str(SOURCE), *flags,
                            '-o', str(program)], check=True)
            result = subprocess.run([sys.executable, str(PROJECT / 'tests/native_wifi_wake.py'), str(program)],
                                    capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(set(result.stdout.split()), CASES)


if __name__ == '__main__':
    unittest.main()
