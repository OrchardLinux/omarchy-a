"""The keyboard keeps its last row clear of a rounded panel's corners."""
import functools
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
KEYBOARD = PROJECT / 'desktop/keyboard'
CONTROLLER = PROJECT / 'desktop/configuration/keyboard.c'
CUTOUTS = PROJECT / 'system/overlay/usr/share/omarchy-platform/display-cutouts.json'
CC = os.environ.get('CC', 'cc')


def output(name, width, height, scale=1.0, enabled=True, transform='normal'):
    return {'name': name, 'enabled': enabled, 'transform': transform, 'scale': scale,
            'modes': [{'width': 1, 'height': 1, 'refresh': 60.0, 'current': False},
                      {'width': width, 'height': height, 'refresh': 60.0, 'current': True}]}


@functools.lru_cache(maxsize=1)
def tools():
    directory = Path(tempfile.mkdtemp(prefix='omarchy-keyboard-corner-'))
    unittest.addModuleCleanup(shutil.rmtree, directory, True)
    subprocess.run([CC, '-O2', '-std=c99', '-Wall', '-Wextra', '-Werror', str(KEYBOARD / 'test-corner.c'),
                    '-I', str(KEYBOARD), '-o', str(directory / 'test-corner'), '-lm'], check=True)
    subprocess.run([CC, '-O2', '-std=c99', '-Wall', '-Wextra', '-Werror', str(CONTROLLER),
                    '-o', str(directory / 'omarchy-keyboard')], check=True)
    return directory


def setUpModule():
    if not sys.platform.startswith('linux'):
        raise unittest.SkipTest('keyboard.c needs Linux headers')


class CornerInsets(unittest.TestCase):
    def test_the_inset_arithmetic(self):
        # 1242x2688 (radius 117) at scales 3 and 2.5, 828x1792 (radius 83) at 2.5 and
        # no corner: the values are asserted in the program.
        result = subprocess.run([str(tools() / 'test-corner')], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('OK', result.stdout)

    def test_the_wvkbd_patch_carries_the_header_that_is_tested(self):
        patch = (KEYBOARD / 'wvkbd-0.20.patch').read_text(encoding='utf-8')
        header = (KEYBOARD / 'orchard-corner.h').read_text(encoding='utf-8')
        added = [line[1:] for line in patch.split('b/orchard-corner.h', 1)[1].splitlines() if line.startswith('+')]
        self.assertEqual('\n'.join(added[1:]) + '\n', header)  # the first '+' is the file header
        self.assertIn('--corner-radius', patch)
        self.assertIn('--corner-panel-short', patch)
        self.assertIn('--notch-depth', patch)
        self.assertIn('wl_output_add_listener', patch)  # the transform is followed live: no restart on rotation
        self.assertIn('orchard_notch_edge(output_transform)', patch)
        self.assertIn('notch_on_output', patch)           # only on the output the surface entered
        self.assertIn('wl_output_release(notch_output)', patch)  # a removed output is released...
        self.assertIn('notch_output_name = name;', patch)        # ...and a re-added one bound again
        self.assertIn('|| notch_relayout_pending) {', patch)     # the next configure acts on a pending rebuild
        self.assertIn('height += orchard_bottom_inset;', patch)


class PanelMatch(unittest.TestCase):
    def corner(self, outputs, compatible=(), cutouts=CUTOUTS):
        result = subprocess.run([str(tools() / 'omarchy-keyboard'), '--test-corner', str(cutouts), *compatible],
                                input=json.dumps(outputs), capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def test_a_rounded_phone_panel_reports_its_physical_corner_and_long_side(self):
        self.assertEqual(self.corner([output('Unknown-1', 1242, 2688, 3.0)]), '117 2688 1242 90')
        self.assertEqual(self.corner([output('Unknown-1', 828, 1792, 2.0)]), '83 1792 828 67')
        self.assertEqual(self.corner([output('Unknown-1', 1125, 2436, 3.0)]), '117 2436 1125 90')

    def test_the_notch_depth_follows_the_panel_whatever_the_transform(self):
        # The controller reports the panel's data, the same at every transform; where the
        # notch went is decided in wvkbd from the output's transform (test-corner.c).
        for transform in ('normal', '90', '180', '270', 'flipped', 'flipped-90', 'flipped-180', 'flipped-270'):
            with self.subTest(transform=transform):
                self.assertEqual(self.corner([output('Unknown-1', 1242, 2688, 3.0, transform=transform)]),
                                 '117 2688 1242 90')
        self.assertEqual(self.corner([output('Unknown-1', 1668, 2388, 2.0)]), '36 2388 1668 0')  # iPad: no notch

    def test_the_corners_stay_at_the_bottom_when_rotated(self):
        # Labwc reports the panel's own mode whichever way up it is turned.
        for transform in ('90', '180', '270'):
            with self.subTest(transform=transform):
                self.assertEqual(self.corner([output('Unknown-1', 1242, 2688, 3.0, transform=transform)]),
                                 '117 2688 1242 90')
        self.assertEqual(self.corner([output('Unknown-1', 2688, 1242, 3.0)]), '117 2688 1242 90')

    def test_a_mode_a_few_pixels_off_still_matches(self):
        self.assertEqual(self.corner([output('Unknown-1', 1244, 2686)]), '117 2686 1244 90')
        self.assertEqual(self.corner([output('Unknown-1', 1250, 2688)]), 'none')

    def test_no_corner_without_a_matching_panel(self):
        self.assertEqual(self.corner([output('HDMI-A-1', 1242, 2688)]), 'none')       # not the panel's connector
        self.assertEqual(self.corner([output('Unknown-1', 1920, 1080)]), 'none')      # no such panel
        self.assertEqual(self.corner([output('Unknown-1', 1242, 2688, enabled=False)]), 'none')
        self.assertEqual(self.corner([]), 'none')

    def test_the_first_enabled_output_decides(self):
        phone = output('Unknown-1', 1242, 2688)
        monitor = output('HDMI-A-1', 3840, 2160)
        self.assertEqual(self.corner([output('eDP-1', 1, 1, enabled=False), phone, monitor]), '117 2688 1242 90')
        self.assertEqual(self.corner([monitor, phone]), 'none')

    def test_the_shared_ipad_mode_needs_a_rounded_board(self):
        ipad = [output('Unknown-1', 2048, 2732, 2.0)]
        self.assertEqual(self.corner(ipad, ['apple,j320', 'apple,t8103']), '36 2732 2048 0')
        self.assertEqual(self.corner(ipad, ['apple,j120', 'apple,t8010']), 'none')
        self.assertEqual(self.corner(ipad), 'none')

    def test_malformed_input_is_no_corner_not_a_crash(self):
        for text in ('', '[', '{"x":', '[{"name":"Unknown-1","modes":[{]}]'):
            with self.subTest(text=text):
                result = subprocess.run([str(tools() / 'omarchy-keyboard'), '--test-corner', str(CUTOUTS)],
                                        input=text, capture_output=True, text=True, timeout=10)
                self.assertIn(result.returncode, (0, 1))
                self.assertNotIn('117', result.stdout)

    def test_the_panel_table_is_the_bars(self):
        # One table: nothing in the controller repeats a panel.
        source = CONTROLLER.read_text(encoding='utf-8')
        self.assertIn('display-cutouts.json', source)
        for panel in json.loads(CUTOUTS.read_text(encoding='utf-8'))['panels']:
            self.assertNotIn(str(panel['width']), source)


if __name__ == '__main__':
    unittest.main()
