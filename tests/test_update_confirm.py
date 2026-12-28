"""omarchy-update-confirm links what's new to the notes of what the update installs, not to main's changelog."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'desktop/shell/bin/omarchy-update-confirm'


class UpdateConfirm(unittest.TestCase):
    def shown(self, channel):
        with tempfile.TemporaryDirectory() as directory:
            stubs = Path(directory)
            for name, body in {
                'gum': 'if [ "$1" = style ]; then shift; for a in "$@"; do case $a in --*|1|2|"1 2") ;; *) echo "$a";; esac; done; fi; exit 0',
                'omarchy-i18n': 'echo "$@"',
                'omarchy-channel-current': f'echo {channel}' if channel else 'exit 1',
            }.items():
                (stubs / name).write_text('#!/bin/sh\n' + body + '\n')
                (stubs / name).chmod(0o755)
            env = {**os.environ, 'PATH': f'{stubs}:{os.environ["PATH"]}'}
            result = subprocess.run(['bash', str(SCRIPT)], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return [line for line in result.stdout.splitlines() if line.startswith('update.whatsNew')]

    def test_stable_links_the_newest_release(self):
        self.assertEqual(self.shown('stable'), ['update.whatsNew https://github.com/OrchardLinux/omarchy-a/releases/latest'])

    def test_edge_links_the_newest_dev_build(self):
        self.assertEqual(self.shown('edge'), ['update.whatsNew https://github.com/OrchardLinux/omarchy-a/releases/tag/dev'])

    def test_an_unknown_channel_links_the_newest_release(self):
        self.assertEqual(self.shown(None), ['update.whatsNew https://github.com/OrchardLinux/omarchy-a/releases/latest'])

    def test_the_dev_pointer_carries_the_newest_dev_builds_notes(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        dev = workflow[workflow.index('\n  dev:\n'):]
        self.assertIn('source/ci/dev-notes', dev)
        self.assertIn('cat new.md', dev[dev.index('pointer-notes.md') - 400:])


if __name__ == '__main__':
    unittest.main()
