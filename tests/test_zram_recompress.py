"""zram swap: lz4 as pages are written, zstd for the ones left idle, and working swap without either."""
import configparser
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
OVERLAY = PROJECT / 'system/overlay'
CONF = OVERLAY / 'usr/lib/systemd/zram-generator.conf'
SCRIPT = OVERLAY / 'usr/libexec/omarchy-zram-recompress'
UNITS = OVERLAY / 'usr/lib/systemd/system'
SERVICE = UNITS / 'omarchy-zram-recompress.service'
TIMER = UNITS / 'omarchy-zram-recompress.timer'
DROP_IN = UNITS / 'systemd-zram-setup@zram0.service.d/omarchy-zram-recompress.conf'
SWAP_ASYNC = UNITS / 'dev-zram0.swap.d/99-omarchy-async.conf'
SETUP_ASYNC = UNITS / 'systemd-zram-setup@zram0.service.d/99-omarchy-async.conf'


def unit(path):
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read_string(path.read_text())
    return parser


class Recompress(unittest.TestCase):
    def run_script(self, files, unwritable=()):
        """Runs the script against a fake /sys/block/zram0 of FILES; returns what each file holds after."""
        with tempfile.TemporaryDirectory() as root:
            zram = Path(root) / 'zram0'
            zram.mkdir()
            for name, data in files.items():
                (zram / name).write_text(data)
            for name in unwritable:
                # A directory stands in for an attribute whose write fails (EINVAL in sysfs).
                (zram / name).unlink(missing_ok=True)
                (zram / name).mkdir()
            script = SCRIPT.read_text().replace('/sys/block/zram0', str(zram))
            done = subprocess.run(['sh', '-c', script], capture_output=True, text=True)
            after = {path.name: path.read_text() for path in zram.iterdir() if path.is_file()}
            return done, after

    def test_idle_pages_are_marked_by_age_then_recompressed(self):
        done, after = self.run_script({'recompress': '', 'idle': '', 'recomp_algorithm': '#1: lzo lz4 [zstd] \n'})
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(after['idle'], '600\n')
        self.assertEqual(after['recompress'], 'type=idle\n')

    def test_a_kernel_without_recompression_is_skipped_quietly(self):
        done, after = self.run_script({'idle': '', 'comp_algorithm': '[lz4] zstd \n'})
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
        self.assertEqual(after['idle'], '')

    def test_no_recompression_algorithm_set_is_skipped_quietly(self):
        done, after = self.run_script({'recompress': '', 'idle': '', 'recomp_algorithm': ''})
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual((after['idle'], after['recompress']), ('', ''))

    def test_a_kernel_that_cannot_age_pages_recompresses_nothing(self):
        # Without CONFIG_ZRAM_TRACK_ENTRY_ACTIME (or before zram0 is set up) the idle write fails.
        done, after = self.run_script({'recompress': '', 'recomp_algorithm': '#1: [zstd] \n'}, unwritable=('idle',))
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(after['recompress'], '')

    def test_a_failed_recompression_fails_the_unit(self):
        done, _ = self.run_script({'idle': '', 'recomp_algorithm': '#1: [zstd] \n'}, unwritable=('recompress',))
        self.assertNotEqual(done.returncode, 0)
        self.assertNotEqual(done.stderr, '')

    def test_the_package_installs_the_script_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        sys.path.insert(0, str(PROJECT / 'tests'))
        from package_tree import system_files
        self.assertEqual(system_files()['usr/libexec/omarchy-zram-recompress'][1], 0o755)


class Config(unittest.TestCase):
    def test_lz4_compresses_and_zstd_recompresses(self):
        conf = unit(CONF)
        # Only algorithms: zram-generator 1.2.1 parses a bare "(type=idle)" but never applies it.
        self.assertEqual(conf['zram0']['compression-algorithm'].split(), ['lz4', 'zstd'])
        self.assertEqual(conf['zram0']['zram-size'], 'min(ram * 2, 4096)')

    def test_every_zram0_starts_the_timer_without_an_enable_step(self):
        self.assertIn('omarchy-zram-recompress.timer', unit(DROP_IN)['Unit']['Wants'].split())

    def test_the_timer_and_service_skip_kernels_without_recompression(self):
        for path in (TIMER, SERVICE):
            self.assertEqual(unit(path)['Unit']['ConditionPathExists'], '/sys/block/zram0/recompress')

    def test_the_timer_runs_every_15_minutes_and_never_wakes_the_tablet(self):
        timer = unit(TIMER)['Timer']
        self.assertEqual((timer['OnActiveSec'], timer['OnUnitActiveSec']), ('15min', '15min'))
        self.assertNotIn('WakeSystem', timer)
        self.assertNotIn('Install', unit(TIMER))

    def test_the_service_runs_on_idle_cpu_only(self):
        service = unit(SERVICE)['Service']
        self.assertEqual(service['ExecStart'], '/usr/libexec/omarchy-zram-recompress')
        self.assertEqual(service['CPUSchedulingPolicy'], 'idle')
        self.assertEqual(service['Nice'], '19')

    def test_zram0_swap_does_not_block_swap_target_and_unmounts_cleanly(self):
        lines = [line.strip() for line in SWAP_ASYNC.read_text().splitlines()
                 if line.strip() and not line.strip().startswith('#')]
        self.assertIn('DefaultDependencies=no', lines)
        self.assertIn('Conflicts=umount.target', lines)
        befores = [line for line in lines if line.startswith('Before=')]
        self.assertEqual(befores, ['Before=', 'Before=umount.target'])

    def test_zram0_setup_runs_asynchronously_at_reduced_boot_priority(self):
        setup = unit(SETUP_ASYNC)
        self.assertEqual(setup['Unit']['DefaultDependencies'], 'no')
        self.assertEqual(setup['Service']['Nice'], '5')
        self.assertEqual(setup['Service']['StartupCPUWeight'], '40')
        self.assertEqual(setup['Service']['IOSchedulingClass'], 'best-effort')
        self.assertEqual(setup['Service']['IOSchedulingPriority'], '6')
        sys.path.insert(0, str(PROJECT / 'tests'))
        from package_tree import system_files
        files = system_files()
        self.assertEqual(files['usr/lib/systemd/system/dev-zram0.swap.d/99-omarchy-async.conf'][1], 0o644)
        self.assertEqual(files['usr/lib/systemd/system/systemd-zram-setup@zram0.service.d/99-omarchy-async.conf'][1], 0o644)


if __name__ == '__main__':
    unittest.main()
