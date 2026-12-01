"""Quickshell drops QT_QPA_PLATFORMTHEME=gtk3 while apps keep it via systemd --user."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class QsNoGtk3Tests(unittest.TestCase):
    def test_autostart_unsets_qt_platformtheme_for_qs(self):
        autostart = (ROOT / 'desktop/shell/default/labwc/autostart').read_text(encoding='utf-8')
        self.assertIn('env -u QT_QPA_PLATFORMTHEME qs -p "$OMARCHY_PATH/shell/shell.qml"', autostart)
        session = (ROOT / 'desktop/configuration/login-session').read_text(encoding='utf-8')
        self.assertIn('systemctl --user import-environment QT_QPA_PLATFORMTHEME', session)


if __name__ == '__main__':
    unittest.main()
