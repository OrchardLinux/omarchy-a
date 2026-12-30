"""Compositor and shell uclamp_min floor, with reset for helpers and launched apps."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest

PROJECT = Path(__file__).resolve().parents[1]
LOGIN = PROJECT / 'desktop/configuration/login-session'
AUTOSTART = PROJECT / 'desktop/shell/default/labwc/autostart'
LAUNCHER = PROJECT / 'desktop/shell/bin/omarchy-launch-shell'
UWSM = PROJECT / 'desktop/shell/bin/uwsm-app'
KEYBOARD_SRC = PROJECT / 'desktop/configuration/keyboard.c'
UWSM_FAST_SRC = PROJECT / 'desktop/shell/src/uwsm-app-fast.c'


class UiUclamp(unittest.TestCase):
    def test_session_scripts_key_on_kernel_uclamp_capability(self):
        login = LOGIN.read_text()
        self.assertIn('/proc/sys/kernel/sched_util_clamp_min', login)
        self.assertIn('uclampset -m 1024 --', login)

        launcher = LAUNCHER.read_text()
        self.assertIn('/proc/sys/kernel/sched_util_clamp_min', launcher)
        self.assertIn('uclampset -m 820 --', launcher)

        autostart = AUTOSTART.read_text()
        self.assertIn('uclampset -m 0 -p "$$"', autostart)
        # Must reset before starting background helpers like rotate-output and keyboard.
        self.assertLess(autostart.index('uclampset -m 0 -p "$$"'),
                        autostart.index('arch-ipad-rotate-output'))

    @unittest.skipUnless(
        Path('/proc/sys/kernel/sched_util_clamp_min').is_file() and shutil.which('uclampset'),
        'needs Linux kernel with CONFIG_UCLAMP_TASK and uclampset',
    )
    def test_uwsm_app_shell_fallback_resets_uclamp_min_to_zero(self):
        env = dict(os.environ, OMARCHY_UWSM_FAST='0', XDG_RUNTIME_DIR='')
        res = subprocess.run(
            ['uclampset', '-m', '820', '--', 'bash', str(UWSM), '--',
             'sh', '-c', 'uclampset -p $$'],
            env=env, capture_output=True, text=True, timeout=10, check=True,
        )
        self.assertIn('min: 0 ', res.stdout)

    @unittest.skipUnless(
        Path('/proc/sys/kernel/sched_util_clamp_min').is_file() and shutil.which('uclampset'),
        'needs Linux kernel with CONFIG_UCLAMP_TASK and uclampset',
    )
    def test_uwsm_app_fast_resets_uclamp_min_to_zero(self):
        pkg = subprocess.run(['pkg-config', '--cflags', '--libs', 'libsystemd'],
                             capture_output=True, text=True)
        if pkg.returncode != 0:
            self.skipTest('libsystemd headers not installed')
        cc = os.environ.get('CC', 'cc')
        with tempfile.TemporaryDirectory(prefix='omarchy-uclamp-test-') as tmp:
            binary = Path(tmp) / 'uwsm-app-fast'
            subprocess.run(
                [cc, '-O2', '-Wall', '-Wextra', '-Werror', str(UWSM_FAST_SRC),
                 *shlex.split(pkg.stdout), '-o', str(binary)],
                check=True,
            )
            env = dict(os.environ, XDG_RUNTIME_DIR='')
            res = subprocess.run(
                ['uclampset', '-m', '820', '--', str(binary), '--',
                 'sh', '-c', 'uclampset -p $$'],
                env=env, capture_output=True, text=True, timeout=10, check=True,
            )
            self.assertIn('min: 0 ', res.stdout)

    @unittest.skipUnless(
        Path('/proc/sys/kernel/sched_util_clamp_min').is_file() and shutil.which('uclampset'),
        'needs Linux kernel with CONFIG_UCLAMP_TASK and uclampset',
    )
    def test_keyboard_policy_and_keyboard_drop_the_floor(self):
        # Labwc starts `listen` directly, past autostart's reset.
        cc = os.environ.get('CC', 'cc')
        with tempfile.TemporaryDirectory(prefix='omarchy-uclamp-test-') as tmp:
            binary = Path(tmp) / 'omarchy-keyboard'
            subprocess.run([cc, '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99',
                            str(KEYBOARD_SRC), '-o', str(binary)], check=True)
            trials = Path(tmp) / 'trials'
            trials.mkdir()
            keyboard = trials / 'wvkbd-mobintl-v0.20-font18-special15-state'
            keyboard.write_text('#!/bin/sh\nuclampset -p $$\n')
            keyboard.chmod(0o755)
            theme = Path(tmp) / '.local/state/omarchy/current/theme'
            theme.mkdir(parents=True)
            (theme / 'colors.toml').write_text(''.join(
                f'{name} = "#112233"\n' for name in
                ('background', 'lighter_background', 'selection', 'accent', 'foreground')))
            env = dict(os.environ, XDG_RUNTIME_DIR=tmp, OMARCHY_PATH=tmp, HOME=tmp, WAYLAND_DISPLAY='')
            with subprocess.Popen(['uclampset', '-m', '1024', '--', str(binary), 'listen'],
                                  env=env, stdin=subprocess.PIPE) as policy:
                try:
                    deadline = time.monotonic() + 5
                    while not (Path(tmp) / 'omarchy-keyboard.sock').exists():
                        self.assertLess(time.monotonic(), deadline, 'the policy did not start')
                        time.sleep(0.02)
                    out = subprocess.run(['uclampset', '-p', str(policy.pid)],
                                         capture_output=True, text=True, check=True).stdout
                    self.assertIn('min: 0 ', out)
                finally:
                    policy.kill()
            res = subprocess.run(['uclampset', '-m', '820', '--', str(binary), 'run'],
                                 env=env, capture_output=True, text=True, timeout=10, check=True)
            self.assertIn('min: 0 ', res.stdout)


if __name__ == '__main__':
    unittest.main()
