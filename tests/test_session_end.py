"""When the login session is told to end, Labwc ends with it: a Labwc left behind kept the screen from the next login."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SESSION = PROJECT / 'desktop/configuration/login-session'
START = '# When the session itself is told to end'


def desktop_loop():
    """The session's last part, from the trap to the end, with a fake Labwc and logger."""
    text = SESSION.read_text()
    block = text[text.index(START):]
    assert '/usr/bin/labwc -m' in block
    return block.replace('/usr/bin/labwc', '"$FAKE"/labwc')


class SessionEnd(unittest.TestCase):
    def start(self, labwc):
        """Run the loop with Labwc as the shell text @labwc; returns (session, fake root)."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / 'labwc').write_text('#!/bin/bash\necho $$ > "$FAKE/labwc-pid"\n' + labwc + '\n')
        (root / 'labwc').chmod(0o755)
        script = 'set -euo pipefail\nlogger() { :; }\n' + desktop_loop()
        session = subprocess.Popen(['bash', '-c', script], env={'PATH': os.environ['PATH'], 'FAKE': str(root)})
        self.addCleanup(lambda: session.poll() is None and session.kill())
        pid_file = root / 'labwc-pid'
        for _ in range(100):
            if pid_file.exists() and pid_file.read_text().strip():
                break
            time.sleep(0.05)
        labwc_pid = int(pid_file.read_text())
        self.addCleanup(self.reap, labwc_pid)
        return session, labwc_pid

    @staticmethod
    def reap(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    @staticmethod
    def alive(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        # A zombie is gone for this purpose: it holds no screen.
        try:
            return Path(f'/proc/{pid}/stat').read_text().split(') ', 1)[1][0] != 'Z'
        except FileNotFoundError:
            return False

    def gone_within(self, pid, seconds):
        for _ in range(int(seconds * 20)):
            if not self.alive(pid):
                return True
            time.sleep(0.05)
        return False

    @unittest.skipUnless(Path('/proc').is_dir(), 'needs /proc')
    def test_labwc_ends_with_the_session(self):
        for sig in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=sig.name):
                session, labwc = self.start('exec sleep 60')
                session.send_signal(sig)
                self.assertEqual(session.wait(timeout=10), 0)
                self.assertTrue(self.gone_within(labwc, 2), 'Labwc outlived the session')

    @unittest.skipUnless(Path('/proc').is_dir(), 'needs /proc')
    def test_a_labwc_that_ignores_term_is_ended_after_its_wait(self):
        session, labwc = self.start("trap '' TERM\nsleep 60 & wait")
        started = time.monotonic()
        session.send_signal(signal.SIGTERM)
        self.assertEqual(session.wait(timeout=15), 0)
        self.assertGreater(time.monotonic() - started, 4)
        self.assertTrue(self.gone_within(labwc, 2))


if __name__ == '__main__':
    unittest.main()
