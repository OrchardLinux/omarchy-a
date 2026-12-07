from pathlib import Path
import unittest

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell'


class OverlayRevealTests(unittest.TestCase):
    def test_ready_overlays_reveal_immediately_only_with_orchard_quickshell(self):
        window = (SHELL / 'Ui/OverlayWindow.qml').read_text()
        self.assertIn('supportsKeepAlive: !!layerShell && ("keepAlive" in layerShell)', window)
        self.assertRegex(window, r'keepAliveAvailable: supportsKeepAlive && !usingHyprland\s+'
                                 r'&& Quickshell\.env\("OMARCHY_OVERLAY_KEEP_ALIVE"\) !== "0"\s+'
                                 r'&& Quickshell\.env\("QS_LAYERSHELL_KEEP_ALIVE"\) !== "0"')
        self.assertIn('fastReveal: keepAliveAvailable && Quickshell.env("OMARCHY_OVERLAY_FAST_REVEAL") !== "0"', window)
        change = window.split('onContentReadyChanged: {', 1)[1].split('\n  }', 1)[0]
        self.assertRegex(change, r'if \(fastReveal && !usingHyprland\) \{\s+'
                                 r'contentRevealed = contentReady\s+return\s+}\s+contentRevealed = false')
        self.assertRegex(change, r'if \(contentReady\) Qt.callLater\(function\(\) \{\s+'
                                 r'if \(window.contentReady\) window.contentRevealed = true')

    def test_centers_choose_slide_caches(self):
        control = (SHELL / 'controlcenter/ControlCenter.qml').read_text()
        notes = (SHELL / 'notificationcenter/NotificationCenter.qml').read_text()
        self.assertIn('useLayerCache: Quickshell.env("OMARCHY_CC_LAYER_CACHE") !== "0"', control)
        self.assertRegex(notes, r'var forced = Quickshell\.env\("OMARCHY_NC_LAYER_CACHE"\)\s+'
                                r'return forced === "1" \|\| \(forced !== "0" && !panel\.keepAliveAvailable\)')
        for center in (control, notes):
            self.assertIn('layer.enabled: root.useLayerCache && root.moving && root.gpu', center)

    def test_the_first_animation_frame_has_visible_content_unless_disabled(self):
        for file, animation in (('controlcenter/ControlCenter.qml', 'root.animateIn()'),
                                ('notificationcenter/NotificationCenter.qml', 'root.animateIn()')):
            with self.subTest(overlay=file):
                overlay = (SHELL / file).read_text()
                change = overlay.split('onContentRevealedChanged:', 1)[1].split('\n    }', 1)[0]
                self.assertIn('root.reveal = panel.fastReveal ? 0.08 : 0', change.split(animation)[0])
                self.assertIn(animation, change)
