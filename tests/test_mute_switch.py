"""desktop/configuration/mute-switch.c: native C mute-switch helper tests."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'desktop/configuration/mute-switch.c'


def fake_input_device(root: Path, event: str, name: str, key_caps: str, phys: str = '') -> None:
    dev = root / event / 'device'
    (dev / 'capabilities').mkdir(parents=True)
    (dev / 'name').write_text(name + '\n', encoding='utf-8')
    (dev / 'capabilities' / 'key').write_text(key_caps + '\n', encoding='utf-8')
    if phys:
        (dev / 'phys').write_text(phys + '\n', encoding='utf-8')


@unittest.skipUnless(shutil.which('cc'), 'C compiler needed to test mute-switch.c')
# mute-switch.c builds against Linux headers (linux/input.h), which a Mac
# lacks, so the binary is tested on Linux only.
@unittest.skipUnless(sys.platform.startswith('linux'), 'mute-switch.c needs Linux headers')
class MuteSwitchBinary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.binary = Path(cls._tmp.name) / 'omarchy-mute-switch'
        subprocess.run(
            ['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99', str(SOURCE), '-o', str(cls.binary)],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_without_a_switch_exits_zero_and_leaves_no_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inp = root / 'input'
            rt = root / 'runtime'
            inp.mkdir()
            rt.mkdir()
            # Keyboard with KEY_MUTE (bit 113) and gpio-keys without KEY_MUTE: neither is a switch.
            fake_input_device(inp, 'event0', 'gpio-keys', '0 0 0 0', phys='gpio-keys/input0')
            fake_input_device(inp, 'event1', 'USB Keyboard', '2000000000000 0', phys='usb-1/input0')
            env = dict(os.environ, XDG_RUNTIME_DIR=str(rt), OMARCHY_INPUT_ROOT=str(inp), LABWC_PID='')
            res = subprocess.run([str(self.binary)], env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn('no hardware mute switch', res.stderr)
            self.assertEqual(os.listdir(rt), [])

    def test_bitmap_detection_and_backoff_logic_in_source(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn('sizeof(unsigned long) * 8', text)
        self.assertIn('EVIOCGKEY', text)
        self.assertIn('MAX_RETRY_MS', text)
        self.assertIn('KEYS_SCAN_MS', text)
        self.assertIn('IDLE_WAIT_MS', text)


class Session(unittest.TestCase):
    def test_the_package_stages_it_and_the_session_starts_it(self):
        makefile = (PROJECT / 'Makefile').read_text(encoding='utf-8')
        self.assertIn('$(BUILD)/omarchy-mute-switch', makefile)
        install = (PROJECT / 'desktop/install-tree').read_text(encoding='utf-8')
        self.assertIn('put "$build/omarchy-mute-switch" "$root/usr/libexec/omarchy-mute-switch" 755', install)
        autostart = (PROJECT / 'desktop/shell/default/labwc/autostart').read_text(encoding='utf-8')
        self.assertIn('/usr/libexec/omarchy-mute-switch > "$XDG_RUNTIME_DIR/omarchy-mute-switch.log" 2>&1 &',
                      autostart)
        rc = (PROJECT / 'desktop/shell/labwc-rc.xml').read_text(encoding='utf-8')
        block = rc[rc.index('<keybind key="XF86AudioMute" allowWhenLocked="yes">'):]
        self.assertIn('command="omarchy-volume mute-key"', block[:block.index('</keybind>')])
        self.assertNotIn('mute-toggle', rc)


MIGRATION = PROJECT / 'desktop/shell/migrations/1795508927.sh'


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

    def test_the_shipped_binding_becomes_mute_key(self):
        shipped = (PROJECT / 'desktop/shell/labwc-rc.xml').read_text(encoding='utf-8')
        old = shipped.replace('omarchy-volume mute-key', 'omarchy-volume mute-toggle')
        self.assertNotEqual(old, shipped)
        migrated = self.migrate(old)
        self.assertIn('<action name="Execute" command="omarchy-volume mute-key" />', migrated)
        self.assertNotIn('mute-toggle', migrated)
        self.assertEqual(migrated, old.replace('mute-toggle', 'mute-key'))
        self.assertEqual(self.migrate(migrated), migrated)

    def test_a_users_own_bindings_are_left_alone(self):
        own = ('<keyboard>\n'
               '    <keybind key="W-m">\n'
               '      <action name="Execute" command="omarchy-volume mute-toggle" />\n'
               '    </keybind>\n'
               '    <keybind key="XF86AudioMute" allowWhenLocked="yes">\n'
               '      <action name="Execute" command="pactl set-sink-mute @DEFAULT_SINK@ toggle" />\n'
               '    </keybind>\n'
               '</keyboard>\n')
        self.assertEqual(self.migrate(own), own)
        self.assertIsNone(self.migrate(None))


if __name__ == '__main__':
    unittest.main()
