"""Upstream's `omarchy sudo passwordless` on the tablet (#551): the command, the
files it checks before it grants sudo for a time, its route and the password
prompt of the package helpers."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from package_tree import PASSWORDLESS_HOOK, PASSWORDLESS_TMPFILES, mode, tree, upstream

PROJECT = Path(__file__).resolve().parents[1]
SHELL_BIN = PROJECT / 'desktop/shell/bin'


@unittest.skipUnless(shutil.which('bash') and shutil.which('jq'), 'bash and jq run desktop/install-tree')
class Package(unittest.TestCase):
    def setUp(self):
        self.root = tree()
        self.command = self.root / 'usr/share/omarchy/bin/omarchy-sudo-passwordless'

    def test_the_command_ships_on_path(self):
        held = (PROJECT / 'desktop/upstream-commands-held').read_text()
        self.assertNotIn('omarchy-sudo-passwordless', held)
        self.assertEqual(mode(self.command), 0o755)
        self.assertEqual(os.readlink(self.root / 'usr/bin/omarchy-sudo-passwordless'),
                         '/usr/share/omarchy/bin/omarchy-sudo-passwordless')
        # The bar's indicator and Setup > Security's entry run it by name.
        menu = (self.root / 'usr/share/omarchy/default/omarchy/omarchy-menu.jsonc').read_text()
        self.assertIn('"action":"omarchy-launch-floating-terminal-with-presentation omarchy-sudo-passwordless"', menu)

    def test_the_hook_revokes_timed_grants_before_omarchy_a_changes(self):
        hook = self.root / 'usr/share/libalpm/hooks/05-omarchy-passwordless-revoke.hook'
        self.assertEqual(hook.read_text(), PASSWORDLESS_HOOK)
        self.assertEqual(mode(hook), 0o644)

    def test_the_command_finds_the_hook_it_checks(self):
        # Timed grants are refused unless the installed hook is the one the
        # command names, word for word: upstream's names omarchy-settings.
        expected = re.search(r"\[\[ \$hook == '(.*?)' \]\]", self.command.read_text(), re.S).group(1)
        installed = (self.root / 'usr/share/libalpm/hooks/05-omarchy-passwordless-revoke.hook').read_text()
        self.assertEqual(expected, installed.rstrip('\n'))
        self.assertNotIn('omarchy-settings', self.command.read_text())

    def test_boot_removes_the_timed_grants_left(self):
        conf = self.root / 'etc/tmpfiles.d/omarchy-nopasswd-sudo.conf'
        self.assertEqual(conf.read_text(), PASSWORDLESS_TMPFILES)
        self.assertEqual(conf.read_bytes(), (upstream() / 'etc/tmpfiles.d/omarchy-nopasswd-sudo.conf').read_bytes())
        self.assertEqual(mode(conf), 0o644)

    def test_a_grant_sorts_after_the_tablets_own_rule(self):
        # sudo takes the last rule that matches, in the order of the file names:
        # a grant named before 90-tablet would ask for the password (#551).
        for name in ('99-omarchy-nopasswd-1000', '99-omarchy-permanent-nopasswd-1000'):
            self.assertGreater(name, '90-tablet')
        self.assertEqual(sorted(p.name for p in (self.root / 'etc/sudoers.d').iterdir()),
                         ['90-tablet', 'omarchy-tzupdate'])

    def test_an_upstream_with_other_package_names_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            import package_tree
            build, source, wheel = package_tree.inputs(base)
            hook = source / 'default/libalpm/hooks/05-omarchy-passwordless-revoke.hook'
            hook.write_text(hook.read_text().replace('Target = omarchy-settings-dev\n', ''))
            result = subprocess.run(['bash', str(package_tree.INSTALL), str(base / 'root'), str(build), str(source)],
                                    capture_output=True, text=True, timeout=120)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('omarchy-settings and omarchy-settings-dev', result.stderr)


@unittest.skipUnless(shutil.which('bash'), 'the commands are bash')
class Commands(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / 'bin'
        self.bin.mkdir()
        self.calls = self.tmp / 'calls'

    def fake(self, name):
        path = self.bin / name
        path.write_text(f'#!/bin/sh\necho "{name}" "$@" >> "{self.calls}"\n')
        path.chmod(0o755)

    def run_bash(self, *argv):
        return subprocess.run(['bash', *argv], capture_output=True, text=True, timeout=10,
                              env={**os.environ, 'PATH': f'{self.bin}:{SHELL_BIN}:{os.environ["PATH"]}'})

    def test_omarchy_sudo_passwordless_runs_the_command(self):
        self.fake('omarchy-sudo-passwordless')
        for args in ((), ('15',), ('permanent',), ('--disable',)):
            with self.subTest(args=args):
                self.calls.write_text('')
                result = self.run_bash(str(SHELL_BIN / 'omarchy'), 'sudo', 'passwordless', *args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.calls.read_text(), ' '.join(('omarchy-sudo-passwordless', *args)) + '\n')

    def test_the_rest_of_the_sudo_group_is_not_routed(self):
        self.fake('omarchy-sudo-docker')
        result = self.run_bash(str(SHELL_BIN / 'omarchy'), 'sudo', 'docker')
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.calls.exists())

    def test_the_package_helpers_ask_no_password_with_passwordless_sudo_on(self):
        # sudo -v asks for it under the default verifypw=all even with a
        # NOPASSWD grant; running a command does not (#551).
        self.fake('sudo')
        result = self.run_bash('-c', f'source "{SHELL_BIN}/omarchy-sudo-keepalive"; echo sourced')
        self.assertEqual(result.stdout, 'sourced\n', result.stderr)
        calls = self.calls.read_text().splitlines()
        self.assertEqual(calls[0], 'sudo true')
        self.assertNotIn('sudo -v', calls)


if __name__ == '__main__':
    unittest.main()
