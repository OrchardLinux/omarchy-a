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

    def test_the_latin_keymap_types_the_us_symbols_the_keys_show(self):
        # The layouts show < > ? on Shift+, . / and the phone's symbol layers
        # send them that way: wvkbd's latin keymap typed ' ? > instead.
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / 'tree'
            shutil.copytree(SOURCE, tree)
            subprocess.run(['patch', '-s', '--batch', '--fuzz=0', '-d', str(tree), '-p1'],
                           stdin=(KEYBOARD / 'wvkbd-0.20.patch').open(), check=True)
            subprocess.run([sys.executable, str(KEYBOARD / 'friendly-layout.py'), str(tree)], check=True)
            text = (tree / 'keymap.mobintl.h').read_text()
            first = text.index('"xkb_keymap {')
            latin = text[first:text.index('"xkb_keymap {', first + 1)]
            levels = {}
            for key in ('AB08', 'AB09', 'AB10'):
                line = latin[latin.index('key <%s>' % key):]
                symbols = line[line.index('[') + 1:line.index(']')]
                levels[key] = [s.strip() for s in symbols.split(',')][:2]
            self.assertEqual(levels, {'AB08': ['comma', 'less'], 'AB09': ['period', 'greater'],
                                      'AB10': ['slash', 'question']})


if __name__ == '__main__':
    unittest.main()
