"""Upstream's pacman commands with Omarchy A's implementations (#246): omarchy-apply-pacman,
omarchy-refresh-pacman and omarchy-reinstall-pkgs set the channel's repositories as
omarchy-channel-set does, never upstream's templates."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_channel import BIN, CONF, EDGE_CONF, LIB, NIGHTLY_CONF, REPOSITORY, fake_bin

APPLY = BIN / 'omarchy-apply-pacman'
REFRESH = BIN / 'omarchy-refresh-pacman'
REINSTALL = BIN / 'omarchy-reinstall-pkgs'
UPDATE = BIN / 'omarchy-update-pacman'
PKG_ADD, PKG_AUR_ADD = BIN / 'omarchy-pkg-add', BIN / 'omarchy-pkg-aur-add'
PKG_INSTALL, PKG_AUR_INSTALL = BIN / 'omarchy-pkg-install', BIN / 'omarchy-pkg-aur-install'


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
        proc = self.root / 'proc'
        (proc / 'self').mkdir(parents=True)
        self.proc_score = proc / 'self/oom_score_adj'
        self.proc_score.write_text('200\n')
        self.env = {**os.environ, 'PATH': f'{bin}:{BIN}:{os.environ["PATH"]}', 'OMARCHY_PACMAN_CONF': str(self.conf),
                    'OMARCHY_CHANNEL_REPOSITORY': str(REPOSITORY), 'INSTALLED': 'omarchy-a',
                    # No platform layer: the kernel is test_channel's.
                    'OMARCHY_PLATFORM_LAYER': str(self.root / 'none'), 'OMARCHY_CHANNEL_STATE': str(self.root / 'state'),
                    'OMARCHY_PACMAN_KEYRING': str(bin / 'pacman-keyring'),
                    'OMARCHY_PACMAN_MEMORY': str(LIB / 'pacman-memory'),
                    'OMARCHY_PACMAN_MEMORY_PROC': str(proc)}

    def run_command(self, script, *args, **env):
        self.calls.write_text('')
        result = subprocess.run(['sh', str(script), *args], env={**self.env, **env},
                                capture_output=True, text=True, timeout=30)
        return result.returncode, [c for c in self.calls.read_text().splitlines()
                                   if not c.startswith(('pacman -Qq', 'pacman -Si', 'sudo env', 'sudo cp', 'sudo rm', 'keyring '))
                                   and 'pacman-keyring' not in c], result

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

    def run_bash(self, script, *args, **env):
        self.calls.write_text('')
        result = subprocess.run(['bash', str(script), *args], env={**self.env, **env},
                                capture_output=True, text=True, timeout=30)
        return result, self.calls.read_text().splitlines()

    def test_the_update_transaction_waits_for_the_keyring(self):
        # omarchy-update, Reinstall, the channel switch: every update's pacman goes through omarchy-update-pacman.
        # Where systemd runs (a Linux host), pacman goes into a scope of PID 1's: here it runs as it is.
        bin_dir = Path(self.env['OMARCHY_PACMAN_KEYRING']).parent
        for tool in ('systemd-run', 'systemd-inhibit'):
            stub = bin_dir / tool
            stub.write_text('#!/bin/sh\nwhile [ "${1#-}" != "$1" ]; do [ "$1" = -- ] && { shift; break; }; shift; done\nexec "$@"\n')
            stub.chmod(0o755)
        result, calls = self.run_bash(UPDATE, '-Syu', '--noconfirm')
        self.assertEqual(result.returncode, 0, result.stderr)
        keyring = self.env['OMARCHY_PACMAN_KEYRING']
        expected_keyring = ['keyring ready'] if os.geteuid() == 0 else [f'sudo {keyring} ready', 'keyring ready']
        self.assertEqual(calls[:len(expected_keyring)], expected_keyring)
        self.assertEqual(calls[-1], 'pacman -Syu --noconfirm')
        self.assertEqual(self.proc_score.read_text().strip(), '-500')
        # Not set up and not to be set up: no pacman.
        Path(keyring).write_text('#!/bin/sh\nexit 1\n')
        result, calls = self.run_bash(UPDATE, '-Syu')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse([c for c in calls if c.startswith('pacman')])

    def test_installs_from_the_menu_wait_for_the_keyring(self):
        # Install > Package / AUR, Update Firmware and every app the menu installs (omarchy-pkg-add, omarchy-pkg-aur-add).
        bin = Path(self.env['OMARCHY_PACMAN_KEYRING']).parent
        for name, body in (('omarchy-pkg-missing', 'exit 0'), ('yay', f'echo "yay $*" >> "{self.calls}"'),
                           ('fzf', 'echo fwupd'), ('omarchy-show-done', ':'), ('omarchy-sudo-keepalive', ':'),
                           ('xargs', 'read -r words; exec "$@" $words'), ('updatedb', ':')):
            (bin / name).write_text(f'#!/bin/sh\n{body}\n')
            (bin / name).chmod(0o755)
        keyring = self.env['OMARCHY_PACMAN_KEYRING']
        for script, installer in ((PKG_ADD, 'pacman -S'), (PKG_AUR_ADD, 'yay -S'),
                                  (PKG_INSTALL, 'pacman -S'), (PKG_AUR_INSTALL, 'yay -S')):
            with self.subTest(script=script.name):
                result, calls = self.run_bash(script, 'fwupd')
                self.assertEqual(result.returncode, 0, result.stderr)
                # As root (omarchy-pkg-add run by root) without sudo; the rest through sudo.
                self.assertIn(f'sudo {keyring} ready', calls if os.geteuid() or script != PKG_ADD else [f'sudo {keyring} ready'])
                calls = [c for c in calls if not c.startswith(('pacman -Q', 'pacman -Sl', 'yay -Sl', 'sudo '))]
                self.assertEqual(calls[0], 'keyring ready')
                self.assertTrue(calls[1].startswith(installer), calls)
                text = script.read_text()
                self.assertIn("# Upstream Omarchy's (at desktop/upstream.lock's pin), except", text)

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
