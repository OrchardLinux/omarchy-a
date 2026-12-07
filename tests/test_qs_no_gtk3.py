"""Quickshell drops QT_QPA_PLATFORMTHEME=gtk3 while apps keep it via systemd --user."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class QsNoGtk3Tests(unittest.TestCase):
    def test_launcher_unsets_qt_platformtheme_for_the_shell(self):
        launcher = (ROOT / 'desktop/shell/bin/omarchy-launch-shell').read_text(encoding='utf-8')
        self.assertIn('unset QT_QPA_PLATFORMTHEME', launcher)
        session = (ROOT / 'desktop/configuration/login-session').read_text(encoding='utf-8')
        self.assertIn('systemctl --user import-environment QT_QPA_PLATFORMTHEME', session)

    def test_launcher_names_the_icon_theme(self):
        # Without the GTK3 platform theme Qt no longer reads GTK's icon theme;
        # Quickshell takes it from QS_ICON_THEME, so named icons still resolve.
        launcher = (ROOT / 'desktop/shell/bin/omarchy-launch-shell').read_text(encoding='utf-8')
        self.assertIn('export QS_ICON_THEME=${QS_ICON_THEME:-Adwaita}', launcher)
        self.assertLess(launcher.index('unset QT_QPA_PLATFORMTHEME'), launcher.index('quickshell -n'))


if __name__ == '__main__':
    unittest.main()
