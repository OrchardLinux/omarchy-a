"""Menu entries whose commands run yay show only where yay is (#286)."""
import json
from pathlib import Path
import re
import unittest

PROJECT = Path(__file__).resolve().parents[1]
MENU = PROJECT / 'desktop/shell/default/omarchy/omarchy-menu.jsonc'

# Entry: why it needs yay (upstream's command at the pin).
NEEDS_YAY = {
    'install.browser.brave': 'omarchy-install-browser brave: omarchy-pkg-aur-add brave-bin',
    'install.browser.brave-origin': 'omarchy-install-browser brave-origin: omarchy-pkg-aur-add brave-origin-bin',
    'install.browser.zen': 'omarchy-install-browser zen: omarchy-pkg-aur-add zen-browser-bin',
    'install.aur': 'omarchy-pkg-aur-install: yay -Slqa',
    'install.editor.emacs': 'omarchy-install-editor-emacs: omarchy-pkg-aur-add omarchy-emacs',
    'remove.package': 'omarchy-pkg-remove: yay -Qqe',
}


def entry(name):
    found = re.search(r'^\s*"' + re.escape(name) + r'":\s*(\{[^\n]+\})', MENU.read_text(), re.M)
    return json.loads(found.group(1))


class MenuYayTests(unittest.TestCase):
    def test_aur_entries_show_only_with_yay(self):
        for name, why in NEEDS_YAY.items():
            with self.subTest(name=name, why=why):
                self.assertEqual(entry(name)['when'], 'omarchy-cmd-present yay')

    def test_edge_needs_x86_and_yay(self):
        self.assertEqual(entry('install.browser.edge')['when'], 'omarchy-hw-x86 && omarchy-cmd-present yay')

    def test_repository_browsers_stay(self):
        # Chromium and Firefox come from pacman's repositories.
        for name in ('install.browser.chromium', 'install.browser.firefox'):
            with self.subTest(name=name):
                self.assertNotIn('when', entry(name))

    def test_no_command_of_ours_runs_yay(self):
        for script in (PROJECT / 'desktop/shell/bin').iterdir():
            if script.is_file():
                self.assertIsNone(re.search(r'\byay\b|omarchy-pkg-aur-', script.read_text(errors='replace')), script.name)

    def test_the_condition_command_is_ours(self):
        self.assertTrue((PROJECT / 'desktop/shell/bin/omarchy-cmd-present').is_file())


if __name__ == '__main__':
    unittest.main()
