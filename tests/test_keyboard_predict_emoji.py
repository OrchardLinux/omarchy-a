"""On-screen keyboard word prediction and adaptive multi-page emoji layer."""
import functools
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
KEYBOARD = PROJECT / 'desktop/keyboard'
CC = os.environ.get('CC', 'cc')


@functools.lru_cache(maxsize=1)
def built_test():
    directory = Path(tempfile.mkdtemp(prefix='omarchy-keyboard-predict-emoji-'))
    unittest.addModuleCleanup(shutil.rmtree, directory, True)
    binary = directory / 'test-predict-emoji'
    subprocess.run(
        [CC, '-O2', '-std=c99', '-Wall', '-Wextra', '-Werror',
         str(KEYBOARD / 'test-predict-emoji.c'), '-I', str(KEYBOARD), '-o', str(binary)],
        check=True,
    )
    return binary


def setUpModule():
    if not sys.platform.startswith('linux'):
        raise unittest.SkipTest('orchard-predict.h needs Linux input-event-codes.h')


class KeyboardPredictAndEmoji(unittest.TestCase):
    def test_predict_and_emoji_logic(self):
        with tempfile.TemporaryDirectory(prefix='omarchy-emoji-state-') as state_dir:
            env = os.environ.copy()
            env['XDG_STATE_HOME'] = state_dir
            result = subprocess.run([str(built_test())], capture_output=True, text=True, timeout=10, env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('OK', result.stdout)
            freq_file = Path(state_dir) / 'omarchy' / 'keyboard-emoji-freq'
            self.assertTrue(freq_file.is_file(), 'emoji frequency file was not written')

    def test_patch_carries_tested_headers_and_triggers(self):
        patch = (KEYBOARD / 'wvkbd-0.20-predict-emoji.patch').read_text(encoding='utf-8')
        for name in ('orchard-predict.h', 'orchard-emoji.h'):
            header = (KEYBOARD / name).read_text(encoding='utf-8')
            section = patch.split(f'diff -ruN a/{name} b/{name}\n', 1)[1]
            section = section.split('\ndiff -ruN ', 1)[0]
            added = [line[1:] for line in section.splitlines() if line.startswith('+')]
            self.assertEqual('\n'.join(added[1:]) + '\n', header, f'{name} in patch diverged from standalone header')
        self.assertIn('kbd_open_emoji', patch)
        self.assertIn('strcmp(k->label, "123") == 0', patch)
        self.assertIn('strcmp(k->label, "Fn") == 0', patch)
        self.assertIn('case EmojiPage:', patch)
        self.assertIn('orchard_predict_reset(&keyboard.predict);', patch)
        self.assertIn('"--predict"', patch)
        self.assertIn('"--emoji"', patch)
        self.assertIn('ORCHARD_PREDICT_BAR_H', patch)
        self.assertIn('zwp_input_method_v2_commit_string', patch)


if __name__ == '__main__':
    unittest.main()
