"""Packaging of the gen-1 Apple Siri Remote (A1513/A1962) C bridge."""
from pathlib import Path
import unittest

from package_tree import mode

ROOT = Path(__file__).resolve().parent.parent
OVERLAY = ROOT / 'system/overlay/usr'
LICENSE = OVERLAY / 'share/licenses/omarchy-siri-bridge'


class SiriRemoteTests(unittest.TestCase):
    def test_bridge_source_and_binary(self):
        source = ROOT / 'desktop/configuration/omarchy-siri-bridge.c'
        self.assertTrue(source.is_file())
        self.assertIn('omarchy-siri-bridge: desktop/configuration/omarchy-siri-bridge.c',
                      (ROOT / 'Makefile').read_text())
        self.assertIn('"$build/omarchy-siri-bridge"',
                      (ROOT / 'desktop/install-tree').read_text())

    def test_service_starts_only_from_udev(self):
        unit = (OVERLAY / 'lib/systemd/user/omarchy-siri-bridge.service').read_text()
        self.assertIn('ExecStart=/usr/libexec/omarchy-siri-bridge', unit)
        self.assertNotIn('Restart=', unit)
        self.assertNotIn('WantedBy=', unit)

    def test_udev_rule_starts_service_and_grants_uinput(self):
        rules = (OVERLAY / 'lib/udev/rules.d/71-appleremote.rules').read_text()
        for product in ('0266', '026d'):
            self.assertIn(f'ATTRS{{id/product}}=="{product}"', rules)
        self.assertIn('TAG+="systemd"', rules)
        self.assertIn('ENV{SYSTEMD_USER_WANTS}+="omarchy-siri-bridge.service"', rules)
        self.assertIn('RUN+="/sbin/modprobe uinput"', rules)
        self.assertIn('KERNEL=="uinput"', rules)
        self.assertIn('GROUP="input"', rules)

    def test_provenance(self):
        text = (LICENSE / 'PROVENANCE').read_text()
        self.assertIn('a-funk/open-appleremote', text)
        self.assertIn('1e6e190c3c29a3d2d8cad2c38c09f8953e9633e3', text)
        self.assertIn('Copyright (c) 2026 open-appleremote contributors',
                      (LICENSE / 'LICENSE').read_text())
        self.assertIn('Unreleased', (ROOT / 'CHANGELOG.md').read_text())
        self.assertIn('Siri Remote', (ROOT / 'CHANGELOG.md').read_text())


if __name__ == '__main__':
    unittest.main()
