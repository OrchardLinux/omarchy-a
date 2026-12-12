"""The shell runs without the Qt platform theme; the apps it starts get the session's back."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ShellQtThemeTests(unittest.TestCase):
    def test_shell_drops_the_theme_but_keeps_it_for_apps(self):
        launcher = (ROOT / 'desktop/shell/bin/omarchy-launch-shell').read_text(encoding='utf-8')
        keep = launcher.index('export OMARCHY_APP_QT_QPA_PLATFORMTHEME=${QT_QPA_PLATFORMTHEME:-}')
        self.assertLess(keep, launcher.index('unset QT_QPA_PLATFORMTHEME'))
        self.assertLess(launcher.index('unset QT_QPA_PLATFORMTHEME'), launcher.index('quickshell -n'))

    def test_uwsm_app_gives_apps_the_theme_back(self):
        source = (ROOT / 'desktop/shell/src/uwsm-app-fast.c').read_text(encoding='utf-8')
        self.assertIn('setenv("QT_QPA_PLATFORMTHEME", app_theme, 1);', source)
        self.assertLess(source.index('setenv("QT_QPA_PLATFORMTHEME"'), source.index('fork()'))

    def test_launcher_names_the_icon_theme(self):
        launcher = (ROOT / 'desktop/shell/bin/omarchy-launch-shell').read_text(encoding='utf-8')
        self.assertIn('export QS_ICON_THEME=${QS_ICON_THEME:-Adwaita}', launcher)


if __name__ == '__main__':
    unittest.main()
