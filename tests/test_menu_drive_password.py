import json
from pathlib import Path
import re
import unittest

PROJECT = Path(__file__).resolve().parents[1]


class PasswordMenu(unittest.TestCase):
    def test_password_sets_the_login_password_with_passwd(self):
        # Upstream's Password runs omarchy-drive-password --login, which sources
        # its LUKS rekey helper; the package does not ship that helper, and these
        # devices' disks are not LUKS-encrypted, so the entry runs passwd, as
        # upstream's does with / unencrypted.
        from package_tree import tree
        root = tree()
        menu = (root / 'usr/share/omarchy/default/omarchy/omarchy-menu.jsonc').read_text()
        entry = json.loads(re.search(r'"update\.password":\s*(\{[^\n]+\})', menu).group(1))
        self.assertFalse((root / 'usr/share/omarchy/install/provisioning/luks-rekey.sh').exists())
        self.assertTrue(entry['action'].endswith(' passwd'), entry['action'])
        self.assertNotIn('omarchy-drive-password', entry['action'])


if __name__ == '__main__':
    unittest.main()
