"""omarchy-capture-region on labwc: the whole screen, in slurp's format."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

COMMAND = Path(__file__).resolve().parents[1] / 'desktop/shell/bin/omarchy-capture-region'
SCREEN = ('[{"name":"DSI-1","enabled":true,"modes":[{"width":1536,"height":2048,"current":true}],'
          '"position":{"x":0,"y":0},"transform":"90","scale":2.0}]')


@unittest.skipUnless(shutil.which('bash') and shutil.which('jq'), 'needs bash and jq')
class CaptureRegion(unittest.TestCase):
    def run_with(self, outputs, *args):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'wlr-randr'
            fake.write_text(f"#!/bin/bash\ncat <<'J'\n{outputs}\nJ\n")
            fake.chmod(0o755)
            env = dict(os.environ, PATH=f'{tmp}:{os.environ["PATH"]}', WAYLAND_DISPLAY='wayland-0')
            return subprocess.run(['bash', str(COMMAND), *args], env=env, capture_output=True, text=True)

    def test_every_mode_takes_the_turned_screen_in_logical_pixels(self):
        code = [line for line in COMMAND.read_text().splitlines() if not line.lstrip().startswith('#')]
        self.assertFalse([line for line in code if 'hyprctl' in line])
        for mode in ('region', 'windows', 'smart', 'fullscreen'):
            self.assertEqual(self.run_with(SCREEN, mode).stdout, '0,0 1024x768\n')
        self.assertEqual(self.run_with(SCREEN, 'smart', '--match-monitor').stdout, 'monitor:DSI-1\n')
        # No freeze is started: its PID line is empty.
        self.assertEqual(self.run_with(SCREEN, 'region', '--keep-freeze').stdout, '\n0,0 1024x768\n')

    def test_without_a_screen_it_fails(self):
        self.assertEqual(self.run_with('[]').returncode, 1)


if __name__ == '__main__':
    unittest.main()
