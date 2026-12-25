"""omarchy-shell called from outside the session (omarchy-powerd, SSH) asks the
display that has a shell, not a second compositor's."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / 'desktop/shell/bin/omarchy-shell'


@unittest.skipUnless(shutil.which('bash') and shutil.which('timeout'), 'needs bash and timeout')
class ShellDisplay(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / 'run').mkdir()
        (self.tmp / 'omarchy/shell').mkdir(parents=True)
        (self.tmp / 'omarchy/shell/shell.qml').touch()
        (self.tmp / 'bin').mkdir()
        qs = self.tmp / 'bin/qs'
        qs.write_text('#!/bin/sh\necho "$WAYLAND_DISPLAY"\n')
        qs.chmod(0o755)

    def listen(self, name, modified):
        path = self.tmp / 'run' / name
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(str(path))
        os.utime(path, (modified, modified))

    def asked(self, **extra):
        env = {'PATH': f"{self.tmp / 'bin'}:{os.environ['PATH']}", 'HOME': str(self.tmp),
               'XDG_RUNTIME_DIR': str(self.tmp / 'run'), 'OMARCHY_PATH': str(self.tmp / 'omarchy')}
        run = subprocess.run(['bash', str(SHELL), 'lock', 'lock'], env=env | extra,
                             capture_output=True, text=True, timeout=30, check=True)
        return run.stdout.strip()

    def test_a_newer_display_without_a_shell_is_not_asked(self):
        self.listen('wayland-0', 1000)
        self.listen('omarchy-shell-display-wayland-0.sock', 1001)
        self.listen('wayland-1', 2000)
        self.assertEqual(self.asked(), 'wayland-0')

    def test_the_newest_of_two_displays_with_shells(self):
        for number, modified in ((0, 2000), (1, 1000)):
            self.listen(f'wayland-{number}', modified)
            self.listen(f'omarchy-shell-display-wayland-{number}.sock', modified)
        self.assertEqual(self.asked(), 'wayland-0')

    def test_the_newest_display_while_no_shell_has_its_socket(self):
        self.listen('wayland-0', 1000)
        self.listen('wayland-1', 2000)
        self.assertEqual(self.asked(), 'wayland-1')

    def test_the_callers_own_display_is_kept(self):
        self.listen('wayland-0', 1000)
        self.listen('omarchy-shell-display-wayland-0.sock', 1001)
        self.listen('wayland-1', 2000)
        self.assertEqual(self.asked(WAYLAND_DISPLAY='wayland-1'), 'wayland-1')


if __name__ == '__main__':
    unittest.main()
