"""Shell idle and open-latency trims: revealMask FBO, icon rescans, missing agent-local probe."""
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

    def test_home_and_the_wallpaper_share_one_window(self):
        background = (SHELL / 'plugins/background/Background.qml').read_text(encoding='utf-8')
        home = (SHELL / 'plugins/home/Home.qml').read_text(encoding='utf-8')
        self.assertIn('visible: !root.suspended && !slot', background)
        self.assertIn('parent: panel.slot || panel.contentItem', background)
        self.assertIn('property: "filled"; value: !root.suspended', background)
        # Labwc's rotation cover waits for the background layer.
        self.assertIn('readonly property bool opaque: wallpaperSlot.filled', home)
        self.assertIn('WlrLayershell.layer: opaque ? WlrLayer.Background : WlrLayer.Bottom', home)
        # A blended full-screen window costs the A7 half its frame rate.
        self.assertIn('color: opaque ? "black" : "transparent"', home)

    def test_app_library_skips_redundant_icon_rescan_unless_forced(self):
        text = (SHELL / 'services/AppLibrary.qml').read_text(encoding='utf-8')
        self.assertIn('function refreshIcons(force)', text)
        self.assertIn('if (!force && Object.keys(root.iconIndex).length > 0) return', text)
        self.assertIn('root.refreshIcons(true)', text)

    def test_agents_probes_omarchy_agent_local_once_before_spawning(self):
        text = (SHELL / 'plugins/agents/Main.qml').read_text(encoding='utf-8')
        self.assertIn('id: localToolProbe', text)
        self.assertIn('command -v omarchy-agent-local', text)
        self.assertIn('if (!root.localToolAvailable) return', text)


    def test_background_intro_does_not_leak_cover_on_labwc(self):
        text = (SHELL / 'services/BackgroundIntro.qml').read_text(encoding='utf-8')
        self.assertIn('readonly property string sessionId:', text)
        self.assertIn('sessionId !== ""', text)
        self.assertIn('property string themeBackground: cover && sessionConsumed', text)


if __name__ == '__main__':
    unittest.main()
