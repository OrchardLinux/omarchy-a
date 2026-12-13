"""Upstream's pacman commands with Omarchy A's implementations (#246): omarchy-apply-pacman,
omarchy-refresh-pacman and omarchy-reinstall-pkgs set the channel's repositories as
omarchy-channel-set does, never upstream's templates."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_channel import BIN, CONF, EDGE_CONF, NIGHTLY_CONF, REPOSITORY, fake_bin

APPLY = BIN / 'omarchy-apply-pacman'
REFRESH = BIN / 'omarchy-refresh-pacman'
REINSTALL = BIN / 'omarchy-reinstall-pkgs'


class PacmanCommands(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'target/etc').mkdir(parents=True)
        self.conf, self.calls = self.root / 'target/etc/pacman.conf', self.root / 'calls'
        self.conf.write_text(CONF)
        bin = fake_bin(self.root, self.calls)
        (bin / 'omarchy-hook').write_text(f'#!/bin/sh\necho "hook $*" >> "{self.calls}"\n')
        (bin / 'omarchy-hook').chmod(0o755)
        self.env = {**os.environ, 'PATH': f'{bin}:{BIN}:{os.environ["PATH"]}', 'OMARCHY_PACMAN_CONF': str(self.conf),
                    'OMARCHY_CHANNEL_REPOSITORY': str(REPOSITORY), 'INSTALLED': 'omarchy-a',
                    # No platform layer: the kernel is test_channel's.
                    'OMARCHY_PLATFORM_LAYER': str(self.root / 'none'), 'OMARCHY_CHANNEL_STATE': str(self.root / 'state')}

    def run_command(self, script, *args, **env):
        self.calls.write_text('')
        result = subprocess.run(['sh', str(script), *args], env={**self.env, **env},
                                capture_output=True, text=True, timeout=30)
        return result.returncode, [c for c in self.calls.read_text().splitlines()
                                   if not c.startswith(('pacman -Qq', 'pacman -Si', 'sudo env', 'sudo cp', 'sudo rm'))], result

    def test_apply_sets_the_channel_in_a_target_and_keeps_a_backup(self):
        code, calls, result = self.run_command(APPLY, 'edge', str(self.root / 'target'))
        self.assertEqual(code, 0, result.stderr)
        self.assertEqual((self.conf.read_text(), calls), (EDGE_CONF, []))
        self.assertEqual((self.root / 'target/etc/pacman.conf.bak').read_text(), CONF)
        self.conf.write_text(NIGHTLY_CONF)
        self.assertEqual(self.run_command(APPLY, 'stable', str(self.root / 'target'))[0], 0)
        self.assertEqual(self.conf.read_text(), CONF)

    def test_apply_renders_without_changing_the_target(self):
        out = self.root / 'out'
        out.mkdir()
        code, _, result = self.run_command(APPLY, '--render', 'edge', str(out), str(self.root / 'target'))
        self.assertEqual(code, 0, result.stderr)
        self.assertEqual(((out / 'pacman.conf').read_text(), self.conf.read_text()), (EDGE_CONF, CONF))

    def test_apply_refuses_other_channels_and_a_target_without_orchard(self):
        for args in (('rc', str(self.root / 'target')), (), ('edge', 'a', 'b'), ('--render', 'edge')):
            with self.subTest(args=args):
                self.assertEqual(self.run_command(APPLY, *args)[0], 1)
        self.conf.write_text(CONF.replace('[orchard]', '[other]'))
        self.assertNotEqual(self.run_command(APPLY, 'edge', str(self.root / 'target'))[0], 0)
        self.assertEqual(self.conf.read_text(), CONF.replace('[orchard]', '[other]'))
        self.assertFalse((self.root / 'target/etc/pacman.conf.bak').exists())

    def test_refresh_restores_the_current_channel_then_moves_every_package_to_its_repository(self):
        self.conf.write_text(CONF)
        code, calls, result = self.run_command(REFRESH, INSTALLED='omarchy-a-dev omaweb-dev')
        self.assertEqual(code, 0, result.stderr)
        self.assertEqual(self.conf.read_text(), EDGE_CONF)
        self.assertEqual(calls, ['pacman -Sy', 'pacman -S --needed --noconfirm --ask 4 omarchy-a-dev omaweb-dev',
                                 'hook pre-refresh-pacman', 'update -Syyuu --noconfirm'])
        self.conf.write_text(NIGHTLY_CONF)
        code, calls, _ = self.run_command(REFRESH)
        self.assertEqual((code, self.conf.read_text()), (0, CONF))
        self.assertEqual(calls, ['pacman -Sy', 'hook pre-refresh-pacman', 'update -Syyuu --noconfirm'])
        # Restoring stable is not the owner choosing it: the move to edge still comes.
        self.assertFalse((self.root / 'state/channel-stable.chosen').exists())

    def test_refresh_takes_a_named_channel_and_refuses_others_before_any_change(self):
        code, _, _ = self.run_command(REFRESH, 'edge')
        self.assertEqual((code, self.conf.read_text()), (0, EDGE_CONF))
        self.conf.write_text(CONF)
        for args in (('rc',), ('dev',), ('nightly',), ('edge', 'stable')):
            with self.subTest(args=args):
                code, calls, _ = self.run_command(REFRESH, *args)
                self.assertNotEqual(code, 0)
                self.assertEqual((calls, self.conf.read_text()), ([], CONF))

    def test_reinstall_keeps_the_channel_and_reinstalls_its_omarchy_a(self):
        code, calls, result = self.run_command(REINSTALL)
        self.assertEqual(code, 0, result.stderr)
        self.assertEqual(self.conf.read_text(), CONF)
        self.assertEqual(calls, ['pacman -Sy', 'hook pre-refresh-pacman', 'update -Syyuu --noconfirm',
                                 'update -S --noconfirm omarchy-a'])
        code, calls, _ = self.run_command(REINSTALL, INSTALLED='omarchy-a-dev')
        self.assertEqual((code, self.conf.read_text()), (0, EDGE_CONF))
        self.assertEqual(calls[-1], 'update -S --noconfirm omarchy-a-dev')

    def test_commands_of_upstreams_kind(self):
        for script in (APPLY, REFRESH, REINSTALL):
            text = script.read_text()
            self.assertTrue(os.access(script, os.X_OK), script)
            self.assertTrue(text.startswith('#!/bin/sh\n'))
            self.assertRegex(text, r'(?m)^# omarchy:summary=')
            self.assertRegex(text, r'(?m)^# omarchy:requires-sudo=true$')
            self.assertNotRegex(text, r'(?m)^[^#]*install/helpers/pacman\.sh')


if __name__ == '__main__':
    unittest.main()
