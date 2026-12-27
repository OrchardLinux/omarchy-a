"""The shell runs without the Qt platform theme; the apps it starts get the session's back."""
import os
from pathlib import Path
import subprocess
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

    def test_shell_avoids_portal_activation_but_apps_keep_it(self):
        launcher = (ROOT / 'desktop/shell/bin/omarchy-launch-shell').read_text(encoding='utf-8')
        self.assertIn('QT_NO_XDG_DESKTOP_PORTAL=1', launcher)
        source = (ROOT / 'desktop/shell/src/uwsm-app-fast.c').read_text(encoding='utf-8')
        self.assertIn('unsetenv("QT_NO_XDG_DESKTOP_PORTAL");', source)
        self.assertLess(source.index('unsetenv("QT_NO_XDG_DESKTOP_PORTAL");'), source.index('fork()'))

        fallback = (ROOT / 'desktop/shell/bin/uwsm-app').read_text(encoding='utf-8')
        fast_exec = fallback.index('exec /usr/libexec/omarchy-uwsm-app')
        self.assertIn('unset QT_NO_XDG_DESKTOP_PORTAL', fallback[fast_exec:])

        env = dict(os.environ, OMARCHY_UWSM_FAST='0', XDG_RUNTIME_DIR='', QT_NO_XDG_DESKTOP_PORTAL='1')
        result = subprocess.run(
            ['bash', str(ROOT / 'desktop/shell/bin/uwsm-app'), '--',
             'sh', '-c', 'printf %s "${QT_NO_XDG_DESKTOP_PORTAL:-unset}"'],
            env=env, capture_output=True, text=True, check=True, timeout=20,
        )
        self.assertEqual(result.stdout, 'unset')

    def test_direct_shell_launchers_strip_portal_suppression(self):
        search = (ROOT / 'desktop/shell/shell/plugins/home/Search.qml').read_text(encoding='utf-8')
        self.assertIn('["env", "-u", "QT_NO_XDG_DESKTOP_PORTAL", "xdg-open", row.file.path]', search)

        util = (ROOT / 'desktop/shell/shell/Commons/Util.qml').read_text(encoding='utf-8')
        self.assertIn('["env", "-u", "QT_NO_XDG_DESKTOP_PORTAL", "bash", "-lc", command]', util)
        self.assertIn('["env", "-u", "QT_NO_XDG_DESKTOP_PORTAL", "bash", "-lc", \'exec "$@"\', "bash"].concat(argv)', util)

        for rel in (
            'desktop/shell/shell/controlcenter/ControlCenterModules.qml',
            'desktop/shell/shell/plugins/home/Home.qml',
            'desktop/shell/shell/notificationcenter/NotificationWeather.qml',
        ):
            text = (ROOT / rel).read_text(encoding='utf-8')
            self.assertIn('["env", "-u", "QT_NO_XDG_DESKTOP_PORTAL", "sh", "-c", command]', text, rel)


if __name__ == '__main__':
    unittest.main()
