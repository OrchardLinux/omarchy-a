"""Sound settings' microphone test shows the input's live level without recording."""
from pathlib import Path
import json
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'desktop/shell'
SETTINGS = ROOT / 'shell/settings'
METER = ROOT / 'shell/Ui/InputLevelMeter.qml'
PANEL = ROOT / 'shell/plugins/panels/audio/Panel.qml'


@unittest.skipUnless(shutil.which('node'), 'node is required for the microphone model')
class MicrophoneModelTests(unittest.TestCase):
    def run_node(self, body):
        script = r'''
const assert = require('node:assert/strict');
const M = require(process.argv[1]);
''' + body
        result = subprocess.run(['node', '-e', script, str(SETTINGS / 'MicrophoneModel.js')],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_peak_is_shown_in_decibels(self):
        self.run_node(r'''
assert.equal(M.decibels(1), 0);
assert.equal(Math.round(M.decibels(0.5)), -6);
assert.equal(M.decibels(0), -60);
assert.equal(M.decibels(-1), -60);
assert.equal(M.decibels(NaN), -60);
assert.equal(M.decibels(0.0001), -60);
assert.equal(M.decibels(2), 0);
assert.equal(M.isHearing(-45), true);
assert.equal(M.isHearing(-45.1), false);
assert.equal(M.levelText(-60, k => k), 'settings.microphoneNoSignal');
assert.equal(M.levelText(-30, k => k), '-30 dBFS');
assert.equal(M.levelText(0, k => k), '0 dBFS');
''')


class MicrophoneSettingsTests(unittest.TestCase):
    def test_sound_page_and_control_center_share_one_level_meter(self):
        sound = (SETTINGS / 'SoundPage.qml').read_text()
        level = (SETTINGS / 'MicrophoneLevel.qml').read_text()
        meter = METER.read_text()
        panel = PANEL.read_text()
        # One meter: Quickshell's peak monitor of the node, running only while
        # it is shown; no helper process, nothing recorded.
        self.assertIn('PwNodePeakMonitor', meter)
        self.assertIn('enabled: meter.active && meter.available', meter)
        self.assertIn('InputLevelMeter 1.0 InputLevelMeter.qml', (ROOT / 'shell/Ui/qmldir').read_text())
        self.assertIn('InputLevelMeter {', level)
        self.assertIn('active: row.visible', level)
        self.assertIn('InputLevelMeter {', panel)
        self.assertIn('active: root.opened', panel)
        self.assertNotIn('PwNodePeakMonitor', panel)
        self.assertNotIn('PwNodePeakMonitor', level)
        self.assertFalse((ROOT / 'bin/omarchy-mic-level').exists())
        for text in (sound, level, meter):
            self.assertNotIn('Process', text)
            for recorder in ('parec', 'pw-record', 'parecord', 'arecord', 'ffmpeg'):
                self.assertNotIn(recorder, text)
        # The row is the default input's; a virtual input has no peak monitor,
        # so the box is not shown for it (the control center shows none either).
        self.assertIn('MicrophoneLevel {', sound)
        self.assertIn('node: page.source', sound)
        self.assertIn('visible: page.inputs.length > 0 && !!page.source && !!page.source.audio', sound)
        # The labels are readable even if a catalog lags behind the page, and
        # the English catalog carries every string they use.
        self.assertIn('Commons.I18n.t("settings.microphoneTest", "Microphone Test")', sound)
        self.assertIn('Commons.I18n.t("settings.microphoneInput", "Input level")', level)
        self.assertIn('Commons.I18n.t("settings.microphoneHearing", "Hearing sound")', level)
        self.assertIn('Commons.I18n.t("settings.microphoneQuiet", "No sound detected")', level)
        catalog = json.loads((ROOT / 'default/i18n/en/shell.json').read_text())
        model = (SETTINGS / 'MicrophoneModel.js').read_text()
        for key in set(re.findall(r'"(settings\.microphone[A-Za-z]*)"', sound + level + model)):
            self.assertIn(key, catalog)
        self.assertNotIn('settings.microphoneUnavailable', catalog)


if __name__ == '__main__':
    unittest.main()
