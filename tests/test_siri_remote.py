"""Packaging of the gen-1 Apple Siri Remote (A1513/A1962) bridge."""
from pathlib import Path
import unittest

from package_tree import mode

OVERLAY = Path(__file__).resolve().parent.parent / 'system/overlay/usr'


class SiriRemoteTests(unittest.TestCase):
    def test_bridge_and_package_are_staged(self):
        self.assertEqual(mode(OVERLAY / 'libexec/omarchy-siri-bridge'), 0o755)
        self.assertTrue((OVERLAY / 'lib/appleremote/device.py').is_file())
        self.assertTrue((OVERLAY / 'lib/systemd/user/omarchy-siri-bridge.service').is_file())
        self.assertTrue((OVERLAY / 'share/licenses/appleremote/LICENSE').is_file())

    def test_udev_rules_cover_both_gen1_models(self):
        rules = (OVERLAY / 'lib/udev/rules.d/71-appleremote.rules').read_text()
        for product in ('0266', '026d'):
            self.assertIn(f'ATTRS{{id/product}}=="{product}"', rules)
        self.assertIn('GROUP="input"', rules)


if __name__ == '__main__':
    unittest.main()
