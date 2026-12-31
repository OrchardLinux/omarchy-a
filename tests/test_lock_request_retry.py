"""A lock request is retried until the session lock holds (lock/Service.qml, powerd.c).

Quickshell takes a session lock at once or not at all, and a refusal comes with
no lockStateChanged: the shell kept the request with no lock and no lock
screen while status said locked, and every later lock (powerd's) then failed
waiting for "secure". powerd asks until the lock holds, with input blocked and
the panel dark meanwhile (docs/power-and-lock.md).
"""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / 'desktop/shell/shell/plugins/lock/Service.qml'
POWERD = ROOT / 'desktop/configuration/powerd.c'


def body(text, start):
    """The braced block that follows START."""
    i = text.index('{', text.index(start))
    depth = 0
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise AssertionError(start)


class ShellRetriesARefusedLock(unittest.TestCase):
    def setUp(self):
        self.text = SERVICE.read_text()

    def test_the_answer_is_read_back_and_a_refusal_keeps_the_request_pending(self):
        request = body(self.text, 'function requestSessionLock(')
        ask = request.index('sessionLock.locked = true')
        check = request.index('if (sessionLock.locked)', ask)
        self.assertLess(ask, check)
        refused = request[check:]
        refused = refused[refused.index('return', 0) + len('return'):]
        self.assertIn('pendingSessionLock = true', refused)
        self.assertIn('pendingSessionLockTimer.start()', refused)
        self.assertIn('sessionLockRefusals += 1', refused)
        # Never given up: nothing in the refusal path drops the request.
        self.assertNotIn('lockRequested = false', request)

    def test_refusals_are_retried_less_often_than_a_missing_screen(self):
        at = self.text.index('id: pendingSessionLockTimer')
        timer = self.text[at:self.text.index('onTriggered', at)]
        screen = int(re.search(r'screenMs: (\d+)', timer).group(1))
        refused = int(re.search(r'refusedMs: (\d+)', timer).group(1))
        self.assertLess(screen, refused)

    def test_a_new_lock_call_tries_a_stuck_request_again(self):
        ipc = body(self.text, 'function lock(): string')
        self.assertIn('root.retrySessionLock()', ipc)
        self.assertLess(ipc.index('root.retrySessionLock()'), ipc.index('return "ok"', ipc.index('beginLock')))

    def test_status_tells_a_request_from_a_lock(self):
        state = body(self.text, 'function lockState(')
        order = [state.index(f'return "{name}"') for name in ('secure', 'locking', 'requested', 'unlocked')]
        self.assertEqual(order, sorted(order))
        status = body(self.text, 'function status(): string')
        self.assertIn('state: root.lockState()', status)
        self.assertIn('secure: sessionLock.secure || (!root.requirePin && !root.currentlyLocked())', status)
        self.assertIn('requirePin: root.requirePin', status)

    def test_pinless_wake_is_a_setting_under_security(self):
        # Security › Lock & PIN › Require PIN on wake: off, a lock request is
        # answered without a session lock and status says "secure", so
        # powerd's lock wait (lock_secure) goes on as for a held lock and a
        # wake lights the desktop.
        prop = body(self.text, 'readonly property bool requirePin:')
        self.assertIn('shell.shellConfig.security', prop)
        self.assertIn('security.requirePin === false', prop)
        ipc = body(self.text, 'function lock(): string')
        pinless = ipc[:ipc.index('passwordPamConfigured')]
        # Only with nothing locked: a lock taken before the setting changed
        # keeps its PIN prompt (and its input) until it is unlocked.
        self.assertIn('if (!root.requirePin && !root.currentlyLocked())', pinless)
        self.assertNotIn('lockRequested = false', pinless)
        self.assertIn('return "ok"', pinless)
        # Only Change PIN asks for a lock all the same (test_pin_change).
        self.assertIn('if (!root.requirePin && !always) return false', body(self.text, 'function beginLock(always)'))
        layout = (ROOT / 'desktop/shell/shell/settings/SettingsLayout.js').read_text()
        self.assertIn('{ page: "lock", label: "settings.lockScreen"', layout)
        page = (ROOT / 'desktop/shell/shell/settings/LockPage.qml').read_text()
        self.assertIn('settings.requirePin', page)
        self.assertIn('settings.lockAfter', page)
        self.assertIn('Model.setRequirePin', page)
        self.assertIn('Model.setIdleSeconds(cfg, "lock", next)', page)

    def test_turning_the_pin_off_takes_the_current_pin(self):
        # Settings asks the lock service, which locks and turns the setting
        # off only on an unlock by PIN: the lock screen's own PIN entry, its
        # failed-attempt count and pam_faillock.
        page = (ROOT / 'desktop/shell/shell/settings/LockPage.qml').read_text()
        setter = body(page, 'function setRequirePin(on)')
        self.assertIn('Model.setRequirePin(cfg, true)', setter)
        self.assertNotIn('Model.setRequirePin(cfg, false)', page)
        self.assertIn('page.shell.requestPinOff()', setter)
        shell = (ROOT / 'desktop/shell/shell/shell.qml').read_text()
        self.assertIn('AuthServiceStore.services["omarchy.lock"]', body(shell, 'function requestPinOff()'))
        request = body(self.text, 'function requestPinOff()')
        self.assertIn('if (!beginLock()) return "failed"', request)
        self.assertLess(request.index('beginLock()'), request.index('root.pinOffPending = true'))
        self.assertIn('if (root.currentlyLocked()) return "locked"', request)
        # Only the PIN's success applies it, and before the unlock clears it.
        pam = self.text[self.text.index('id: passwordPam'):]
        completed = body(pam, 'onCompleted: function(result)')
        self.assertLess(completed.index('if (root.pinOffPending) root.applyPinOff()'),
                        completed.index('root.finishUnlock()'))
        self.assertIn('root.handlePasswordFailure()', completed)
        self.assertNotIn('applyPinOff', body(self.text, 'function handleFingerprintFinished(result)'))
        self.assertIn('pinOffPending) return', body(self.text, 'function startFingerprint()'))
        # Any other end of the lock drops the request.
        self.assertIn('root.pinOffPending = false', body(self.text, 'function finishUnlock()'))
        self.assertIn('if (!locked) root.pinOffPending = false', self.text)
        apply = body(self.text, 'function applyPinOff()')
        self.assertIn('config.security.requirePin = false', apply)

    def test_nothing_looks_the_lock_up_as_a_public_service(self):
        # shell.qml keeps authentication services out of its service map, so
        # firstPartyServiceFor() answers null for them.
        shell = ROOT / 'desktop/shell/shell'
        hidden = [m['id'] for m in map(json.loads, (p.read_text() for p in shell.glob('plugins/**/manifest.json')))
                  if 'authentication' in m.get('omarchy', {}).get('capabilities', [])]
        self.assertIn('omarchy.lock', hidden)
        for path in shell.rglob('*.qml'):
            for name in hidden:
                self.assertNotRegex(path.read_text(), rf'[sS]erviceFor\("{re.escape(name)}"\)', str(path))

    def test_the_session_start_waits_for_the_users_pin_setting(self):
        # The default is "PIN required": the start lock is decided only once
        # the user's shell.json is read, and decided once.
        start = body(self.text, 'function takeStartLock()')
        self.assertIn('!root.userConfigKnown', start.split('\n')[1])
        pinless = start[start.index('if (!root.requirePin)'):start.index('if (!passwordPamConfigured) return')]
        self.assertIn('startLockTaken = true', pinless)
        self.assertIn('liftStartup()', pinless)
        self.assertIn('onUserConfigKnownChanged: takeStartLock()', self.text)
        shell = (ROOT / 'desktop/shell/shell/shell.qml').read_text()
        self.assertIn('property bool userConfigLoaded: false', shell)
        self.assertEqual(shell.count('shell.userConfigLoaded = true'), 2)


class PowerdAsksUntilTheLockHolds(unittest.TestCase):
    """powerd blocks input and keeps the panel dark until the lock holds: it
    asks the shell again and again, and never gives up into a lit desktop."""

    def setUp(self):
        self.text = POWERD.read_text()
        self.lock = body(self.text, 'static bool lock_session(')

    def test_an_unreachable_or_refusing_shell_is_asked_again_without_end(self):
        loop = body(self.lock, 'while (!daemon_stopping(d))')
        self.assertIn('lock_wait(d,', loop)
        # No budget that ends in a failed lock, no "Unable to lock" notice.
        self.assertNotIn('return false', loop)
        self.assertNotIn('Unable to lock', self.text)
        self.assertNotIn('EV_LOCK_FAILED', self.text)

    def test_a_press_asks_again_at_once(self):
        self.assertIn('d->lock_kick = true', self.text)
        wait = body(self.text, 'static void lock_wait(')
        self.assertIn('while (!d->lock_kick && !d->stopping)', wait)

    def test_secure_is_still_what_confirms_the_lock(self):
        secure = body(self.text, 'static bool lock_secure(')
        self.assertIn('json_has_secure_true(out, len)', secure)
        self.assertIn('LOCK_SECURE_SECONDS', secure)
        self.assertIn('lock_secure(d, u)', self.lock)

    def test_the_shell_asks_the_compositor_at_once(self):
        service = SERVICE.read_text()
        self.assertNotIn('sessionLockStabilizeTimer', service)
        queue = body(service, 'function queueSessionLock(')
        self.assertIn('Qt.callLater(root.requestSessionLock)', queue)


if __name__ == '__main__':
    unittest.main()
