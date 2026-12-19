"""desktop/configuration/touch-output: touchscreens mapped to the connected panel."""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'desktop/configuration/touch-output'
# capabilities/key words are a C long, as `getconf LONG_BIT` in the script.
LONG_64 = struct.calcsize('l') == 8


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
            for i, (name, props, *key) in enumerate(inputs):
                d = sys_root / f'class/input/input{i}'
                d.mkdir(parents=True)
                (d / 'name').write_text(name + '\n')
                (d / 'properties').write_text(props + '\n')
                if key:
                    (d / 'capabilities').mkdir()
                    (d / 'capabilities/key').write_text(key[0] + '\n')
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

    def test_a5_gpu_card_not_yet_probed_still_wins(self):
        # At login apple-sgx's connector can still read "unknown" while
        # simpledrm's reads "connected" (iPad mini 1, P107).
        connectors = {'card0-Unknown-1': 'connected', 'card1-Unknown-2': 'unknown'}
        drivers = {'card0': 'simple-framebuffer', 'card1': 'apple-sgx'}
        touch = [('S5L8940X Capacitive TouchScreen', '2')]
        xml = self.run_script(connectors, touch, drivers, {'WLR_DRM_DEVICES': '/dev/dri/card1'})
        self.assertIn('mapToOutput="Unknown-2"', xml)
        # A card Labwc does not open still has to be connected.
        xml = self.run_script(connectors, touch, drivers)
        self.assertIn('mapToOutput="Unknown-1"', xml)
        # The opened card's connector known to be disconnected is skipped.
        connectors['card1-Unknown-2'] = 'disconnected'
        xml = self.run_script(connectors, touch, drivers, {'WLR_DRM_DEVICES': '/dev/dri/card1'})
        self.assertIn('mapToOutput="Unknown-1"', xml)

    def test_simpledrm_alone_is_still_the_panel(self):
        xml = self.run_script({'card0-Unknown-1': 'connected'}, [('Touch', '2')],
                              {'card0': 'simple-framebuffer'})
        self.assertIn('mapToOutput="Unknown-1"', xml)

    @unittest.skipUnless(LONG_64, 'the key bitmaps below are in 64-bit words')
    def test_a_pen_maps_the_tablet_to_the_panel(self):
        # The iPad 8's apple_z2 devices as sysfs shows them: the touchscreen
        # has BTN_TOUCH (330), its Pencil device BTN_TOOL_PEN (320) as well.
        xml = self.run_script({'card0-DSI-1': 'connected'},
                              [('iPad 8 Touchscreen', '2', '400 0 0 0 0 0'),
                               ('iPad 8 Touchscreen Pen', '2', '401 0 0 0 0 0'),
                               ('Logitech Rugged Combo 3', '0', '140 0 0 0 40000000000000 0')])
        self.assertEqual(xml, '<?xml version="1.0"?>\n<labwc_config>\n'
                              '  <touch deviceName="iPad 8 Touchscreen" mapToOutput="DSI-1" '
                              'mouseEmulation="no" />\n'
                              '  <tablet mapToOutput="DSI-1" />\n</labwc_config>\n')

    @unittest.skipUnless(LONG_64, 'the key bitmaps below are in 64-bit words')
    def test_a_pen_alone_still_maps_the_tablet(self):
        xml = self.run_script({'card0-eDP-1': 'connected'}, [('Pen', '2', '401 0 0 0 0 0')])
        self.assertEqual(xml, '<?xml version="1.0"?>\n<labwc_config>\n'
                              '  <tablet mapToOutput="eDP-1" />\n</labwc_config>\n')

    def test_nothing_without_a_panel_or_a_touchscreen(self):
        self.assertIsNone(self.run_script({'card0-eDP-1': 'disconnected'}, [('Touch', '2')]))
        self.assertIsNone(self.run_script({'card0-eDP-1': 'connected'}, [('gpio-keys', '0')]))


if __name__ == '__main__':
    unittest.main()
