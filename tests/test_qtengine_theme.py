"""Qt apps take the theme through upstream's qtengine platform theme, as at the pin."""
from pathlib import Path
import shutil
import unittest

from package_tree import PROJECT, tree


@unittest.skipUnless(shutil.which('bash'), 'bash runs desktop/install-tree')
class QtengineThemeTests(unittest.TestCase):
    def test_session_uses_qtengine(self):
        session = (PROJECT / 'desktop/configuration/login-session').read_text()
        self.assertIn('export QT_QPA_PLATFORMTHEME=qtengine\n', session)
        self.assertNotIn('QT_QPA_PLATFORMTHEME=gtk3', session)

    def test_package_ships_upstreams_template_and_config(self):
        target = tree()
        omarchy = target / 'usr/share/omarchy'
        self.assertTrue((omarchy / 'default/themed/qtengine.colors.tpl').is_file())
        self.assertTrue((omarchy / 'config/qtengine/config.json').is_file())
        self.assertTrue((target / 'etc/skel/.config/qtengine/config.json').is_file())

    def test_switch_and_first_start_run_upstreams_qt_step(self):
        for script in ('desktop/shell/bin/omarchy-theme-set', 'desktop/configuration/first-theme'):
            self.assertIn('omarchy-theme-set-qt', (PROJECT / script).read_text(), script)

    def test_switch_drops_the_previous_theme(self):
        switch = (PROJECT / 'desktop/shell/bin/omarchy-theme-set').read_text()
        self.assertLess(switch.index('omarchy-shell -q background set'), switch.rindex('rm -rf -- "$previous"'))

    def test_first_start_seeds_a_missing_config_only(self):
        first_theme = (PROJECT / 'desktop/configuration/first-theme').read_text()
        self.assertIn('if [[ ! -e $qt_config && ! -L $qt_config', first_theme)
        self.assertIn('for rendered in kdeglobals.colors qtengine.colors; do', first_theme)


if __name__ == '__main__':
    unittest.main()
