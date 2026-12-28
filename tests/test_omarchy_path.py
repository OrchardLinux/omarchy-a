import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from package_tree import PROJECT, mode, tree, upstream


PROFILE = 'etc/profile.d/omarchy.sh'
# Direct source and dot commands with a literal path below OMARCHY_PATH.
INSTALL_SOURCE = re.compile(
    r'(?:^|[ \t;&|])(?:source|\.)[ \t]+"?\$(?:OMARCHY_PATH|\{OMARCHY_PATH\})'
    r'/(install/[\w./-]+)')

# Known gaps at the real upstream pin, by command and path. This test exercises
# their stand-ins in package_tree.py; it does not read the upstream checkout.
MISSING_INSTALL_SOURCES = {
    # Update > Password > Drive Encryption is still in the menu, but the
    # tablet does not ship upstream's LUKS provisioning helper.
    ('omarchy-drive-password', 'install/provisioning/luks-rekey.sh'),
    # Upstream's owner setup runs in its installer, not on the tablet.
    ('omarchy-provision-owner', 'install/provisioning/luks-rekey.sh'),
    ('omarchy-provision-owner', 'install/provisioning/setup-form.sh'),
    ('omarchy-provision-owner', 'install/provisioning/console-font.sh'),
    ('omarchy-provision-owner', 'install/provisioning/oem.sh'),
    ('omarchy-provision-owner', 'install/provisioning/progress-icon.sh'),
}


@unittest.skipUnless(shutil.which('bash') and shutil.which('jq'), 'bash and jq run desktop/install-tree')
class OmarchyPath(unittest.TestCase):
    def test_login_profile_ships_with_mode_644(self):
        self.assertEqual(mode(tree() / PROFILE), 0o644)

    def test_login_profile_exports_the_default_and_keeps_an_existing_value(self):
        for name in ('/bin/sh', 'bash', 'dash', 'zsh'):
            with self.subTest(shell=name):
                shell = shutil.which(name)
                if shell is None:
                    self.skipTest(f'{name} is unavailable')
                for options in ([], ['-u']):
                    for env, expected in (({}, '/usr/share/omarchy'), ({'OMARCHY_PATH': '/x'}, '/x')):
                        with self.subTest(options=options, env=env):
                            # Read the value in a child shell to check it was exported.
                            result = subprocess.run(
                                [shell, *options, '-ec',
                                 '. "$1"; exec "$0" -uc \'printf "%s" "$OMARCHY_PATH"\'',
                                 shell, str(tree() / PROFILE)],
                                env={**env, 'HOME': '/tmp/tablet', 'PATH': '/usr/local/bin:/usr/bin'},
                                capture_output=True, text=True, timeout=5)
                            self.assertEqual(result.returncode, 0, result.stderr)
                            self.assertEqual(result.stdout, expected)

    def test_login_profile_adds_mise_and_user_tool_paths(self):
        home = '/tmp/tablet'
        with tempfile.TemporaryDirectory() as temporary:
            # The package's scripts use their installed absolute paths; point
            # the profile at this test's temporary package tree.
            profile = Path(temporary) / 'omarchy.sh'
            profile.write_text((tree() / PROFILE).read_text().replace(
                '/usr/share/omarchy', str(tree() / 'usr/share/omarchy')))
            result = subprocess.run(
                ['/bin/sh', '-ec', '. "$1"; printf "%s" "$PATH"', '/bin/sh', str(profile)],
                env={'HOME': home, 'PATH': '/usr/local/bin:/usr/bin'}, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
        mise = home + '/.local/share/mise'
        self.assertEqual(result.stdout,
                         mise + '/command-wrappers/bin:/usr/local/bin:/usr/bin:' + mise + '/shims:' + home + '/.local/bin')

    def test_desktop_sources_the_same_bootstrap_and_imports_path_into_the_user_manager(self):
        session = (tree() / 'usr/libexec/arch-ipad-login-session').read_text()
        self.assertLess(session.index('export PATH=/usr/local/bin:/usr/bin'),
                        session.index('. /usr/share/omarchy/default/bash/env-bootstrap'))
        self.assertLess(session.index('. /usr/share/omarchy/default/bash/env-bootstrap'),
                        session.index('OMARCHY_MIGRATE_LOCK_WAIT=0 timeout 120 omarchy-migrate'))
        imports = re.findall(r'^systemctl --user import-environment (.+)$', session, re.MULTILINE)
        imported = ' '.join(imports).split()
        if '"${_import_vars[@]}"' in imported:
            arr_entries = re.findall(r'_import_vars\+?=\(([^)]+)\)', session)
            imported.extend(' '.join(arr_entries).split())
        self.assertIn('OMARCHY_PATH', imported)
        self.assertIn('PATH', imported)

    def test_shipped_upstream_commands_have_the_install_files_they_source(self):
        omarchy = tree() / 'usr/share/omarchy'
        ports = PROJECT / 'desktop/shell/bin'
        sources = set()
        for original in (upstream() / 'bin').glob('omarchy-*'):
            command = omarchy / 'bin' / original.name
            if not command.is_file() or (ports / command.name).exists():
                continue
            for line in command.read_text().splitlines():
                if not line.lstrip().startswith('#'):
                    sources.update((command.name, path) for path in INSTALL_SOURCE.findall(line))

        self.assertIn(('omarchy-install-browser', 'install/helpers/browser-policy.sh'), sources)
        missing = {(command, path) for command, path in sources if not (omarchy / path).is_file()}
        self.assertSetEqual(missing, MISSING_INSTALL_SOURCES)

    def test_upstreams_pacman_commands_ship_as_omarchy_a_s_own(self):
        # Upstream's source install/helpers/pacman.sh, which stays out: it
        # overwrites the tablet's pacman.conf with upstream's channel templates.
        for name in ('omarchy-apply-pacman', 'omarchy-refresh-pacman', 'omarchy-reinstall-pkgs'):
            with self.subTest(command=name):
                self.assertEqual((tree() / 'usr/share/omarchy/bin' / name).read_text(),
                                 (PROJECT / 'desktop/shell/bin' / name).read_text())
        self.assertFalse((tree() / 'usr/share/omarchy/install/helpers/pacman.sh').exists())


if __name__ == '__main__':
    unittest.main()
