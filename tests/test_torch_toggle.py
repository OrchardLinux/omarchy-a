"""Control Center torch tile and its helper (omarchy-a#639)."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from package_tree import mode

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / 'system/overlay/usr/libexec/omarchy-torch'
RULES = ROOT / 'system/overlay/usr/lib/udev/rules.d/71-omarchy-torch.rules'
QML = ROOT / 'desktop/shell/shell/controlcenter/ControlCenter.qml'


class TorchHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.led = base / 'white:flash'
        self.led.mkdir()
        (self.led / 'brightness').write_text('0\n')
        (self.led / 'max_brightness').write_text('7\n')
        self.model = base / 'model'
        text = HELPER.read_text()
        text = text.replace('LED=/sys/class/leds/white:flash', f'LED={self.led}')
        text = text.replace('MODEL=/proc/device-tree/model', f'MODEL={self.model}')
        self.helper = base / 'omarchy-torch'
        self.helper.write_text(text)
        os.chmod(self.helper, 0o755)

    def run_helper(self, *args):
        return subprocess.run(['sh', str(self.helper), *args], capture_output=True, text=True, timeout=10)

    def test_iphone_with_led_switches_it(self):
        self.model.write_bytes(b'Apple iPhone 7 (Qualcomm)\0')
        self.assertEqual(self.run_helper('status').stdout, '0\n')
        self.assertEqual(self.run_helper('on').returncode, 0)
        # The driver's default intensity: half the top level, rounded up.
        self.assertEqual((self.led / 'brightness').read_text(), '4\n')
        self.assertEqual(self.run_helper('status').stdout, '1\n')
        self.assertEqual(self.run_helper('toggle').returncode, 0)
        self.assertEqual((self.led / 'brightness').read_text(), '0\n')

    def test_ipad_gets_no_torch(self):
        self.model.write_bytes(b'Apple iPad Pro (9.7-inch) (Wi-Fi)\0')
        result = self.run_helper('status')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertNotEqual(self.run_helper('on').returncode, 0)
        self.assertEqual((self.led / 'brightness').read_text(), '0\n')

    def test_iphone_without_led_gets_no_torch(self):
        self.model.write_bytes(b'Apple iPhone 6s (TSMC)\0')
        (self.led / 'brightness').unlink()
        result = self.run_helper('status')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')


class TorchStagingTests(unittest.TestCase):
    def test_helper_and_rule_are_staged(self):
        self.assertEqual(mode(HELPER), 0o755)
        rule = RULES.read_text()
        self.assertIn('ACTION=="add|change"', rule)
        self.assertIn('KERNEL=="white:flash"', rule)
        self.assertIn('chgrp video /sys/class/leds/%k/brightness', rule)

    def test_package_install_triggers_torch_rule_on_live_system(self):
        install = ROOT / 'system/overlay/usr/lib/omarchy-a/package-install'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            run_systemd = base / 'run-systemd'
            run_systemd.mkdir()
            led_brightness = base / 'white-flash-brightness'
            led_brightness.write_text('0\n')
            bin_dir = base / 'bin'
            bin_dir.mkdir()
            calls = base / 'udevadm.calls'
            calls.write_text('')
            (bin_dir / 'udevadm').write_text(f'#!/bin/sh\necho "$*" >> "{calls}"\n')
            (bin_dir / 'systemd-detect-virt').write_text('#!/bin/sh\nexit 1\n')
            for tool in ('udevadm', 'systemd-detect-virt'):
                (bin_dir / tool).chmod(0o755)
            script = install.read_text().replace(
                '/sys/class/leds/white:flash/brightness', str(led_brightness),
            ).replace('/run/systemd/system', str(run_systemd))
            snippet = f'{script.rsplit("\ncase ", 1)[0]}\napply_torch_rule\n'
            env = {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}'}
            subprocess.run(['bash', '-c', snippet], check=True, env=env)
            self.assertEqual(
                calls.read_text().splitlines(),
                [
                    'control --reload',
                    'trigger --action=add --subsystem-match=leds --sysname-match=white:flash',
                ],
            )
            # Without the LED node (e.g. iPads), udevadm is not invoked.
            calls.write_text('')
            led_brightness.unlink()
            subprocess.run(['bash', '-c', snippet], check=True, env=env)
            self.assertEqual(calls.read_text().splitlines(), [])

    def test_tile_only_where_the_helper_offers_it(self):
        qml = QML.read_text()
        self.assertIn('].concat(root.torchAvailable ? [', qml)
        self.assertIn('key: "torch"', qml)
        self.assertIn('controlCenter.torch', qml)


if __name__ == '__main__':
    unittest.main()
