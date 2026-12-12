"""Run the native launcher against a private D-Bus session."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == 'linux' and shutil.which('pkg-config') and
                     subprocess.run(['pkg-config', '--exists', 'libsystemd']).returncode == 0,
                     'Linux and the libsystemd build dependency are required')
class FastScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.command = cls.root / 'uwsm-app-fast'
        subprocess.run(['make', f'BUILD={cls.root}', str(cls.command)], cwd=PROJECT, check=True, timeout=30)

    def test_usage_and_no_bus_exec(self):
        env = dict(os.environ, XDG_RUNTIME_DIR='', WLR_RENDERER='gles2', QT_QUICK_BACKEND='software',
                   LIBGL_KOPPER_DISABLE='1', egl_wayland_max_buffers='2', GALLIUM_THREAD='0')
        for args in ([], ['--'], ['-a'], ['-x']):
            result = subprocess.run([self.command, *args], env=env, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 2)
            self.assertIn(b'Usage: uwsm-app', result.stderr)
        result = subprocess.run([self.command, '--', 'sh', '-c',
                                 'env; printf "%s" "$1"; exit 42', 'sh', 'one argument'],
                                env=env, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 42)
        self.assertTrue(result.stdout.endswith(b'one argument'))
        # Like the uwsm-app script, only the shell's own Qt backend is dropped;
        # everything else the session sets reaches the app.
        self.assertNotIn(b'QT_QUICK_BACKEND=', result.stdout)
        for key, value in (('LIBGL_KOPPER_DISABLE', '1'), ('egl_wayland_max_buffers', '2'),
                           ('GALLIUM_THREAD', '0')):
            self.assertIn(f'{key}={value}\n'.encode(), result.stdout)

    @unittest.skipUnless(all(shutil.which(x) for x in ('dbus-run-session', 'dbus-test-tool', 'dbus-monitor',
                                                       'busctl', 'stdbuf')), 'D-Bus test tools required')
    def test_scope_registers_the_running_child(self):
        # The echo service stands in for systemd. The child waits for the
        # launcher to return, so waiting for the app would deadlock this test.
        script = """
set -eu
dbus-test-tool echo --name=org.freedesktop.systemd1 >/dev/null 2>&1 &
echo_pid=$!
stdbuf -oL dbus-monitor --session "member='StartTransientUnit'" > "$log" &
monitor=$!
trap 'touch "$donefile"; kill "$echo_pid" "$monitor" 2>/dev/null || :' EXIT
until busctl --user --no-pager list | grep -q '^org.freedesktop.systemd1 ' &&
      grep -q NameAcquired "$log"; do sleep .02; done
"$command" -a '.App-test' -- sh -c 'echo $$ > "$started"; while ! test -f "$donefile"; do sleep .02; done'
touch "$donefile"
until test -s "$started" && grep -q 'inactive-or-failed' "$log"; do sleep .02; done
"""
        log, started = self.root / 'bus.log', self.root / 'pid'
        env = dict(os.environ, XDG_RUNTIME_DIR=str(self.root), command=str(self.command),
                   log=str(log), started=str(started), donefile=str(self.root / 'done'))
        result = subprocess.run(['dbus-run-session', '--', 'bash', '-c', script], env=env,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        message = log.read_text()
        self.assertRegex(message, r'app-\\x2eApp\\x2dtest-[0-9a-f]{8}\.scope')
        self.assertIn('uint32 ' + started.read_text().strip(), message)
        for word in ('"fail"', '"PIDs"', '"Slice"', '"app.slice"', '"CollectMode"', '"inactive-or-failed"'):
            self.assertIn(word, message)
