"""About (fastfetch) names the system Omarchy A, never a device or a preview."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
CONFIG = PROJECT / 'desktop/shell/fastfetch/config.jsonc'
MIGRATION = PROJECT / 'desktop/shell/migrations/1797303623.sh'
NEW_OS = '''"text": "version=$(omarchy-version) && echo \\"Omarchy A $version\\""'''
# The OS lines as shipped before: they named an iPad preview on every device.
OLD_OS = '''"text": "printf 'Omarchy for iPad · Community Preview'"
    },
    {
      "type": "command",
      "key": "│ ├󰘬",
      "keyColor": "blue",
      "text": "printf 'iPad hardware demo'"'''


def old_config():
    text = CONFIG.read_text().replace(NEW_OS, OLD_OS, 1)
    return text.replace('"text": "omarchy-channel-current"', '"text": "omarchy-version"', 1)


class FastfetchNames(unittest.TestCase):
    def test_the_shipped_config_names_omarchy_a_only(self):
        text = CONFIG.read_text()
        for stale in ('iPad', 'iPhone', 'Preview', 'demo'):
            self.assertNotIn(stale, text)
        self.assertIn(NEW_OS, text)
        self.assertIn('"text": "omarchy-channel-current"', text)

    @unittest.skipUnless(shutil.which('bash') and shutil.which('python3'), 'bash and python3 are required')
    def test_the_migration_brings_an_old_config_to_the_shipped_one(self):
        old = old_config()
        self.assertIn("iPad hardware demo", old)
        with tempfile.TemporaryDirectory() as home:
            config = Path(home) / '.config/fastfetch/config.jsonc'
            config.parent.mkdir(parents=True)
            config.write_text(old)
            result = subprocess.run(['bash', str(MIGRATION)], capture_output=True, text=True, timeout=30,
                                    env={**os.environ, 'HOME': home})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(config.read_text(), CONFIG.read_text())
            subprocess.run(['bash', str(MIGRATION)], check=True, capture_output=True, timeout=30,
                           env={**os.environ, 'HOME': home})
            self.assertEqual(config.read_text(), CONFIG.read_text())


if __name__ == '__main__':
    unittest.main()
