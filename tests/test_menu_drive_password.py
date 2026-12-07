import json
from pathlib import Path
import re
import subprocess
import unittest

PROJECT = Path(__file__).resolve().parents[1]


class DrivePasswordMenu(unittest.TestCase):
    def test_missing_rekey_helper_hides_the_entry(self):
        from package_tree import tree
        root = tree()
        menu = (root / 'usr/share/omarchy/default/omarchy/omarchy-menu.jsonc').read_text()
        entry = json.loads(re.search(r'"update\.password\.drive":\s*(\{[^\n]+\})', menu).group(1))
        helper = root / 'usr/share/omarchy/install/provisioning/luks-rekey.sh'
        self.assertFalse(helper.exists())
        # Test the installed condition against the staged package, not the host.
        condition = entry['when'].replace('/usr/share/omarchy/', str(root / 'usr/share/omarchy') + '/')
        result = subprocess.run(['bash', '-c', condition], timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('crypto_LUKS', condition)
