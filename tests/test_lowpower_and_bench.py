"""Configurable Low Power Mode controller and battery/boot benchmark CLIs."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

PROJECT = Path(__file__).resolve().parents[1]
LOWPOWER = PROJECT / 'desktop/shell/bin/omarchy-lowpower-ctl'
BATTERY_BENCH = PROJECT / 'tools/omarchy-battery-bench'
BOOT_BENCH = PROJECT / 'tools/omarchy-boot-bench'


class LowPowerAndBenchTests(unittest.TestCase):
    def test_lowpower_ctl_self_test_passes(self):
        self.assertTrue(os.access(LOWPOWER, os.X_OK))
        res = subprocess.run([sys.executable, str(LOWPOWER), '--self-test'],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn('0 failed', res.stdout)

    def test_battery_bench_self_test_passes(self):
        self.assertTrue(os.access(BATTERY_BENCH, os.X_OK))
        res = subprocess.run([sys.executable, str(BATTERY_BENCH), '--self-test'],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn('0 failed', res.stdout)

    def test_boot_bench_self_test_passes(self):
        self.assertTrue(os.access(BOOT_BENCH, os.X_OK))
        syntax = subprocess.run(['bash', '-n', str(BOOT_BENCH)], capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        res = subprocess.run(['bash', str(BOOT_BENCH), '--self-test'],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn('0 failed', res.stdout)


if __name__ == '__main__':
    unittest.main()
