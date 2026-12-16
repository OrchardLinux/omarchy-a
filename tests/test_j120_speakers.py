"""The iPad Pro 2's speakers: applications play through the routing sink, which reaches the PCM."""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
CONFIG = PROJECT / 'desktop/configuration/j120-speakers.conf'
RULE = PROJECT / 'system/overlay/etc/wireplumber/wireplumber.conf.d/61-omarchy-a-j120-speakers.conf'
SERVICE = PROJECT / 'system/overlay/usr/lib/systemd/user/omarchy-j120-speakers.service'
VOLUME = PROJECT / 'system/overlay/usr/libexec/omarchy-j120-speaker-volume'
SOUND_PAGE = PROJECT / 'desktop/shell/shell/settings/SoundPage.qml'
NODES_MODEL = PROJECT / 'desktop/shell/shell/Commons/AudioNodesModel.js'
PCM = 'alsa_output.platform-sound-speaker-transport.HiFi__Speaker__sink'


def block(text, name):
    """The body of `name = { ... }` in a PipeWire config."""
    start = text.index(name + ' = {')
    depth, i = 0, text.index('{', start)
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i + 1:j]
    raise AssertionError(f'{name} is not closed')


class Routing(unittest.TestCase):
    def test_the_playback_side_targets_the_pcm_by_name_not_as_a_smart_filter(self):
        # As a smart filter the graph was bypassed (PipeWire 1.6.12, WirePlumber 0.5.21; omarchy-a#506).
        text = CONFIG.read_text()
        code = '\n'.join(line.split('#', 1)[0] for line in text.splitlines())
        self.assertNotIn('filter.smart', code)
        self.assertIn(f'target.object = "{PCM}"', block(code, 'playback.props'))

    def test_the_routing_sink_ranks_as_the_speakers_did_and_starts_at_half_volume(self):
        capture = block(CONFIG.read_text(), 'capture.props')
        self.assertIn('media.class = "Audio/Sink"', capture)
        # WirePlumber ranks PCM 0 at 1000; the headphone jack's 1100 still wins.
        self.assertIn('priority.session = 1000', capture)
        self.assertIn('priority.session = 1100',
                      (RULE.parent / '63-omarchy-a-headphones.conf').read_text())
        self.assertIn('state.default-volume = 0.125', capture)
        self.assertIn('node.nick = "Speakers"', capture)

    def test_the_pcm_is_internal_so_only_the_routing_sink_is_offered(self):
        rule = RULE.read_text()
        self.assertIn(f'node.name = "{PCM}"', rule)
        self.assertIn('media.class = "Audio/Sink/Internal"', rule)

    def test_the_service_plays_the_pcm_at_full_volume_without_failing_on_it(self):
        self.assertIn('ExecStartPost=-/usr/libexec/omarchy-j120-speaker-volume --wait 45',
                      SERVICE.read_text())
        self.assertTrue(os.access(VOLUME, os.X_OK))


class SpeakerVolume(unittest.TestCase):
    def run_volume(self, nodes, *args):
        """Run the helper with a fake PipeWire holding NODES ({id: name}); returns (exit code, wpctl calls)."""
        with tempfile.TemporaryDirectory() as directory:
            bin_dir, log = Path(directory), Path(directory) / 'calls'
            listing = ''.join(
                f'\tid {node}, type PipeWire:Interface:Node/3\n'
                f' \t\tobject.serial = "{node}"\n'
                f' \t\tnode.name = "{name}"\n'
                f' \t\tmedia.class = "Audio/Sink"\n'
                for node, name in nodes.items())
            (bin_dir / 'listing').write_text(listing)
            scripts = {
                'pw-cli': f'#!/bin/sh\n[ "$*" = "ls Node" ] && cat {bin_dir}/listing\n',
                'wpctl': f'#!/bin/sh\necho "$*" >> {log}\n',
                'timeout': '#!/bin/sh\nshift\nexec "$@"\n',
            }
            for name, script in scripts.items():
                (bin_dir / name).write_text(script)
                (bin_dir / name).chmod(0o755)
            env = dict(os.environ, PATH=f'{bin_dir}:/usr/bin:/bin')
            result = subprocess.run(['sh', str(VOLUME), *args], env=env,
                                    capture_output=True, text=True, timeout=10)
            calls = log.read_text().splitlines() if log.exists() else []
            return result.returncode, calls

    def test_sets_the_pcm_to_full_volume(self):
        code, calls = self.run_volume({41: 'omarchy.j120-speaker-routing', 57: PCM}, '--wait', '0')
        self.assertEqual((code, calls), (0, ['set-volume 57 1.0']))

    def test_a_missing_pcm_sets_nothing_and_fails(self):
        code, calls = self.run_volume({41: 'alsa_output.platform-sound.HiFi__Speaker__sink'})
        self.assertEqual((code, calls), (1, []))

    def test_rejects_a_wait_that_is_not_whole_seconds(self):
        code, calls = self.run_volume({57: PCM}, '--wait', 'soon')
        self.assertEqual((code, calls), (2, []))


@unittest.skipUnless(shutil.which('node'), 'node is required for the audio node model')
class PlatformHints(unittest.TestCase):
    def hides(self, name, names):
        script = r'''
const model = require(process.argv[1]);
const hints = model.parsePlatformAudio(JSON.stringify({
  replaced: [{node: 'alsa_output\\.platform-sound-speaker-transport\\..*', by: 'omarchy\\.j120-speaker-routing'}],
}));
console.log(JSON.stringify(model.platformHidesNode(process.argv[2], hints, JSON.parse(process.argv[3]))));
'''
        result = subprocess.run(['node', '-e', script, str(NODES_MODEL), name, json.dumps(names)],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_a_replaced_node_needs_the_graphs_node_names(self):
        self.assertTrue(self.hides(PCM, [PCM, 'omarchy.j120-speaker-routing']))
        self.assertFalse(self.hides(PCM, []))

    def test_settings_passes_the_node_names_for_outputs_and_inputs(self):
        page = SOUND_PAGE.read_text()
        self.assertNotIn('platformHides(n.name, [])', page)
        self.assertRegex(page, re.compile(r'^\s+if \(AudioNodes\.platformHides\(n\.name, page\.nodeNames\)\) continue$', re.M))
        self.assertIn('readonly property var nodeNames', page)


if __name__ == '__main__':
    unittest.main()
