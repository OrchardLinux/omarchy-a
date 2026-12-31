"""Settings › Lock & PIN › Change PIN (orchard#1109).

The PIN is the installer's: a SHA-512 crypt hash per user in /etc/orchard/pin,
checked by /usr/lib/orchard/pin-check for the lock's PAM service. The lock
screen asks for the current PIN through that PAM service, then for the new one
twice; root's helper checks the current PIN again with the installer's own
check and replaces the hash, with the file's owner and mode, atomically.
"""
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SHELL = PROJECT / 'desktop/shell/shell'
SERVICE = SHELL / 'plugins/lock/Service.qml'
VIEW = SHELL / 'plugins/lock/LockView.qml'
PAGE = SHELL / 'settings/LockPage.qml'
OVERLAY = PROJECT / 'system/overlay'
HELPER = OVERLAY / 'usr/lib/omarchy-a/pin-change'
POLICY = OVERLAY / 'usr/share/polkit-1/actions/org.omarchy.pin-change.policy'
GRANT = OVERLAY / 'etc/polkit-1/rules.d/60-omarchy-tablet-pin.rules'


def body(text, start):
    """The braced block that follows START."""
    i = text.index('{', text.index(start))
    depth = 0
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise AssertionError(start)


def installer():
    """orchard's install_device.py, which sets the PIN at install, or None."""
    candidates = [PROJECT / '.orchard', PROJECT.parent / 'orchard']
    if os.environ.get('ORCHARD_SRC'):
        candidates.insert(0, Path(os.environ['ORCHARD_SRC']).parent)
    try:
        common = subprocess.run(['git', '-C', str(PROJECT), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                                capture_output=True, text=True, timeout=10).stdout.strip()
        if common:
            candidates.append(Path(common).parent.parent / 'orchard')
    except (OSError, subprocess.SubprocessError):
        pass
    for root in candidates:
        path = root / 'boot/initramfs/install/install_device.py'
        if path.is_file():
            return path
    return None


def pin_check_source(path):
    """install_device.py's PIN_CHECK, the script it installs as /usr/lib/orchard/pin-check."""
    text = path.read_text()
    return re.search(r"^PIN_CHECK = r'''(.*?)'''$", text, re.S | re.M).group(1)


class TheLockAsksForThePins(unittest.TestCase):
    def setUp(self):
        self.text = SERVICE.read_text()

    def test_settings_asks_the_lock_service(self):
        page = PAGE.read_text()
        self.assertIn('page.shell.requestPinChange()', page)
        shell = (SHELL / 'shell.qml').read_text()
        self.assertIn('AuthServiceStore.services["omarchy.lock"]', body(shell, 'function requestPinChange()'))

    def test_the_current_pin_goes_through_the_locks_pam_check(self):
        request = body(self.text, 'function requestPinChange()')
        # A lock even with Require PIN on wake off: the PIN still signs in at boot.
        self.assertIn('beginLock(true)', request)
        self.assertLess(request.index('beginLock(true)'), request.index('root.pinChangeStep = "current"'))
        self.assertIn('if (root.currentlyLocked()) return "locked"', request)
        self.assertIn('if (!root.requirePin && !always) return false', body(self.text, 'function beginLock(always)'))
        # The PAM success at the current step keeps the lock for the new PIN.
        pam = self.text[self.text.index('id: passwordPam'):]
        completed = body(pam, 'onCompleted: function(result)')
        step = completed.index('if (root.pinChangeStep === "current")')
        self.assertLess(step, completed.index('root.finishUnlock()'))
        current = body(completed[step:], 'if (root.pinChangeStep === "current")')
        self.assertIn('root.pinChangeStep = "new"', current)
        self.assertIn('return', current)
        self.assertNotIn('finishUnlock', current)
        # A fingerprint is not the PIN.
        self.assertIn('if (pinChangeStep !== "") return', body(self.text, 'function startFingerprint()'))

    def test_the_new_pin_is_asked_twice_and_must_match(self):
        submit = body(self.text, 'function submitPassword(value)')
        self.assertLess(submit.index('submitNewPin(password)'), submit.index('passwordPam.start()'))
        new = body(self.text, 'function submitNewPin(pin)')
        self.assertIn('/^[0-9]{6}$/.test(pin)', new)
        self.assertIn('root.pinChangeStep = "repeat"', new)
        differ = body(new, 'if (pin !== root.pinChangeNew)')
        self.assertIn('root.pinChangeStep = "new"', differ)
        self.assertIn('lock.pinsDiffer', differ)
        self.assertLess(new.index('if (pin !== root.pinChangeNew)'), new.index('pinChangeProc.running = true'))

    def test_the_pins_go_to_the_helper_on_stdin_and_are_never_logged(self):
        proc = self.text[self.text.index('id: pinChangeProc'):]
        proc = proc[:proc.index('\n  }\n')]
        self.assertIn('command: ["pkexec", "/usr/lib/omarchy-a/pin-change"]', proc)
        self.assertIn('stdinEnabled: true', proc)
        self.assertIn('write(secret); secret = ""', proc)
        for line in self.text.splitlines():
            if 'logEvent(' in line or 'console.' in line:
                for secret in ('pinChangeCurrent', 'pinChangeNew', 'attempted', 'pendingPassword', 'secret', 'pin)'):
                    self.assertNotIn(secret, line, line)
        done = body(self.text, 'function finishPinChange(exitCode)')
        self.assertLess(done.index('endPinChange()'), done.index('root.finishUnlock()'))

    def test_a_verified_pin_never_waits_for_someone_else(self):
        # Every other end of the lock, a dark screen and any lock request end the change.
        self.assertIn('root.endPinChange()', body(self.text, 'function finishUnlock()'))
        self.assertIn('root.endPinChange()', body(self.text, 'onLockStateChanged:'))
        self.assertIn('root.endPinChange()', body(self.text, 'function runBlank()'))
        ipc = self.text[self.text.index('ShellIpc {'):]
        self.assertIn('root.endPinChange()', body(ipc, 'function lock(): string'))
        end = body(self.text, 'function endPinChange()')
        for name in ('pinChangeStep = ""', 'pinChangeCurrent = ""', 'pinChangeNew = ""', 'secret = ""'):
            self.assertIn(name, end)

    def test_cancel_before_the_current_pin_keeps_the_lock(self):
        cancel = body(self.text, 'function cancelPinChange()')
        self.assertIn('var verified = root.pinChangeStep !== "current"', cancel)
        self.assertIn('if (verified || !root.requirePin) root.finishUnlock()', cancel)

    def test_the_view_shows_the_step_and_cancel_in_the_keypads_empty_cell(self):
        view = VIEW.read_text()
        self.assertIn('readonly property bool cancelKey: modelData === "" && root.pinChangeStep !== ""', view)
        cancel = view[view.index('id: cancelMouse'):]
        cancel = cancel[:cancel.index('\n                }\n')]
        self.assertIn('enabled: pinKey.cancelKey && !root.pinBusy', cancel)
        self.assertIn('root.cancelPinChange()', cancel)
        failure = view[view.index('id: failureLine'):]
        failure = failure[:failure.index('\n        }\n')]
        self.assertIn('root.pinChangePrompt', failure)
        self.assertIn('pinChangePrompt ||', view)  # the field's placeholder in password mode
        service = SERVICE.read_text()
        self.assertIn('pinChangeStep: root.pinChangeStep', service)
        self.assertIn('onCancelPinChange: root.cancelPinChange()', service)


class PolkitGrant(unittest.TestCase):
    def test_the_action_runs_only_the_helper_for_the_tablets_own_session(self):
        policy = POLICY.read_text()
        self.assertIn('<action id="org.omarchy.pin-change">', policy)
        self.assertIn('<annotate key="org.freedesktop.policykit.exec.path">/usr/lib/omarchy-a/pin-change</annotate>', policy)
        self.assertNotIn('<allow_active>yes', policy)
        grant = GRANT.read_text()
        self.assertIn('action.id === "org.omarchy.pin-change"', grant)
        self.assertIn('subject.user === "tablet" && subject.local && subject.active', grant)
        self.assertTrue(os.access(HELPER, os.X_OK))


class InstallerContract(unittest.TestCase):
    def test_the_helper_uses_the_installers_file_and_check(self):
        path = installer()
        if path is None:
            self.skipTest('no orchard checkout with boot/initramfs/install/install_device.py')
        text = path.read_text()
        self.assertIn("root / 'etc/orchard/pin', f'{user}:{digest}\\n', 0o640, group=gid", text)
        self.assertIn("'openssl', 'passwd', '-6', '-stdin'", text)
        self.assertIn("root / 'usr/lib/orchard/pin-check'", text)
        helper = HELPER.read_text()
        self.assertIn('pin=/etc/orchard/pin\n', helper)
        self.assertIn('check=/usr/lib/orchard/pin-check\n', helper)
        self.assertIn('openssl passwd -6 -stdin', helper)
        self.assertIn('chmod 0640', helper)


@unittest.skipUnless(shutil.which('flock') and shutil.which('openssl') and shutil.which('getent'),
                     'the helper runs on Linux (flock, getent, openssl)')
class Helper(unittest.TestCase):
    def setUp(self):
        path = installer()
        if path is None:
            self.skipTest('no orchard checkout with boot/initramfs/install/install_device.py')
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.user = subprocess.run(['id', '-un'], capture_output=True, text=True, check=True).stdout.strip()
        self.pin = self.tmp / 'etc/orchard/pin'
        self.pin.parent.mkdir(parents=True)
        self.check = self.tmp / 'pin-check'
        self.check.write_text(pin_check_source(path).replace('/etc/orchard/pin', str(self.pin)))
        self.check.chmod(0o755)
        self.pin.write_text(f'other:{self.hash("111111")}\n{self.user}:{self.hash("123456")}\n')
        self.pin.chmod(0o640)

    def hash(self, pin):
        return subprocess.run(['openssl', 'passwd', '-6', '-stdin'], input=pin, capture_output=True,
                              text=True, check=True).stdout.strip()

    def run_helper(self, stdin):
        env = {**os.environ, 'PIN_FILE': str(self.pin), 'PIN_CHECK': str(self.check)}
        env.pop('PKEXEC_UID', None)
        return subprocess.run(['sh', str(HELPER)], input=stdin, capture_output=True, text=True, timeout=20, env=env)

    def accepts(self, pin, user=None):
        result = subprocess.run([str(self.check)], input=pin + '\0', capture_output=True, timeout=10,
                                env={**os.environ, 'PAM_USER': user or self.user}, text=True)
        return result.returncode == 0

    def test_the_current_pin_changes_it(self):
        result = self.run_helper('123456\n654321\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout + result.stderr, '')
        self.assertTrue(self.accepts('654321'))
        self.assertFalse(self.accepts('123456'))
        # Only this user's line changes; the file keeps its mode, and nothing is left beside it.
        self.assertTrue(self.accepts('111111', 'other'))
        lines = self.pin.read_text().splitlines()
        self.assertEqual([line.split(':')[0] for line in lines], ['other', self.user])
        self.assertTrue(lines[1].split(':', 1)[1].startswith('$6$'))
        self.assertEqual(stat.S_IMODE(self.pin.stat().st_mode), 0o640)
        self.assertEqual(sorted(p.name for p in self.pin.parent.iterdir()), ['pin'])

    def test_a_wrong_current_pin_changes_nothing(self):
        before = self.pin.read_text()
        result = self.run_helper('000000\n654321\n')
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout + result.stderr, '')
        self.assertEqual(self.pin.read_text(), before)

    def test_a_malformed_request_changes_nothing(self):
        before = self.pin.read_text()
        for stdin in ('123456\n65432\n', '123456\nabcdef\n', '123456\n', '12345\n654321\n', '123456\n6543210\n'):
            self.assertEqual(self.run_helper(stdin).returncode, 2, stdin)
        self.assertEqual(self.pin.read_text(), before)

    def test_no_pin_for_the_user_changes_nothing(self):
        self.pin.write_text(f'other:{self.hash("111111")}\n')
        self.assertEqual(self.run_helper('123456\n654321\n').returncode, 1)
        self.pin.unlink()
        self.assertEqual(self.run_helper('123456\n654321\n').returncode, 1)


if __name__ == '__main__':
    unittest.main()
