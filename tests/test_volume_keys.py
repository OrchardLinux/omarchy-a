"""The volume keys control the volume, and a new output starts at a usable volume."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'desktop/shell/bin/omarchy-volume'


CURVE = PROJECT / 'desktop/shell/shell/Commons/VolumeCurve.js'


def level(percent):
    """PipeWire's volume at PERCENT of the slider, as the scripts pass it to wpctl."""
    return f"{(int(percent.rstrip('%')) / 100) ** (2 / 3):.4f}"


@unittest.skipUnless(shutil.which('node'), 'needs node')
class VolumeCurve(unittest.TestCase):
    def test_the_sliders_use_the_keys_curve(self):
        script = (f'const c = require({json.dumps(str(CURVE))});'
                  'const steps = [...Array(21).keys()].map(i => i * 5);'
                  'console.log(JSON.stringify([steps.map(p => c.toVolume(p / 100).toFixed(4)),'
                  ' steps.map(p => Math.round(c.toPosition(c.toVolume(p / 100)) * 100)),'
                  ' [-1, 2, NaN, undefined].map(c.toVolume)]))')
        volumes, positions, odd = json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True,
                                                            check=True).stdout)
        self.assertEqual(volumes, [level(f'{p}%') for p in range(0, 101, 5)])
        self.assertEqual(positions, list(range(0, 101, 5)))
        self.assertEqual(odd, [0, 1, 0, 0])


class VolumeKeys(unittest.TestCase):
    def run_keys(self, action, volume='0.45', switch=None):
        """Run omarchy-volume ACTION at VOLUME; returns (exit code, the calls it made).

        SWITCH: what $XDG_RUNTIME_DIR/omarchy-mute-switch holds (omarchy-mute-switch's pid), if anything.
        """
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory) / 'runtime'
            runtime.mkdir()
            if switch is not None:
                (runtime / 'omarchy-mute-switch').write_text(switch)
            bin_dir, log, level = Path(directory), Path(directory) / 'calls', Path(directory) / 'level'
            level.write_text(volume)
            (bin_dir / 'omarchy-shell').write_text(f'#!/bin/sh\necho "shell $*" >> {log}\n')
            # A fake wpctl that keeps the level, to 0.01 as the real one prints it.
            (bin_dir / 'wpctl').write_text(f"""#!/bin/sh
echo "wpctl $*" >> {log}
case $1 in
  get-volume) echo "Volume: $(cat {level})" ;;
  set-volume) awk -v v="$3" 'BEGIN {{ printf "%.2f", v }}' > {level} ;;
esac
""")
            for name in ('omarchy-shell', 'wpctl'):
                (bin_dir / name).chmod(0o755)
            env = {**os.environ, 'PATH': f'{bin_dir}:/usr/bin:/bin', 'XDG_RUNTIME_DIR': str(runtime)}
            result = subprocess.run(['bash', str(SCRIPT), action], env=env, capture_output=True, text=True)
            calls = log.read_text().splitlines() if log.exists() else []
            return result.returncode, [line for line in calls if 'get-volume' not in line]

    def test_steps_land_on_multiples_of_5(self):
        # Percent of the slider, not of PipeWire's volume (Commons/VolumeCurve.js):
        # 0.59 is 45 %, 0.24 is 12 %, 0.10 is 3 %.
        for action, volume, expected in (('raise', '0.59', '50%'), ('raise', '0.24', '15%'),
                                         ('lower', '0.24', '10%'), ('lower', '0.59', '40%'),
                                         ('raise', '0.98', '100%'), ('lower', '0.10', '0%')):
            with self.subTest(action=action, volume=volume):
                code, calls = self.run_keys(action, volume)
                self.assertEqual(code, 0)
                self.assertEqual(calls[0], f'wpctl set-volume @DEFAULT_AUDIO_SINK@ {level(expected)}')
                self.assertTrue(calls[-1].startswith('shell -q shell summon omarchy.osd '))
                self.assertIn(f'"progressText":"{expected}"', calls[-1])

    def test_every_step_moves_one_step(self):
        """wpctl prints 0.01 steps: no press may be lost to that rounding."""
        for percent in range(0, 100, 5):
            with self.subTest(percent=percent):
                volume = f'{float(level(str(percent))):.2f}'
                self.assertIn(f'"progressText":"{percent + 5}%"', self.run_keys('raise', volume)[1][-1])

    def test_mute_toggles(self):
        code, calls = self.run_keys('mute-toggle')
        self.assertEqual(calls[0], 'wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle')

    def test_the_mute_switch_sets_the_mute_with_the_osd(self):
        for action, value in (('mute-on', '1'), ('mute-off', '0')):
            with self.subTest(action=action):
                code, calls = self.run_keys(action)
                self.assertEqual(code, 0)
                self.assertEqual(calls[0], f'wpctl set-mute @DEFAULT_AUDIO_SINK@ {value}')
                self.assertTrue(calls[-1].startswith('shell -q shell summon omarchy.osd '))

    def test_the_mute_key_toggles_only_without_a_followed_switch(self):
        code, calls = self.run_keys('mute-key')
        self.assertEqual(calls[0], 'wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle')
        # omarchy-mute-switch follows the side switch: the key (the switch itself) changes nothing.
        code, calls = self.run_keys('mute-key', switch=f'{os.getpid()}\n')
        self.assertEqual((code, calls), (0, []))
        # One that is gone, or a flag that names no process, is no switch followed.
        dead = subprocess.Popen(['true'])
        dead.wait()
        for flag in (f'{dead.pid}\n', 'garbage\n', ''):
            with self.subTest(flag=flag):
                code, calls = self.run_keys('mute-key', switch=flag)
                self.assertEqual(calls[0], 'wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle')

    def test_labwc_only_swallows_the_keys_omarchy_powerd_acts_on(self):
        # omarchy-powerd changes the volume on the press (test_powerd.py); a
        # labwc binding that ran omarchy-volume too would act twice. Bound to
        # nothing, the focused app and the lock screen do not get them either.
        rc = (PROJECT / 'desktop/shell/labwc-rc.xml').read_text()
        self.assertNotIn('omarchy-volume', rc)
        for key in ('XF86AudioRaiseVolume', 'XF86AudioLowerVolume', 'XF86AudioMute'):
            block = rc[rc.index(f'<keybind key="{key}" allowWhenLocked="yes"'):]
            self.assertIn('<action name="Execute" command="/usr/bin/true" />', block[:block.index('</keybind>')])

    def test_the_held_side_switch_runs_nothing(self):
        # The side switch holds KEY_MUTE down while on silent, and labwc
        # repeats a held binding: only a binding on the release runs nothing
        # for as long as the switch stays there.
        tree = ET.fromstring((PROJECT / 'desktop/shell/labwc-rc.xml').read_bytes())
        mute = tree.findall("./keyboard/keybind[@key='XF86AudioMute']")
        self.assertEqual(len(mute), 1)
        self.assertEqual(mute[0].get('onRelease'), 'yes')
        self.assertEqual(mute[0].get('allowWhenLocked'), 'yes')

    def test_a_new_output_starts_at_fifty_percent(self):
        conf = (PROJECT / 'system/overlay/etc/wireplumber/wireplumber.conf.d/60-omarchy-a-volume.conf').read_text()
        self.assertIn('device.routes.default-sink-volume = 0.125', conf)  # 0.5 on the cubic scale

    def test_the_bar_has_volume_and_the_osd_is_on(self):
        config = (PROJECT / 'desktop/shell/config/omarchy/shell.json').read_text()
        self.assertIn('"omarchy.audio"', config)
        self.assertNotIn('"omarchy.osd"', config)  # not in disabledPlugins


MIGRATION = PROJECT / 'desktop/shell/migrations/1796963962.sh'
OLD_BINDINGS = ('    <keybind key="XF86AudioRaiseVolume" allowWhenLocked="yes">\n'
                '      <action name="Execute" command="omarchy-volume raise" />\n'
                '    </keybind>\n'
                '    <keybind key="XF86AudioLowerVolume" allowWhenLocked="yes">\n'
                '      <action name="Execute" command="omarchy-volume lower" />\n'
                '    </keybind>\n'
                '    <keybind key="XF86AudioMute" allowWhenLocked="yes">\n'
                '      <action name="Execute" command="omarchy-volume {mute}" />\n'
                '    </keybind>\n')


class Migration(unittest.TestCase):
    def migrate(self, text):
        with tempfile.TemporaryDirectory() as home:
            rc = Path(home) / '.config/labwc/rc.xml'
            if text is not None:
                rc.parent.mkdir(parents=True)
                rc.write_text(text, encoding='utf-8')
            result = subprocess.run(['bash', '-euo', 'pipefail', str(MIGRATION)], capture_output=True, text=True,
                                    env={'PATH': os.environ['PATH'], 'HOME': home}, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return rc.read_text(encoding='utf-8') if rc.exists() else None

    def test_the_shipped_bindings_stop_running_omarchy_volume(self):
        swallowed = '<action name="Execute" command="/usr/bin/true" />'
        for mute in ('mute-key', 'mute-toggle'):
            with self.subTest(mute=mute):
                old = '<keyboard>\n' + OLD_BINDINGS.format(mute=mute) + '</keyboard>\n'
                migrated = self.migrate(old)
                self.assertNotIn('omarchy-volume', migrated)
                self.assertEqual(migrated.count(swallowed), 3)
                self.assertEqual(self.migrate(migrated), migrated)

    def test_a_users_own_bindings_are_left_alone(self):
        own = ('<keyboard>\n'
               '    <keybind key="W-v">\n'
               '      <action name="Execute" command="omarchy-volume raise" />\n'
               '    </keybind>\n'
               '    <keybind key="XF86AudioMute" allowWhenLocked="yes">\n'
               '      <action name="Execute" command="pactl set-sink-mute @DEFAULT_SINK@ toggle" />\n'
               '    </keybind>\n'
               '</keyboard>\n')
        self.assertEqual(self.migrate(own), own)
        self.assertIsNone(self.migrate(None))


RELEASE_MIGRATION = PROJECT / 'desktop/shell/migrations/1797333327.sh'
HELD_MUTE = ('    <keybind key="XF86AudioMute" allowWhenLocked="yes">\n'
             '      <action name="Execute" command="/usr/bin/true" />\n'
             '    </keybind>\n')


class ReleaseMigration(unittest.TestCase):
    def migrate(self, text):
        with tempfile.TemporaryDirectory() as home:
            rc = Path(home) / '.config/labwc/rc.xml'
            if text is not None:
                rc.parent.mkdir(parents=True)
                rc.write_text(text, encoding='utf-8')
            result = subprocess.run(['bash', '-euo', 'pipefail', str(RELEASE_MIGRATION)], capture_output=True,
                                    text=True, env=dict(os.environ, HOME=home))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(Path(str(rc) + '.new').exists())
            return rc.read_text(encoding='utf-8') if rc.exists() else None

    def test_the_shipped_mute_binding_moves_to_the_release(self):
        volume = HELD_MUTE.replace('XF86AudioMute', 'XF86AudioRaiseVolume')
        migrated = self.migrate('<keyboard>\n' + volume + HELD_MUTE + '</keyboard>\n')
        self.assertEqual(migrated, '<keyboard>\n' + volume + HELD_MUTE.replace(
            'allowWhenLocked="yes">', 'allowWhenLocked="yes" onRelease="yes">') + '</keyboard>\n')
        self.assertEqual(self.migrate(migrated), migrated)

    def test_a_users_own_mute_binding_is_left_alone(self):
        own = HELD_MUTE.replace('/usr/bin/true', 'pactl set-sink-mute @DEFAULT_SINK@ toggle')
        self.assertEqual(self.migrate('<keyboard>\n' + own + '</keyboard>\n'), '<keyboard>\n' + own + '</keyboard>\n')
        self.assertIsNone(self.migrate(None))


if __name__ == '__main__':
    unittest.main()
