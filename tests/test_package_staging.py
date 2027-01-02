"""The package's layout (desktop/install-tree): the login, the Omarchy tree, the user's defaults."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from package_tree import INSTALL, PROJECT, inputs, mode, tree

HERE = PROJECT / 'desktop'


@unittest.skipUnless(shutil.which('bash'), 'bash runs desktop/install-tree')
class PackageStagingTests(unittest.TestCase):
    def test_cs42l75_filter_and_session_helper_ship_together(self):
        root = tree()
        self.assertEqual(mode(root / 'usr/lib/omarchy-a/cs42l75-microphone.so'), 0o644)
        self.assertEqual(mode(root / 'usr/libexec/omarchy-cs42l75-microphones'), 0o755)
        unit = root / 'usr/lib/systemd/user/wireplumber.service.d/64-cs42l75-microphones.conf'
        self.assertIn('ExecStartPre=-/usr/libexec/omarchy-cs42l75-microphones', unit.read_text())

    def test_xr_haptics_session_files(self):
        target = tree()
        units = target / 'usr/lib/systemd/user'
        link = units / 'wireplumber.service.wants/xr-hapticsd.service'
        # Resolved on both sides: on macOS the temporary directory is reached through a link (/var -> /private/var).
        self.assertEqual(link.resolve(strict=True), (units / 'xr-hapticsd.service').resolve(strict=True))
        self.assertEqual(mode(target / 'usr/libexec/xr-hapticsd'), 0o755)
        self.assertEqual(mode(target / 'usr/libexec/xr-haptics-present'), 0o755)
        self.assertTrue((target / 'usr/share/feedbackd/themes/apple,t8020.json').is_file())
        self.assertTrue((target / 'usr/share/feedbackd/themes/apple,n66.json').is_file())
        self.assertTrue((target / 'usr/share/xr-hapticsd/apple,n66.conf').is_file())
        self.assertTrue((target / 'usr/share/feedbackd/themes/apple,n66m.json').is_file())
        self.assertTrue((target / 'usr/share/xr-hapticsd/apple,n66m.conf').is_file())
        self.assertTrue((target / 'usr/share/xr-hapticsd/apple,d111.conf').is_file())
        self.assertTrue((target / 'usr/share/xr-hapticsd/apple,d10.conf').is_file())
        self.assertTrue((target / 'usr/lib/udev/rules.d/71-xr-haptics.rules').is_file())

    def test_modes_whatever_the_umask(self):
        target = tree()
        skel = target / 'etc/skel'
        for directory in [target, *target.rglob('*')]:
            if not directory.is_symlink() and directory.is_dir():
                expected = 0o700 if directory.is_relative_to(skel) and directory != skel else 0o755
                self.assertEqual(mode(directory), expected, directory)
        # The package writes into no home: the tablet user's defaults are /etc/skel's.
        self.assertFalse((target / 'home').exists())

    def test_omarchy_version_is_the_release_the_pin_belongs_to(self):
        # Omafox needs `omarchy version` to read Quattro (4) or newer; it is
        # recorded with the pin, not upstream's stale version file.
        lock = dict(line.split('=', 1) for line in (HERE / 'upstream.lock').read_text().splitlines() if '=' in line)
        self.assertRegex(lock['omarchy_version'], r'^4\.[0-9]+\.')
        self.assertEqual((tree() / 'usr/share/omarchy/version').read_text(), lock['omarchy_version'] + '\n')

    def test_the_packaged_omarchy_version_answers_quattro(self):
        # What Omafox runs before setting up, on the packaged files: without a
        # Quattro (4) or newer answer the first login ended (0.4.2).
        omarchy = tree() / 'usr/share/omarchy'
        result = subprocess.run(['bash', str(omarchy / 'bin/omarchy'), 'version'], capture_output=True, text=True,
                                timeout=30, env={**os.environ, 'OMARCHY_PATH': str(omarchy)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(int(result.stdout.strip().split('.')[0]), 4, result.stdout)

    def test_a_failed_firefox_theme_never_ends_the_login(self):
        first_theme = (HERE / 'configuration/first-theme').read_text()
        omafox = first_theme[first_theme.index('command -v omafox'):]
        self.assertIn("omafox setup || echo", omafox)
        self.assertNotIn('exit 1', omafox)

    def test_the_shell_ships_with_its_qtquick_version_named(self):
        # A bare `import QtQuick` is rewritten by Quickshell at load, which keeps the file's text in memory.
        source, shipped = HERE / 'shell/shell', tree() / 'usr/share/omarchy/shell'
        files = sorted(path.relative_to(source) for path in source.rglob('*.qml'))
        self.assertTrue(files)
        for name in files:
            text = (shipped / name).read_text()
            self.assertNotRegex(text, r'(?m)^[ \t]*import[ \t]+QtQuick[ \t]*(?:$|;|//|/\*|as[ \t])', name)
            self.assertEqual(text.replace('import QtQuick 6.11', 'import QtQuick'),
                             (source / name).read_text().replace('import QtQuick 6.11', 'import QtQuick'), name)
        self.assertEqual(list(shipped.rglob('*.orig')), [])

    def test_upstream_commands_ship_except_the_held_ones(self):
        target = tree()
        omarchy = target / 'usr/share/omarchy'
        # Upstream's own command, on PATH as upstream's are.
        self.assertEqual((omarchy / 'bin/omarchy-upstream-only').read_text(), '#!/bin/bash\necho upstream\n')
        self.assertTrue((target / 'usr/bin/omarchy-upstream-only').is_symlink())
        # One the tablet's shell runs by itself waits until it is checked here.
        held = (HERE / 'upstream-commands-held').read_text()
        self.assertIn('omarchy-battery-low\t', held)
        self.assertFalse((omarchy / 'bin/omarchy-battery-low').exists())
        # Where the tablet has its own (labwc's), that one is shipped.
        self.assertEqual((omarchy / 'bin/omarchy-theme-set').read_bytes(), (HERE / 'shell/bin/omarchy-theme-set').read_bytes())

    def test_trusted_ui_fallback_theme_and_tmpfiles_are_staged(self):
        target = tree()
        skel = target / 'etc/skel'
        omarchy = target / 'usr/share/omarchy'
        self.assertTrue((omarchy / 'themes/external-theme').is_symlink())
        # greetd owns its config: the package's goes there through its etc-overrides.
        overrides = omarchy / 'etc-overrides'
        self.assertFalse((target / 'etc/greetd').exists())
        self.assertEqual((overrides / 'etc/greetd/config.toml').read_bytes(), (HERE / 'login/greetd.toml').read_bytes())
        self.assertEqual((overrides / 'etc/skel/.bashrc').read_bytes(), (HERE / 'configuration/bashrc').read_bytes())
        self.assertEqual(mode(target / 'usr/libexec/arch-ipad-login-session'), 0o755)
        menu = (omarchy / 'default/omarchy/omarchy-menu.jsonc').read_text()
        self.assertIn('"system.shutdown": {"icon":"󰐥","label":"Shutdown","action":"omarchy-system shutdown"}', menu)
        self.assertIn('"system.reboot": {"icon":"󰜉","label":"Reboot","action":"omarchy-system reboot"}', menu)
        self.assertIn('"label":"Logout","action":"omarchy-system logout"}', menu)
        # Suspend is offered once the charger PM contract is ready.
        self.assertIn('"when":"command -v ipadlinux-suspend-ready >/dev/null && ipadlinux-suspend-ready"', menu)
        self.assertNotIn('! omarchy-toggle-enabled suspend-off && ! omarchy-sleep-disabled', menu)
        for command in ('omarchy-system', 'omarchy-system-lock', 'omarchy-system-wake', 'omarchy-update',
                        'omarchy-migrate', 'omarchy-launch-floating-terminal-with-presentation'):
            self.assertEqual(os.readlink(target / 'usr/bin' / command), '/usr/share/omarchy/bin/' + command)
            self.assertTrue(mode(omarchy / 'bin' / command) & 0o111, command)
        # Upstream's terminal launcher prints the logo above the command (omarchy-show-logo): Omarchy A's mark.
        self.assertEqual((omarchy / 'logo.txt').read_bytes(), (HERE / 'shell/fastfetch/about-compact.txt').read_bytes())
        # No login screen of its own: the session's lock is the PIN screen.
        self.assertFalse((target / 'usr/share/omarchy-greeter').exists())
        # Upstream's themes, Tokyo Night the tablet's first.
        themes = omarchy / 'themes'
        self.assertTrue((themes / 'jade-horse/colors.toml').is_file())
        self.assertTrue((themes / 'tokyo-night/colors.toml').is_file())
        # Upstream's app icon sets, drawn in the theme's colors at login and on every switch.
        self.assertTrue((omarchy / 'icons/papercraft/folio.svg.tpl').is_file())
        for name in ('papercraft', 'arcade'):
            self.assertEqual((omarchy / 'icons' / name / 'firefox.svg.tpl').read_bytes(),
                             (HERE / 'icons' / name / 'firefox.svg.tpl').read_bytes())
        self.assertEqual(os.readlink(omarchy / 'icons/papercraft/omactivity.svg.tpl'), 'btop.svg.tpl')
        # Firefox stays the default browser beside Omaweb (which shows upstream's own browser icon).
        defaults = (target / 'etc/xdg/mimeapps.list').read_text()
        for kind in ('x-scheme-handler/http', 'x-scheme-handler/https', 'text/html'):
            self.assertIn(f'{kind}=firefox.desktop\n', defaults)
        # Camera (omacam) is drawn in both of our sets, in every theme's colours.
        for name in ('papercraft', 'arcade'):
            self.assertEqual((omarchy / 'icons' / name / 'org.orchardlinux.camera.svg.tpl').read_bytes(),
                             (HERE / 'icons' / name / 'org.orchardlinux.camera.svg.tpl').read_bytes())
        self.assertIn('omarchy-theme-set-icons', (target / 'usr/libexec/arch-ipad-first-theme').read_text())
        first_theme = (target / 'usr/libexec/arch-ipad-first-theme').read_text()
        self.assertIn('themes/tokyo-night"', first_theme)
        self.assertIn("'tokyo-night' >", first_theme)
        self.assertFalse((omarchy / 'bin/omarchy-greeter-theme-publish').exists())
        # Boot logs the tablet in through greetd on VT1, without a prompt and
        # once (its initial session), not a tty1 autologin; the session starts
        # locked. greetd's default session only says the session is not running.
        greetd = (overrides / 'etc/greetd/config.toml').read_text()
        self.assertIn('vt = 1', greetd)
        initial = greetd[greetd.index('[initial_session]'):greetd.index('[default_session]')]
        self.assertIn('command = "/usr/libexec/arch-ipad-login-session"', initial)
        self.assertIn('user = "tablet"', initial)
        self.assertIn('command = "/usr/libexec/omarchy-session-failed"', greetd[greetd.index('[default_session]'):])
        self.assertTrue(mode(target / 'usr/libexec/omarchy-session-failed') & 0o111)
        session = (target / 'usr/libexec/arch-ipad-login-session').read_text()
        self.assertIn('export OMARCHY_START_LOCKED=1', session)
        self.assertTrue((target / 'etc/systemd/system/greetd.service.d/seatd.conf').is_file())
        self.assertTrue((target / 'etc/systemd/system/seatd.service.d/run-socket.conf').is_file())
        self.assertFalse((target / 'etc/systemd/system/getty@tty1.service.d').exists())
        self.assertFalse((skel / '.bash_profile').exists())
        self.assertTrue(mode(target / 'usr/libexec/arch-ipad-rotate-output') & 0o111)
        self.assertTrue(mode(target / 'usr/libexec/arch-ipad-touch-output') & 0o111)
        self.assertEqual(mode(target / 'usr/libexec/omarchy-mute-switch'), 0o755)
        # The user's defaults, and the same files where omarchy-refresh-config takes them from.
        for name in ('labwc/rc.xml', 'labwc/autostart', 'foot/foot.ini', 'omarchy-ipad/shell.json'):
            self.assertEqual((skel / '.config' / name).read_bytes(), (omarchy / 'config' / name).read_bytes(), name)
        self.assertIn('. /usr/share/omarchy/default/labwc/autostart', (skel / '.config/labwc/autostart').read_text())
        self.assertTrue(mode(omarchy / 'default/labwc/autostart') & 0o111)
        self.assertTrue((skel / '.local/share/applications/foot.desktop').is_file())
        self.assertTrue((omarchy / 'applications/foot.desktop').is_file())
        # The compiled helpers and the extension.
        self.assertEqual(mode(omarchy / 'trials/wvkbd-mobintl-v0.20-font18-special15-state'), 0o755)
        self.assertEqual(mode(target / 'usr/libexec/omarchy-wtype'), 0o755)
        self.assertTrue((target / 'usr/lib/firefox/distribution/extensions/@omafox.xpi').is_file())
        self.assertFalse(list(target.rglob('__pycache__')))

    def test_missing_inputs_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            result = subprocess.run(['bash', str(INSTALL), str(base / 'root'), str(base), str(base), str(base)],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Missing input', result.stderr)
            self.assertFalse((base / 'root').exists())


if __name__ == '__main__':
    unittest.main()
