"""The session's start lock loads before every other plugin (shell.qml).

Nothing is seen before the lock is drawn, and loading the other plugins kept
the shell from drawing it. The order must never cost the lock itself, nor
leave the shell without its plugins.
"""
from pathlib import Path
import re
import unittest

from test_lock_request_retry import body

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / 'desktop/shell/shell/shell.qml'
SERVICE = ROOT / 'desktop/shell/shell/plugins/lock/Service.qml'


class StartLockFirst(unittest.TestCase):
    def setUp(self):
        self.shell = SHELL.read_text()
        self.load = body(self.shell, 'function loadStartLock(')

    def test_plugins_always_start(self):
        done = self.shell[self.shell.index('function(mutate) { shell.mutateShellConfig(mutate) }'):]
        done = done[:done.index('// Orchard: a session that starts locked')]
        self.assertRegex(done, r'else \{\s*shell\.startPlugins\(\)')
        self.assertIn('startLockWait.start()', done)
        timer = self.shell[self.shell.index('id: startLockWait'):]
        self.assertIn('onTriggered: shell.startPlugins()', timer[:timer.index('}')])
        # No lock, one already settled, or one that settles later.
        self.assertRegex(self.load, r'if \(!lock \|\| lock\.startSettled\) startPlugins\(\)\s*'
                                    r'else lock\.startSettledChanged\.connect\(shell\.startPlugins\)')

    def test_a_lock_that_is_off_or_replaced_is_not_loaded(self):
        self.assertIn('!userConfigLoaded', self.load[:self.load.index('return')])
        self.assertLess(self.load.index('!pluginRegistry.isDisabled(shellConfig, manifest.id)'),
                        self.load.index('ensureService(manifest.id, manifest)'))

    def test_a_sync_before_the_scan_keeps_the_lock(self):
        sync = body(self.shell, 'function _syncServices(')
        guard = sync.index('if (Object.keys(plugins).length === 0) return')
        self.assertLess(guard, sync.index('AuthServiceStore.destroy('))

    def test_settled_covers_the_starts_without_a_lock(self):
        settled = re.search(r'property bool startSettled: (.*)', SERVICE.read_text()).group(1)
        self.assertEqual(settled, 'startupLifted || (startLockTaken && !lockRequested)')


if __name__ == '__main__':
    unittest.main()
