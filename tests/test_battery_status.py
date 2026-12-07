"""The battery page's size comes from whichever capacity the gauge measures."""
import os
from pathlib import Path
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


if __name__ == '__main__':
    unittest.main()
