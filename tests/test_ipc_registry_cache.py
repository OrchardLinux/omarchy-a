"""The shell's IPC registry caches each handler's functions in a Map.

Qt 6.12's WeakMap.set does not mark its value while an incremental garbage
collection runs, so a value cached during one can be freed while still in the
map. On the iPad 5 the next omarchy-shell call then read a dead value: the
shell crashed (SIGSEGV in QV4::Value::toObject) or failed the call without a
reply. A Map marks both, and handlers leave it when they unregister.
"""
from pathlib import Path
import re
import shutil
import subprocess
import unittest

REGISTRY = Path(__file__).resolve().parents[1] / 'desktop/shell/shell/Commons/IpcRegistry.qml'


class IpcRegistryCacheTests(unittest.TestCase):
    def test_no_weak_collections(self):
        source = REGISTRY.read_text()
        self.assertIn('readonly property var methods: new Map()', source)
        for weak in ('WeakMap', 'WeakSet', 'WeakRef'):
            self.assertNotIn('new ' + weak, source)

    @unittest.skipUnless(shutil.which('node'), 'node is required to exercise the registry')
    def test_unregister_drops_the_cached_functions(self):
        source = REGISTRY.read_text()
        # Only the registry's functions, each from its line to its closing brace.
        functions = '\n'.join(re.findall(r'(?ms)^  function .*?^  }$', source))
        script = """
const assert = require('node:assert/strict')
let handlers = [], revision = 0
const methods = new Map()
const builtins = []
""" + functions + """
const handler = {target: 'shell', enabled: true, ping() { return 'ok' }}
register(handler)
assert.deepEqual(call('shell', 'ping', []), {ran: true, output: 'ok'})
assert.ok(methods.has(handler))
assert.deepEqual(call('shell', 'ping', []), {ran: true, output: 'ok'})
unregister(handler)
assert.ok(!methods.has(handler))
assert.deepEqual(call('shell', 'ping', []), {ran: false})
"""
        subprocess.run(['node', '-e', script], check=True)


if __name__ == '__main__':
    unittest.main()
