from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'desktop/shell/bin/omarchy-theme-set'


class QtThemeReloadTests(unittest.TestCase):
    def test_theme_switch_tells_qt_kde_theme_to_reload(self):
        text = SCRIPT.read_text()
        signal = ('/org/freedesktop/portal/desktop org.freedesktop.portal.Settings.SettingChanged \\\n'
                  '      string:org.kde.kdeglobals.General string:ColorScheme')
        self.assertIn(signal, text)
        # The palette is written before running applications are told to reload it.
        self.assertLess(text.index('omarchy-theme-set-kde"; then'), text.index(signal))


if __name__ == '__main__':
    unittest.main()
