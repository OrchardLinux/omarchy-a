"""The menu's floating terminals are named in the overview and the dock (#287)."""
import configparser
from pathlib import Path
import re
import shutil
import unittest

from package_tree import mode, tree

PROJECT = Path(__file__).resolve().parents[1]
ENTRY = PROJECT / 'desktop/shell/applications/org.omarchy.terminal.desktop'
# Upstream's omarchy-launch-floating-terminal-with-presentation (which the package
# takes as it is) and the menu's own terminal entries start them with this app id.
MENU = PROJECT / 'desktop/shell/default/omarchy/omarchy-menu.jsonc'


def entry():
    parser = configparser.ConfigParser(interpolation=None, comment_prefixes=('#',))
    parser.optionxform = str
    parser.read_string(ENTRY.read_text())
    return parser['Desktop Entry']


class FloatingTerminalName(unittest.TestCase):
    def test_the_entry_has_the_windows_app_id(self):
        # labwc's overview and the dock look a window's name up by the desktop
        # entry whose id is its app id, and show the bare id without one.
        app_ids = set(re.findall(r'--app-id=([\w.-]+)', MENU.read_text()))
        self.assertEqual(len(app_ids), 1, app_ids)
        app_id = app_ids.pop()
        self.assertEqual(ENTRY.name, app_id + '.desktop')
        self.assertEqual(entry()['StartupWMClass'], app_id)

    def test_it_names_and_draws_them_as_the_terminal_without_a_launcher_tile(self):
        self.assertEqual(entry()['Name'], 'Terminal')
        self.assertEqual(entry()['Icon'], 'foot')
        self.assertEqual(entry()['NoDisplay'], 'true')
        self.assertEqual(entry()['Exec'], 'foot')

    @unittest.skipUnless(shutil.which('bash') and shutil.which('jq'), 'bash and jq run desktop/install-tree')
    def test_the_package_installs_it(self):
        installed = tree() / 'usr/share/applications/org.omarchy.terminal.desktop'
        self.assertEqual(installed.read_text(), ENTRY.read_text())
        self.assertEqual(mode(installed), 0o644)


if __name__ == '__main__':
    unittest.main()
