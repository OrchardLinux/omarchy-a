"""desktop/shell/bin/omarchy-launch-shell: event-driven GPU device-loss watcher."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

PROJECT = Path(__file__).resolve().parents[1]
LAUNCH_SHELL = PROJECT / 'desktop/shell/bin/omarchy-launch-shell'


def gnu_tail() -> bool:
    try:
        return subprocess.run(['tail', '--version'], capture_output=True, timeout=5).returncode == 0
    except OSError:
        return False


def _extract_watch_fn() -> str:
    lines = LAUNCH_SHELL.read_text().splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith('watch_device_loss()'))
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == '}')
    return '\n'.join(lines[start:end + 1])


class WatchDeviceLoss(unittest.TestCase):
    def test_uses_inotify_tail_instead_of_sleep_polling(self):
        fn = _extract_watch_fn()
        self.assertIn('tail -F', fn)
        self.assertIn('--pid=', fn)
        self.assertNotIn('sleep 2', fn)

    @unittest.skipUnless(shutil.which('bash') and gnu_tail(), 'needs bash and GNU tail')
    def test_kills_target_on_new_device_loss_and_ignores_prior_lines(self):
        fn = _extract_watch_fn()
        with tempfile.TemporaryDirectory(prefix='omarchy-watch-loss-') as tmp:
            log_path = Path(tmp) / 'shell.log'
            # Pre-existing loss line before the watcher starts must be ignored.
            log_path.write_text('old VK_ERROR_DEVICE_LOST line\n')

            target = subprocess.Popen(['sleep', '30'])
            try:
                script = (
                    f'log={str(log_path)!r}\n'
                    'logger() { :; }\n'
                    f'{fn}\n'
                    f'watch_device_loss {target.pid}\n'
                )
                watcher = subprocess.Popen(['bash', '-c', script])
                try:
                    time.sleep(0.25)
                    # Still alive because the pre-existing line was before offset.
                    self.assertIsNone(target.poll())

                    t0 = time.monotonic()
                    with log_path.open('a') as f:
                        f.write('qt.rhi: graphics device lost\n')
                        f.flush()
                    target.wait(timeout=3)
                    elapsed = time.monotonic() - t0
                    watcher.wait(timeout=3)

                    self.assertNotEqual(target.returncode, 0)
                    self.assertLess(elapsed, 1.5, 'inotify watcher should react well under 2 s')
                finally:
                    if watcher.poll() is None:
                        watcher.kill()
                        watcher.wait(timeout=3)
            finally:
                if target.poll() is None:
                    target.kill()
                    target.wait(timeout=3)

    @unittest.skipUnless(shutil.which('bash') and gnu_tail(), 'needs bash and GNU tail')
    def test_exits_cleanly_when_target_exits_normally(self):
        fn = _extract_watch_fn()
        with tempfile.TemporaryDirectory(prefix='omarchy-watch-exit-') as tmp:
            log_path = Path(tmp) / 'shell.log'
            log_path.write_text('normal startup\n')

            target = subprocess.Popen(['sleep', '0.3'])
            script = (
                f'log={str(log_path)!r}\n'
                'logger() { :; }\n'
                f'{fn}\n'
                f'watch_device_loss {target.pid}\n'
            )
            watcher = subprocess.Popen(['bash', '-c', script])
            try:
                target.wait(timeout=3)
                # GNU tail -F -s 2 checks --pid every 2 s, so allow up to 5 s.
                rc = watcher.wait(timeout=5)
                self.assertEqual(rc, 0)
            finally:
                if watcher.poll() is None:
                    watcher.kill()
                    watcher.wait(timeout=3)


if __name__ == '__main__':
    unittest.main()
