from pathlib import Path
import unittest

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell'
WINDOW = SHELL / 'Ui/OverlayWindow.qml'


class OverlayKeepAliveTests(unittest.TestCase):
    def test_only_the_warm_overlays_request_reuse(self):
        self.assertIn('property bool reuseOnHide: false', WINDOW.read_text())
        self.assertEqual({path.relative_to(SHELL).as_posix() for path in SHELL.rglob('*.qml')
                          if 'reuseOnHide: true' in path.read_text()},
                         {'controlcenter/ControlCenter.qml',
                          'notificationcenter/NotificationCenter.qml'})

    def test_keep_alive_binding_requires_patch_and_respects_both_switches(self):
        window = WINDOW.read_text()
        self.assertIn('layerShell: window.WlrLayershell', window)
        self.assertIn('supportsKeepAlive: !!layerShell && ("keepAlive" in layerShell)', window)
        self.assertIn('property bool keepAlive: keepAliveAvailable && reuseOnHide', window)
        self.assertRegex(window, r'keepAliveAvailable: supportsKeepAlive && !usingHyprland\s+'
                                 r'&& Quickshell\.env\("OMARCHY_OVERLAY_KEEP_ALIVE"\) !== "0"\s+'
                                 r'&& Quickshell\.env\("QS_LAYERSHELL_KEEP_ALIVE"\) !== "0"')
        self.assertRegex(window, r'target: window\.supportsKeepAlive \? window\.layerShell : null\s+'
                                 r'property: "keepAlive"\s+value: window\.keepAlive')

    def test_hide_preserves_only_a_reused_windows_output_and_removal_clears_it(self):
        window = WINDOW.read_text()
        self.assertRegex(window, r'if \(shown\) targetScreen = focusedScreen\(\)\s+'
                                 r'else if \(!keepAlive\) targetScreen = null')
        self.assertRegex(window, r'function onScreensChanged\(\) \{\s+'
                                 r'if \(Quickshell\.screens\.indexOf\(window\.targetScreen\) < 0\) \{\s+'
                                 r'window\.targetScreen = null\s+if \(!window\.shown\) return')

    def test_centers_stay_loaded_only_while_their_window_is_kept_alive(self):
        shell = (SHELL / 'shell.qml').read_text()
        self.assertIn('keepAlive: !!item && (item.writingBrightness || item.retainWindow)', shell)
        self.assertRegex(shell, r'id: notificationCenterLoader\s+keepAlive: !!item && item\.retainWindow')
        for file in ('controlcenter/ControlCenter.qml', 'notificationcenter/NotificationCenter.qml'):
            with self.subTest(center=file):
                self.assertIn('readonly property bool retainWindow: panel.keepAlive', (SHELL / file).read_text())
