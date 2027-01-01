"""A press on the bare desktop must leave the labwc menu closed."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell'
RC = (SHELL / 'labwc-rc.xml').read_text()
MIGRATION = SHELL / 'migrations/1798499460.sh'


class RootMenu(unittest.TestCase):
    def test_only_the_three_root_presses_override_the_defaults(self):
        mouse = ET.fromstring(RC).find('mouse')
        self.assertEqual([node.tag for node in mouse], ['default', 'context'])
        self.assertEqual(mouse[1].get('name'), 'Root')
        self.assertEqual([bind.get('button') for bind in mouse[1]], ['Left', 'Right', 'Middle'])
        for bind in mouse[1]:
            self.assertEqual(bind.tag, 'mousebind')
            self.assertEqual(bind.get('action'), 'Press')
            self.assertEqual([(node.tag, node.attrib) for node in bind], [('action', {'name': 'None'})])


@unittest.skipUnless(shutil.which('bash') and shutil.which('sha256sum'), 'needs bash and sha256sum')
class Migration(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.rc = self.home / '.config/labwc/rc.xml'
        self.rc.parent.mkdir(parents=True)
        self.old = RC[:RC.index('  <mouse>')] + RC[RC.index('</labwc_config>'):]

    def migrate(self):
        subprocess.run(['bash', '-euo', 'pipefail', str(MIGRATION)], check=True, timeout=10,
                       env={'HOME': str(self.home), 'PATH': os.environ['PATH']}, capture_output=True)

    def test_the_stock_file_gets_the_same_bindings_once(self):
        self.rc.write_text(self.old)
        self.rc.chmod(0o640)
        self.migrate()
        self.assertEqual(self.rc.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.rc.read_text(), RC)
        self.migrate()
        self.assertEqual(self.rc.read_text(), RC)

    def test_the_older_file_keeps_its_original_keys(self):
        start = RC.index('    <!-- KEY_SCALE')
        end = RC.index('    <keybind key="A-Tab">', start)
        self.rc.write_text(self.old[:start] + self.old[end:])
        self.migrate()
        self.assertEqual(self.rc.read_text(), RC[:start] + RC[end:])

    def test_custom_missing_and_linked_files_stay_as_the_user_left_them(self):
        self.migrate()
        self.assertFalse(self.rc.exists())
        for text in (self.old.replace('</labwc_config>', '<mouse /></labwc_config>'), '<broken'):
            self.rc.write_text(text)
            self.migrate()
            self.assertEqual(self.rc.read_text(), text)
        target = self.home / 'original'
        target.write_text(self.old)
        self.rc.unlink()
        self.rc.symlink_to(target)
        self.migrate()
        self.assertTrue(self.rc.is_symlink())
        self.assertEqual(target.read_text(), self.old)
