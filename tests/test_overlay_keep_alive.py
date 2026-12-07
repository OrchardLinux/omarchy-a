from pathlib import Path
import shutil
import subprocess
import unittest

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell'
WINDOW = SHELL / 'Ui/OverlayWindow.qml'


class OverlayKeepAliveTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'node is required to exercise the pre-warm timer')
    def test_prewarm_checks_current_available_memory_for_each_overlay(self):
        shell = (SHELL / 'shell.qml').read_text()
        timer = shell.split('id: prewarmTimer', 1)[1].split('\n  }', 1)[0]
        self.assertIn('interval: firstAfterUnlock ? 2000 : 400', timer)
        self.assertIn('running: shell.overlayKeepAlive && unlocked && step < 2 && Quickshell.env("OMARCHY_OVERLAY_PREWARM") !== "0"', timer)
        self.assertIn('onUnlockedChanged: firstAfterUnlock = true', timer)
        self.assertIn('!inst.locked && (!inst.startLocked || inst.startLockTaken)', shell)
        tick = timer.split('onTriggered: {', 1)[1].rsplit('}', 1)[0]
        script = """
const assert = require('node:assert/strict')
let calls = [], reads = 0, contents = ''
const memInfo = {reload() { reads++ }, text() { return contents }}
let retained = true
const [controlCenter, notificationCenter] = ['cc', 'nc'].map(
    name => ({prewarm() { calls.push(name); return retained }}))
let step, firstAfterUnlock
function tick() {""" + tick + """}
function run(samples, expected, keep = true) {
    step = reads = 0
    calls = []
    retained = keep
    for (const sample of samples) {
        if (step >= 2) break
        contents = 'MemFree: 999999 kB\\n' + sample
        tick()
    }
    assert.deepEqual(calls, expected)
    return reads
}
const kb = n => 'MemAvailable:  ' + n + ' kB\\n'
assert.equal(run([kb(350 * 1024), kb(350 * 1024 - 1)], ['cc']), 2)
assert.equal(run([kb(350 * 1024 - 1), kb(350 * 1024)], ['nc']), 2)
assert.equal(run(['', 'MemAvailable: unknown'], []), 2)
// Without a kept window the first center ends the pre-warm.
assert.equal(run([kb(999999), kb(999999)], ['cc'], false), 1)
"""
        subprocess.run(['node', '-e', script], check=True)

    def test_prewarm_window_accepts_no_input_and_yields_to_a_real_open(self):
        window = WINDOW.read_text()
        self.assertIn('prewarmEnabled: keepAlive && Quickshell.env("OMARCHY_OVERLAY_PREWARM") !== "0"', window)
        self.assertIn('WlrLayershell.layer: prewarming && !shown ? WlrLayer.Bottom : shownLayer', window)
        self.assertIn('WlrLayershell.keyboardFocus: prewarming && !shown ? WlrKeyboardFocus.None', window)
        self.assertIn('if (shown && prewarmEnabled) finishPrewarm()', window)
        self.assertIn('function onFrameSwapped()', window)
        self.assertIn('interval: 400; onTriggered: window.finishPrewarm()', window)
        for file in ('controlcenter/ControlCenter.qml', 'notificationcenter/NotificationCenter.qml'):
            with self.subTest(overlay=file):
                overlay = (SHELL / file).read_text()
                self.assertIn('root.opened || root.mapped || !panel.prewarmEnabled || panel.prewarmed', overlay)
                self.assertRegex(overlay, r'mask: .*panel.prewarming && !root.mapped \? (null|emptyInput)')
                self.assertIn('paintReveal: prewarming && !shown ? 1 : root.reveal', overlay)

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

    def test_centers_warm_only_when_kept_and_fetch_weather_off_thread(self):
        shell = (SHELL / 'shell.qml').read_text()
        center = shell.split('component CenterLoader: OnDemandLoader {', 1)[1].split('\n  }', 1)[0]
        self.assertRegex(center, r'function prewarm\(\) \{\s+var center = load\(\)\s+'
                                 r'if \(!center \|\| !center\.retainWindow\) return false\s+'
                                 r'center\.prewarm\(\)\s+warmed = true\s+return true')
        self.assertIn('requested: notificationCenterLoader.mapped || notificationCenterLoader.warmed', shell)
        self.assertIn('asynchronous: notificationCenterLoader.warmed && !notificationCenterLoader.mapped', shell)

    def test_without_orchard_quickshell_nothing_is_built_ahead(self):
        shell = (SHELL / 'shell.qml').read_text()
        probe = shell.split('id: keepAliveProbe', 1)[1].split('\n  }', 1)[0]
        self.assertIn('visible: false', probe)
        self.assertIn('supported: "keepAlive" in keepAliveProbe.WlrLayershell', probe)
        self.assertRegex(shell, r'overlayKeepAlive: keepAliveProbe\.supported\s+'
                                r'&& !Quickshell\.env\("HYPRLAND_INSTANCE_SIGNATURE"\)\s+'
                                r'&& Quickshell\.env\("OMARCHY_OVERLAY_KEEP_ALIVE"\) !== "0"\s+'
                                r'&& Quickshell\.env\("QS_LAYERSHELL_KEEP_ALIVE"\) !== "0"')
