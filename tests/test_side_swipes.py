"""Swipes in from the left and right screen edges: Back and Forward (labwc's 0022)."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

PROJECT = Path(__file__).resolve().parents[1]
RC = PROJECT / 'desktop/shell/labwc-rc.xml'
MIGRATION = PROJECT / 'desktop/shell/migrations/1797248825.sh'
BACK = '/usr/libexec/omarchy-wtype -M alt -k Left -m alt'
FORWARD = '/usr/libexec/omarchy-wtype -M alt -k Right -m alt'
LINES = f'\n    leftSwipeCommand="{BACK}"\n    rightSwipeCommand="{FORWARD}"'


class Shipped(unittest.TestCase):
    def test_left_edge_is_back_and_right_edge_forward(self):
        touch = ET.parse(RC).find('touch')
        self.assertEqual(touch.get('leftSwipeCommand'), BACK)
        self.assertEqual(touch.get('rightSwipeCommand'), FORWARD)
        # The bottom swipe stays as it was.
        self.assertEqual(touch.get('bottomSwipeCommand'), 'omarchy-bottom-swipe')

    def test_the_keys_go_through_the_shipped_virtual_keyboard(self):
        tree = (PROJECT / 'desktop/install-tree').read_text()
        self.assertIn('"$root/usr/libexec/omarchy-wtype"', tree)


@unittest.skipUnless(shutil.which('bash') and shutil.which('python3'), 'bash and python3 are required')
class Migration(unittest.TestCase):
    def migrate(self, text):
        with tempfile.TemporaryDirectory() as home:
            rc = Path(home) / '.config/labwc/rc.xml'
            if text is not None:
                rc.parent.mkdir(parents=True)
                rc.write_text(text)
            # LABWC_PID: a process that is surely there, so no running labwc is signalled.
            result = subprocess.run(['bash', '-euo', 'pipefail', str(MIGRATION)], capture_output=True, text=True,
                                    env={'PATH': os.environ['PATH'], 'HOME': home, 'LABWC_PID': str(os.getpid())},
                                    timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return rc.read_text() if rc.exists() else None

    def setUp(self):
        import signal
        self.previous = signal.signal(signal.SIGHUP, lambda *_: None)
        self.addCleanup(signal.signal, signal.SIGHUP, self.previous)
        self.shipped = RC.read_text()
        self.old = self.shipped.replace(LINES, '', 1)
        self.assertNotIn('SwipeCommand="/usr/libexec', self.old)

    def test_an_older_rc_gets_the_shipped_swipes(self):
        migrated = self.migrate(self.old)
        self.assertEqual(migrated, self.shipped)
        self.assertEqual(self.migrate(migrated), migrated)

    def test_a_users_own_swipe_is_left_alone(self):
        own = self.old.replace('<touch ', '<touch leftSwipeCommand="mine" ', 1)
        self.assertEqual(self.migrate(own), own)

    def test_a_bare_touch_element_gets_them_too(self):
        migrated = self.migrate('<labwc_config>\n  <touch/>\n</labwc_config>\n')
        touch = ET.fromstring(migrated).find('touch')
        self.assertEqual((touch.get('leftSwipeCommand'), touch.get('rightSwipeCommand')), (BACK, FORWARD))

    def test_an_rc_without_touch_or_none_at_all_is_left_alone(self):
        self.assertEqual(self.migrate('<labwc_config />\n'), '<labwc_config />\n')
        self.assertIsNone(self.migrate(None))


if __name__ == '__main__':
    unittest.main()
