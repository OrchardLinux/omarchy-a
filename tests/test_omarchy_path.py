import re
import shutil
import subprocess
import unittest

from package_tree import PROJECT, mode, tree, upstream


PROFILE = 'etc/profile.d/omarchy.sh'
# Direct source and dot commands with a literal path below OMARCHY_PATH.
INSTALL_SOURCE = re.compile(
    r'(?:^|[ \t;&|])(?:source|\.)[ \t]+"?\$(?:OMARCHY_PATH|\{OMARCHY_PATH\})'
    r'/(install/[\w./-]+)')

# Known gaps at the real upstream pin, by command and path. This test exercises
# their stand-ins in package_tree.py; it does not read the upstream checkout.
MISSING_INSTALL_SOURCES = {
    # Update > Channel is still in the menu. pacman.sh must stay out: it
    # overwrites the tablet's pacman.conf with upstream's channel templates.
    ('omarchy-channel-set', 'install/helpers/pacman.sh'),
    # These other pacman commands are outside the tablet's update flow.
    ('omarchy-apply-pacman', 'install/helpers/pacman.sh'),
    ('omarchy-refresh-pacman', 'install/helpers/pacman.sh'),
    ('omarchy-reinstall-pkgs', 'install/helpers/pacman.sh'),
    # Upstream's Update > Password runs it; the tablet's runs passwd instead,
    # as it does not ship upstream's LUKS provisioning helper.
    ('omarchy-drive-password', 'install/provisioning/luks-rekey.sh'),
    # Upstream's owner setup runs in its installer, not on the tablet.
    ('omarchy-provision-owner', 'install/provisioning/luks-rekey.sh'),
    ('omarchy-provision-owner', 'install/provisioning/setup-form.sh'),
    ('omarchy-provision-owner', 'install/provisioning/console-font.sh'),
    ('omarchy-provision-owner', 'install/provisioning/kmscon.sh'),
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
                                env=env, capture_output=True, text=True, timeout=5)
                            self.assertEqual(result.returncode, 0, result.stderr)
                            self.assertEqual(result.stdout, expected)

    def test_desktop_imports_omarchy_path_into_the_user_manager(self):
        session = (tree() / 'usr/libexec/arch-ipad-login-session').read_text()
        imports = re.findall(r'^systemctl --user import-environment (.+)$', session, re.MULTILINE)
        self.assertIn('OMARCHY_PATH', ' '.join(imports).split())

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


if __name__ == '__main__':
    unittest.main()
