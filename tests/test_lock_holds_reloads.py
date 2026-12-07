"""The shell does not reload while locked, and a reload does not lock (lock/Service.qml).

A reload destroys the session lock without unlocking it, a protocol error the
compositor answers by disconnecting the shell: the tablet stayed locked with
nothing on screen to unlock it after a shell file changed while it was locked.
"""
from pathlib import Path
import re
import unittest

SERVICE = Path(__file__).resolve().parents[1] / 'desktop/shell/shell/plugins/lock/Service.qml'


def function(text, name):
    """The braced body of function NAME."""
    at = text.index(f'function {name}(')
    depth, i = 0, text.index('{', at)
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise AssertionError(name)


class LockHoldsReloads(unittest.TestCase):
    def setUp(self):
        self.text = SERVICE.read_text()

    def test_file_watching_follows_the_lock(self):
        self.assertIn('onLockedChanged: holdReloads(locked)', self.text)
        self.assertIn('Quickshell.watchFiles = !hold', function(self.text, 'holdReloads'))

    def test_a_change_while_locked_reloads_after_the_unlock(self):
        self.assertRegex(self.text, r'find \\"\$1\\" -cnewer \\"\$2\\"')
        check = self.text[self.text.index('id: changedWhileLocked'):]
        check = check[:check.index('Quickshell.reload(false)')]
        # Never while locked: that reload is what strands the lock.
        self.assertIn('root.currentlyLocked()) return', check)

    def test_the_start_lock_is_taken_once_per_shell_process(self):
        body = function(self.text, 'takeStartLock')
        self.assertIn('String(Quickshell.processId)', body)
        self.assertLess(body.index('String(Quickshell.processId)'), body.index('beginLock()'))
        self.assertRegex(body, re.compile(r'startLockMark\.setText\(Quickshell\.processId'))


if __name__ == '__main__':
    unittest.main()
