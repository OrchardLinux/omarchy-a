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

import fake_screens

PROJECT = Path(__file__).resolve().parents[1]
KEYBOARD = PROJECT / 'desktop/keyboard'
CONTROLLER = PROJECT / 'desktop/configuration/keyboard.c'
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
    # The board's own compatibles, as the device tree lists them.
    XS_MAX = fake_screens.BOARDS['apple,d331p']

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.screens = fake_screens.write(Path(work.name) / 'screens.json')

    def corner(self, outputs, compatible=XS_MAX, screens=None):
        result = subprocess.run([str(tools() / 'omarchy-keyboard'), '--test-corner', str(screens or self.screens),
                                 *compatible], input=json.dumps(outputs), capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def test_a_rounded_phone_panel_reports_its_physical_corner_and_long_side(self):
        self.assertEqual(self.corner([output('Unknown-1', 1242, 2688, 3.0)]), '117 2688 1242 90')
        self.assertEqual(self.corner([output('Unknown-1', 828, 1792, 2.0)], fake_screens.BOARDS['apple,n841']),
                         '83 1792 828 66')
        self.assertEqual(self.corner([output('Unknown-1', 1125, 2436, 3.0)], fake_screens.BOARDS['apple,d321']),
                         '117 2436 1125 90')

    def test_the_notch_depth_follows_the_panel_whatever_the_transform(self):
        # The controller reports the panel's data, the same at every transform; where the
        # notch went is decided in wvkbd from the output's transform (test-corner.c).
        for transform in ('normal', '90', '180', '270', 'flipped', 'flipped-90', 'flipped-180', 'flipped-270'):
            with self.subTest(transform=transform):
                self.assertEqual(self.corner([output('Unknown-1', 1242, 2688, 3.0, transform=transform)]),
                                 '117 2688 1242 90')
        self.assertEqual(self.corner([output('Unknown-1', 1668, 2388, 2.0)], fake_screens.BOARDS['apple,j317']),
                         '36 2388 1668 0')  # iPad: no notch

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

    def test_the_panel_is_known_by_its_mode_whatever_its_connector(self):
        self.assertEqual(self.corner([output('DSI-1', 1242, 2688)]), '117 2688 1242 90')

    def test_no_corner_without_the_boards_panel(self):
        self.assertEqual(self.corner([output('Unknown-1', 1920, 1080)]), 'none')      # not the board's panel
        self.assertEqual(self.corner([output('Unknown-1', 828, 1792)]), 'none')       # another board's panel
        self.assertEqual(self.corner([output('Unknown-1', 1242, 2688, enabled=False)]), 'none')
        self.assertEqual(self.corner([]), 'none')

    def test_the_first_enabled_output_decides(self):
        phone = output('Unknown-1', 1242, 2688)
        monitor = output('HDMI-A-1', 3840, 2160)
        self.assertEqual(self.corner([output('eDP-1', 1, 1, enabled=False), phone, monitor]), '117 2688 1242 90')
        self.assertEqual(self.corner([monitor, phone]), 'none')

    def test_the_board_picks_its_entry_most_specific_first(self):
        ipad = [output('Unknown-1', 2048, 2732, 2.0)]
        # The rounded 12.9-inch iPad Pro has an entry; the square ones of the same mode have none.
        self.assertEqual(self.corner(ipad, ['apple,j320', 'apple,t8027']), '36 2732 2048 0')
        self.assertEqual(self.corner(ipad, ['apple,j120', 'apple,t8011']), 'none')
        self.assertEqual(self.corner(ipad, ['apple,j320', 'apple,d331p']), '36 2732 2048 0')
        self.assertEqual(self.corner(ipad, []), 'none')

    def test_a_board_without_a_corner_radius_has_only_its_notch(self):
        # Apple's device tree gives the iPhone X no radius.
        self.assertEqual(self.corner([output('Unknown-1', 1125, 2436, 3.0)], fake_screens.BOARDS['apple,d22']),
                         '0 2436 1125 90')

    def test_other_schemas_and_broken_files_give_no_corner(self):
        for text in ('', 'not JSON', json.dumps({'schema': 2, 'screens': [fake_screens.XS_MAX]}),
                     json.dumps({'schema': 1, 'screens': {}})):
            with self.subTest(text=text):
                self.screens.write_text(text)
                result = subprocess.run([str(tools() / 'omarchy-keyboard'), '--test-corner', str(self.screens),
                                         *self.XS_MAX], input=json.dumps([output('Unknown-1', 1242, 2688)]),
                                        capture_output=True, text=True, timeout=10)
                self.assertIn(result.returncode, (0, 1))
                self.assertNotIn('117', result.stdout)

    def test_orchards_outlines_do_not_overflow_the_reader(self):
        # The real file carries each board's outline: some tens of KiB per platform.
        entries = [{**entry, 'outline': 'M0 0 ' + 'L1 1 ' * 4000} for entry in fake_screens.ENTRIES]
        fake_screens.write(self.screens, entries)
        self.assertEqual(self.corner([output('Unknown-1', 1242, 2688, 3.0)]), '117 2688 1242 90')

    def test_malformed_input_is_no_corner_not_a_crash(self):
        for text in ('', '[', '{"x":', '[{"name":"Unknown-1","modes":[{]}]'):
            with self.subTest(text=text):
                result = subprocess.run([str(tools() / 'omarchy-keyboard'), '--test-corner', str(self.screens),
                                         *self.XS_MAX], input=text, capture_output=True, text=True, timeout=10)
                self.assertIn(result.returncode, (0, 1))
                self.assertNotIn('117', result.stdout)

    def test_the_screen_data_is_orchards(self):
        # One source: orchard's file, and no panel repeated in the controller.
        source = CONTROLLER.read_text(encoding='utf-8')
        self.assertIn('/usr/lib/orchard/screens.json', source)
        self.assertNotIn('display-cutouts.json', source)
        for entry in fake_screens.ENTRIES:
            self.assertNotIn(str(entry['height']), source)


if __name__ == '__main__':
    unittest.main()
