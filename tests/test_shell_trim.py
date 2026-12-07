"""Shell idle and open-latency trims: revealMask FBO, icon rescans."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / 'desktop/shell/shell'


class ShellTrimTests(unittest.TestCase):
    def test_background_reveal_mask_layer_is_conditional(self):
        text = (SHELL / 'plugins/background/Background.qml').read_text(encoding='utf-8')
        mask = text[text.index('id: revealMask'):text.index('id: revealMask') + 400]
        self.assertIn('layer.enabled: root.incomingBackground !== ""', mask)
        self.assertNotIn('layer.enabled: true', mask)

    def test_app_library_skips_redundant_icon_rescan_unless_forced(self):
        text = (SHELL / 'services/AppLibrary.qml').read_text(encoding='utf-8')
        self.assertIn('function refreshIcons(force)', text)
        self.assertIn('if (!force && Object.keys(root.iconIndex).length > 0) return', text)
        self.assertIn('root.refreshIcons(true)', text)


if __name__ == '__main__':
    unittest.main()
