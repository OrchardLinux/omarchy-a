"""Control Center torch toggle and its v4l2 helper."""
from pathlib import Path
import unittest

from package_tree import mode

OVERLAY = Path(__file__).resolve().parent.parent / 'system/overlay/usr'
QML = Path(__file__).resolve().parent.parent / 'desktop/shell/shell/controlcenter/ControlCenter.qml'


class TorchToggleTests(unittest.TestCase):
    def test_helper_is_staged(self):
        helper = OVERLAY / 'libexec/omarchy-torch'
        self.assertEqual(mode(helper), 0o755)
        text = helper.read_text()
        self.assertIn('/sys/class/leds/white:flash/brightness', text)
        self.assertIn('/dev/v4l-subdev*', text)
        self.assertIn('led_mode=2', text)
        self.assertIn('led_mode=0', text)

    def test_control_center_declares_torch_tile(self):
        qml = QML.read_text()
        self.assertIn('key: "torch"', qml)
        self.assertIn('/usr/libexec/omarchy-torch', qml)


if __name__ == '__main__':
    unittest.main()
