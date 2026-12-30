"""Fingerprint setup on the tablet: the reader is named, the lock setup has its files, and the PIN stays."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from package_tree import tree

PROJECT = Path(__file__).resolve().parents[1]
READERS = PROJECT / 'system/overlay/usr/share/omarchy-platform/fingerprint-readers'
APPLY_LOCK = PROJECT / 'desktop/shell/bin/omarchy-apply-lock'
PIN_CHECK = '/etc/pam.d/omarchy-lock-password'


class FingerprintReaders(unittest.TestCase):
    def test_every_line_is_a_file_and_its_value(self):
        # omarchy-hw-fingerprint reads "GLOB VALUE": an absolute path, one value, nothing more.
        lines = READERS.read_text().splitlines()
        self.assertTrue(lines)
        for line in lines:
            fields = line.split()
            self.assertEqual(len(fields), 2, line)
            self.assertTrue(fields[0].startswith('/sys/'), line)

    def test_the_reader_is_named_by_what_it_reports_not_by_a_board(self):
        # The Secure Enclave's sensor on every board that has one: its driver's own readiness file.
        text = READERS.read_text()
        self.assertIn('/sys/bus/spi/devices/*/session_ready 1', text)
        for board in ('j99', 'j97', 'ipad', 'iphone'):
            self.assertNotIn(board, text.lower())


@unittest.skipUnless(shutil.which('bash'), 'bash runs desktop/install-tree and the lock setup')
class LockSetup(unittest.TestCase):
    def test_the_package_ships_what_the_lock_setup_installs(self):
        omarchy = tree() / 'usr/share/omarchy'
        text = APPLY_LOCK.read_text()
        for name in ('default/systemd/system-sleep/fprintd-resume',
                     'default/systemd/system/fprintd.service.d/10-stop-timeout.conf'):
            self.assertTrue((omarchy / name).is_file(), name)
            self.assertIn('$OMARCHY_PATH/' + name, text)

    def test_the_tablets_lock_setup_replaces_upstreams(self):
        shipped = (tree() / 'usr/share/omarchy/bin/omarchy-apply-lock').read_text()
        self.assertEqual(shipped, APPLY_LOCK.read_text())
        self.assertNotIn('echo upstream', shipped)

    def run_setup(self, fprintd_list):
        """What the lock setup ran as root, with fprintd-list answering FPRINTD_LIST (None: not installed)."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / 'root.log'
            (tmp / 'bin').mkdir()
            # Root's part is recorded, not run; tee's input goes with it.
            (tmp / 'bin/sudo').write_text(f'#!/bin/bash\necho "$*" >> {log}\n[[ $1 == tee ]] && cat >> {log}\nexit 0\n')
            (tmp / 'bin/omarchy-shell').write_text('#!/bin/bash\nexit 1\n')
            script = APPLY_LOCK.read_text()
            if fprintd_list is not None:
                (tmp / 'bin/fprintd-list').write_text(f"#!/bin/bash\ncat <<'EOF'\n{fprintd_list}\nEOF\n")
                script = script.replace('/usr/bin/fprintd-list', str(tmp / 'bin/fprintd-list'))
            else:
                script = script.replace('/usr/bin/fprintd-list', str(tmp / 'bin/no-fprintd-list'))
            for tool in (tmp / 'bin').iterdir():
                tool.chmod(0o755)
            (tmp / 'apply-lock').write_text(script)
            env = dict(os.environ, PATH=f"{tmp / 'bin'}:{os.environ['PATH']}", USER='tablet', OMARCHY_PATH='/usr/share/omarchy')
            for name in ('SUDO_USER', 'PKEXEC_UID', 'OMARCHY_INSTALL_USER'):
                env.pop(name, None)
            result = subprocess.run(['bash', str(tmp / 'apply-lock')], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return log.read_text() if log.exists() else ''

    @unittest.skipIf(os.geteuid() == 0, 'as root the setup would change this machine')
    def test_an_enrolled_finger_sets_up_the_fingerprint_and_leaves_the_pin(self):
        ran = self.run_setup('Fingerprints for user tablet on a reader (press):\n - #0: right-index-finger')
        self.assertIn('tee /etc/pam.d/omarchy-lock-fingerprint', ran)
        self.assertIn('pam_fprintd.so', ran)
        self.assertIn('/usr/lib/systemd/system-sleep/fprintd-resume', ran)
        # The installer's PIN check is the lock's password check: never written, never removed.
        self.assertNotIn(PIN_CHECK, ran)
        self.assertNotIn('pam_unix', ran)

    @unittest.skipIf(os.geteuid() == 0, 'as root the setup would change this machine')
    def test_no_finger_takes_the_fingerprint_part_away_and_leaves_the_pin(self):
        for answer in ('User tablet has no fingers enrolled for a reader.', None):
            ran = self.run_setup(answer)
            self.assertIn('rm -f /etc/pam.d/omarchy-lock-fingerprint', ran)
            self.assertNotIn(PIN_CHECK, ran)

    @unittest.skipIf(os.geteuid() == 0, 'as root the setup would change this machine')
    def test_an_unreachable_reader_changes_nothing(self):
        self.assertEqual(self.run_setup('failed to claim device'), '')

    def test_the_script_never_names_the_pin_check_outside_its_comment(self):
        code = [line for line in APPLY_LOCK.read_text().splitlines() if not line.lstrip().startswith('#')]
        self.assertFalse([line for line in code if 'omarchy-lock-password' in line])


if __name__ == '__main__':
    unittest.main()
