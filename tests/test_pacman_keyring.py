"""pacman-keyring ready: before any pacman of the desktop, the first boot's keyring set up
(omarchy-pacman-init.service) and orchard's key trusted, so [orchard] is never refused as
"unknown trust" while the service is still populating it."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_channel import KEY, KEYRING, PROJECT, keyring_copy

INIT = PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-pacman-init.service'


class Ready(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = root = Path(temporary.name)
        self.calls, self.trust, self.gnupg = root / 'calls', root / 'trust', root / 'gnupg'
        self.marker = self.gnupg / '.omarchy-populated'
        (root / 'keyrings').mkdir()
        (root / 'keyrings/orchard-trusted').write_text(f'{KEY}:4:\n')
        self.gnupg.mkdir()
        (root / 'systemd').mkdir()
        self.trust.write_text('f')
        self.bin = root / 'bin'
        self.bin.mkdir()
        calls, marker, trust = self.calls, self.marker, self.trust
        self.fake('gpg', f'[ "$2" = "{self.gnupg}" ] || exit 2\n'
                         f'for a; do [ "$a" = {KEY} ] && echo "pub:$(cat "{trust}"):255:22:B2E8B9F67D52036B:1:::-:::scSC::::::23::0:"; done\n'
                         'exit 0')
        # The service sets the keyring up and writes its marker, as omarchy-pacman-init does.
        self.fake('systemctl', f'echo "systemctl $*" >> "{calls}"\n: > "{marker}"')
        self.fake('pacman-key', f'echo "pacman-key $*" >> "{calls}"\necho f > "{trust}"')
        self.fake('gpgconf', f'echo "gpgconf $*" >> "{calls}"')
        self.fake('systemd-detect-virt', 'exit 1')

    def fake(self, name, body):
        (self.bin / name).write_text('#!/bin/sh\n' + body + '\n')
        (self.bin / name).chmod(0o755)

    def ready(self, *args, systemd=True):
        script = keyring_copy(self.root, systemd=self.root / ('systemd' if systemd else 'no-systemd'))
        self.calls.write_text('')
        result = subprocess.run(['bash', str(script), *(args or ('ready',))], capture_output=True, text=True, timeout=30,
                                env={**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}'})
        return result, self.calls.read_text().splitlines()

    def test_the_first_boot_keyring_is_waited_for(self):
        result, calls = self.ready()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ['systemctl start omarchy-pacman-init.service'])
        self.assertIn('Setting up the package keyring', result.stderr)

    def test_a_set_up_and_trusted_keyring_costs_nothing(self):
        self.marker.write_text('')
        result, calls = self.ready()
        self.assertEqual((result.returncode, calls, result.stderr), (0, [], ''))

    def test_orchards_key_present_but_untrusted_is_trusted_again(self):
        # A tablet a pacman ran on while the keyring was half populated: "unknown trust".
        self.marker.write_text('')
        for validity in ('-', 'q', 'n', ''):
            with self.subTest(validity=validity):
                self.trust.write_text(validity)
                result, calls = self.ready()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(calls, ['pacman-key --populate orchard',
                                         f'gpgconf --homedir {self.gnupg} --kill gpg-agent'])

    def test_a_key_that_stays_untrusted_stops_the_transaction(self):
        self.marker.write_text('')
        self.trust.write_text('-')
        self.fake('pacman-key', 'exit 0')
        result, _ = self.ready()
        self.assertEqual(result.returncode, 1)
        self.assertIn('still does not trust', result.stderr)

    def test_a_keyring_reset_while_the_service_is_active_runs_it_again(self):
        # start has nothing to do for an active oneshot: restart.
        self.fake('systemctl', f'echo "systemctl $*" >> "{self.calls}"\n[ "$1" = restart ] && : > "{self.marker}"; exit 0')
        result, calls = self.ready()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ['systemctl start omarchy-pacman-init.service',
                                 'systemctl restart omarchy-pacman-init.service'])

    def test_a_service_that_fails_stops_the_transaction(self):
        self.fake('systemctl', f'echo "systemctl $*" >> "{self.calls}"\nexit 1')
        result, calls = self.ready()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, ['systemctl start omarchy-pacman-init.service'])

    def test_without_systemd_nothing_is_started(self):
        # A chroot or an image build: pacman's own to report.
        result, calls = self.ready(systemd=False)
        self.assertEqual((result.returncode, calls), (0, []))

    def test_without_orchard_keyring_nothing_is_trusted(self):
        self.marker.write_text('')
        (self.root / 'keyrings/orchard-trusted').unlink()
        self.trust.write_text('-')
        result, calls = self.ready()
        self.assertEqual((result.returncode, calls), (0, []))

    def test_trusted_names_the_first_untrusted_key(self):
        self.assertEqual(self.ready('trusted')[0].returncode, 0)
        self.trust.write_text('-')
        result, _ = self.ready('trusted')
        self.assertEqual((result.returncode, result.stdout), (1, f'{KEY}\n'))
        self.assertEqual(self.ready('other')[0].returncode, 2)


class Unit(unittest.TestCase):
    def test_the_package_installs_it_executable(self):
        self.assertTrue(os.access(KEYRING, os.X_OK))
        self.assertRegex((PROJECT / 'desktop/install-tree').read_text(), r'usr/lib/omarchy-a/pacman-keyring[|)]')

    def test_the_keyring_service_is_never_starved(self):
        # SCHED_IDLE runs only when nothing else wants the CPU: under desktop load every
        # pacman waiting on it would wait too. Low priority stays.
        lines = INIT.read_text().splitlines()
        self.assertNotIn('CPUSchedulingPolicy=idle', lines)
        self.assertIn('Nice=19', lines)
        self.assertIn('IOSchedulingClass=idle', lines)
        self.assertIn('Type=oneshot', lines)


if __name__ == '__main__':
    unittest.main()
