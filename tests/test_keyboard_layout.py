"""The package applies wvkbd-0.20-layout.patch, the result of friendly-layout.py: the two must agree.

Needs a wvkbd v0.20 source tree (WVKBD_SOURCE, the release archive unpacked); skipped without one.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

KEYBOARD = Path(__file__).resolve().parents[1] / 'desktop/keyboard'
SOURCE = os.environ.get('WVKBD_SOURCE')


@unittest.skipUnless(SOURCE and shutil.which('patch') and shutil.which('diff'), 'set WVKBD_SOURCE to a wvkbd v0.20 tree')
class LayoutPatch(unittest.TestCase):
    def test_the_patch_is_the_generators_result(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copytree(SOURCE, root / 'patched')
            subprocess.run(['patch', '-s', '--batch', '--fuzz=0', '-d', str(root / 'patched'), '-p1'],
                           stdin=(KEYBOARD / 'wvkbd-0.20.patch').open(), check=True)
            shutil.copytree(root / 'patched', root / 'generated')
            shutil.copytree(root / 'patched', root / 'applied')
            subprocess.run([sys.executable, str(KEYBOARD / 'friendly-layout.py'), str(root / 'generated')], check=True)
            subprocess.run(['patch', '-s', '--batch', '--fuzz=0', '-d', str(root / 'applied'), '-p1'],
                           stdin=(KEYBOARD / 'wvkbd-0.20-layout.patch').open(), check=True)
            self.assertEqual(subprocess.run(['diff', '-r', str(root / 'generated'), str(root / 'applied')]).returncode, 0)

    def test_the_microphone_key_dictates(self):
        # F24 is XF86Dictate in the latin keymap (labwc runs omarchy-dictation),
        # every letters layout and the phone's short row have it, and the
        # keyboard draws the wave while omarchy-dictation records.
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / 'tree'
            shutil.copytree(SOURCE, tree)
            subprocess.run(['patch', '-s', '--batch', '--fuzz=0', '-d', str(tree), '-p1'],
                           stdin=(KEYBOARD / 'wvkbd-0.20.patch').open(), check=True)
            subprocess.run([sys.executable, str(KEYBOARD / 'friendly-layout.py'), str(tree)], check=True)
            keymap = (tree / 'keymap.mobintl.h').read_text()
            first = keymap.index('"xkb_keymap {')
            latin = keymap[first:keymap.index('"xkb_keymap {', first + 1)]
            self.assertRegex(latin, r'key <FK24>\s*\{\s*\[\s*XF86Dictate\s*\]')
            layout = (tree / 'layout.mobintl.h').read_text()
            for name in ('keys_full', 'keys_landscape', 'keys_phone', 'keys_phone_num', 'keys_phone_sym'):
                block = layout[layout.index('static struct key %s[] = {' % name):]
                self.assertIn('KEY_F24', block[:block.index('\n};')], name)
            main = (tree / 'main.c').read_text()
            self.assertIn('dictation_draw(&keyboard);', main)
            self.assertIn('sigaddset(&signal_mask, SIGRTMIN + 1);', main)
            self.assertIn('omarchy-dictation/recording', (tree / 'keyboard.c').read_text())


if __name__ == '__main__':
    unittest.main()
