"""Files upstream's shipped commands read: their texts (#278) and the browser policy helper (#279)."""
import json
from pathlib import Path
import re
import shutil
import unittest

from package_tree import mode, tree

PROJECT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('bash') and shutil.which('jq'), 'bash and jq run desktop/install-tree')
class Texts(unittest.TestCase):
    def setUp(self):
        self.i18n = tree() / 'usr/share/omarchy/default/i18n'

    def test_english_is_upstreams_with_ours_over_it(self):
        english = json.loads((self.i18n / 'en/cli.json').read_text())
        ours = json.loads((PROJECT / 'desktop/shell/default/i18n/en/cli.json').read_text())
        self.assertEqual(english['webapp.intro'], "Let's create a new web app")
        for key, text in ours.items():
            self.assertEqual(english[key], text, key)
        # Readable by everyone, whatever mode our own catalog had: omarchy-i18n
        # runs as the tablet user and prints the bare key for a catalog it can't read.
        self.assertEqual(mode(self.i18n / 'en/cli.json'), 0o644)

    def test_each_upstream_language_ships_its_catalog(self):
        self.assertEqual(json.loads((self.i18n / 'da/cli.json').read_text()),
                         {'webapp.intro': 'Lad os lave en webapp'})
        self.assertEqual(mode(self.i18n / 'da/cli.json'), 0o644)

    def test_the_shells_texts_stay_ours(self):
        shell = json.loads((self.i18n / 'en/shell.json').read_text())
        self.assertNotIn('upstream.only', shell)
        self.assertEqual(shell, json.loads((PROJECT / 'desktop/shell/default/i18n/en/shell.json').read_text()))


@unittest.skipUnless(shutil.which('bash') and shutil.which('jq'), 'bash and jq run desktop/install-tree')
class BrowserPolicy(unittest.TestCase):
    def setUp(self):
        self.omarchy = tree() / 'usr/share/omarchy'

    def test_the_helper_and_its_files_ship(self):
        for name in ('install/helpers/as-root.sh', 'install/helpers/browser-policy.sh',
                     'default/chromium/policies/omarchy.json',
                     'default/chromium/native-messaging-hosts/com.omarchy.copy_url.json',
                     'default/firefox/policies.json', 'config/chromium-flags.conf'):
            self.assertTrue((self.omarchy / name).is_file(), name)
            self.assertEqual(mode(self.omarchy / name), 0o644, name)

    def test_an_extensions_linked_icon_ships_as_a_file(self):
        # Chromium refuses an extension whose manifest names an icon it can't
        # read: copy-url's icon.png links to upstream's icon.png.
        icon = self.omarchy / 'default/chromium/extensions/copy-url/icon.png'
        self.assertFalse(icon.is_symlink())
        self.assertEqual(icon.read_bytes(), b'\x89PNG')
        self.assertEqual(mode(icon), 0o644)

    def test_upstreams_installer_helpers_stay_out(self):
        # pacman.sh rewrites pacman.conf from upstream's channel templates,
        # which the tablet's repositories are not.
        self.assertEqual(sorted(p.name for p in (self.omarchy / 'install/helpers').iterdir()),
                         ['as-root.sh', 'browser-policy.sh'])

    def test_install_tree_names_every_helper_a_shipped_command_sources(self):
        # The menu's browser commands source these two; install-tree copies
        # exactly the helpers it checks for.
        text = (PROJECT / 'desktop/install-tree').read_text()
        self.assertEqual(sorted(set(re.findall(r'install/helpers/([a-z-]+\.sh)', text))),
                         ['as-root.sh', 'browser-policy.sh'])


if __name__ == '__main__':
    unittest.main()
