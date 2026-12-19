"""Sound settings' microphone test shows a live dBFS level without recording."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'desktop/shell'
SETTINGS = ROOT / 'shell/settings'
HELPER = ROOT / 'bin/omarchy-mic-level'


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

    def test_the_helper_level_is_shown_in_decibels(self):
        self.run_node(r'''
assert.equal(M.fraction(-60), 0);
assert.equal(M.fraction(0), 1);
assert.equal(M.isHearing(-45), true);
assert.equal(M.isHearing(-45.1), false);
assert.equal(M.levelText(-60, k => k), 'settings.microphoneNoSignal');
assert.equal(M.levelText(-30, k => k), '-30 dBFS');
assert.equal(M.levelText(0, k => k), '0 dBFS');
''')


class MicrophoneSettingsTests(unittest.TestCase):
    def test_sound_page_has_a_live_microphone_test_row(self):
        sound = (SETTINGS / 'SoundPage.qml').read_text()
        level = (SETTINGS / 'MicrophoneLevel.qml').read_text()
        self.assertIn('omarchy-mic-level', level)
        self.assertIn('SplitParser', level)
        self.assertNotIn('PwNodePeakMonitor', level)
        self.assertIn('MicrophoneLevel', sound)
        self.assertIn('settings.microphoneTest', sound)
        self.assertIn('Commons.I18n.t("settings.microphoneTest", "Microphone Test")', sound)
        # The helper captures PCM into memory for the meter only; it never
        # writes a recording to disk.
        self.assertTrue(os.access(HELPER, os.X_OK))
        helper = HELPER.read_text()
        self.assertIn('parec', helper)
        self.assertNotIn('wave', helper)
        self.assertNotIn('.wav', helper)
        self.assertNotIn('"wb"', helper)
        for recorder in ('pw-record', 'parecord', 'arecord', 'ffmpeg'):
            self.assertNotIn(recorder, sound)
            self.assertNotIn(recorder, level)
        # The labels are readable even if a catalog lags behind the page.
        self.assertIn('Commons.I18n.t("settings.microphoneInput", "Input level")', level)
        self.assertIn('Commons.I18n.t("settings.microphoneHearing", "Hearing sound")', level)
        self.assertIn('Commons.I18n.t("settings.microphoneQuiet", "No sound detected")', level)
        catalog = json.loads((ROOT / 'default/i18n/en/shell.json').read_text())
        for key in ('settings.microphoneTest', 'settings.microphoneInput',
                    'settings.microphoneHearing', 'settings.microphoneQuiet',
                    'settings.microphoneUnavailable', 'settings.microphoneNoSignal',
                    'settings.microphoneNotRecorded'):
            self.assertIn(key, catalog)

    def test_the_helper_prints_decibels_without_saving_audio(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / 'parec'
            fake.write_text('#!/usr/bin/env python3\n'
                            'import struct, sys\n'
                            'sys.stdout.buffer.write(struct.pack("<9600h", *([16000, -16000] * 4800)))\n')
            fake.chmod(0o755)
            env = dict(os.environ, PATH=f'{directory}:/usr/bin:/bin')
            result = subprocess.run([str(HELPER)], env=env, capture_output=True,
                                    text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [float(line) for line in result.stdout.splitlines() if line.strip()]
        self.assertTrue(lines, result.stdout)
        self.assertAlmostEqual(lines[0], -6.2, delta=0.2)


if __name__ == '__main__':
    unittest.main()
