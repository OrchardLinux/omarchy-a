"""desktop/configuration/touch-output: touchscreens mapped to the connected panel."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'desktop/configuration/touch-output'


class TouchOutput(unittest.TestCase):
    def run_script(self, connectors, inputs, drivers=None, env=None):
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp) / 'sys'
            for name, status in connectors.items():
                d = sys_root / 'class/drm' / name
                d.mkdir(parents=True)
                (d / 'status').write_text(status + '\n')
            for card, driver in (drivers or {}).items():
                target = Path(tmp) / 'bus/drivers' / driver
                target.mkdir(parents=True, exist_ok=True)
                device = sys_root / 'devices' / card
                device.mkdir(parents=True)
                (device / 'driver').symlink_to(target)
                (sys_root / 'class/drm' / card).mkdir(parents=True, exist_ok=True)
                (sys_root / 'class/drm' / card / 'device').symlink_to(device)
            for i, (name, props) in enumerate(inputs):
                d = sys_root / f'class/input/input{i}'
                d.mkdir(parents=True)
                (d / 'name').write_text(name + '\n')
                (d / 'properties').write_text(props + '\n')
            out = Path(tmp) / 'config/labwc/rc.xml'
            base = {k: v for k, v in os.environ.items() if k != 'WLR_DRM_DEVICES'}
            subprocess.run(['bash', str(SCRIPT), str(out)],
                           env={**base, 'SYSFS_ROOT': str(sys_root), **(env or {})},
                           check=True, timeout=20)
            return out.read_text() if out.exists() else None

    def test_touchscreens_follow_the_connected_panel(self):
        xml = self.run_script({'card0-Unknown-1': 'connected', 'card0-HDMI-A-1': 'disconnected'},
                              [('gpio-keys', '0'), ('iPad7,5 Touchscreen', '2')])
        self.assertEqual(xml, '<?xml version="1.0"?>\n<labwc_config>\n'
                              '  <touch deviceName="iPad7,5 Touchscreen" mapToOutput="Unknown-1" '
                              'mouseEmulation="no" />\n</labwc_config>\n')

    def test_names_are_escaped(self):
        xml = self.run_script({'card0-eDP-1': 'connected'}, [('A & "B" <touch>', '2')])
        self.assertIn('deviceName="A &amp; &quot;B&quot; &lt;touch&gt;" mapToOutput="eDP-1"', xml)

    def test_a5_touch_follows_the_gpu_card_not_simpledrm(self):
        # simpledrm (card0) and apple-sgx (card1) are two cards on one screen.
        connectors = {'card0-Unknown-1': 'connected', 'card1-DSI-1': 'connected'}
        drivers = {'card0': 'simple-framebuffer', 'card1': 'apple-sgx'}
        touch = [('S5L8940X Capacitive TouchScreen', '2')]
        # Labwc opens apple-sgx's card (login-session).
        xml = self.run_script(connectors, touch, drivers, {'WLR_DRM_DEVICES': '/dev/dri/card1'})
        self.assertIn('mapToOutput="DSI-1"', xml)
        # Without it, the card that isn't simpledrm's still wins.
        xml = self.run_script(connectors, touch, drivers)
        self.assertIn('mapToOutput="DSI-1"', xml)

    def test_simpledrm_alone_is_still_the_panel(self):
        xml = self.run_script({'card0-Unknown-1': 'connected'}, [('Touch', '2')],
                              {'card0': 'simple-framebuffer'})
        self.assertIn('mapToOutput="Unknown-1"', xml)

    def test_nothing_without_a_panel_or_a_touchscreen(self):
        self.assertIsNone(self.run_script({'card0-eDP-1': 'disconnected'}, [('Touch', '2')]))
        self.assertIsNone(self.run_script({'card0-eDP-1': 'connected'}, [('gpio-keys', '0')]))


if __name__ == '__main__':
    unittest.main()
