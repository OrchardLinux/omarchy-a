"""Menu entries whose commands prompt through gum show only where gum is (#274)."""
import json
from pathlib import Path
import re
import unittest

PROJECT = Path(__file__).resolve().parents[1]
MENU = PROJECT / 'desktop/shell/default/omarchy/omarchy-menu.jsonc'


def entry(name):
    found = re.search(r'^\s*"' + re.escape(name) + r'":\s*(\{[^\n]+\})', MENU.read_text(), re.M)
    return json.loads(found.group(1))


class MenuGumTests(unittest.TestCase):
    def test_web_app_and_tui_show_only_with_gum(self):
        # omarchy-webapp-install and omarchy-tui-install, run from the menu
        # without arguments, ask for the name, address and icon with gum.
        for name in ('install.webapp', 'install.tui'):
            with self.subTest(name=name):
                self.assertEqual(entry(name)['when'], 'omarchy-cmd-present gum')

    def test_the_condition_command_is_ours(self):
        self.assertTrue((PROJECT / 'desktop/shell/bin/omarchy-cmd-present').is_file())


if __name__ == '__main__':
    unittest.main()
