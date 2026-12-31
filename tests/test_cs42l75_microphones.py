"""The CS42L75 input policy follows the capture PCM, not a board identifier."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


OVERLAY = Path(__file__).resolve().parents[1] / 'system/overlay'
HELPER = OVERLAY / 'usr/libexec/omarchy-cs42l75-microphones'
UNIT = OVERLAY / 'usr/lib/systemd/user/wireplumber.service.d/64-cs42l75-microphones.conf'
MAIN = 'alsa_input.platform-sound.HiFi__Mic__source'


class Microphones(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.conf = self.root / 'wireplumber/wireplumber.conf.d/64-omarchy-a-cs42l75.conf'
        self.script = self.root / 'policy'
        self.script.write_text(HELPER.read_text().replace('/sys/', str(self.root) + '/sys/')
                               .replace('/usr/lib/', str(self.root) + '/usr/lib/'))
        self.plugin = self.root / 'usr/lib/omarchy-a/cs42l75-microphone.so'
        self.host = self.root / 'usr/lib/spa-0.2/filter-graph/libspa-filter-graph-plugin-ladspa.so'
        sound = self.root / 'sys/class/sound'
        node = sound / 'card12/device/of_node'
        (node / 'mic/codec').mkdir(parents=True)
        (node / 'mic/codec/sound-dai').touch()
        self.compatible = node / 'compatible'
        self.compatible.write_bytes(b'apple,t8020-speakers\0')
        self.capture = sound / 'pcmC12D2c'
        self.capture.mkdir()
        self.codec = self.root / 'sys/module/snd_soc_cs42l75'
        self.codec.mkdir(parents=True)

    def generate(self):
        subprocess.run(['sh', self.script], env=dict(os.environ, XDG_CONFIG_HOME=str(self.root)),
                       check=True, timeout=5)

    def test_only_the_codec_with_its_capture_pcm(self):
        self.assertIn('ExecStartPre=-/usr/libexec/' + HELPER.name, UNIT.read_text())
        self.assertTrue(os.access(HELPER, os.X_OK))
        self.generate()
        self.assertTrue(self.conf.is_file())
        self.capture.rmdir()
        self.generate()
        self.assertFalse(self.conf.exists())
        self.capture.mkdir()
        self.compatible.write_bytes(b'apple,other\0')
        self.generate()
        self.assertFalse(self.conf.exists())
        self.compatible.write_bytes(b'apple,t8020-speakers\0')
        self.codec.rmdir()
        self.generate()
        self.assertFalse(self.conf.exists())

    def test_one_input_per_slot_and_no_forced_sample_width(self):
        self.generate()
        config = self.conf.read_text()
        self.assertNotIn('audio.format', config)
        self.assertIn('media.class = "Audio/Source/Internal"', config)
        self.assertIn('api.alsa.path = "~^hw:[^,]+,2$"', config)
        self.assertIn('audio.position = [ AUX0 AUX1 AUX2 AUX3 ]', config)
        self.assertNotIn('Audio/Sink', config)
        chains = config.split('name = libpipewire-module-filter-chain')[1:]
        self.assertEqual(len(chains), 4)
        inputs = (
            (MAIN, 'Bottom Left', 1712),
            ('omarchy.cs42l75.rear', 'Rear', 1612),
            ('omarchy.cs42l75.front', 'Front', 1611),
            ('omarchy.cs42l75.bottom-right', 'Bottom Right', 1610),
        )
        for i, (name, label, priority) in enumerate(inputs):
            chain = chains[i]
            self.assertIn(f'node.nick = "{label} Microphone"', chain)
            self.assertIn(f'node.description = "{label} Microphone"', chain)
            self.assertIn(f'provides = omarchy.cs42l75.mic{i}', chain)
            self.assertIn(f'omarchy.cs42l75.mic{i} = required', config)
            self.assertIn(f'priority.session = {priority}', chain)
            self.assertIn('type = pw-module-client', chain)
            self.assertIn('node.passive = true', chain)
            self.assertIn('node.dont-fallback = true', chain)
            self.assertIn('target.object = "omarchy.cs42l75.array"', chain)
            self.assertIn(f'audio.position = [ AUX{i} ]', chain)
            self.assertIn(f'node.name = "{name}"', chain)
            self.assertIn('node.virtual = false', chain)
            stages = [float(x) for x in re.findall(r'Mult=([\d.]+) }', chain)]
            self.assertEqual(len(stages), 3)
            self.assertAlmostEqual(stages[0] * stages[1] * stages[2], 10 ** (35 / 20), places=5)
            self.assertIn('Mult=2.44140625 Add=1.0', chain)

    def test_package_filter_preserves_every_route_and_has_a_builtin_fallback(self):
        self.generate()
        fallback = self.conf.read_text()
        self.assertEqual(fallback.count('type=builtin'), 4 * 12)
        self.plugin.parent.mkdir(parents=True)
        self.plugin.write_bytes(b'plugin')
        self.generate()
        self.assertEqual(self.conf.read_text(), fallback)
        self.host.parent.mkdir(parents=True)
        self.host.write_bytes(b'host')
        self.generate()
        active = self.conf.read_text()
        self.assertEqual(active.count(f'type=ladspa name=mic plugin="{self.plugin}" label=omarchy_cs42l75'), 4)
        self.assertEqual(active.count('inputs = [ "mic:Input" ]'), 4)
        self.assertEqual(active.count('outputs = [ "mic:Output" ]'), 4)
        self.assertNotIn('type=builtin', active)
        graph = re.compile(r'filter\.graph = .*?capture\.props', re.S)
        self.assertEqual(graph.sub('', active), graph.sub('', fallback))
        self.plugin.unlink()
        self.generate()
        self.assertEqual(self.conf.read_text(), fallback)

    @unittest.skipUnless(shutil.which(os.environ.get('CC', 'cc')), 'C compiler required')
    def test_gain_response_limiting_and_independent_state(self):
        src = OVERLAY.parents[1] / 'desktop/configuration'
        binary = self.root / 'test-filter'
        subprocess.run([os.environ.get('CC', 'cc'), '-std=c99', '-Wall', '-Wextra', '-Werror',
                        '-O2', '-ffp-contract=off', '-fno-math-errno', '-I', str(src),
                        str(src / 'cs42l75-microphone.c'), str(Path(__file__).with_name('cs42l75_microphone.c')), '-lm', '-o', str(binary)],
                       check=True, timeout=30)
        subprocess.run([str(binary)], stdout=subprocess.PIPE, check=True, timeout=10)

    def test_only_processed_sources_advertise_microphone_gain(self):
        self.generate()
        marker = 'omarchy.microphone.gain-applied = true'
        policy, *chains = self.conf.read_text().split('name = libpipewire-module-filter-chain')
        self.assertNotIn(marker, policy)
        self.assertEqual(len(chains), 4)
        for chain in chains:
            capture, playback = chain.split('playback.props = {')
            self.assertNotIn(marker, capture)
            self.assertIn(marker, playback.split('}', 1)[0])
            self.assertEqual(chain.count(marker), 1)

    def test_refreshes_a_previous_generated_profile(self):
        self.conf.parent.mkdir(parents=True)
        self.conf.write_text('# Generated by omarchy-cs42l75-microphones\n# Previous version\n')
        self.generate()
        config = self.conf.read_text()
        self.assertNotIn('Previous version', config)
        self.assertEqual(config.count('name = libpipewire-module-filter-chain'), 4)
        self.assertIn('node.name = "omarchy.cs42l75.bottom-right"', config)

    def test_idempotent_and_preserves_a_local_replacement(self):
        self.generate()
        before = self.conf.stat()
        self.generate()
        self.assertEqual(before.st_ino, self.conf.stat().st_ino)
        self.conf.write_text('# local selection\n')
        self.generate()
        self.assertEqual(self.conf.read_text(), '# local selection\n')
        self.capture.rmdir()
        self.generate()
        self.assertEqual(self.conf.read_text(), '# local selection\n')
