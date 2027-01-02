"""Channels as upstream Omarchy's: omarchy-channel-set stable|edge, omarchy-channel-current,
and what package-install does for them."""
import os
import json
import re
from pathlib import Path
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
BIN = PROJECT / 'desktop/shell/bin'
SET = BIN / 'omarchy-channel-set'
CURRENT = BIN / 'omarchy-channel-current'
LIB = PROJECT / 'system/overlay/usr/lib/omarchy-a'
REPOSITORY = LIB / 'channel-repository'
INSTALL = LIB / 'package-install'

# pacman.conf as an image has it (system/assemble-rootfs), shortened.
CONF = '''[options]
Architecture = aarch64
SigLevel = Required DatabaseOptional

[orchard]
SigLevel = Optional TrustAll
Server = https://github.com/OrchardLinux/packages/releases/download/repo-$arch

[omarchy]
Server = https://pkgs.omarchy.org/stable/$arch

[core]
Include = /etc/pacman.d/mirrorlist
'''
NIGHTLY = '''[omarchy-a-nightly]
SigLevel = Optional TrustAll
Server = https://github.com/OrchardLinux/omarchy-a/releases/download/pacman-nightly

'''
EDGE = '''[orchard-edge]
SigLevel = Optional TrustAll
Server = https://github.com/OrchardLinux/packages/releases/download/repo-edge-$arch

'''
# A tablet on the old nightly channel: the old omarchy-channel nightly put it above [orchard].
NIGHTLY_CONF = CONF.replace('[orchard]\n', NIGHTLY + '[orchard]\n')
EDGE_CONF = CONF.replace('[omarchy]\n', EDGE + '[omarchy]\n')


def fake_bin(root, calls):
    """sudo runs what it is given; pacman records and answers -Qq from $INSTALLED."""
    bin = root / 'bin'
    bin.mkdir()
    for name, body in (
            ('sudo', f'echo "sudo $*" >> "{calls}"\nexec "$@"'),
            ('pacman', f'echo "pacman $*" >> "{calls}"\n'
                       'if [ "$1" = -Qq ]; then for p in $INSTALLED; do [ "$p" = "$2" ] && exit 0; done; exit 1; fi\n'
                       # A twin the repository does not have: $UNAVAILABLE.
                       'if [ "$1" = -Si ]; then for p in ${UNAVAILABLE:-}; do [ "$p" = "$2" ] && exit 1; done; exit 0; fi\n'
                       # Whether a package owns the platform layer: not where the kernel came as loose files.
                       '[ "$1" = -Qqo ] && [ -n "${LOOSE:-}" ] && exit 1; exit 0'),
            ('omarchy-update-pacman', f'echo "update $*" >> "{calls}"'),
            # pacman-keyring ready: the keyring set up and orchard's key trusted, before any pacman.
            ('pacman-keyring', f'echo "keyring $*" >> "{calls}"'),
            ('id', 'echo 1000')):
        (bin / name).write_text('#!/bin/sh\n' + body + '\n')
        (bin / name).chmod(0o755)
    return bin


class ChannelSet(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.conf, self.calls = root / 'pacman.conf', root / 'calls'
        self.conf.write_text(CONF)
        self.layer = root / 'platform.json'
        self.layer.write_text('{"platform": "apple-16k", "architecture": "arm64"}\n')
        bin = fake_bin(root, self.calls)
        self.env = {**os.environ, 'PATH': f'{bin}:{BIN}:{os.environ["PATH"]}', 'OMARCHY_PACMAN_CONF': str(self.conf),
                    'OMARCHY_CHANNEL_REPOSITORY': str(REPOSITORY), 'INSTALLED': 'omarchy-a',
                    'OMARCHY_PLATFORM_LAYER': str(self.layer), 'OMARCHY_CHANNEL_STATE': str(root / 'state'),
                    'OMARCHY_PACMAN_KEYRING': str(bin / 'pacman-keyring')}

    def run_command(self, script, *args, **env):
        self.calls.write_text('')
        result = subprocess.run(['sh', str(script), *args], env={**self.env, **env},
                                capture_output=True, text=True, timeout=30)
        self.all_calls = self.calls.read_text().splitlines()
        return result.returncode, [c for c in self.all_calls
                                   if not c.startswith(('pacman -Qq', 'pacman -Si', 'sudo env', 'sudo rm', 'sudo mkdir', 'sudo touch',
                                                        'keyring ')) and 'pacman-keyring' not in c], result

    def test_every_pacman_transaction_waits_for_the_keyring(self):
        # omarchy-pacman-init may still be populating the keyring: each pacman comes after
        # pacman-keyring ready, as root.
        for args in (('edge',), ('stable',)):
            with self.subTest(args=args):
                code, _, result = self.run_command(SET, *args, INSTALLED='omarchy-a omarchy-a-dev mesa-dev')
                self.assertEqual(code, 0, result.stderr)
                pacman = [i for i, c in enumerate(self.all_calls)
                          if c.startswith('pacman -S') and not c.startswith('pacman -Si')]
                self.assertTrue(pacman)
                for i in pacman:
                    self.assertEqual(self.all_calls[i - 3:i], [f'sudo {self.env["OMARCHY_PACMAN_KEYRING"]} ready', 'keyring ready',
                                                               'sudo env OMARCHY_UPDATE_PACMAN=1 ' + self.all_calls[i]])

    def test_a_keyring_that_cannot_be_set_up_stops_before_pacman(self):
        (Path(self.env['OMARCHY_PACMAN_KEYRING'])).write_text('#!/bin/sh\nexit 1\n')
        code, _, _ = self.run_command(SET, 'edge')
        self.assertNotEqual(code, 0)
        self.assertFalse([c for c in self.all_calls if c.startswith('pacman -S') and not c.startswith('pacman -Si')])

    def test_edge_lists_the_repository_after_orchard_and_swaps_in_the_twins(self):
        code, calls, result = self.run_command(SET, 'edge', INSTALLED='omarchy-a omaweb omactivity mesa ladybird')
        self.assertEqual(code, 0, result.stderr)
        self.assertEqual(self.conf.read_text(), EDGE_CONF)
        self.assertTrue(any(call.startswith('sudo cp ') for call in calls))
        self.assertEqual([c for c in calls if not c.startswith('sudo cp')], [
            'pacman -Sy',
            # Mesa and Ladybird from their main too (mesa-dev, ladybird-dev).
            'pacman -S --needed --noconfirm --ask 4 omarchy-a-dev omaweb-dev omactivity-dev mesa-dev ladybird-dev',
            # orchard's dev kernel in place of the release kernel.
            'pacman -S --needed --noconfirm --ask 4 linux-orchard-dev-apple-16k',
            'update -Syu'])

    def test_edge_leaves_out_a_twin_the_repository_does_not_have(self):
        code, calls, result = self.run_command(SET, 'edge', INSTALLED='omarchy-a omaweb mesa', UNAVAILABLE='mesa-dev')
        self.assertEqual(code, 0, result.stderr)
        self.assertIn('pacman -S --needed --noconfirm --ask 4 omarchy-a-dev omaweb-dev', calls)

    def test_cellular_provider_follows_both_channel_switches(self):
        code, calls, result = self.run_command(SET, 'edge', INSTALLED='omarchy-a cellular-intel')
        self.assertEqual(code, 0, result.stderr)
        self.assertIn('pacman -S --needed --noconfirm --ask 4 omarchy-a-dev cellular-intel-dev', calls)

        code, calls, result = self.run_command(SET, 'stable', INSTALLED='omarchy-a-dev cellular-intel-dev')
        self.assertEqual(code, 0, result.stderr)
        self.assertIn('pacman -S --noconfirm --ask 4 omarchy-a cellular-intel', calls)

    def test_edge_skips_cellular_without_an_installed_provider_or_an_available_twin(self):
        for installed, unavailable in [('omarchy-a', ''), ('omarchy-a cellular-intel', 'cellular-intel-dev')]:
            with self.subTest(installed=installed, unavailable=unavailable):
                code, calls, result = self.run_command(SET, 'edge', INSTALLED=installed, UNAVAILABLE=unavailable)
                self.assertEqual(code, 0, result.stderr)
                self.assertIn('pacman -S --needed --noconfirm --ask 4 omarchy-a-dev', calls)

    def test_edge_twice_changes_the_file_once(self):
        self.run_command(SET, 'edge')
        code, calls, _ = self.run_command(SET, 'edge', INSTALLED='omarchy-a-dev omacam-dev')
        self.assertEqual(code, 0)
        self.assertEqual(self.conf.read_text(), EDGE_CONF)
        self.assertEqual(calls, ['pacman -Sy', 'pacman -S --needed --noconfirm --ask 4 omarchy-a-dev omacam-dev',
                                 'pacman -S --needed --noconfirm --ask 4 linux-orchard-dev-apple-16k', 'update -Syu'])

    def test_edge_takes_loose_kernel_files_over(self):
        # An earlier installer copied the kernel in as files no package owns.
        code, calls, _ = self.run_command(SET, 'edge', OMARCHY_CHANNEL_UNATTENDED='1', LOOSE='1')
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1], "pacman -S --needed --noconfirm --ask 4 --overwrite /usr/* linux-orchard-dev-apple-16k")

    def test_edge_without_a_platform_keeps_the_kernel_with_a_note(self):
        for layer in (None, '{}'):
            with self.subTest(layer=layer):
                self.layer.unlink(missing_ok=True)
                if layer is not None:
                    self.layer.write_text(layer)
                code, calls, result = self.run_command(SET, 'edge', OMARCHY_CHANNEL_UNATTENDED='1')
                self.assertEqual(code, 0, result.stderr)
                self.assertEqual(calls[-1], 'pacman -S --needed --noconfirm --ask 4 omarchy-a-dev')
                self.assertIn('names no platform: the kernel stays as it is', result.stderr)

    def test_unattended_only_swaps(self):
        code, calls, _ = self.run_command(SET, 'edge', OMARCHY_CHANNEL_UNATTENDED='1')
        self.assertEqual(code, 0)
        self.assertNotIn('update -Syu', calls)

    def test_edge_from_nightly_replaces_the_nightly_repository(self):
        self.conf.write_text(NIGHTLY_CONF)
        code, _, _ = self.run_command(SET, 'edge')
        self.assertEqual(code, 0)
        self.assertEqual(self.conf.read_text(), EDGE_CONF)

    def test_stable_takes_it_out_and_swaps_the_releases_back(self):
        self.run_command(SET, 'edge')
        code, calls, _ = self.run_command(SET, 'stable', INSTALLED='omarchy-a-dev omacam-dev mesa-dev')
        self.assertEqual(code, 0)
        self.assertEqual(self.conf.read_text(), CONF)
        # The dev kernel stays: every channel runs it.
        self.assertEqual([c for c in calls if not c.startswith('sudo cp')],
                         ['pacman -Sy', 'pacman -S --noconfirm --ask 4 omarchy-a omacam mesa', 'update -Syuu'])
        # On stable already: nothing to write or swap, only the update.
        code, calls, _ = self.run_command(SET, 'stable')
        self.assertEqual((code, calls), (0, ['pacman -Sy', 'update -Syuu']))
        self.assertEqual(self.conf.read_text(), CONF)

    def test_stable_from_nightly_takes_the_nightly_repository_out(self):
        self.conf.write_text(NIGHTLY_CONF)
        code, _, _ = self.run_command(SET, 'stable')
        self.assertEqual(code, 0)
        self.assertEqual(self.conf.read_text(), CONF)

    def test_rc_dev_and_others_are_refused_and_nothing_changes(self):
        for args, expected in ((('rc',), 1), (('dev',), 1), ((), 2), (('nightly',), 2), (('edge', 'stable'), 2)):
            with self.subTest(args=args):
                code, calls, result = self.run_command(SET, *args)
                self.assertEqual((code, calls, self.conf.read_text()), (expected, [], CONF))
        self.assertIn('no rc channel', self.run_command(SET, 'rc')[2].stderr)
        self.assertIn('no dev channel', self.run_command(SET, 'dev')[2].stderr)

    def test_without_orchard_nothing_changes(self):
        self.conf.write_text(CONF.replace('[orchard]', '[other]'))
        code, calls, _ = self.run_command(SET, 'edge')
        self.assertNotEqual(code, 0)
        self.assertEqual(calls, [])

    def test_current(self):
        self.assertEqual(self.run_command(CURRENT, INSTALLED='omarchy-a')[2].stdout, 'stable\n')
        self.assertEqual(self.run_command(CURRENT, INSTALLED='omarchy-a-dev')[2].stdout, 'edge\n')

    def test_commands_of_the_menu_s_kind(self):
        for script in (SET, CURRENT, REPOSITORY):
            self.assertTrue(os.access(script, os.X_OK), script)
        for script in (SET,):
            text = script.read_text()
            self.assertTrue(text.startswith('#!/bin/sh\n'))
            self.assertRegex(text, r'(?m)^# omarchy:summary=')
            self.assertRegex(text, r'(?m)^# omarchy:requires-sudo=true$')

    def test_menu_offers_stable_and_edge(self):
        menu = (PROJECT / 'desktop/shell/default/omarchy/omarchy-menu.jsonc').read_text()
        entries = dict((name, json.loads(entry)) for name, entry in
                       re.findall(r'"update\.channel\.(\w+)":\s*(\{[^\n]+\})', menu))
        self.assertEqual(set(entries), {'stable', 'edge'})
        for name, entry in entries.items():
            self.assertIn("omarchy-channel-set " + name, entry['action'])
            self.assertIn(f'"$(omarchy-channel-current)" == "{name}"', entry['checked'])
            # edge has twins for 32-bit tablets too.
            self.assertNotIn('when', entry)


class PackageInstall(unittest.TestCase):
    """package-install on an upgrade: the retired first-boot move leaves nothing behind, and the
    retired nightly channel becomes edge. Moving the packages is pacman -Syu's (the twins replace
    them), never a step of the hook's or of the first boot's."""

    def hook(self, root, conf_text):
        conf = root / 'pacman.conf'
        conf.write_text(conf_text)
        calls = root / 'calls'
        calls.write_text('')
        bin = root / 'bin'
        if not bin.exists():
            bin.mkdir()
            (bin / 'systemctl').write_text(f'#!/bin/sh\necho "systemctl $*" >> "{calls}"\n')
            (bin / 'systemd-detect-virt').write_text('#!/bin/sh\nexit 1\n')
            for tool in bin.iterdir():
                tool.chmod(0o755)
        (root / 'run-systemd').mkdir(exist_ok=True)
        state = root / 'state'
        state.mkdir(exist_ok=True)
        wants = root / 'etc/systemd/system/multi-user.target.wants'
        wants.mkdir(parents=True, exist_ok=True)
        script = (INSTALL.read_text()
                  .replace('/run/systemd/system', str(root / 'run-systemd'))
                  .replace('/etc/systemd/system/multi-user.target.wants', str(wants))
                  .replace('/var/lib/omarchy-greeter-theme', str(root / 'greeter-theme'))
                  .replace('/proc/pressure/memory', str(root / 'no-psi'))
                  .replace('/etc/pacman.conf', str(conf))
                  .replace('/var/lib/omarchy-a', str(state))
                  .replace('/usr/lib/omarchy-a/channel-repository', str(REPOSITORY)))
        (root / 'package-install').write_text(script)
        result = subprocess.run(['bash', str(root / 'package-install'), 'post-upgrade', '0.5.0-1', '0.4.10-1'],
                                env={**os.environ, 'PATH': f'{bin}:{os.environ["PATH"]}'},
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return conf.read_text(), [c for c in calls.read_text().splitlines() if 'omarchy-channel-edge' in c]

    def test_the_retired_first_boot_move_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state = root / 'state'
            state.mkdir()
            for name in ('edge-move.done', 'channel-edge.done', 'channel-stable.chosen'):
                (state / name).write_text('')
            wants = root / 'etc/systemd/system/multi-user.target.wants'
            wants.mkdir(parents=True)
            (wants / 'omarchy-channel-edge.service').symlink_to('/usr/lib/systemd/system/omarchy-channel-edge.service')
            for conf in (CONF, EDGE_CONF):
                with self.subTest(conf=conf):
                    # pacman.conf as it was, and no service started.
                    self.assertEqual(self.hook(root, conf), (conf, []))
                    for name in ('edge-move.done', 'channel-edge.done', 'channel-stable.chosen'):
                        self.assertFalse((state / name).exists(), name)
                    self.assertFalse(os.path.lexists(wants / 'omarchy-channel-edge.service'))

    def test_a_nightly_tablet_gets_edge(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(self.hook(root, NIGHTLY_CONF), (EDGE_CONF, []))
            self.assertEqual(oct((root / 'pacman.conf').stat().st_mode & 0o777), oct(0o644))

    def test_no_first_boot_service_ships(self):
        self.assertFalse((PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-channel-edge.service').exists())
        self.assertFalse((LIB / 'channel-edge').exists())
        tree = (PROJECT / 'desktop/install-tree').read_text()
        self.assertIn('usr/lib/omarchy-a/channel-repository|', tree)
        self.assertNotIn('channel-edge', tree)


class Repository(unittest.TestCase):
    def edit(self, channel, text):
        with tempfile.TemporaryDirectory() as temporary:
            conf = Path(temporary) / 'pacman.conf'
            conf.write_text(text)
            result = subprocess.run(['sh', str(REPOSITORY), channel, str(conf)], capture_output=True, text=True,
                                    timeout=10)
            return result.returncode, result.stdout

    def test_orchard_last_in_the_file(self):
        text = CONF[:CONF.index('[omarchy]')].rstrip('\n') + '\n'
        code, out = self.edit('edge', text)
        self.assertEqual((code, out), (0, text + '\n' + EDGE))
        self.assertEqual(self.edit('stable', out), (0, text + '\n'))

    def test_edge_is_idempotent(self):
        code, out = self.edit('edge', EDGE_CONF)
        self.assertEqual((code, out), (0, EDGE_CONF))


SIGNED = LIB / 'signed-repositories'
KEYRING = LIB / 'pacman-keyring'


def keyring_copy(root, **paths):
    """pacman-keyring with its paths in ROOT: the keyring (gnupg), orchard-keyring's lists (keyrings), systemd's."""
    script = (KEYRING.read_text()
              .replace('/etc/pacman.d/gnupg', str(paths.get('gnupg', root / 'gnupg')))
              .replace('/usr/share/pacman/keyrings', str(paths.get('keyrings', root / 'keyrings')))
              .replace('/run/systemd/system', str(paths.get('systemd', root / 'no-systemd'))))
    copy = root / 'pacman-keyring'
    copy.write_text(script)
    copy.chmod(0o755)
    return copy
KEY = '3487317EC3E52603C54B6743B2E8B9F67D52036B'


def signed(text):
    return (text.replace('SigLevel = Optional TrustAll\nServer = https://github.com/OrchardLinux/packages/releases/download/repo-',
                         'SigLevel = Required DatabaseOptional\nServer = https://github.com/OrchardLinux/packages/releases/download/orchard-'))


class SignedRepositories(unittest.TestCase):
    """[orchard] and [orchard-edge] move to their signed copies once pacman trusts orchard-keyring's key."""

    def edit(self, text):
        with tempfile.TemporaryDirectory() as temporary:
            conf = Path(temporary) / 'pacman.conf'
            conf.write_text(text)
            result = subprocess.run(['sh', str(SIGNED), str(conf)], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

    def test_both_sections_and_nothing_else(self):
        out = self.edit(EDGE_CONF + NIGHTLY)
        self.assertEqual(out, signed(EDGE_CONF) + NIGHTLY)
        self.assertIn('[orchard]\nSigLevel = Required DatabaseOptional\n'
                      'Server = https://github.com/OrchardLinux/packages/releases/download/orchard-$arch\n', out)
        self.assertIn('[orchard-edge]\nSigLevel = Required DatabaseOptional\n'
                      'Server = https://github.com/OrchardLinux/packages/releases/download/orchard-edge-$arch\n', out)
        # Moved already: the same again.
        self.assertEqual(self.edit(out), out)

    def test_the_edge_entry_follows_orchard(self):
        with tempfile.TemporaryDirectory() as temporary:
            conf = Path(temporary) / 'pacman.conf'
            for text, expected in ((CONF, EDGE_CONF), (signed(CONF), signed(EDGE_CONF))):
                conf.write_text(text)
                result = subprocess.run(['sh', str(REPOSITORY), 'edge', str(conf)], capture_output=True, text=True,
                                        timeout=10)
                self.assertEqual((result.returncode, result.stdout), (0, expected))

    def hook(self, conf_text, trusted=True, keyring=True, argv=('post-upgrade', '0.5.0-2', '0.5.0-1')):
        """package-install with gpg answering for pacman's keyring; the pacman.conf it leaves."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            conf = root / 'pacman.conf'
            conf.write_text(conf_text)
            conf.chmod(0o644)
            keyrings = root / 'keyrings'
            keyrings.mkdir()
            if keyring:
                (keyrings / 'orchard-trusted').write_text(f'{KEY}:4:\n')
            bin = root / 'bin'
            bin.mkdir()
            validity = 'f' if trusted else '-'
            (bin / 'gpg').write_text('#!/bin/sh\n'
                                     f'[ "$2" = "{root}/gnupg" ] || exit 2\n'
                                     f'for a; do [ "$a" = {KEY} ] && echo "pub:{validity}:255:22:B2E8B9F67D52036B:1:::-:::scSC::::::23::0:"; done\n')
            (bin / 'gpg').chmod(0o755)
            script = (INSTALL.read_text()
                      .replace('/run/systemd/system', str(root / 'no-systemd'))
                      .replace('/var/lib/omarchy-greeter-theme', str(root / 'greeter-theme'))
                      .replace('/usr/local', str(root / 'local'))
                      .replace('/arch-ipad-ui-manifest.json', str(root / 'manifest.json'))
                      .replace('/etc/pacman.conf', str(conf))
                      .replace('/etc/pacman.d/gnupg', str(root / 'gnupg'))
                      .replace('/usr/share/pacman/keyrings', str(keyrings))
                      .replace('/var/lib/omarchy-a', str(root / 'state'))
                      .replace('/usr/lib/omarchy-a/signed-repositories', str(SIGNED))
                      .replace('/usr/lib/omarchy-a/pacman-keyring', str(keyring_copy(root, keyrings=keyrings)))
                      .replace('/usr/lib/omarchy-a/channel-repository', str(REPOSITORY)))
            (root / 'package-install').write_text(script)
            result = subprocess.run(['bash', str(root / 'package-install'), *argv], capture_output=True, text=True,
                                    timeout=30, env={**os.environ, 'PATH': f'{bin}:{os.environ["PATH"]}'})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(oct(conf.stat().st_mode & 0o777), oct(0o644))
            return conf.read_text(), result

    def test_an_update_with_the_key_trusted_moves_the_tablet(self):
        for argv in (('post-upgrade', '0.5.0-2', '0.5.0-1'), ('post-install', '0.5.0-2')):
            with self.subTest(argv=argv):
                text, result = self.hook(EDGE_CONF, argv=argv)
                self.assertEqual(text, signed(EDGE_CONF))
                self.assertIn('signed now', result.stdout)

    def test_without_the_trusted_key_the_tablet_stays_unsigned(self):
        # Never a pacman.conf asking for signatures pacman cannot check: the next update tries again.
        for trusted, keyring in ((False, True), (True, False)):
            with self.subTest(trusted=trusted, keyring=keyring):
                text, result = self.hook(EDGE_CONF, trusted=trusted, keyring=keyring)
                self.assertEqual(text, EDGE_CONF)
                self.assertIn('stays unsigned', result.stderr)

    def test_a_moved_or_custom_file_is_left_alone(self):
        for text in (signed(EDGE_CONF), '[options]\n'):
            with self.subTest(text=text):
                self.assertEqual(self.hook(text)[0], text)

    def test_the_nightly_move_after_it_lists_the_signed_edge(self):
        self.assertEqual(self.hook(NIGHTLY_CONF)[0], signed(EDGE_CONF))

    def test_the_package_installs_it(self):
        self.assertIn('usr/lib/omarchy-a/signed-repositories|', (PROJECT / 'desktop/install-tree').read_text())


if __name__ == '__main__':
    unittest.main()
