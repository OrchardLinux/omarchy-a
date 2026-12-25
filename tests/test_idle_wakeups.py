"""Idle-power and wakeup discipline for the shell's battery and rotation-lock status."""

from pathlib import Path
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]


class BatteryStatusScriptTests(unittest.TestCase):
    SCRIPT = PROJECT / 'desktop/shell/bin/omarchy-battery-status'

    def run_script(self, supplies):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for name, files in supplies.items():
                d = base / name
                d.mkdir()
                for key, value in files.items():
                    (d / key).write_text(value)
            # Run with an empty PATH so any external fork (awk, etc.) fails.
            env = {'PATH': '', 'OMARCHY_POWER_SUPPLY_PATH': str(base)}
            res = subprocess.run(['/bin/bash', str(self.SCRIPT), '--shell'],
                                 capture_output=True, text=True, env=env, check=True)
            return dict(line.split('\t', 1) for line in res.stdout.splitlines() if '\t' in line)

    def test_pure_bash_computes_size_and_rate_from_current_and_voltage(self):
        out = self.run_script({
            'battery': {
                'type': 'Battery\n',
                'present': '1\n',
                'capacity': '36\n',
                'energy_full': '30450000\n',
                'cycle_count': '1110\n',
                'current_now': '-195000\n',
                'voltage_now': '3769000\n',
            },
            'lightning': {
                'type': 'USB\n',
                'online': '1\n',
            },
        })
        self.assertEqual(out['percentage'], '36%')
        self.assertEqual(out['external_power'], 'connected')
        self.assertEqual(out['size'], '30.5Wh')
        self.assertEqual(out['cycles'], '1110')
        # 195000 * 3769000 / 1e12 = 0.734955 -> 0.7W
        self.assertEqual(out['rate'], '0.7W')

    def test_handles_leading_zeros_empty_optional_files_and_overflow_guards(self):
        out = self.run_script({
            'BAT0': {
                'type': 'Battery\n',
                'capacity': '08\n',
                'energy_full': '99999999999999999999\n',  # out-of-range: ignored
                'power_now': '',  # empty optional file: must not abort under set -e
            },
            'AC': {
                'type': 'Mains\n',
                'online': '0\n',
            },
        })
        self.assertEqual(out['percentage'], '8%')
        self.assertEqual(out['external_power'], 'disconnected')
        self.assertNotIn('size', out)
        self.assertNotIn('rate', out)

        out2 = self.run_script({
            'BAT0': {
                'type': 'Battery\n',
                'capacity': '80\n',
                'power_now': '-00150000\n',
            },
        })
        self.assertEqual(out2['rate'], '0.2W')

    def test_charge_full_fallback_in_pure_bash(self):
        # Charge-reporting gauges (no energy_full) report size in mAh without awk.
        out = self.run_script({
            'battery': {
                'type': 'Battery\n',
                'capacity': '50\n',
                'charge_full': '1960000\n',
            },
        })
        self.assertEqual(out['size'], '1960mAh')

        # Rounding and leading zeros (avoiding octal interpretation).
        out_round = self.run_script({
            'battery': {
                'type': 'Battery\n',
                'capacity': '50\n',
                'charge_full': '01406500\n',
            },
        })
        self.assertEqual(out_round['size'], '1407mAh')

        # Valid energy_full wins over charge_full.
        out_both = self.run_script({
            'battery': {
                'type': 'Battery\n',
                'capacity': '50\n',
                'energy_full': '10000000\n',
                'charge_full': '1960000\n',
            },
        })
        self.assertEqual(out_both['size'], '10.0Wh')

        # Unusable energy_full falls back to charge_full.
        for bad_energy in ('0\n', 'garbage\n', '-5\n', '\n', '', '99999999999999999999\n'):
            with self.subTest(bad_energy=bad_energy):
                out_fb = self.run_script({
                    'battery': {
                        'type': 'Battery\n',
                        'capacity': '50\n',
                        'energy_full': bad_energy,
                        'charge_full': '1960000\n',
                    },
                })
                self.assertEqual(out_fb['size'], '1960mAh')

        # Unusable charge_full omits size without aborting under set -e.
        for bad_charge in ('0\n', 'garbage\n', '-5\n', '\n', '', '99999999999999999999\n'):
            with self.subTest(bad_charge=bad_charge):
                out_bad = self.run_script({
                    'battery': {
                        'type': 'Battery\n',
                        'capacity': '50\n',
                        'charge_full': bad_charge,
                    },
                })
                self.assertNotIn('size', out_bad)


class ShellSingletonTests(unittest.TestCase):
    def test_battery_and_rotation_status_are_thin_singleton_proxies(self):
        qmldir = (PROJECT / 'desktop/shell/shell/Commons/qmldir').read_text()
        self.assertIn('singleton BatteryStatus 1.0 BatteryStatus.qml', qmldir)
        self.assertIn('singleton RotationLockState 1.0 RotationLockState.qml', qmldir)

        power_status = (PROJECT / 'desktop/shell/shell/plugins/panels/power/Status.qml').read_text()
        self.assertNotIn('Timer {', power_status)
        self.assertNotIn('Process {', power_status)
        self.assertIn('BatteryStatus.batteryInfo', power_status)

        battery_singleton = (PROJECT / 'desktop/shell/shell/Commons/BatteryStatus.qml').read_text()
        self.assertIn('refreshPending', battery_singleton)

        rotation_lock = (PROJECT / 'desktop/shell/shell/plugins/status/RotationLock.qml').read_text()
        self.assertNotIn('Timer {', rotation_lock)
        self.assertNotIn('Process {', rotation_lock)
        self.assertIn('RotationLockState.locked', rotation_lock)
        self.assertIn('function setLocked(', rotation_lock)

        rotation_singleton = (PROJECT / 'desktop/shell/shell/Commons/RotationLockState.qml').read_text()
        self.assertIn('watchChanges: true', rotation_singleton)
        self.assertIn('parentDirWatcher', rotation_singleton)
        self.assertNotIn('repeat: true', rotation_singleton)

        # Both callers route through the lock's toggle() rather than writing
        # the read-only locked property. DisplayPage calls its alias
        # rotationLock: a property named rotation on its Item would collide
        # with Item.rotation and never reach the lock object.
        display_page = (PROJECT / 'desktop/shell/shell/settings/DisplayPage.qml').read_text()
        self.assertIn('rotationLock.toggle()', display_page)
        self.assertNotIn('rotationLock.locked =', display_page)
        self.assertNotIn('property var rotation:', display_page)
        control_center = (PROJECT / 'desktop/shell/shell/controlcenter/ControlCenter.qml').read_text()
        self.assertIn('rotation.toggle()', control_center)
        self.assertNotIn('rotation.locked =', control_center)

    def test_disabled_idle_keeps_thirty_second_powerd_keepalive(self):
        idle_service = (PROJECT / 'desktop/shell/shell/plugins/services/idle/Service.qml').read_text()
        self.assertIn('IdleModel.powerdHoldSeconds(root.powerdFirstSeconds)', idle_service)
        idle_model = PROJECT / 'desktop/shell/shell/plugins/services/idle/IdleModel.js'
        res = subprocess.run(
            ['node', '-e',
             'const assert = require("node:assert/strict");'
             'const m = require(process.argv[1]);'
             'assert.equal(m.powerdHoldSeconds(0), 30);'
             'assert.equal(m.powerdHoldSeconds(6), 5);'
             'assert.equal(m.powerdHoldSeconds(30), 15);'
             'assert.equal(m.powerdHoldSeconds(300), 30);',
             str(idle_model)],
            capture_output=True, text=True, check=True, timeout=15)
        self.assertEqual(res.returncode, 0)


if __name__ == '__main__':
    unittest.main()
