"""omarchy-restart-shell restarts the shell into the Labwc session (desktop/shell/bin)."""
from pathlib import Path
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'desktop/shell/bin/omarchy-restart-shell'


class RestartShellLabwc(unittest.TestCase):
    def setUp(self):
        self.text = SCRIPT.read_text()

    def test_it_asks_labwc_not_hyprland(self):
        self.assertNotIn('hyprctl', self.text)
        self.assertIn('pgrep -u "$UID" -xo labwc', self.text)

    def test_the_new_shell_has_the_sessions_display_and_environment(self):
        self.assertIn('< "/proc/$labwc/environ"', self.text)
        self.assertIn('--setenv=WAYLAND_DISPLAY=', self.text)

    def test_it_runs_under_the_users_systemd_for_polkit(self):
        self.assertIn('systemd-run --user --unit=omarchy-shell', self.text)

    def test_it_replaces_labwcs_shell_and_an_earlier_restarts(self):
        self.assertIn('shell="(.*/)?qs -p $config"', self.text)
        self.assertIn('systemctl --user stop omarchy-shell.service', self.text)


if __name__ == '__main__':
    unittest.main()
