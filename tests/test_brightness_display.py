from pathlib import Path
import os
import subprocess
import tempfile
import time
import unittest

import sealed  # noqa: F401: keeps the script away from the real session


PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'desktop/shell/bin/omarchy-brightness-display'
MIGRATION = PROJECT / 'desktop/shell/migrations/1797607053.sh'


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

    def run_with_osd(self, *args):
        """Runs the script with a stand-in omarchy-osd; returns its arguments, or None."""
        tools = self.base / 'tools'
        tools.mkdir(exist_ok=True)
        log = self.base / 'osd.log'
        log.unlink(missing_ok=True)
        stub = tools / 'omarchy-osd'
        stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" > "{log}"\n')
        stub.chmod(0o755)
        env = {**os.environ, 'IPADLINUX_BACKLIGHT_DIR': str(self.base),
               'PATH': f'{tools}:{os.environ["PATH"]}'}
        env.pop('OMARCHY_TOUCH_MODE', None)
        result = subprocess.run(['bash', str(SCRIPT), *args], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return log.read_text().strip() if log.exists() else None

    def test_a_brightness_key_shows_the_new_level_in_the_osd(self):
        # The keyboard's brightness keys (labwc-rc.xml) step by 5%, as upstream's
        # script does, with the OSD.
        self.assertEqual(self.run_with_osd('+5%'), '-i brightness -p 41')
        self.assertEqual(self.run_with_osd('-5%'), '-i brightness -p 36')
        self.assertEqual(self.run_with_osd('80%'), '-i brightness -p 80')

    def test_the_sliders_set_brightness_without_the_osd(self):
        self.assertIsNone(self.run_with_osd('--no-osd', '+5%'))
        self.assertIsNone(self.run_with_osd('--no-osd', '--monitor', 'DSI-1', '60%'))

    def test_a_panel_turned_off_shows_no_osd(self):
        self.set_raw(0)
        self.assertIsNone(self.run_with_osd('+5%'))

    def test_the_brightness_keys_ask_for_the_osd(self):
        rc = (PROJECT / 'desktop/shell/labwc-rc.xml').read_text()
        self.assertIn('omarchy-brightness-display +5%', rc)
        self.assertIn('omarchy-brightness-display -5%', rc)
        self.assertNotIn('omarchy-brightness-display --no-osd', rc)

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

    def test_no_osd_skips_touch_monitor_refresh(self):
        tools = self.base / 'tools'
        tools.mkdir(exist_ok=True)
        log = self.base / 'shell.log'
        stub = tools / 'omarchy-shell'
        stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\n')
        stub.chmod(0o755)
        (tools / 'omarchy-osd').write_text('#!/bin/sh\n')
        (tools / 'omarchy-osd').chmod(0o755)
        env = {**os.environ, 'IPADLINUX_BACKLIGHT_DIR': str(self.base),
               'OMARCHY_TOUCH_MODE': '1', 'PATH': f'{tools}:{os.environ["PATH"]}'}

        result = subprocess.run(['bash', str(SCRIPT), '--no-osd', '55%'],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(log.exists())

        result = subprocess.run(['bash', str(SCRIPT), '+5%'],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(log.read_text().strip(), '-q omarchy.monitor refresh')

    def test_display_page_streams_brightness_like_control_center(self):
        display = (PROJECT / 'desktop/shell/shell/settings/DisplayPage.qml').read_text()
        self.assertIn('["omarchy-brightness-display", "--stream"]', display)
        self.assertIn('stdinEnabled: true', display)
        self.assertNotIn('--no-osd', display)


class BrightnessKeysMigration(unittest.TestCase):
    def migrate(self, text):
        with tempfile.TemporaryDirectory() as home:
            rc = Path(home) / '.config/labwc/rc.xml'
            if text is not None:
                rc.parent.mkdir(parents=True)
                rc.write_text(text, encoding='utf-8')
            result = subprocess.run(['bash', '-euo', 'pipefail', str(MIGRATION)], capture_output=True,
                                    text=True, env=dict(os.environ, HOME=home))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(Path(str(rc) + '.new').exists())
            return rc.read_text(encoding='utf-8') if rc.exists() else None

    def test_the_shipped_bindings_get_the_osd(self):
        # As shipped before: the same file with the keys' --no-osd
        new = (PROJECT / 'desktop/shell/labwc-rc.xml').read_text(encoding='utf-8')
        old = new.replace('omarchy-brightness-display +5%', 'omarchy-brightness-display --no-osd +5%').replace(
            'omarchy-brightness-display -5%', 'omarchy-brightness-display --no-osd -5%')
        self.assertNotEqual(old, new)
        migrated = self.migrate(old)
        self.assertEqual(migrated, new)
        self.assertEqual(self.migrate(migrated), migrated)

    def test_a_users_own_binding_is_left_alone(self):
        own = '<keybind key="XF86MonBrightnessUp">\n  <action name="Execute" command="brightnessctl set +10%" />\n</keybind>\n'
        self.assertEqual(self.migrate(own), own)
        self.assertIsNone(self.migrate(None))
