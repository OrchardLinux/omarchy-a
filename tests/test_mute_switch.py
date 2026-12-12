"""desktop/configuration/mute-switch.c: native C mute-switch helper tests."""
import os
from pathlib import Path
import shutil
import struct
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
        # Keyboards' Mute keys are omarchy-powerd's now.
        self.assertNotIn('KEYS_SCAN_MS', text)
        self.assertNotIn('toggle_mute', text)
        self.assertIn('IDLE_WAIT_MS', text)

    def test_scanner_recognizes_smc_and_gpio_switches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'scan.c'
            binary = root / 'scan'
            source.write_text('''\
#define main mute_switch_main
#include "mute-switch.c"
#undef main

int main(int argc, char **argv) {
    if (argc != 2)
        return 1;
    char switches[MAX_DEVICES][128], keys[MAX_DEVICES][128];
    size_t nswitches, nkeys;
    scan_input_devices(argv[1], switches, &nswitches, keys, &nkeys);
    for (size_t i = 0; i < nswitches; i++)
        printf("switch %s\\n", switches[i]);
    for (size_t i = 0; i < nkeys; i++)
        printf("key %s\\n", keys[i]);
    return 0;
}
''', encoding='utf-8')
            subprocess.run(
                ['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99',
                 '-I', str(SOURCE.parent), str(source), '-o', str(binary)],
                check=True, timeout=10,
            )

            def bitmap(*codes):
                word_bits = struct.calcsize('L') * 8
                bits = sum(1 << code for code in codes)
                mask = (1 << word_bits) - 1
                words = [f'{(bits >> shift) & mask:x}'
                         for shift in range(0, max(codes) + 1, word_bits)]
                return ' '.join(reversed(words))

            smc_keys = bitmap(113, 114, 115, 116)  # Mute, Volume Down, Volume Up, Power
            fake_input_device(root, 'event0', 'Apple SMC power/lid events', smc_keys)
            fake_input_device(root, 'event1', 'SMC input', smc_keys, phys='macsmc-input (0)')
            fake_input_device(root, 'event2', 'gpio-keys', bitmap(113), phys='gpio-keys/input0')
            fake_input_device(root, 'event3', 'Apple SMC power/lid events', bitmap(116), phys='macsmc-input (0)')
            fake_input_device(root, 'event4', 'USB Keyboard', bitmap(113), phys='usb-1/input0')

            result = subprocess.run([str(binary), str(root)], capture_output=True, text=True,
                                    check=True, timeout=5)
            self.assertEqual(result.stdout.splitlines(), [
                'switch /dev/input/event0',
                'switch /dev/input/event1',
                'switch /dev/input/event2',
                'key /dev/input/event4',
            ])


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
        # As labwc-rc.xml shipped it then (now the key is omarchy-powerd's,
        # and migration 1796963962 takes the binding away again).
        old = ('<keyboard>\n'
               '    <keybind key="XF86AudioMute" allowWhenLocked="yes">\n'
               '      <action name="Execute" command="omarchy-volume mute-toggle" />\n'
               '    </keybind>\n'
               '</keyboard>\n')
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
