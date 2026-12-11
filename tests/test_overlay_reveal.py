from pathlib import Path
import unittest

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell'


class OverlayRevealTests(unittest.TestCase):
    def test_ready_overlays_reveal_immediately_except_on_hyprland(self):
        window = (SHELL / 'Ui/OverlayWindow.qml').read_text()
        self.assertIn('readonly property bool fastReveal: !usingHyprland', window)
        self.assertNotIn('OMARCHY_OVERLAY_FAST_REVEAL', window)
        change = window.split('onContentReadyChanged: {', 1)[1].split('\n  }', 1)[0]
        self.assertRegex(change, r'if \(fastReveal\) \{\s+'
                                 r'contentRevealed = contentReady\s+return\s+}\s+contentRevealed = false')
        self.assertRegex(change, r'if \(contentReady\) Qt.callLater\(function\(\) \{\s+'
                                 r'if \(window.contentReady\) window.contentRevealed = true')

    def test_the_first_animation_frame_has_visible_content(self):
        for file, animation in (('controlcenter/ControlCenter.qml', 'root.animateIn()'),
                                ('notificationcenter/NotificationCenter.qml', 'root.animateIn()')):
            with self.subTest(overlay=file):
                overlay = (SHELL / file).read_text()
                change = overlay.split('onContentRevealedChanged:', 1)[1].split('\n    }', 1)[0]
                self.assertIn('root.reveal = panel.fastReveal ? 0.08 : 0', change.split(animation)[0])
                self.assertIn(animation, change)
