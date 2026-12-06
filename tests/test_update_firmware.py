"""Update Firmware: "nothing to update" is not a failure (#252)."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'desktop/shell/bin/omarchy-update-firmware'


class UpdateFirmware(unittest.TestCase):
    def run_with(self, update_status, refresh_status=0):
        with tempfile.TemporaryDirectory() as stubs:
            calls = Path(stubs) / 'calls'
            for name, body in {
                'omarchy-cmd-missing': 'exit 1\n',
                'sudo': 'exec "$@"\n',
                'fwupdmgr': f'echo "fwupdmgr $*" >> {calls}\n'
                            f'[ "$1" = refresh ] && exit {refresh_status}\n'
                            f'exit {update_status}\n',
            }.items():
                stub = Path(stubs) / name
                stub.write_text('#!/bin/bash\n' + body)
                stub.chmod(0o755)
            env = dict(os.environ, PATH=f'{stubs}:{os.environ["PATH"]}')
            result = subprocess.run(['bash', str(SCRIPT)], env=env, capture_output=True, text=True)
            return result.returncode, calls.read_text().splitlines()

    def test_nothing_to_update_ends_well(self):
        status, calls = self.run_with(update_status=2)
        self.assertEqual(status, 0)
        self.assertEqual(calls, ['fwupdmgr refresh --force', 'fwupdmgr update'])

    def test_an_update_that_fails_still_fails(self):
        self.assertEqual(self.run_with(update_status=1)[0], 1)

    def test_an_update_that_works_ends_well(self):
        self.assertEqual(self.run_with(update_status=0)[0], 0)

    def test_a_failed_refresh_stops_before_the_update(self):
        status, calls = self.run_with(update_status=0, refresh_status=1)
        self.assertEqual(status, 1)
        self.assertEqual(calls, ['fwupdmgr refresh --force'])


if __name__ == '__main__':
    unittest.main()
