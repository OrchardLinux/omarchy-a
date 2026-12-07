"""The bar's notch floor and corner margins on Apple panels."""
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import tomllib
import unittest

import fake_screens
import orchard_source  # noqa: F401  (makes orchard importable)
from test_monitor_state import IPAD

PROJECT = Path(__file__).resolve().parents[1]
BAR = PROJECT / 'desktop/shell/shell/plugins/bar'
MODEL = BAR / 'BarModel.js'
# Every fake board's own panel in one list (each read as on its own board),
# so one script measures them all. The iPhone X shares the XS's mode and is
# measured on its own.
BOARD_CUTOUTS = r'''
const screensText = require('node:fs').readFileSync(process.argv[%d], 'utf8');
const cutouts = JSON.parse(screensText).screens.map(s => s.compatible).filter(c => c !== 'apple,d22')
  .flatMap(c => model.parseScreens(screensText, [c, 'apple,soc']));
'''


@unittest.skipUnless(shutil.which('node'), 'node is required for bar model validation')
class BarCutoutTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.screens = fake_screens.write(Path(work.name) / 'screens.json')

    def node(self, script, *args):
        result = subprocess.run(['node', '-e', script, str(MODEL), *map(str, args)],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_parses_legacy_notches_and_rounded_panels(self):
        parsed = self.node(r'''
const model = require(process.argv[1]);
const panel = {connector: 'Unknown', width: 1242, height: 2688};
console.log(JSON.stringify(model.parseCutouts(JSON.stringify({panels: [
  {...panel, connector: 'eDP', top: 64},
  {...panel, top: 90, corner: 117},
  {...panel, top: 0, corner: 117},
  {...panel, top: 90, corner: -117},
  {...panel, top: 90, notchLeft: 283},
  {...panel, top: 90, notchLeft: 959, notchRight: 283},
  {...panel, top: 90, notchLeft: 283, notchRight: 959},
  {...panel, corner: 117},
  {...panel, top: 0},
]}))));
''')
        self.assertEqual([(p['connector'], p['top'], p.get('corner')) for p in parsed],
                         [('eDP', 64, None), ('Unknown', 90, 117), ('Unknown', 0, 117),
                          ('Unknown', 90, None), ('Unknown', 90, None), ('Unknown', 90, None)])
        self.assertFalse(any('notchLeft' in panel or 'notchRight' in panel for panel in parsed[:-1]))
        self.assertEqual((parsed[-1]['notchLeft'], parsed[-1]['notchRight']), (283, 959))

    def test_notch_floor_and_wait_at_whole_and_fractional_scales(self):
        results = self.node(r'''
const model = require(process.argv[1]);
''' + BOARD_CUTOUTS % 2 + r'''const mode = {width: 1242, height: 2688, transform: 0};
const measure = (w, h, dpr, mode, position = 'top', name = 'Unknown-1', panels = cutouts) => [
  model.cutoutTop(panels, name, w, h, dpr, mode),
  model.cutoutPending(panels, position, name, w, h, dpr, mode),
  model.centerBesideRight(panels, position, name, w, h, dpr, mode),
];
console.log(JSON.stringify({
  whole: measure(414, 896, 3, null),
  fractionalBeforeMode: measure(496, 1075, 3, null),
  landscapeBeforeMode: measure(1075, 496, 3, null),
  fractionalWithMode: measure(496, 1075, 3, mode),
  rotated: measure(1075, 496, 3, {...mode, transform: 1}),
  flipped: measure(496, 1075, 3, {...mode, transform: 4}),
  noNotch: measure(834, 1194, 2, null),
  plainIpad: measure(768, 1024, 2, null),
  fractionalIpadPro: measure(667, 955, 3, null),
  xr: measure(414, 896, 2, {width: 828, height: 1792, transform: 0}),
  cornerOnlyUnmatched: measure(667, 955, 3, null, 'top', 'Unknown-1', cutouts.filter(p => !p.top)),
  external: measure(496, 1075, 3, null, 'top', 'HDMI-A-1'),
  bottom: measure(496, 1075, 3, null, 'bottom'),
  macFloor: model.notchFloor([{connector: 'eDP', width: 3024, height: 1964, top: 64}],
    'top', 'eDP-1', 1512, 982, 2, null, 36),
}));
''', self.screens)
        self.assertEqual(results, {
            'whole': [30, False, False],
            'fractionalBeforeMode': [0, True, False],
            'landscapeBeforeMode': [0, True, False],
            'fractionalWithMode': [36, False, False],
            'rotated': [0, False, False],
            'flipped': [36, False, False],
            'noNotch': [0, False, False],
            'plainIpad': [0, False, False],
            'fractionalIpadPro': [0, False, False],
            'xr': [33, False, False],  # Apple's mask: the XR's notch is 66 px deep.
            'cornerOnlyUnmatched': [0, False, False],
            # The built-in panel is known by its mode, whatever the connector:
            # a screen of its shape waits for its mode like the panel does.
            'external': [0, True, False],
            'bottom': [0, False, False],
            'macFloor': 36,
        })

    def test_notch_ears_use_the_current_scale_and_only_the_top_edge(self):
        results = self.node(r'''
const model = require(process.argv[1]);
''' + BOARD_CUTOUTS % 2 + r'''const measure = (width, height, scale, w, h, transform = 0, edge = 'top') => {
  const dpr = Math.ceil(scale);
  const mode = {width, height, transform, scale};
  const thickness = Math.max(26, model.notchFloor(cutouts, edge, 'Unknown-1', w, h, dpr, mode));
  const inset = Math.max(4, Math.ceil(model.cornerInset(cutouts, 'Unknown-1', w, h, dpr, mode, thickness, 16)) + 2);
  const ears = model.notchEars(cutouts, edge, 'Unknown-1', w, h, dpr, mode, inset);
  return ears && [ears.left.x, ears.left.width, ears.right.x, ears.right.width];
};
const xs = (scale, w, h, transform, edge) => measure(1242, 2688, scale, w, h, transform, edge);
const xr = (scale, w, h) => measure(828, 1792, scale, w, h);
const mac = [{connector: 'eDP', width: 3024, height: 1964, top: 64}];
const macArgs = ['top', 'eDP-1', 1512, 982, 2, null];
console.log(JSON.stringify({
  xs: [xs(3, 414, 896), xs(2.5, 496, 1075), xs(2, 621, 1344)],
  xr: [xr(3, 276, 597), xr(2.5, 331, 717), xr(2, 414, 896)],
  moved: [1, 2, 3, 5, 6, 7].map(t => t % 2 ? xs(3, 896, 414, t) : xs(3, 414, 896, t)),
  flipped: measure(1125, 2436, 3, 375, 812, 4),
  upside: xs(3, 414, 896, 2, 'bottom'),
  bottom: xs(3, 414, 896, 0, 'bottom'),
  cornerOnly: measure(1668, 2388, 2, 834, 1194),
  mac: [model.notchEars(mac, ...macArgs, 4), model.centerBesideRight(mac, ...macArgs)],
}));
''', self.screens)
        self.assertEqual(results, {
            'xs': [[19, 75, 320, 75], [20, 93, 384, 92], [22, 119, 480, 119]],
            'xr': [[14, 41, 221, 41], [17, 49, 265, 49], [19, 64, 331, 64]],
            'moved': [None] * 6, 'flipped': [19, 52, 300, 56],
            'upside': None, 'bottom': None, 'cornerOnly': None, 'mac': [None, True],
        })

    def test_ear_overflow_accounts_for_widget_width_and_keeps_widget_order(self):
        results = self.node(r'''
const model = require(process.argv[1]);
const layout = {
  left: [{id: 'menu'}, {id: 'fixed', narrow: false}, {id: 'wide'}],
  center: [{id: 'clock', narrow: 'left'}],
  right: [{id: 'speaker'}, {id: 'hidden', narrow: 'hidden'}, {id: 'wifi'}, {id: 'battery'}],
};
const widgets = model.layoutWidgets(model.notchWidgetLayout(layout));
const measure = (width, widths) => model.notchPages(widgets, {left: {width}, right: {width}},
  key => widths[widgets.entries[key].id] ?? 20).map(page =>
    ['left', 'center', 'right'].map(region => page[region].map(key => widgets.entries[key].id)));
console.log(JSON.stringify({
  pages: measure(65, {clock: 40, wide: 80, battery: 32}),
  veryNarrow: measure(38, {clock: 35, wide: 80, battery: 32}),
  roomy: measure(200, {clock: 40, wide: 80, battery: 32}),
}));
''')
        self.assertEqual(results['pages'], [
            [['menu'], ['clock'], ['battery', 'omarchy.overflow']],
            [['fixed'], [], ['speaker', 'wifi', 'omarchy.overflow']],
            [['wide'], [], ['omarchy.overflow']],
        ])
        self.assertEqual(results['veryNarrow'], [
            [[], ['clock'], ['omarchy.overflow']],
            [['omarchy.overflow'], [], ['speaker']],
            [['omarchy.overflow'], [], ['wifi']],
            [['omarchy.overflow'], [], ['battery']],
            [['menu'], [], ['omarchy.overflow']],
            [['fixed'], [], ['omarchy.overflow']],
            [['wide'], [], ['omarchy.overflow']],
        ])
        self.assertEqual(results['roomy'][0], [
            ['menu', 'wide'], ['clock'], ['speaker', 'wifi', 'battery', 'omarchy.overflow'],
        ])

    def test_phone_first_page_keeps_menu_clock_and_battery_compacting_the_battery(self):
        # The shipped phone layout, with the measured widths: icon slots of 27
        # px, the clock 40, the power widget 74 with "100%" and 27 as an icon.
        # Priority: menu, clock (left ear), battery (right ear), then the
        # overflow button; the battery goes compact before anything is paged out.
        results = self.node(r'''
const model = require(process.argv[1]);
''' + BOARD_CUTOUTS % 3 + r'''const config = JSON.parse(require('node:fs').readFileSync(process.argv[2], 'utf8'));
const widgets = model.layoutWidgets(model.notchWidgetLayout(config.bar.layout));
const id = key => widgets.entries[key].id;
// Widget widths: icon slot 27; the clock's 39 px of text plus 2 x 5 px of
// margin (2 x 1 compact); the power widget two slots, one compact.
const natural = {'omarchy.clock': 49, 'omarchy.power': 54};
const compactOf = {'omarchy.clock': 41, 'omarchy.power': 27};
const names = pages => pages.map(p => ['left', 'center', 'right', 'compact'].map(g => p[g].map(id)));
const run = (w, h, scale) => {
  const mode = {width: w, height: h, transform: 0, scale};
  const lw = Math.floor(w / scale), lh = Math.floor(h / scale), dpr = Math.ceil(scale);
  const thickness = Math.max(26, model.notchFloor(cutouts, 'top', 'Unknown-1', lw, lh, dpr, mode));
  const inset = Math.max(4, Math.ceil(model.cornerInset(cutouts, 'Unknown-1', lw, lh, dpr, mode, thickness, 16)) + 2);
  const ears = model.notchEars(cutouts, 'top', 'Unknown-1', lw, lh, dpr, mode, inset);
  const widths = [ears.left.width, ears.right.width];
  return {widths, pages: names(model.notchPages(widgets, ears, k => natural[id(k)] ?? 27,
    k => compactOf[id(k)] ?? 0))};
};
console.log(JSON.stringify({
  xs3: run(1242, 2688, 3), xs25: run(1242, 2688, 2.5), xs2: run(1242, 2688, 2),
  xr2: run(828, 1792, 2), xr3: run(828, 1792, 3),
}));
''', PROJECT / 'desktop/shell/config/omarchy/shell.json', self.screens)
        first = {name: result['pages'][0] for name, result in results.items()}
        self.assertEqual({name: result['widths'] for name, result in results.items()}, {
            'xs3': [75, 75], 'xs25': [93, 92], 'xs2': [119, 119], 'xr2': [64, 64], 'xr3': [41, 41]})
        # 75 px: menu + clock (compact, 68 px) on the left, the compact battery
        # and the button on the right. Natural widths do not fit: the menu and
        # clock make 76 px, and the clock and battery 76 px in the other ear.
        self.assertEqual(first['xs3'], [['omarchy.menu'], ['omarchy.clock'],
                                        ['omarchy.power', 'omarchy.overflow'],
                                        ['omarchy.clock', 'omarchy.power']])
        # 93/92 px and up: every priority widget fits at its normal width.
        for name in ('xs25', 'xs2'):
            self.assertEqual(first[name][:2], [['omarchy.menu'], ['omarchy.clock']], name)
            self.assertEqual(first[name][2][-2:], ['omarchy.power', 'omarchy.overflow'], name)
            self.assertEqual(first[name][3], [], name)
        # 64 px: menu, clock and battery cannot all be there with the button
        # (122 px of the 128); the clock outranks the battery, so the clock
        # takes the right ear and the button the left, and the battery moves on.
        self.assertEqual(first['xr2'], [['omarchy.overflow', 'omarchy.menu'], [], ['omarchy.clock'], []])
        self.assertTrue(any('omarchy.power' in page[2] for page in results['xr2']['pages'][1:]))
        # 41 px: only the menu and the button fit; the others get their own pages.
        self.assertEqual(first['xr3'], [['omarchy.menu'], [], ['omarchy.overflow'], []])
        self.assertTrue(any('omarchy.power' in page[2] for page in results['xr3']['pages'][1:]))
        self.assertTrue(any('omarchy.clock' in page[1] for page in results['xr3']['pages'][1:]))
        for name, result in results.items():
            seen = [key for page in result['pages'] for part in page[:3] for key in part if key != 'omarchy.overflow']
            self.assertEqual(len(seen), len(set(seen)), name)  # every widget on exactly one page

    def test_lock_status_row_clears_the_corner_and_notch(self):
        results = self.node(r'''
const model = require(process.argv[1]);
''' + BOARD_CUTOUTS % 2 + r'''// The lock's row: a 24 px band, a row about 20 px high, margin 12 on a phone.
const lock = (w, h, scale) => {
  const mode = {width: w, height: h, transform: 0, scale};
  const lw = Math.floor(w / scale), lh = Math.floor(h / scale), dpr = Math.ceil(scale);
  const inset = Math.max(12, Math.ceil(model.cornerInset(cutouts, 'Unknown-1', lw, lh, dpr, mode, 24, 20, false, [])) + 2);
  const ears = model.notchEars(cutouts, 'top', 'Unknown-1', lw, lh, dpr, mode, inset);
  return [inset, ears.right.x, ears.right.width];
};
console.log(JSON.stringify({xs3: lock(1242, 2688, 3), xs25: lock(1242, 2688, 2.5), xr2: lock(828, 1792, 2)}));
''', self.screens)
        # The row ends `inset` px from the right edge (past the rounded
        # corner, not at the old 12 px) and starts right of the notch.
        self.assertEqual(results, {'xs3': [29, 320, 65], 'xs25': [36, 384, 76], 'xr2': [31, 331, 52]})

    def test_lock_view_uses_the_panel_geometry_and_the_cluster_fits_the_ear(self):
        lock = (BAR.parent / 'lock/LockView.qml').read_text()
        service = (BAR.parent / 'lock/Service.qml').read_text()
        cluster = (BAR.parent / 'status/StatusCluster.qml').read_text()
        self.assertRegex(lock, r'BarModel\.cornerInset\(PanelGeometry\.displayCutouts')
        self.assertRegex(lock, r'BarModel\.notchEars\(PanelGeometry\.displayCutouts, "top"')
        self.assertIn('anchors.rightMargin: parent.statusInset', lock)
        self.assertIn('maxWidth: parent.notchEars ? parent.notchEars.right.width : 0', lock)
        self.assertIn('panelScreen: lockSurface.screen', service)
        self.assertIn('panelScreen: previewWindow.screen', service)
        # Least important icons go first and the battery glyph is never dropped.
        self.assertIn('dropOrder: ["focus", "stayAwake", "rotation", "microphone", "bluetooth", "network"]', cluster)
        self.assertIn('property real maxWidth: 0', cluster)

    def test_a_clock_in_the_right_section_stays_there(self):
        results = self.node(r'''
const model = require(process.argv[1]);
const layout = {
  left: [{id: 'omarchy.menu'}], centerEnd: [{id: 'omarchy.power'}],
  right: [{id: 'omarchy.clock'}, {id: 'a'}],
};
const widgets = model.layoutWidgets(model.notchWidgetLayout(layout));
const id = key => widgets.entries[key].id;
const pages = model.notchPages(widgets, {left: {width: 40}, right: {width: 60}}, () => 25, key => id(key) === 'omarchy.power' ? 10 : 0);
console.log(JSON.stringify(pages.map(p => ['left', 'centerBegin', 'center', 'centerEnd', 'right'].flatMap(r => p[r]).map(id))));
''')
        shown = [name for page in results for name in page if name != 'omarchy.overflow']
        self.assertCountEqual(shown, ['omarchy.menu', 'omarchy.power', 'omarchy.clock', 'a'])

    def test_notch_pages_show_every_widget_once_for_random_layouts(self):
        # A fixed-seed fuzz: 5,000 layouts, ear widths, widget widths and
        # compact forms. Every widget is on exactly one page, the button is on
        # every page of several and on no lone page.
        results = self.node(r'''
const model = require(process.argv[1]);
const ids = ['omarchy.menu', 'omarchy.clock', 'omarchy.power', 'omarchy.battery', 'a', 'b', 'c', 'd', 'e', 'f', 'g'];
let seed = 1;
const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const regions = ['left', 'centerBegin', 'center', 'centerEnd', 'right'];
const bad = [];
for (let n = 0; n < 5000; n++) {
  const layout = {tray: []};
  regions.forEach(r => layout[r] = []);
  ids.forEach(id => {
    if (rnd() >= 0.7) return;
    const entry = {id}, r = rnd();
    if (r < 0.1) entry.narrow = false; else if (r < 0.15) entry.narrow = 'hidden'; else if (r < 0.25) entry.narrow = 'left';
    layout[regions[Math.floor(rnd() * 5)]].push(entry);
  });
  const widgets = model.layoutWidgets(model.notchWidgetLayout(layout));
  const widths = {}, compacts = {};
  widgets.keys.forEach(k => { widths[k] = rnd() < 0.1 ? 0 : 10 + rnd() * 120; compacts[k] = rnd() < 0.3 ? widths[k] * rnd() : 0; });
  const ears = {left: {width: Math.floor(rnd() * 140)}, right: {width: Math.floor(rnd() * 140)}};
  const pages = model.notchPages(widgets, ears, k => widths[k], k => compacts[k]);
  const button = widgets.sections.right[widgets.sections.right.length - 1];
  const on = page => regions.flatMap(r => page[r]);
  const want = regions.flatMap(r => widgets.sections[r]).filter(k => k !== button).sort();
  const seen = pages.flatMap(on).filter(k => k !== button).sort();
  const buttons = pages.map(page => on(page).filter(k => k === button).length);
  if (JSON.stringify(want) !== JSON.stringify(seen) || buttons.some(b => b > 1) ||
      (pages.length > 1 && buttons.some(b => b !== 1)) || (pages.length === 1 && buttons[0] !== 0)) bad.push(n);
}
console.log(JSON.stringify(bad));
''')
        self.assertEqual(results, [])

    def test_corner_insets_use_the_physical_radius_at_each_scale_and_rotation(self):
        results = self.node(r'''
const model = require(process.argv[1]);
''' + BOARD_CUTOUTS % 2 + r'''const mode = {width: 1242, height: 2688, transform: 0};
const inset = (w, h, dpr, mode, thickness, name = 'Unknown-1') =>
  model.cornerInset(cutouts, name, w, h, dpr, mode, thickness, 16);
console.log(JSON.stringify({
  xsMax: inset(414, 896, 3, null, 30),
  fractional: inset(496, 1075, 3, mode, 36),
  xr: inset(414, 896, 2, null, 34),
  ipad: inset(834, 1194, 2, null, 26),
  rotated: inset(896, 414, 3, {...mode, transform: 1}, 30),
  swapped: inset(896, 414, 3, {width: 2688, height: 1242, transform: 1}, 30),
  vertical: model.cornerInset(cutouts, 'Unknown-1', 496, 1075, 3, mode, 36, 16, true),
  verticalRotated: model.cornerInset(cutouts, 'Unknown-1', 1075, 496, 3,
    {...mode, transform: 1}, 36, 16, true),
  tall: inset(414, 896, 3, null, 100),
  external: inset(414, 896, 3, {width: 1920, height: 1080, transform: 0}, 30, 'HDMI-A-1'),
}));
''', self.screens)
        for panel, expected in {'xsMax': 16.71, 'fractional': 17.84, 'xr': 15.69, 'ipad': 5.55,
                                'rotated': 16.71, 'swapped': 16.71, 'vertical': 17.88,
                                'verticalRotated': 17.84, 'tall': 0, 'external': 0}.items():
            with self.subTest(panel=panel):
                self.assertAlmostEqual(results[panel], expected, places=2)

    def test_reads_current_modes_and_transforms_from_wlr_randr(self):
        outputs = [
            *IPAD,
            {**IPAD[0], 'name': 'HDMI-A-1', 'enabled': False},
            {**IPAD[0], 'name': 'Unknown-2', 'transform': 'flipped-270', 'scale': 2.5, 'modes': [
                {'width': 1125, 'height': 2436, 'current': False},
                {'width': 1242, 'height': 2688, 'current': True},
            ]},
            {**IPAD[0], 'name': 'Unknown-3', 'modes': []},
        ]
        results = self.node(r'''
const model = require(process.argv[1]);
console.log(JSON.stringify([model.parseRandrModes(process.argv[2]), model.parseRandrModes('not JSON')]));
''', json.dumps(outputs))
        self.assertEqual(results, [{
            'Unknown-1': {'width': 1536, 'height': 2048, 'transform': 1, 'scale': 2},
            'Unknown-2': {'width': 1242, 'height': 2688, 'transform': 7, 'scale': 2.5},
        }, {}])

    def test_reads_this_boards_screen_from_orchards_data(self):
        results = self.node(r'''
const model = require(process.argv[1]);
const text = require('node:fs').readFileSync(process.argv[2], 'utf8');
const read = (...compatibles) => model.parseScreens(text, compatibles);
const entry = JSON.parse(text).screens.find(s => s.compatible === 'apple,d331p');
const variant = change => JSON.stringify({schema: 1, screens: [{...entry, ...change}]});
console.log(JSON.stringify({
  xsMax: read('apple,d331p', 'apple,t8020'),
  xr: read('apple,n841', 'apple,t8020'),
  ipad: read('apple,j317', 'apple,t8027'),
  iphoneX: read('apple,d22', 'apple,t8015'),
  squareIpadPro: read('apple,j98a', 'apple,t8011'),
  mostSpecificFirst: read('apple,j320', 'apple,d331p'),
  noCompatibles: model.parseScreens(text, []),
  notJson: model.parseScreens('not JSON', ['apple,d331p']),
  otherSchema: model.parseScreens(JSON.stringify({schema: 2, screens: [entry]}), ['apple,d331p']),
  noSize: model.parseScreens(variant({width: undefined}), ['apple,d331p']),
  badNotch: model.parseScreens(variant({notch: {left: 959, right: 283, bottom: 90}}), ['apple,d331p']),
  noShape: model.parseScreens(variant({notch: undefined, corner_radius: undefined}), ['apple,d331p']),
}));
''', self.screens)
        self.assertEqual(results['xsMax'], [{'connector': '', 'width': 1242, 'height': 2688, 'top': 90,
                                             'corner': 117, 'notchLeft': 283, 'notchRight': 959}])
        self.assertEqual(results['xr'], [{'connector': '', 'width': 828, 'height': 1792, 'top': 66,
                                          'corner': 83, 'notchLeft': 167, 'notchRight': 661}])
        self.assertEqual(results['ipad'], [{'connector': '', 'width': 1668, 'height': 2388, 'top': 0, 'corner': 36}])
        # Apple's device tree gives the iPhone X no radius: the notch only.
        self.assertEqual(results['iphoneX'], [{'connector': '', 'width': 1125, 'height': 2436, 'top': 90,
                                               'notchLeft': 226, 'notchRight': 911}])
        self.assertEqual(results['mostSpecificFirst'][0]['width'], 2048)
        self.assertEqual(results['badNotch'], [{'connector': '', 'width': 1242, 'height': 2688, 'top': 0, 'corner': 117}])
        for name in ('squareIpadPro', 'noCompatibles', 'notJson', 'otherSchema', 'noSize', 'noShape'):
            self.assertEqual(results[name], [], name)

    def test_the_12_9_inch_ipad_pros_are_told_apart_by_their_board(self):
        # The rounded and the square 12.9-inch iPad Pros share a mode; only the
        # rounded ones have an entry in orchard's data.
        results = self.node(r'''
const model = require(process.argv[1]);
const text = require('node:fs').readFileSync(process.argv[2], 'utf8');
const inset = board => model.cornerInset(model.parseScreens(text, ['apple,' + board, 'apple,soc']),
  'Unknown-1', 1024, 1366, 2, null, 26, 16, false);
console.log(JSON.stringify({rounded: inset('j320'), square: ['j98a', 'j99a', 'j120', 'j121'].map(inset)}));
''', self.screens)
        self.assertAlmostEqual(results['rounded'], 5.55, places=2)
        self.assertEqual(results['square'], [0, 0, 0, 0])

    def test_the_iphone_x_gets_its_notch_without_corner_margins(self):
        results = self.node(r'''
const model = require(process.argv[1]);
const text = require('node:fs').readFileSync(process.argv[2], 'utf8');
const cutouts = model.parseScreens(text, ['apple,d22', 'apple,t8015']);
const mode = {width: 1125, height: 2436, transform: 0, scale: 3};
const ears = model.notchEars(cutouts, 'top', 'Unknown-1', 375, 812, 3, mode, 4);
console.log(JSON.stringify({
  floor: model.notchFloor(cutouts, 'top', 'Unknown-1', 375, 812, 3, mode),
  corner: model.cornerInset(cutouts, 'Unknown-1', 375, 812, 3, mode, 30, 16),
  ears: [ears.left.x, ears.left.width, ears.right.x, ears.right.width],
}));
''', self.screens)
        self.assertEqual(results, {'floor': 30, 'corner': 0, 'ears': [4, 71, 304, 67]})

    def test_the_shipped_shell_reads_orchards_screens_by_board(self):
        geometry = (BAR.parent.parent / 'Commons/PanelGeometry.qml').read_text()
        self.assertIn('path: "/usr/lib/orchard/screens.json"', geometry)
        self.assertIn('BarModel.parseScreens(screensText, geometry.panelCompatibles)', geometry)
        self.assertIn('path: "/sys/firmware/devicetree/base/compatible"', geometry)
        # No table of panels of its own any more.
        self.assertFalse((PROJECT / 'system/overlay/usr/share/omarchy-platform/display-cutouts.json').exists())

    def test_turned_notched_panel_reserves_the_notch_on_its_edge(self):
        results = self.node(r"""
const model = require(process.argv[1]);
const cutouts = model.parseCutouts(require('node:fs').readFileSync(process.argv[2], 'utf8'));
const phone = {width: 1242, height: 2688};
const area = (w, h, mode, name = 'Unknown-1', panels = cutouts) =>
  model.notchSafeArea(panels, name, w, h, 3, mode);
const out = {};
// Logical size of the 1242x2688 panel turned to landscape at scale 3.
for (let t = 0; t < 8; t++) out['t' + t] = area(896, 414, {...phone, transform: t, scale: 3});
out.portrait = area(414, 896, {...phone, transform: 0, scale: 3});
out.scale25 = area(1075, 496, {...phone, transform: 1, scale: 2.5});
out.scale3 = area(896, 414, {...phone, transform: 1, scale: 3});
out.noScaleField = area(896, 414, {...phone, transform: 3});
out.noMode = area(896, 414, null);
out.noNotch = area(2388 / 2, 1668 / 2, {width: 1668, height: 2388, transform: 1, scale: 2});
out.external = area(896, 414, {...phone, transform: 1, scale: 3}, 'HDMI-A-1');
out.upsideDown = area(414, 896, {...phone, transform: 2, scale: 3});
out.xr = area(896, 414, {width: 828, height: 1792, transform: 3, scale: 2});
console.log(JSON.stringify(out));
""", CUTOUTS)
        edges = {'t0': None, 't4': None, 't1': 'right', 't3': 'left', 't5': 'left',
                 't7': 'right', 't2': 'bottom', 't6': 'bottom'}
        for key, edge in edges.items():
            if edge is None:
                self.assertIsNone(results[key], key)
            else:
                self.assertEqual((results[key]['edge'], results[key]['depth']), (edge, 30), key)
        self.assertIsNone(results['portrait'])
        self.assertEqual(results['scale3'], {'edge': 'right', 'depth': 30})
        self.assertEqual(results['scale25'], {'edge': 'right', 'depth': 36})
        # Without the compositor's scale, the aligned physical mode gives it.
        self.assertEqual(results['noScaleField'], {'edge': 'left', 'depth': 30})
        self.assertIsNone(results['noMode'])
        self.assertIsNone(results['noNotch'])
        self.assertIsNone(results['external'])
        # Upside down, the notch is at the bottom of a portrait screen.
        self.assertEqual(results['upsideDown'], {'edge': 'bottom', 'depth': 30})
        self.assertEqual(results['xr'], {'edge': 'left', 'depth': 34})

    def test_safe_area_strip_is_wired_into_the_shell(self):
        shell = PROJECT / 'desktop/shell/shell'
        strip = (shell / 'services/NotchSafeArea.qml').read_text()
        self.assertIn('BarModel.notchSafeArea(PanelGeometry.displayCutouts', strip)
        self.assertIn('PanelGeometry.modeFor(screen)', strip)
        self.assertIn('visible: area !== null', strip)
        self.assertIn('exclusiveZone: area ? area.depth : 0', strip)
        self.assertIn('WlrLayershell.layer: WlrLayer.Bottom', strip)
        self.assertIn('mask: Region {}', strip)
        self.assertRegex(strip, r'top: !!area && area\.edge !== "bottom"')
        self.assertRegex(strip, r'bottom: !!area && area\.edge !== "top"')
        self.assertRegex((shell / 'shell.qml').read_text(), r'\n  NotchSafeArea \{ \}\n')


class BarCutoutIntegrationTests(unittest.TestCase):
    def test_the_fake_screens_match_orchards_screen_data(self):
        # Orchard's devices/ is in a source checkout only (orchard_source finds
        # it beside this one, or beside the main checkout of a worktree). CI
        # installs orchard as a package, which has no devices/, so this skips
        # there.
        orchard = Path(os.environ['ORCHARD_CHECKOUT']).expanduser() if os.environ.get('ORCHARD_CHECKOUT') \
            else Path(importlib.util.find_spec('orchard').origin).parents[2]
        screens = {}
        for path in (orchard / 'devices').glob('*/screen.json'):
            device = tomllib.loads((path.parent / 'device.toml').read_text())['device']
            # A board whose Linux device tree orchard lacks yet has no compatible.
            for compatible in device.get('dt_compatible', ['apple,' + path.parent.name]):
                screens[compatible] = json.loads(path.read_text())
        if not screens:
            self.skipTest(f'No Orchard screen data in {orchard}; set ORCHARD_CHECKOUT to its checkout')
        layer = orchard / 'producers/platform_layer.py'
        spec = importlib.util.spec_from_file_location('orchard_platform_layer', layer)
        platform_layer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(platform_layer)
        for entry in fake_screens.ENTRIES:
            with self.subTest(compatible=entry['compatible']):
                screen = screens[entry['compatible']]
                for key in ('scale', 'corner_radius', 'width', 'height'):
                    self.assertEqual(entry.get(key), screen.get(key), key)
                if hasattr(platform_layer, 'outline_notch'):
                    self.assertEqual(entry.get('notch'), platform_layer.outline_notch(
                        screen['outline'], screen['width'], screen['height']))

    def test_bar_uses_output_modes_and_corner_margins(self):
        bar = (BAR / 'Bar.qml').read_text()
        geometry = (BAR.parent.parent / 'Commons/PanelGeometry.qml').read_text()
        self.assertIn('singleton PanelGeometry 1.0 PanelGeometry.qml', (BAR.parent.parent / 'Commons/qmldir').read_text())
        self.assertIn('command: ["wlr-randr", "--json"]', geometry)
        panel_mode = geometry.split('function modeFor(screen) {', 1)[1].split('\n  }', 1)[0]
        self.assertIn('return geometry.outputModes[screen.name]', panel_mode)
        self.assertIn('return PanelGeometry.modeFor(screen)', bar)
        self.assertRegex(bar, r'BarModel\.cornerInset\([^)]*,\s*Style\.bar\.iconCanvas,\s*'
                              r'root\.vertical\)')
        self.assertIn('Math.ceil(cornerInset) + Style.space(2)', bar)
        for edge in ('top', 'bottom'):
            with self.subTest(edge=edge):
                self.assertRegex(bar, rf'anchors\.{edge}Margin: [^\n]*\bbarWindow\.cornerInset\b')
        for edge in ('left', 'right'):
            self.assertIn(f'anchors.{edge}Margin: barWindow.horizontalInset', bar)

    def test_top_bar_wires_the_ears_to_the_paged_widget_pool(self):
        bar = (BAR / 'Bar.qml').read_text()
        self.assertRegex(bar, r'BarModel\.notchEars\([^)]*panelMode,\s*horizontalInset\)')
        self.assertIn('barWindow.notchEars ? notchedBar : horizontalBar', bar)
        notched = bar.split('id: notchedBar', 1)[1].split('id: verticalBar', 1)[0]
        for side in ('left', 'right'):
            self.assertIn(f'x: ears ? ears.{side}.x : 0', notched)
            self.assertIn(f'width: ears ? ears.{side}.width : 0', notched)
        self.assertIn('anchors.left: notchedLeft.right', notched)
        self.assertIn('BarModel.notchPages(layout, ears', bar)
        self.assertIn('pages[BarModel.overflowPageIndex(overflowPage, pages.length)]', bar)
        self.assertIn('target.pager = pool && pool.ears ? pool : root', bar)
        self.assertIn('if ("compact" in target) target.compact = compact', bar)
        self.assertIn('hosts[key].compactWidth', bar)
        self.assertIn('OMARCHY_BAR_DEBUG', bar)
        clock = (BAR.parent / 'panels/clock/BarWidget.qml').read_text()
        self.assertIn('horizontalMargin: root.compact ? 1 : 5', clock)
        self.assertIn('button.labelWidth + 2 * Style.spaceReal(5)', clock)
        self.assertIn('JSON.stringify(measuredPages) !== JSON.stringify(pages)', bar)
        power = (BAR.parent / 'panels/power/Panel.qml').read_text()
        self.assertIn('property bool compact: false', power)
        self.assertIn('readonly property bool showText: showPercentage && !compact', power)


if __name__ == '__main__':
    unittest.main()
