from pathlib import Path
import os
import subprocess
import tempfile
import time
import unittest


PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'desktop/shell/bin/omarchy-brightness-display'


class BrightnessDisplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.device = self.base / '20e200080.backlight'
        self.device.mkdir()
        (self.device / 'max_brightness').write_text('2047\n')
        self.set_raw(731)

    def set_raw(self, value):
        (self.device / 'brightness').write_text(f'{value}\n')

    def raw(self):
        return int((self.device / 'brightness').read_text())

    def run_script(self, *args):
        env = {**os.environ, 'IPADLINUX_BACKLIGHT_DIR': str(self.base)}
        env.pop('OMARCHY_TOUCH_MODE', None)
        return subprocess.run(['bash', str(SCRIPT), *args], env=env,
                              capture_output=True, text=True)

    def stream_env(self):
        env = {**os.environ, 'IPADLINUX_BACKLIGHT_DIR': str(self.base)}
        env.pop('OMARCHY_TOUCH_MODE', None)
        return env

    def run_stream(self, text):
        return subprocess.run(['bash', str(SCRIPT), '--stream'], env=self.stream_env(),
                              input=text, capture_output=True, text=True)

    def test_stream_writes_levels_to_a_hundredth_of_a_percent(self):
        for line, raw in (('41.37', 847), ('50', 1024), ('7.5%', 154), ('100', 2047)):
            with self.subTest(line=line):
                self.assertEqual(self.run_stream(line + '\n').returncode, 0)
                self.assertEqual(self.raw(), raw)

    def test_stream_writes_each_level_as_it_arrives(self):
        # The slider's writer stays running: a level must not wait for the end.
        proc = subprocess.Popen(['bash', str(SCRIPT), '--stream'], env=self.stream_env(),
                                stdin=subprocess.PIPE, text=True)
        self.addCleanup(proc.kill)
        for line, raw in (('60', 1228), ('12.5', 256)):
            proc.stdin.write(line + '\n')
            proc.stdin.flush()
            deadline = time.monotonic() + 3
            seen = None
            while time.monotonic() < deadline:
                text = (self.device / 'brightness').read_text().strip()
                seen = int(text) if text else None
                if seen == raw:
                    break
                time.sleep(0.01)
            self.assertEqual(seen, raw)
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=3), 0)

    def test_stream_skips_what_is_not_a_level_and_clamps(self):
        self.assertEqual(self.run_stream('not a level\n-5\n\n').returncode, 0)
        self.assertEqual(self.raw(), 731)
        self.run_stream('150\n')
        self.assertEqual(self.raw(), 2047)
        self.run_stream('0\n')
        self.assertEqual(self.raw(), 20)

    def test_stream_takes_a_last_line_without_a_newline(self):
        self.run_stream('30')
        self.assertEqual(self.raw(), 614)

    def test_stream_lights_a_panel_that_is_off_like_an_absolute_value(self):
        self.set_raw(0)
        self.run_stream('25\n')
        self.assertEqual(self.raw(), 512)

    def test_relative_steps(self):
        self.assertEqual(self.run_script('--no-osd', '+5%').stdout, '41\n')
        self.assertEqual(self.raw(), 839)
        self.assertEqual(self.run_script('--no-osd', '-5%').stdout, '36\n')
        self.assertEqual(self.raw(), 737)

    def test_steps_do_not_light_a_panel_turned_off_by_the_toggle(self):
        for step in ('+5%', '-5%'):
            with self.subTest(step=step):
                self.set_raw(0)
                result = self.run_script('--no-osd', step)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, '0\n')
                self.assertEqual(self.raw(), 0)

    def test_absolute_value_still_turns_the_panel_on(self):
        self.set_raw(0)
        self.assertEqual(self.run_script('--no-osd', '50%').stdout, '50\n')
        self.assertEqual(self.raw(), 1024)

    def test_the_monitor_name_upstream_passes_is_accepted(self):
        # Upstream's Display panel names the display; the tablet has one backlight.
        self.assertEqual(self.run_script('--monitor', 'Unknown-1').stdout, '36\n')
        self.assertEqual(self.run_script('--no-osd', '--monitor', 'Unknown-1', '50%').stdout, '50\n')
        self.assertEqual(self.raw(), 1024)

