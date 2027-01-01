"""Internal Apple MCA and PipeWire speaker limiter labels and speaker-first output sorting."""
from pathlib import Path
import shutil
import subprocess
import unittest

PROJECT = Path(__file__).resolve().parents[1]
NODES_MODEL = PROJECT / 'desktop/shell/shell/Commons/AudioNodesModel.js'
AUDIO_MODEL = PROJECT / 'desktop/shell/shell/plugins/panels/audio/Model.js'
AUDIO_PANEL = PROJECT / 'desktop/shell/shell/plugins/panels/audio/Panel.qml'
SOUND_PAGE = PROJECT / 'desktop/shell/shell/settings/SoundPage.qml'


@unittest.skipUnless(shutil.which('node'), 'node is required for audio label model tests')
class AudioLabelAndSortTests(unittest.TestCase):
    def test_internal_apple_mca_and_limiter_labels_map_cleanly(self):
        script = r'''
const assert = require('node:assert/strict');
const nodesModel = require(process.argv[1]);
const audioModel = require(process.argv[2]);

// Raw PipeWire limiter sink names -> iPad Speakers
for (const name of ['omarchy.j2a.speaker-limiter', 'omarchy.j2a-speaker-limiter', 'omarchy.speaker-limiter']) {
  assert.equal(nodesModel.cleanInternalDeviceLabel(name, false), 'iPad Speakers');
  assert.equal(audioModel.nodeLabel({ isSink: true, name }), 'iPad Speakers');
  assert.equal(audioModel.isBuiltInSpeakers({ isSink: true, name }), true);
  assert.equal(nodesModel.isBuiltInSpeakerNode({ isSink: true, name }), true);
}

// Apple MCA and Cirrus codec output strings -> iPad Speakers
for (const raw of ['s8000-mca-cs35l19 HiFi-0', 's8000-mca-cs42l81-speaker', 'cs42l63 Speaker']) {
  assert.equal(audioModel.nodeLabel({ isSink: true, nickname: raw, name: 'alsa_output.platform-sound.0' }), 'iPad Speakers');
  assert.equal(audioModel.friendlyDeviceLabel(raw), 'iPad Speakers');
}

// Apple MCA and Cirrus codec input strings -> Built-in Microphone
for (const raw of ['s8000-mca-cs42l81 HiFi-0', 'cs42l63', 's8000-mca-cs42l81-mic']) {
  assert.equal(audioModel.nodeLabel({ isSink: false, nickname: raw, name: 'alsa_input.platform-sound.0' }), 'Built-in Microphone');
}
assert.equal(audioModel.friendlyDeviceLabel('s8000-mca-cs42l81 Input'), 'Built-in Microphone');

// Headphones on cs42l81/cs42l63 must stay Headphones and never count as built-in speakers
const hp = {
  isSink: true,
  name: 'alsa_output.platform-sound.HiFi__Headphones__sink',
  nickname: 's8000-mca-cs42l81 Headphones',
};
assert.equal(audioModel.isHeadphones(hp), true);
assert.equal(audioModel.isBuiltInSpeakers(hp), false);
assert.equal(audioModel.nodeLabel(hp), 'Headphones');

// Explicit friendly names stay unchanged
const j120 = { isSink: true, name: 'omarchy.j120-speaker-routing', nickname: 'Speakers' };
assert.equal(audioModel.nodeLabel(j120), 'Speakers');
assert.equal(audioModel.isBuiltInSpeakers(j120), true);

const bt = { isSink: true, name: 'bluez_output.AA_BB_CC.1', nickname: 'AirPods Pro' };
const cast = { isSink: true, name: 'omarchy.cast.living_room', nickname: 'Living Room Speaker' };
const airplay = { isSink: true, name: 'raop_sink.homepod.10.0.0.5.7000', nickname: 'Kitchen HomePod' };
assert.equal(audioModel.nodeLabel(bt), 'AirPods Pro');
assert.equal(audioModel.nodeLabel(cast), 'Living Room Speaker');
assert.equal(audioModel.nodeLabel(airplay), 'Kitchen HomePod');
assert.equal(audioModel.isBuiltInSpeakers(bt), false);
assert.equal(audioModel.isBuiltInSpeakers(cast), false);
assert.equal(audioModel.isBuiltInSpeakers(airplay), false);

// Sorting places built-in speakers first and preserves relative order of others without mutating input
const limiter = { id: 40, isSink: true, name: 'omarchy.j2a.speaker-limiter' };
const sinks = [bt, airplay, hp, limiter, cast];
const snapshot = sinks.slice();
const sorted = audioModel.sortAudioSinks(sinks);
assert.deepEqual(sinks, snapshot);
assert.deepEqual(sorted.map(n => n.name), [limiter.name, bt.name, airplay.name, hp.name, cast.name]);
'''
        result = subprocess.run(['node', '-e', script, str(NODES_MODEL), str(AUDIO_MODEL)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_panel_and_sound_page_sort_output_sinks(self):
        self.assertIn('return Model.sortAudioSinks(list)', AUDIO_PANEL.read_text())
        self.assertIn('if (output) matched = AudioModel.sortAudioSinks(matched)', SOUND_PAGE.read_text())


if __name__ == '__main__':
    unittest.main()
