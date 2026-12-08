"""The shell's launcher and restart: dead Quickshell instances leave no
runtime directories behind, and a hung shell does not stop a restart."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / 'desktop/shell/bin/omarchy-launch-shell'
RESTART = ROOT / 'desktop/shell/bin/omarchy-restart-shell'


def function_text(script, name):
    lines = script.read_text(encoding='utf-8').splitlines()
    start = lines.index(f'{name}() {{')
    end = lines.index('}', start)
    return '\n'.join(lines[start:end + 1])


@unittest.skipUnless(shutil.which('bash'), 'the launcher is bash')
class DeadInstances(unittest.TestCase):
    def setUp(self):
        self.runtime = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.runtime)
        self.base = self.runtime / 'quickshell'
        (self.base / 'by-pid').mkdir(parents=True)
        (self.base / 'by-id').mkdir()

    def instance(self, name, pid=None, age=120):
        path = self.base / 'by-id' / name
        path.mkdir()
        (path / 'log.qslog').write_bytes(b'x' * 16)
        then = time.time() - age
        os.utime(path, (then, then))
        if pid is not None:
            (self.base / 'by-pid' / str(pid)).symlink_to(path)
        return path

    def prune(self):
        script = function_text(LAUNCHER, 'prune_dead_instances') + '\nprune_dead_instances\n'
        subprocess.run(['bash', '-c', script], check=True,
                       env=dict(os.environ, XDG_RUNTIME_DIR=str(self.runtime)))

    def test_only_the_directories_of_live_instances_and_new_ones_stay(self):
        dead_pid = 2 ** 22 + 12345  # above any pid_max: never a live process
        live = self.instance('live', pid=os.getpid())
        dead = self.instance('dead', pid=dead_pid)
        unlinked = self.instance('unlinked')
        starting = self.instance('starting', age=0)
        self.prune()
        self.assertTrue(live.exists())
        self.assertTrue(starting.exists())
        self.assertFalse(dead.exists())
        self.assertFalse(unlinked.exists())
        self.assertFalse((self.base / 'by-pid' / str(dead_pid)).is_symlink())
        self.assertTrue((self.base / 'by-pid' / str(os.getpid())).is_symlink())

    def test_no_runtime_directory_yet_is_fine(self):
        shutil.rmtree(self.base)
        self.prune()
        self.assertFalse(self.base.exists())

    def test_the_shell_starts_after_the_prune_without_detailed_logs(self):
        text = LAUNCHER.read_text(encoding='utf-8')
        start = text.index('quickshell -n --no-detailed-logs -p')
        self.assertLess(text.index('  prune_dead_instances\n'), start)


class HungShell(unittest.TestCase):
    def test_a_shell_that_outlives_the_launchers_term_is_killed(self):
        text = RESTART.read_text(encoding='utf-8')
        usr1 = text.index('kill -USR1 "$launcher"')
        kill = text.index('kill -KILL "$old"', usr1)
        self.assertLess(kill, text.index('wait_ready\n  exit', usr1))


if __name__ == '__main__':
    unittest.main()
