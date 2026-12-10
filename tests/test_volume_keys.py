"""The volume keys control the volume, and a new output starts at a usable volume."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'desktop/shell/bin/omarchy-volume'


class VolumeKeys(unittest.TestCase):
    def run_keys(self, action, volume='0.45', switch=None, reply='unhandled', ipc_status=0):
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
            (bin_dir / 'omarchy-shell').write_text(f"""#!/bin/sh
echo "shell $*" >> {log}
if [ "$1" = volume ]; then echo "$IPC_REPLY"; exit "$IPC_STATUS"; fi
""")
            # A fake wpctl that keeps the level: set-volume N% stores N/100.
            (bin_dir / 'wpctl').write_text(f"""#!/bin/sh
echo "wpctl $*" >> {log}
case $1 in
  get-volume) echo "Volume: $(cat {level})" ;;
  set-volume) awk -v v="${{3%\\%}}" 'BEGIN {{ printf "%.2f", v / 100 }}' > {level} ;;
esac
""")
            for name in ('omarchy-shell', 'wpctl'):
                (bin_dir / name).chmod(0o755)
            env = {**os.environ, 'PATH': f'{bin_dir}:/usr/bin:/bin', 'XDG_RUNTIME_DIR': str(runtime),
                   'IPC_REPLY': reply, 'IPC_STATUS': str(ipc_status)}
            result = subprocess.run(['bash', str(SCRIPT), action], env=env, capture_output=True, text=True)
            calls = log.read_text().splitlines() if log.exists() else []
            return result.returncode, calls

    def test_one_shell_call_when_the_shell_answers(self):
        for action in ('raise', 'lower', 'mute-key', 'mute-on', 'mute-off'):
            key = 'mute-toggle' if action == 'mute-key' else action
            with self.subTest(action=action):
                self.assertEqual(self.run_keys(action, reply='ok'), (0, [f'shell volume key {key}']))

    def test_a_busy_shell_falls_back_to_wpctl_without_the_osd(self):
        # On the slow boards the shell can be busy for minutes after boot; the keys must still work.
        busy = {'reply': 'omarchy-shell is not responding', 'ipc_status': 1}
        code, calls = self.run_keys('raise', **busy)
        self.assertEqual((code, calls), (0, ['shell volume key raise', 'wpctl get-volume @DEFAULT_AUDIO_SINK@',
                                             'wpctl set-volume @DEFAULT_AUDIO_SINK@ 50%']))
        for action, value in (('mute-key', 'toggle'), ('mute-on', '1'), ('mute-off', '0')):
            key = 'mute-toggle' if action == 'mute-key' else action
            with self.subTest(action=action):
                code, calls = self.run_keys(action, **busy)
                self.assertEqual(code, 0)
                self.assertEqual(calls[:2], [f'shell volume key {key}', f'wpctl set-mute @DEFAULT_AUDIO_SINK@ {value}'])
                self.assertFalse(any('summon' in call for call in calls))

    def test_steps_land_on_multiples_of_5(self):
        for action, volume, expected in (('raise', '0.45', '50%'), ('raise', '0.12', '15%'),
                                         ('lower', '0.12', '10%'), ('lower', '0.45', '40%'),
                                         ('raise', '0.98', '100%'), ('lower', '0.03', '0%')):
            with self.subTest(action=action, volume=volume):
                code, calls = self.run_keys(action, volume)
                self.assertEqual(code, 0)
                self.assertEqual(calls[:3], [f'shell volume key {action}', 'wpctl get-volume @DEFAULT_AUDIO_SINK@',
                                             f'wpctl set-volume @DEFAULT_AUDIO_SINK@ {expected}'])
                self.assertEqual(len(calls), 4)
                self.assertTrue(calls[-1].startswith('shell -q shell summon omarchy.osd '))
                self.assertIn(f'"progressText":"{expected}"', calls[-1])

    def test_mute_toggles(self):
        code, calls = self.run_keys('mute-toggle')
        self.assertEqual(calls[:2], ['shell volume key mute-toggle', 'wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle'])

    def test_the_mute_switch_sets_the_mute_with_the_osd(self):
        for action, value in (('mute-on', '1'), ('mute-off', '0')):
            with self.subTest(action=action):
                code, calls = self.run_keys(action)
                self.assertEqual(code, 0)
                self.assertEqual(calls[:3], [f'shell volume key {action}', f'wpctl set-mute @DEFAULT_AUDIO_SINK@ {value}',
                                             'wpctl get-volume @DEFAULT_AUDIO_SINK@'])
                self.assertEqual(len(calls), 4)
                self.assertTrue(calls[-1].startswith('shell -q shell summon omarchy.osd '))

    def test_the_mute_key_toggles_only_without_a_followed_switch(self):
        code, calls = self.run_keys('mute-key')
        self.assertEqual(calls[:2], ['shell volume key mute-toggle', 'wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle'])
        # omarchy-mute-switch follows the side switch: the key (the switch itself) changes nothing.
        code, calls = self.run_keys('mute-key', switch=f'{os.getpid()}\n')
        self.assertEqual((code, calls), (0, []))
        # One that is gone, or a flag that names no process, is no switch followed.
        dead = subprocess.Popen(['true'])
        dead.wait()
        for flag in (f'{dead.pid}\n', 'garbage\n', ''):
            with self.subTest(flag=flag):
                code, calls = self.run_keys('mute-key', switch=flag)
                self.assertEqual(calls[:2], ['shell volume key mute-toggle', 'wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle'])

    def test_the_volume_keys_are_bound_to_volume(self):
        rc = (PROJECT / 'desktop/shell/labwc-rc.xml').read_text()
        for key, action in (('XF86AudioRaiseVolume', 'raise'), ('XF86AudioLowerVolume', 'lower'),
                            ('XF86AudioMute', 'mute-key')):
            block = rc[rc.index(f'<keybind key="{key}" allowWhenLocked="yes">'):]
            self.assertIn(f'omarchy-volume {action}', block[:block.index('</keybind>')])

    def test_a_new_output_starts_at_fifty_percent(self):
        conf = (PROJECT / 'system/overlay/etc/wireplumber/wireplumber.conf.d/60-omarchy-a-volume.conf').read_text()
        self.assertIn('device.routes.default-sink-volume = 0.125', conf)  # 0.5 on the cubic scale

    def test_the_bar_has_volume_and_the_osd_is_on(self):
        config = (PROJECT / 'desktop/shell/config/omarchy/shell.json').read_text()
        self.assertIn('"omarchy.audio"', config)
        self.assertNotIn('"omarchy.osd"', config)  # not in disabledPlugins


if __name__ == '__main__':
    unittest.main()
