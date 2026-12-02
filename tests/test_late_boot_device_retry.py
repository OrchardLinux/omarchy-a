"""A late device event can leave generated boot units inactive after login."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'system/overlay/usr/libexec/omarchy-late-boot-device-retry'


class LateBootDeviceRetry(unittest.TestCase):
    def test_installed_helper_is_executable(self):
        self.assertTrue(SCRIPT.stat().st_mode & 0o111)

    def run_retry(self, active=(), failing=(), wanted=('boot.mount', 'dev-zram0.swap')):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generator = root / 'generator'
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            calls = root / 'calls'
            for unit in wanted:
                target = 'local-fs.target.wants' if unit == 'boot.mount' else 'swap.target.wants'
                path = generator / target / unit
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to('/usr/lib/systemd/system/' + unit)
            systemctl = bin_dir / 'systemctl'
            systemctl.write_text('#!/bin/sh\n'
                                 'case "$1" in\n'
                                 '  is-active) case " $ACTIVE " in *" $3 "*) exit 0;; esac; exit 3;;\n'
                                 '  start) echo "$2" >> "$CALLS"; '
                                 'case " $FAILING " in *" $2 "*) exit 1;; esac;;\n'
                                 'esac\n')
            systemctl.chmod(0o755)
            timeout = bin_dir / 'timeout'
            timeout.write_text('#!/bin/sh\nshift 3\nexec "$@"\n')
            timeout.chmod(0o755)
            env = os.environ | {
                'OMARCHY_GENERATOR_DIR': str(generator),
                'PATH': str(bin_dir) + os.pathsep + os.environ.get('PATH', ''),
                'CALLS': str(calls),
                'ACTIVE': ' '.join(active),
                'FAILING': ' '.join(failing),
            }
            result = subprocess.run(['sh', str(SCRIPT)], env=env, text=True,
                                    capture_output=True, timeout=5)
            return result, calls.read_text().splitlines() if calls.exists() else []

    def test_retries_only_generated_inactive_units(self):
        result, calls = self.run_retry(active=('boot.mount',))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ['dev-zram0.swap'])

    def test_one_failed_retry_does_not_skip_the_other(self):
        result, calls = self.run_retry(failing=('dev-zram0.swap',))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(calls, ['dev-zram0.swap', 'boot.mount'])

    def test_unrequested_mount_is_left_alone(self):
        result, calls = self.run_retry(wanted=('dev-zram0.swap',))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ['dev-zram0.swap'])
