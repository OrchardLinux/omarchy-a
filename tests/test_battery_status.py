"""The battery page's size comes from whichever capacity the gauge measures."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'desktop/shell/bin/omarchy-battery-status'


def report(**fields):
    with tempfile.TemporaryDirectory() as root:
        battery = Path(root) / 'battery'
        battery.mkdir()
        for key, value in dict(type='Battery', capacity=50, **fields).items():
            (battery / key).write_text(f'{value}\n')
        env = dict(os.environ, OMARCHY_POWER_SUPPLY_PATH=root)
        out = subprocess.run(['bash', str(SCRIPT), '--shell'], env=env, check=True,
                             capture_output=True, text=True).stdout
    return dict(line.split('\t', 1) for line in out.splitlines())


class BatterySize(unittest.TestCase):
    def test_energy_full_is_shown_in_watt_hours(self):
        self.assertEqual(report(energy_full=10000000)['size'], '10.0Wh')

    def test_charge_full_alone_is_shown_in_milliamp_hours(self):
        self.assertEqual(report(charge_full=1960000)['size'], '1960mAh')

    def test_energy_full_wins_over_charge_full(self):
        self.assertEqual(report(energy_full=10000000, charge_full=1960000)['size'], '10.0Wh')

    def test_no_capacity_attribute_prints_no_size(self):
        self.assertNotIn('size', report())

    def test_an_unusable_charge_full_prints_no_size(self):
        for value in ('0', 'garbage', '-5', ''):
            with self.subTest(value=value):
                self.assertNotIn('size', report(charge_full=value))

    def test_an_unusable_energy_full_falls_back_to_charge_full(self):
        self.assertEqual(report(energy_full=0, charge_full=1960000)['size'], '1960mAh')


class BatteryTime(unittest.TestCase):
    """The time left comes from the gauge's own estimate, never from a guess."""

    def test_a_discharging_gauge_reports_its_time_to_empty(self):
        self.assertEqual(report(status='Discharging', time_to_empty_now=9060)['time_to_empty'], '9060')

    def test_a_charging_gauge_reports_its_time_to_full(self):
        fields = report(status='Charging', time_to_full_now=1800, time_to_empty_now=9060)
        self.assertEqual(fields['time_to_full'], '1800')
        self.assertNotIn('time_to_empty', fields)

    def test_the_average_answers_where_there_is_no_value_for_now(self):
        self.assertEqual(report(status='Discharging', time_to_empty_avg=7200)['time_to_empty'], '7200')
        self.assertEqual(report(status='Discharging', time_to_empty_now=0, time_to_empty_avg=7200)['time_to_empty'],
                         '7200')

    def test_no_time_without_an_estimate_or_a_direction(self):
        for fields in (dict(status='Discharging'), dict(time_to_empty_now=9060),
                       dict(status='Full', time_to_empty_now=9060), dict(status='Not charging', time_to_full_now=60),
                       dict(status='Discharging', time_to_empty_now='garbage'),
                       dict(status='Discharging', time_to_empty_now=-5)):
            with self.subTest(fields=fields):
                out = report(**fields)
                self.assertNotIn('time_to_empty', out)
                self.assertNotIn('time_to_full', out)

    def test_the_rest_of_the_report_stays(self):
        out = report(status='Discharging', time_to_empty_now=9060, charge_full=1960000, cycle_count=3)
        self.assertEqual((out['percentage'], out['size'], out['cycles']), ('50%', '1960mAh', '3'))


MODEL = SCRIPT.parents[1] / 'shell/plugins/panels/power/Model.js'


@unittest.skipUnless(shutil.which('node'), 'node is required for the power model')
class BatteryTimeLabel(unittest.TestCase):
    def label(self, expression):
        script = "const m = require(process.argv[1]); console.log(JSON.stringify(" + expression + "))"
        result = subprocess.run(['node', '-e', script, str(MODEL)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_the_gauge_estimate_is_shown_in_hours_and_minutes(self):
        self.assertEqual(self.label("m.batteryTime({time_to_empty: '9060'}, null, true, false)"), '2h 31m')
        self.assertEqual(self.label("m.batteryTime({time_to_full: '1800'}, null, false, true)"), '30m')
        self.assertEqual(self.label("m.batteryTime({time_to_empty: '20'}, null, true, false)"), '1m')

    def test_upower_answers_where_the_gauge_has_no_estimate(self):
        device = "{isPresent: true, timeToEmpty: 3600, timeToFull: 600}"
        self.assertEqual(self.label(f"m.batteryTime({{}}, {device}, true, false)"), '1h 0m')
        self.assertEqual(self.label(f"m.batteryTime({{}}, {device}, false, true)"), '10m')
        self.assertEqual(self.label(f"m.batteryTime({{time_to_empty: '9060'}}, {device}, true, false)"), '2h 31m')

    def test_nothing_is_shown_without_an_estimate_or_a_direction(self):
        for expression in ("m.batteryTime({}, null, true, false)",
                           "m.batteryTime({}, {isPresent: true, timeToEmpty: 0}, true, false)",
                           "m.batteryTime({}, {isPresent: false, timeToEmpty: 3600}, true, false)",
                           "m.batteryTime({time_to_empty: '9060'}, null, false, false)",
                           "m.batteryTime({time_to_full: '1800'}, null, true, false)"):
            with self.subTest(expression=expression):
                self.assertEqual(self.label(expression), '')

    def test_the_label_is_translated_and_takes_the_language_digits(self):
        expression = ("m.batteryTime({time_to_empty: '9060'}, null, true, false, "
                      "(key, english) => key === 'power.durationHoursMinutes' ? '%1 Std. %2 Min.' : english, "
                      "(value) => '<' + value + '>')")
        self.assertEqual(self.label(expression), '<2> Std. <31> Min.')


if __name__ == '__main__':
    unittest.main()
