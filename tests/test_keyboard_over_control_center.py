"""The keyboard typed with in the control center stays above it until put away."""
from pathlib import Path
import re
import unittest

CONTROL_CENTER = Path(__file__).resolve().parents[1] / 'desktop/shell/shell/controlcenter/ControlCenter.qml'


class KeyboardOverControlCenter(unittest.TestCase):
    def setUp(self):
        self.text = CONTROL_CENTER.read_text()

    def test_the_layer_stays_under_the_keyboard_after_enter(self):
        # Enter takes the field's focus (typing goes false); the keyboard used
        # there is still up and must not end up under the control center.
        self.assertRegex(self.text, re.compile(
            r'shownLayer: typing \|\| \(root\.keyboardForTyping && root\.keyboardShown\) \? WlrLayer\.Top : WlrLayer\.Overlay'))
        self.assertIn('onTypingChanged: if (typing) root.keyboardForTyping = true', self.text)

    def test_it_is_forgotten_when_the_keyboard_or_the_control_center_goes(self):
        self.assertIn('onKeyboardShownChanged: if (!keyboardShown) keyboardForTyping = false', self.text)
        self.assertRegex(self.text, re.compile(r'onMappedChanged: \{[^}]*if \(!mapped\) keyboardForTyping = false', re.S))


if __name__ == '__main__':
    unittest.main()
