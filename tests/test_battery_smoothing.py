"""The shown battery percentage moves smoothly; the raw gauge value stays underneath."""
from pathlib import Path
import shutil
import subprocess
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SHELL = PROJECT / 'desktop/shell/shell'
MODEL = SHELL / 'plugins/panels/power/Model.js'
BATTERY_MODEL = SHELL / 'plugins/services/battery/BatteryModel.js'

PRELUDE = r'''
const assert = require('node:assert/strict');
const model = require(process.argv[1]);
const battery = require(process.argv[2]);
const MIN = 60000;
// Feeds readings every 30 s (the reader's own refresh) and returns the shown values.
function run(state, readings, flow, plugged, start) {
  const shown = [];
  let now = start;
  for (const raw of readings) {
    state = model.smoothBattery(state, raw, flow, plugged, now);
    shown.push(state.shown);
    now += MIN / 2;
  }
  return {state, shown, now};
}
'''


@unittest.skipUnless(shutil.which('node'), 'node is required for the battery model')
class BatterySmoothing(unittest.TestCase):
    def node(self, body):
        result = subprocess.run(['node', '-e', PRELUDE + body, str(MODEL), str(BATTERY_MODEL)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_the_first_reading_is_shown_as_it_is(self):
        self.node(r'''
assert.equal(model.smoothBattery(null, 63, 'discharging', false, 0).shown, 63);
assert.equal(model.smoothBattery(null, null, 'discharging', false, 0), null);
assert.equal(model.smoothBattery({value: 50, shown: 50, plugged: false, at: 0, farSince: null}, null, '', false, 1), null);
''')

    def test_a_jump_down_while_discharging_is_spread_over_minutes(self):
        self.node(r'''
let s = model.smoothBattery(null, 80, 'discharging', false, 0);
// The gauge drops 4 points at once: at most 1 point a minute follows.
const r = run(s, Array(10).fill(76), 'discharging', false, MIN / 2);
for (let i = 1; i < r.shown.length; i++) {
  assert.ok(r.shown[i] <= r.shown[i - 1], 'never rises: ' + r.shown);
  assert.ok(r.shown[i - 1] - r.shown[i] <= 1, 'one point at a time: ' + r.shown);
}
assert.equal(r.shown[1], 79);
assert.equal(r.shown[r.shown.length - 1], 76);
''')

    def test_it_never_rises_while_discharging(self):
        self.node(r'''
let s = model.smoothBattery(null, 50, 'discharging', false, 0);
const r = run(s, [58, 60, 55, 52, 51, 49, 49], 'discharging', false, MIN);
assert.deepEqual(r.shown, [50, 50, 50, 50, 50, 50, 49]);
''')

    def test_it_never_falls_while_charging(self):
        self.node(r'''
let s = model.smoothBattery(null, 40, 'charging', true, 0);
const r = run(s, [35, 33, 38, 40, 41, 42, 43], 'charging', true, MIN);
for (let i = 1; i < r.shown.length; i++) assert.ok(r.shown[i] >= r.shown[i - 1], String(r.shown));
assert.equal(r.shown[0], 40);
assert.ok(r.shown[r.shown.length - 1] > 40);
''')

    def test_far_off_for_two_minutes_takes_the_raw_value(self):
        self.node(r'''
let s = model.smoothBattery(null, 70, 'discharging', false, 0);
// 15 points off: 1 point a minute for 2 minutes, then the real value.
const r = run(s, Array(6).fill(55), 'discharging', false, MIN / 2);
assert.ok(r.shown[3] >= 68, String(r.shown));
assert.deepEqual(r.shown.slice(4), [55, 55], String(r.shown));
// Then it is smooth again.
assert.equal(run(r.state, [51, 51], 'discharging', false, r.now).shown[1], 54);
// A dip under load that ends within 2 minutes never shows.
const dip = run(s, [60, 60, 60, 70, 70, 70], 'discharging', false, MIN / 2);
assert.ok(Math.min(...dip.shown) >= 68, String(dip.shown));
''')

    def test_it_converges_and_never_passes_the_raw_value(self):
        self.node(r'''
let s = model.smoothBattery(null, 90, 'discharging', false, 0);
const raws = [];
for (let i = 0; i < 120; i++) raws.push(90 - Math.floor(i / 6) - (i % 20 === 5 ? 6 : 0));
const r = run(s, raws, 'discharging', false, MIN / 2);
for (let i = 0; i < raws.length; i++) assert.ok(r.shown[i] >= Math.min(...raws.slice(0, i + 1)), String(r.shown));
assert.ok(Math.abs(r.shown[r.shown.length - 1] - raws[raws.length - 1]) <= 1, String(r.shown));
''')

    def test_full_shows_100_at_once(self):
        self.node(r'''
let s = model.smoothBattery(null, 90, 'charging', true, 0);
assert.equal(model.smoothBattery(s, 100, 'full', true, 1000).shown, 100);
assert.equal(model.smoothBattery(s, 100, 'charging', true, 1000).shown, 100);
''')

    def test_plug_and_unplug_take_the_raw_value(self):
        self.node(r'''
let s = model.smoothBattery(null, 60, 'discharging', false, 0);
s = model.smoothBattery(s, 50, 'discharging', false, MIN / 2);
assert.equal(s.shown, 60);
assert.equal(model.smoothBattery(s, 52, 'charging', true, MIN).shown, 52);
let c = model.smoothBattery(null, 80, 'charging', true, 0);
c = model.smoothBattery(c, 85, 'charging', true, MIN / 2);
assert.equal(model.smoothBattery(c, 85, 'discharging', false, MIN).shown, 85);
''')

    def test_a_long_sleep_and_a_clock_step_back(self):
        self.node(r'''
let s = model.smoothBattery(null, 80, 'discharging', false, 10 * MIN);
// Hours asleep: the shown value is the real one on waking.
assert.equal(model.smoothBattery(s, 40, 'discharging', false, 300 * MIN).shown, 40);
// A clock set back moves nothing and breaks nothing.
const back = model.smoothBattery(s, 70, 'discharging', false, 0);
assert.equal(back.shown, 80);
assert.equal(model.smoothBattery(back, 70, 'discharging', false, MIN).shown, 79);
''')

    def test_the_gauge_catching_up_after_a_sleep_shows_at_once(self):
        self.node(r'''
// Charging over a sleep: the first reading is still the one from before it.
let s = model.smoothBattery(null, 57, 'charging', true, 0);
s = model.smoothBattery(s, 57, 'charging', true, 45 * MIN);
assert.equal(s.shown, 57);
s = model.smoothBattery(s, 83, 'charging', true, 45.5 * MIN);
assert.equal(s.shown, 83);
// Settled, it is smooth again.
s = model.smoothBattery(s, 83, 'charging', true, 47 * MIN);
assert.equal(model.smoothBattery(s, 89, 'charging', true, 47.5 * MIN).shown, 84);
// Discharging, and unplugged during the sleep.
for (const before of [false, true]) {
  let d = model.smoothBattery(null, 100, before ? 'charging' : 'discharging', before, 0);
  d = model.smoothBattery(d, 100, 'discharging', false, 600 * MIN);
  assert.equal(model.smoothBattery(d, 80, 'discharging', false, 600.5 * MIN).shown, 80);
}
// A clock set back while settling does not leave it unsmoothed.
let c = model.smoothBattery(null, 80, 'discharging', false, 100 * MIN);
c = model.smoothBattery(c, 80, 'discharging', false, 200 * MIN);
c = model.smoothBattery(c, 80, 'discharging', false, 10 * MIN);
assert.equal(model.smoothBattery(c, 70, 'discharging', false, 11 * MIN).shown, 79);
''')

    def test_neither_charging_nor_discharging_follows_both_ways(self):
        self.node(r'''
let s = model.smoothBattery(null, 50, '', true, 0);
assert.equal(model.smoothBattery(s, 55, '', true, 2 * MIN).shown, 52);
assert.equal(model.smoothBattery(s, 45, '', true, 2 * MIN).shown, 48);
''')

    def test_a_sustained_large_discrepancy_ends_against_the_flow(self):
        self.node(r'''
// omarchy-a#543: shown stuck at 3% while raw stays at 54% while discharging.
let s = model.smoothBattery(null, 3, 'discharging', false, 0);
// Held during the first 2 minutes, then the real value.
const r = run(s, Array(5).fill(54), 'discharging', false, MIN / 2);
assert.deepEqual(r.shown, [3, 3, 3, 3, 54]);
// Opposite direction: shown stuck at 15% while raw drops to 4% while charging.
let c = model.smoothBattery(null, 15, 'charging', true, 0);
const rc = run(c, Array(5).fill(4), 'charging', true, MIN / 2);
assert.deepEqual(rc.shown, [15, 15, 15, 15, 4]);
''')

    def test_the_icon_and_the_warning_use_the_shown_value(self):
        self.node(r'''
const states = {Charging: 1, Discharging: 2, FullyCharged: 4, PendingCharge: 5};
const device = {isPresent: true, percentage: 0.05, state: 2};
assert.equal(model.batteryIcon(device, true, states, false, 95), model.batteryIcon({isPresent: true, percentage: 0.95, state: 2}, true, states, false));
assert.equal(model.batteryIcon(device, true, states, false, null), model.batteryIcon(device, true, states, false));
let warn = battery.shouldWarnLowBattery(device, true, 2, 10, false, 12);
assert.equal(warn.notify, false);
assert.equal(warn.level, 12);
warn = battery.shouldWarnLowBattery(device, true, 2, 10, false, 9);
assert.equal(warn.notify, true);
assert.equal(warn.level, 9);
// Without a shown value it is the device's own.
assert.equal(battery.shouldWarnLowBattery(device, true, 2, 10, false, -1).level, 5);
''')


class OneReaderSmooths(unittest.TestCase):
    def test_the_shared_reader_smooths_without_a_new_timer(self):
        reader = (SHELL / 'Commons/BatteryStatus.qml').read_text()
        self.assertIn('Model.smoothBattery(', reader)
        self.assertEqual(reader.count('Timer {'), 1)
        self.assertIn('BatteryStatus.percentage', (SHELL / 'plugins/services/battery/Service.qml').read_text())
        status = (SHELL / 'plugins/panels/power/Status.qml').read_text()
        self.assertIn('externalPower, displayedPercentage)', status)

    def test_the_empty_battery_sleep_keeps_the_raw_value(self):
        powerd = (PROJECT / 'desktop/configuration/powerd.c').read_text()
        self.assertIn('/capacity"', powerd)


if __name__ == '__main__':
    unittest.main()
