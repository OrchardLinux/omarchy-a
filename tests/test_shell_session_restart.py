"""A new session gets its shell while the ended session's one is still there.

quickshell -n refuses, with status 0, to start beside a running shell on the
same socket name, which a new Labwc reuses (omarchy-a#641). The whole launcher
runs here against a stub quickshell, in a private runtime directory.
"""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / 'desktop/shell/bin/omarchy-launch-shell'

# Refuses like quickshell -n: status 0 while the instance in by-pid still runs.
QUICKSHELL = r"""#!/bin/bash
echo start >> "$XDG_RUNTIME_DIR/starts"
for link in "$XDG_RUNTIME_DIR"/quickshell/by-pid/*; do
  if grep -qs . "/proc/${link##*/}/cmdline"; then
    echo 'An instance of this configuration is already running.'
    exit 0
  fi
done
exit "${STUB_STATUS:-0}"
"""


@unittest.skipUnless(Path('/proc/self/environ').exists(), 'the launcher reads /proc')
class SessionRestart(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / 'quickshell/by-pid').mkdir(parents=True)
        bin_dir = self.tmp / 'bin'
        bin_dir.mkdir()
        stubs = {'quickshell': QUICKSHELL, 'logger': '#!/bin/sh\n', 'gsettings': '#!/bin/sh\n',
                 'omarchy-center-note': '#!/bin/sh\n'}
        for name, text in stubs.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        wayland = socket.socket(socket.AF_UNIX)
        self.addCleanup(wayland.close)
        wayland.bind(str(self.tmp / 'wayland-0'))
        self.labwc = self.spawn(['sleep', '60'])
        self.env = dict(os.environ, HOME=str(self.tmp), OMARCHY_PATH=str(self.tmp),
                        XDG_RUNTIME_DIR=str(self.tmp), WAYLAND_DISPLAY='wayland-0',
                        LABWC_PID=str(self.labwc.pid),
                        PATH=f'{bin_dir}:{os.environ["PATH"]}')

    def spawn(self, args, **kwargs):
        process = subprocess.Popen(args, **kwargs)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def running_shell(self, labwc_pid, seconds):
        """A shell as Quickshell records it, of the session with that Labwc.
        Its command line has no config path, as after a crash, when Quickshell
        starts itself again under the same pid without its arguments."""
        hold = self.tmp / 'hold'
        os.mkfifo(hold)
        shell = self.spawn(['/usr/bin/quickshell', '-c', f'read -t {seconds} <> "{hold}"; exit 0'],
                           executable=shutil.which('bash'),
                           env=dict(os.environ, LABWC_PID=str(labwc_pid)))
        (self.tmp / 'quickshell/by-pid' / str(shell.pid)).symlink_to(self.tmp)
        return shell

    def ended_labwc(self):
        labwc = self.spawn(['true'])
        labwc.wait()
        return labwc.pid

    def launch(self):
        # stderr: the GPU watch outlives the launcher by a tick, past the cleanup
        return self.spawn(['bash', str(LAUNCHER)], env=self.env, stderr=subprocess.DEVNULL)

    def finish(self, launcher, shell=None):
        # the ended shell is not the new launcher's child: reap it here, as its
        # own launcher would
        deadline = time.monotonic() + 15
        while launcher.poll() is None and time.monotonic() < deadline:
            if shell:
                shell.poll()
            time.sleep(0.05)
        self.assertEqual(launcher.poll(), 0)

    def starts(self):
        path = self.tmp / 'starts'
        return len(path.read_text().splitlines()) if path.exists() else 0

    def refusals(self):
        return (self.tmp / 'omarchy-shell.log').read_text().count('already running')

    def test_an_ended_sessions_shell_is_waited_for(self):
        old = self.running_shell(self.ended_labwc(), 1.5)
        self.finish(self.launch(), old)
        self.assertEqual((self.starts(), self.refusals()), (1, 0))
        self.assertEqual(old.wait(timeout=5), 0)  # it ended by itself

    def test_an_ended_sessions_hung_shell_is_killed(self):
        old = self.running_shell(self.ended_labwc(), 60)
        self.finish(self.launch(), old)
        self.assertEqual((self.starts(), self.refusals()), (1, 0))
        self.assertEqual(old.wait(timeout=5), -9)

    def test_a_stop_during_the_wait_starts_no_shell(self):
        old = self.running_shell(self.ended_labwc(), 2)
        launcher = self.launch()
        time.sleep(0.7)  # in the wait for the old shell
        launcher.terminate()
        self.finish(launcher, old)
        self.assertEqual(self.starts(), 0)

    def test_a_shell_of_this_session_stays_and_is_not_doubled(self):
        shell = self.running_shell(self.labwc.pid, 60)
        self.finish(self.launch())
        self.assertIsNone(shell.poll())
        self.assertEqual((self.starts(), self.refusals()), (1, 1))

    def test_a_clean_exit_ends_the_launcher(self):
        self.finish(self.launch())
        self.assertEqual(self.starts(), 1)

    def test_no_relaunch_once_the_compositor_ended_during_the_pause(self):
        self.env['STUB_STATUS'] = '1'
        launcher = self.launch()
        deadline = time.monotonic() + 10
        while not self.starts() and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.3)  # in the launcher's 1 s pause
        self.labwc.kill()
        self.labwc.wait()
        self.finish(launcher)
        self.assertEqual(self.starts(), 1)


if __name__ == '__main__':
    unittest.main()
