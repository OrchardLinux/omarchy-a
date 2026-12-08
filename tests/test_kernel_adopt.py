"""Tablets whose kernel was copied in as loose files get orchard's kernel package back."""
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'system/overlay/usr/lib/omarchy-a/kernel-adopt'
INSTALL = PROJECT / 'system/overlay/usr/lib/omarchy-a/package-install'
UNIT = PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-kernel-adopt.service'


class KernelAdopt(unittest.TestCase):
    def run_script(self, owned, layer='{"platform": "apple-16k", "architecture": "arm64"}'):
        """kernel-adopt with pacman faked: what pacman was asked to do."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            script = SCRIPT.read_text().replace('/usr/lib/orchard/platform.json', str(tmp / 'platform.json'))
            script = script.replace('/var/lib/pacman/db.lck', str(tmp / 'db.lck'))
            (tmp / 'adopt').write_text(script)
            if layer is not None:
                (tmp / 'platform.json').write_text(layer)
            bin_dir = tmp / 'bin'
            bin_dir.mkdir()
            pacman = bin_dir / 'pacman'
            pacman.write_text(f'#!/bin/sh\necho "$@" >> {tmp}/asked\n[ "$1" = -Qqo ] && exit {0 if owned else 1}\nexit 0\n')
            pacman.chmod(0o755)
            env = dict(os.environ, PATH=f'{bin_dir}:{os.environ["PATH"]}')
            subprocess.run(['bash', str(tmp / 'adopt')], check=True, env=env, capture_output=True, timeout=30)
            asked = tmp / 'asked'
            return asked.read_text().splitlines() if asked.exists() else []

    def test_loose_kernel_files_get_the_dev_kernel_package(self):
        asked = self.run_script(owned=False)
        self.assertEqual(asked[-1], "-S --noconfirm --needed --overwrite /usr/* linux-orchard-dev-apple-16k")

    def test_a_kernel_a_package_owns_is_left_alone(self):
        self.assertEqual(self.run_script(owned=True)[-1].split()[0], '-Qqo')

    def test_no_layer_no_platform_nothing_happens(self):
        self.assertEqual(self.run_script(owned=False, layer=None), [])
        self.assertEqual([a for a in self.run_script(owned=False, layer='{}') if a.startswith('-S')], [])

    def test_every_update_starts_it_after_the_transaction(self):
        text = INSTALL.read_text()
        self.assertIn('systemctl --no-block start omarchy-kernel-adopt.service', text)
        body = text[text.index('post_upgrade() {'):]
        self.assertIn('adopt_kernel', body[:body.index('\n}')])
        self.assertTrue(SCRIPT.stat().st_mode & stat.S_IXUSR)
        self.assertIn('ExecStart=/usr/lib/omarchy-a/kernel-adopt', UNIT.read_text())
        self.assertIn('usr/lib/omarchy-a/kernel-adopt)', (PROJECT / 'desktop/install-tree').read_text())


if __name__ == '__main__':
    unittest.main()
