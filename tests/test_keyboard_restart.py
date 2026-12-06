import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_keyboard_policy import compiled_binary, setUpModule  # noqa: F401

BINARY_REL = 'trials/wvkbd-mobintl-v0.20-font18-special15-state'


class LivePidTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix='omarchy-keyboard-pid-')))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.binary = self.tmp / BINARY_REL
        self.binary.parent.mkdir(parents=True)
        shutil.copy(shutil.which('sleep'), self.binary)
        self.env = dict(os.environ, OMARCHY_PATH=str(self.tmp),
                        XDG_RUNTIME_DIR=str(self.tmp))
        self.proc = None
        self.addCleanup(self.stop)

    def stop(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()

    def use_symlinked_omarchy_path(self):
        root = self.tmp / 'root'
        (root).mkdir()
        (root / 'trials').symlink_to(self.tmp / 'trials')
        self.env['OMARCHY_PATH'] = str(root)

    def start(self, binary):
        self.proc = subprocess.Popen([str(binary), '60'])
        (self.tmp / 'omarchy-keyboard.pid').write_text(f'{self.proc.pid}\n')

    def live(self):
        return subprocess.run([str(compiled_binary()), '--test-live-pid'],
                              env=self.env).returncode == 0

    def test_running_keyboard_is_live(self):
        self.start(self.binary)
        self.assertTrue(self.live())

    def test_keyboard_whose_binary_was_replaced_is_still_live(self):
        # pacman replaces the file: the old process now runs "<path> (deleted)".
        self.start(self.binary)
        self.binary.unlink()
        self.assertTrue(os.readlink(f'/proc/{self.proc.pid}/exe').endswith('(deleted)'))
        self.assertTrue(self.live())

    def test_binary_reached_through_symlinked_directory_is_live(self):
        self.use_symlinked_omarchy_path()
        self.start(self.binary)
        self.assertTrue(self.live())

    def test_replaced_binary_through_symlinked_directory_is_live(self):
        self.use_symlinked_omarchy_path()
        self.start(self.binary)
        self.binary.unlink()
        self.assertTrue(self.live())

    def test_other_process_with_reused_pid_is_not_live(self):
        other = self.tmp / 'other'
        shutil.copy(shutil.which('sleep'), other)
        self.start(other)
        self.assertFalse(self.live())

    def test_dead_pid_is_not_live(self):
        self.start(self.binary)
        self.stop()
        self.proc = None
        self.assertFalse(self.live())


if __name__ == '__main__':
    unittest.main()
