"""A handle on the on-screen keyboard puts it away, as the person's choice."""
import json
from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / 'desktop/shell/shell/plugins/keyboard-handle'


class KeyboardHandle(unittest.TestCase):
    def setUp(self):
        self.qml = (PLUGIN / 'Handle.qml').read_text()

    def test_it_is_a_service_of_its_own(self):
        # Not part of the keyboard's bar button: that plugin is enabled only
        # while its button is in the bar, and the default bar leaves it out.
        manifest = json.loads((PLUGIN / 'manifest.json').read_text())
        self.assertEqual(manifest['kinds'], ['service'])
        self.assertTrue((PLUGIN / manifest['entryPoints']['service']).is_file())
        config = json.loads((PROJECT / 'desktop/shell/config/omarchy/shell.json').read_text())
        self.assertNotIn(manifest['id'], config.get('disabledPlugins', []))

    def test_it_shows_only_while_the_keyboard_is_up(self):
        self.assertIn('shell.keyboardVisible', self.qml)
        self.assertIn('visible: root.keyboardVisible && !root.dismissing', self.qml)

    def test_it_puts_the_keyboard_away_through_the_policy(self):
        # `hide` tells omarchy-keyboard's policy the person put it away, so a
        # field staying focused does not bring it straight back.
        self.assertIn('"/bin/omarchy-keyboard", "hide"]', self.qml)
        script = (PROJECT / 'desktop/shell/bin/omarchy-keyboard').read_text()
        self.assertIn('tell_policy("hide")', script)

    def test_it_sits_above_the_keyboard_and_takes_no_focus(self):
        self.assertIn('exclusionMode: ExclusionMode.Normal', self.qml)
        self.assertIn('anchors { bottom: true }', self.qml)
        self.assertIn('WlrLayershell.keyboardFocus: WlrKeyboardFocus.None', self.qml)


if __name__ == '__main__':
    unittest.main()
