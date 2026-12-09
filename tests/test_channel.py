"""Channels as upstream Omarchy's: omarchy-channel-set stable|edge, omarchy-channel-current,
and the move of nightly tablets to edge."""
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
ALIAS = BIN / 'omarchy-channel'
LIB = PROJECT / 'system/overlay/usr/lib/omarchy-a'
REPOSITORY = LIB / 'channel-repository'
EDGE_SERVICE = LIB / 'channel-edge'
INSTALL = LIB / 'package-install'
UNIT = PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-channel-edge.service'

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
# A tablet on the nightly channel: omarchy-channel nightly put it above [orchard].
NIGHTLY_CONF = CONF.replace('[orchard]\n', NIGHTLY + '[orchard]\n')
EDGE_CONF = CONF.replace('[omarchy]\n', EDGE + '[omarchy]\n')


def fake_bin(root, calls):
    """sudo runs what it is given; pacman records and answers -Qq from $INSTALLED."""
    bin = root / 'bin'
    bin.mkdir()
    for name, body in (
            ('sudo', f'echo "sudo $*" >> "{calls}"\nexec "$@"'),
            ('pacman', f'echo "pacman $*" >> "{calls}"\n'
                       'if [ "$1" = -Qq ]; then for p in $INSTALLED; do [ "$p" = "$2" ] && exit 0; done; exit 1; fi'),
            ('omarchy-update-pacman', f'echo "update $*" >> "{calls}"'),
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
        bin = fake_bin(root, self.calls)
        self.env = {**os.environ, 'PATH': f'{bin}:{BIN}:{os.environ["PATH"]}', 'OMARCHY_PACMAN_CONF': str(self.conf),
                    'OMARCHY_CHANNEL_REPOSITORY': str(REPOSITORY), 'INSTALLED': 'omarchy-a'}

    def run_command(self, script, *args, **env):
        self.calls.write_text('')
        result = subprocess.run(['sh', str(script), *args], env={**self.env, **env},
                                capture_output=True, text=True, timeout=30)
        return result.returncode, [c for c in self.calls.read_text().splitlines()
                                   if not c.startswith(('pacman -Qq', 'sudo env'))], result

    def test_edge_lists_the_repository_after_orchard_and_swaps_in_the_twins(self):
        code, calls, result = self.run_command(SET, 'edge', INSTALLED='omarchy-a omaweb omactivity')
        self.assertEqual(code, 0, result.stderr)
        self.assertEqual(self.conf.read_text(), EDGE_CONF)
        self.assertTrue(any(call.startswith('sudo cp ') for call in calls))
        self.assertEqual([c for c in calls if not c.startswith('sudo cp')], [
            'pacman -Sy',
            'pacman -S --needed --noconfirm --ask 4 omarchy-a-dev omaweb-dev omactivity-dev',
            'update -Syu'])

    def test_edge_twice_changes_the_file_once(self):
        self.run_command(SET, 'edge')
        code, calls, _ = self.run_command(SET, 'edge', INSTALLED='omarchy-a-dev omacam-dev')
        self.assertEqual(code, 0)
        self.assertEqual(self.conf.read_text(), EDGE_CONF)
        self.assertEqual(calls, ['pacman -Sy', 'pacman -S --needed --noconfirm --ask 4 omarchy-a-dev omacam-dev',
                                 'update -Syu'])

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
        code, calls, _ = self.run_command(SET, 'stable', INSTALLED='omarchy-a-dev omacam-dev')
        self.assertEqual(code, 0)
        self.assertEqual(self.conf.read_text(), CONF)
        self.assertEqual([c for c in calls if not c.startswith('sudo cp')],
                         ['pacman -Sy', 'pacman -S --noconfirm --ask 4 omarchy-a omacam', 'update -Syuu'])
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

    def test_the_old_command_maps_nightly_to_edge(self):
        code, calls, result = self.run_command(ALIAS, 'nightly')
        self.assertEqual(code, 0, result.stderr)
        self.assertEqual(self.conf.read_text(), EDGE_CONF)
        self.assertIn('deprecated', result.stderr)
        code, _, _ = self.run_command(ALIAS, 'stable')
        self.assertEqual((code, self.conf.read_text()), (0, CONF))
        self.assertEqual(self.run_command(ALIAS, 'beta')[0], 2)

    def test_current(self):
        self.assertEqual(self.run_command(CURRENT, INSTALLED='omarchy-a')[2].stdout, 'stable\n')
        self.assertEqual(self.run_command(CURRENT, INSTALLED='omarchy-a-dev')[2].stdout, 'edge\n')

    def test_commands_of_the_menu_s_kind(self):
        for script in (SET, CURRENT, ALIAS, REPOSITORY, EDGE_SERVICE):
            self.assertTrue(os.access(script, os.X_OK), script)
        for script in (SET, ALIAS):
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


class NightlyMovesToEdge(unittest.TestCase):
    """package-install on a nightly tablet: its repository becomes [orchard-edge], the swap is started."""

    def hook(self, root, conf_text, installed='omarchy-a', stamp=False):
        conf = root / 'pacman.conf'
        conf.write_text(conf_text)
        calls = root / 'calls'
        calls.write_text('')
        bin = root / 'bin'
        if not bin.exists():
            bin.mkdir()
            (bin / 'systemctl').write_text(f'#!/bin/sh\necho "systemctl $*" >> "{calls}"\n')
            (bin / 'systemd-detect-virt').write_text('#!/bin/sh\nexit 1\n')
            (bin / 'pacman').write_text(
                '#!/bin/sh\n[ "$1" = -Qq ] && { for p in $INSTALLED; do [ "$p" = "$2" ] && exit 0; done; exit 1; }\nexit 0\n')
            for tool in bin.iterdir():
                tool.chmod(0o755)
        (root / 'run-systemd').mkdir(exist_ok=True)
        (root / 'done').unlink(missing_ok=True)
        if stamp:
            (root / 'done').write_text('')
        script = (INSTALL.read_text()
                  .replace('/run/systemd/system', str(root / 'run-systemd'))
                  .replace('/var/lib/omarchy-greeter-theme', str(root / 'greeter-theme'))
                  .replace('/proc/pressure/memory', str(root / 'no-psi'))
                  .replace('/usr/lib/orchard/platform.json', str(root / 'none'))
                  .replace('/etc/pacman.conf', str(conf))
                  .replace('/var/lib/omarchy-a/channel-edge.done', str(root / 'done'))
                  .replace('/usr/lib/omarchy-a/channel-repository', str(REPOSITORY)))
        (root / 'package-install').write_text(script)
        result = subprocess.run(['bash', str(root / 'package-install'), 'post-upgrade', '0.4.12-1', '0.4.11-1'],
                                env={**os.environ, 'PATH': f'{bin}:{os.environ["PATH"]}', 'INSTALLED': installed},
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return conf.read_text(), [c for c in calls.read_text().splitlines() if 'omarchy-channel-edge' in c]

    def test_a_nightly_tablet_moves_to_edge_once(self):
        mode = 0o644
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            text, calls = self.hook(root, NIGHTLY_CONF)
            self.assertEqual(text, EDGE_CONF)
            self.assertEqual(oct((root / 'pacman.conf').stat().st_mode & 0o777), oct(mode))
            self.assertEqual(calls, ['systemctl enable omarchy-channel-edge.service',
                                     'systemctl --no-block start omarchy-channel-edge.service'])
            # Again, before the swap worked: the file stays, the swap is started again.
            text, calls = self.hook(root, text)
            self.assertEqual(text, EDGE_CONF)
            self.assertEqual(len(calls), 2)
            # After it worked (the stamp, or the twin installed): nothing more.
            self.assertEqual(self.hook(root, EDGE_CONF, stamp=True), (EDGE_CONF, []))
            self.assertEqual(self.hook(root, EDGE_CONF, installed='omarchy-a-dev'), (EDGE_CONF, []))

    def test_a_stable_tablet_is_left_alone(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(self.hook(Path(temporary), CONF), (CONF, []))

    def test_the_service_swaps_unattended_and_stamps_once_done(self):
        for conf_text, swaps in ((EDGE_CONF, True), (CONF, False)):
            with self.subTest(swaps=swaps), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / 'pacman.conf').write_text(conf_text)
                bin = root / 'bin'
                bin.mkdir()
                (bin / 'omarchy-channel-set').write_text(
                    f'#!/bin/sh\necho "$OMARCHY_CHANNEL_UNATTENDED $*" >> "{root}/asked"\n')
                (bin / 'omarchy-channel-set').chmod(0o755)
                script = (EDGE_SERVICE.read_text().replace('/etc/pacman.conf', str(root / 'pacman.conf'))
                          .replace('/var/lib/omarchy-a/channel-edge.done', str(root / 'state/done'))
                          .replace('/var/lib/pacman/db.lck', str(root / 'db.lck')))
                (root / 'service').write_text(script)
                subprocess.run(['bash', str(root / 'service')], check=True, capture_output=True, timeout=30,
                               env={**os.environ, 'PATH': f'{bin}:{os.environ["PATH"]}'})
                asked = root / 'asked'
                self.assertEqual(asked.read_text() if asked.exists() else '', '1 edge\n' if swaps else '')
                self.assertTrue((root / 'state/done').exists())

    def test_the_unit_runs_once_until_done_and_after_the_network(self):
        unit = UNIT.read_text()
        self.assertIn('ConditionPathExists=!/var/lib/omarchy-a/channel-edge.done', unit)
        self.assertIn('ExecStart=/usr/lib/omarchy-a/channel-edge', unit)
        self.assertIn('After=network-online.target', unit)
        self.assertIn('WantedBy=multi-user.target', unit)
        tree = (PROJECT / 'desktop/install-tree').read_text()
        self.assertIn('usr/lib/omarchy-a/channel-repository|', tree)
        self.assertIn('usr/lib/omarchy-a/channel-edge|', tree)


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


if __name__ == '__main__':
    unittest.main()
