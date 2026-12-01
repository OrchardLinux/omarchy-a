"""A swipe right from the left edge presses Escape, in the touch session."""
import json
from pathlib import Path
import re
import unittest

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / 'desktop/shell/shell/plugins/edge-back'


class EdgeBack(unittest.TestCase):
    def setUp(self):
        self.qml = (PLUGIN / 'EdgeBack.qml').read_text()

    def test_it_is_a_first_party_service(self):
        manifest = json.loads((PLUGIN / 'manifest.json').read_text())
        self.assertEqual(manifest['id'], 'omarchy.edge-back')
        self.assertEqual(manifest['kinds'], ['service'])
        self.assertTrue((PLUGIN / manifest['entryPoints']['service']).is_file())
        # On unless the person turns it off: not in the default disabledPlugins.
        config = json.loads((PROJECT / 'desktop/shell/config/omarchy/shell.json').read_text())
        self.assertNotIn('omarchy.edge-back', config.get('disabledPlugins', []))

    def test_only_the_touch_session_has_the_edge(self):
        self.assertIn('Quickshell.env("OMARCHY_TOUCH_MODE") === "1"', self.qml)
        self.assertRegex(self.qml, r'model: root\.touchMode \? Quickshell\.screens : \[\]')

    def test_escape_goes_through_the_packaged_wtype(self):
        self.assertIn('["/usr/libexec/omarchy-wtype", "-k", "Escape"]', self.qml)
        self.assertIn('put "$build/wtype" "$root/usr/libexec/omarchy-wtype" 755',
                      (PROJECT / 'desktop/install-tree').read_text())
        # Only a swipe that is mostly rightwards, and far enough, presses it.
        self.assertIn('dx > root.commitDistance && dx > 1.5 * Math.abs(dy)', self.qml)
        self.assertIn('if (strip.armed) Quickshell.execDetached(root.escapeCommand)', self.qml)

    def test_the_focused_surface_keeps_its_keyboard(self):
        self.assertIn('WlrLayershell.keyboardFocus: WlrKeyboardFocus.None', self.qml)

    def test_the_strip_leaves_the_bottom_edge_and_the_keyboard_alone(self):
        self.assertRegex(self.qml, r'Math\.min\(Math\.round\(modelData\.height \* 0\.59\),\s*'
                                   r'modelData\.height - keyboardInset - 8\)')
        self.assertIn('root.keyboardVisible', self.qml)

    def test_labwc_has_no_left_edge_gesture_of_its_own(self):
        rc = (PROJECT / 'desktop/shell/labwc-rc.xml').read_text()
        self.assertIsNone(re.search(r'(?i)left\w*swipe|swipe\w*left', rc))


if __name__ == '__main__':
    unittest.main()
