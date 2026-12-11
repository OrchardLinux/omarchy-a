"""Command (Super) with X, C, V and A: upstream Omarchy's universal clipboard under labwc."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

PROJECT = Path(__file__).resolve().parents[1]
RC = PROJECT / 'desktop/shell/labwc-rc.xml'
MIGRATION = PROJECT / 'desktop/shell/migrations/1796378339.sh'
WTYPE = '/usr/libexec/omarchy-wtype'
TERMINALS = ['foot', 'footclient', 'org.omarchy.terminal', 'com.mitchellh.ghostty']


def binding(tree, key):
    found = tree.findall("./keyboard/keybind[@key='%s']" % key)
    assert len(found) == 1, key
    return found[0].find('action')


class Bindings(unittest.TestCase):
    def setUp(self):
        self.tree = ET.parse(RC)

    def test_cut_and_select_all_send_ctrl_everywhere(self):
        self.assertEqual(binding(self.tree, 'W-x').get('command'), WTYPE + ' -M ctrl x -m ctrl')
        self.assertEqual(binding(self.tree, 'W-a').get('command'), WTYPE + ' -M ctrl a -m ctrl')

    def test_copy_and_paste_know_the_terminals(self):
        for key, terminal, app in (('W-c', '-M ctrl -k Insert -m ctrl', '-M ctrl c -m ctrl'),
                                   ('W-v', '-M ctrl -M shift v -m shift -m ctrl', '-M ctrl v -m ctrl')):
            action = binding(self.tree, key)
            self.assertEqual(action.get('name'), 'If')
            self.assertEqual([q.get('identifier') for q in action.findall('query')], TERMINALS)
            self.assertEqual(action.find('then/action').get('command'), WTYPE + ' ' + terminal)
            self.assertEqual(action.find('else/action').get('command'), WTYPE + ' ' + app)

    def test_a_terminal_never_gets_ctrl_c(self):
        # Ctrl+Shift+C from the virtual keyboard reaches Ghostty's shell as
        # Ctrl+C, which stops what runs: copy there is Ctrl+Insert.
        then = binding(self.tree, 'W-c').find('then/action').get('command')
        self.assertNotIn(' c ', then)

    def test_foot_copies_and_pastes_with_those_keys(self):
        ini = (PROJECT / 'desktop/shell/foot/foot.ini').read_text()
        self.assertIn('clipboard-copy=Control+Insert', ini)
        self.assertRegex(ini, r'clipboard-paste=.*Control\+Shift\+v')


@unittest.skipUnless(shutil.which('bash'), 'bash is required')
class Migration(unittest.TestCase):
    def migrate(self, text):
        with tempfile.TemporaryDirectory() as home:
            rc = Path(home) / '.config/labwc/rc.xml'
            if text is not None:
                rc.parent.mkdir(parents=True)
                rc.write_text(text)
            result = subprocess.run(['bash', '-euo', 'pipefail', str(MIGRATION)], capture_output=True, text=True,
                                    env={'PATH': os.environ['PATH'], 'HOME': home}, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return rc.read_text() if rc.exists() else None

    def shipped_without(self):
        shipped = RC.read_text()
        start = shipped.index('    <!-- Super (Command on an Apple keyboard)')
        end = shipped.index('  </keyboard>')
        return shipped, shipped[:start] + shipped[end:]

    def test_an_older_rc_gets_the_shipped_bindings(self):
        shipped, old = self.shipped_without()
        self.assertNotIn('omarchy-wtype -M ctrl', old)
        migrated = self.migrate(old)
        self.assertEqual(migrated, shipped)
        ET.fromstring(migrated)
        self.assertEqual(self.migrate(migrated), migrated)

    def test_a_users_own_binding_is_left_alone(self):
        _, old = self.shipped_without()
        own = old.replace('  </keyboard>', '    <keybind key="W-v">\n      <action name="Close" />\n    </keybind>\n  </keyboard>')
        self.assertEqual(self.migrate(own), own)
        self.assertIsNone(self.migrate(None))


if __name__ == '__main__':
    unittest.main()
