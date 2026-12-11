"""The shell keeps the session's Qt platform theme, so the apps it starts get it too."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ShellQtThemeTests(unittest.TestCase):
    def test_shell_keeps_the_qt_platform_theme_for_its_apps(self):
        launcher = (ROOT / 'desktop/shell/bin/omarchy-launch-shell').read_text(encoding='utf-8')
        self.assertNotIn('unset QT_QPA_PLATFORMTHEME', launcher)
        session = (ROOT / 'desktop/configuration/login-session').read_text(encoding='utf-8')
        self.assertIn('systemctl --user import-environment QT_QPA_PLATFORMTHEME', session)

    def test_launcher_names_the_icon_theme(self):
        launcher = (ROOT / 'desktop/shell/bin/omarchy-launch-shell').read_text(encoding='utf-8')
        self.assertIn('export QS_ICON_THEME=${QS_ICON_THEME:-Adwaita}', launcher)


if __name__ == '__main__':
    unittest.main()
