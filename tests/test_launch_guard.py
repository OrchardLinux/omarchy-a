"""A tap on an app that is still starting doesn't start it again (AppLibrary.qml).

A slow first start showed nothing for seconds, and every further tap started
another copy until the OOM killer ended them. Runs AppLibrary's own launch()
and its launcher's exit handler under node, on a clock of the test's.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

LIBRARY = (Path(__file__).resolve().parents[1] / 'desktop/shell/shell/services/AppLibrary.qml').read_text()


def block(start):
    """The braced body that opens at or after START."""
    end = LIBRARY.index('{', start) + 1
    first = end
    depth = 1
    while depth:
        depth += {'{': 1, '}': -1}.get(LIBRARY[end], 0)
        end += 1
    return LIBRARY[first:end - 1]


def function(name):
    at = LIBRARY.index('function %s(' % name)
    args = LIBRARY[LIBRARY.index('(', at) + 1:LIBRARY.index(')', at)]
    return 'root.%s = function(%s) { %s };' % (name, args, block(at))


FUNCTIONS = ('launch', 'isStarting', 'windowClasses', 'windowCount', 'markStarting', 'endStarting',
             'settleStarting', 'showStillStarting', 'beginLaunchFeedback', 'closeLaunchFeedback',
             'normalizeDesktopId', 'toplevelCount')


def harness(steps):
    guard = int(re.search(r'launchGuardMs: (\d+)', LIBRARY).group(1))
    component = LIBRARY.index('id: launcher\n')
    exited = block(LIBRARY.index('onExited: function(code, status)', component))
    return '''
let now = 1000000;
Date.now = () => now;
const spawns = [], osd = [], processes = [], windows = [];
const timer = () => ({ running: false, restart() { this.running = true }, stop() { this.running = false } });
const launchDelay = timer(), launchTimeout = timer();
const entries = { firefox: { id: 'firefox', command: ['firefox', '%%u'] },
                  voidmoths: { id: 'voidmoths', startupClass: 'Voidmoths', command: ['voidmoths'] } };
const DesktopEntries = { byId: (id) => entries[id] || null };
const ToplevelManager = { activeToplevel: null, toplevels: { get values() { return windows } } };
const I18n = { t: (key) => ({ arg: (value) => key + ':' + value }) };
const Quickshell = { execDetached(argv) { if (argv[1] === 'osd' && argv[2] === 'show') osd.push(JSON.parse(argv[3]).message) } };
const root = { launchGuardMs: %d, startingApps: {}, startingSerial: 0, launchSerial: 0,
               launchToplevelCount: 0, launchActiveToplevel: null, launchOsdOpen: false, launchOsdMessage: '' };
const launcher = { createObject(parent, props) {
  const process = Object.assign({ destroyed: false, destroy() { this.destroyed = true } }, props);
  Object.defineProperty(process, 'running', { set(value) { if (value) spawns.push(process.command.join(' ')) } });
  processes.push(process);
  return process;
} };
%s
function exited(process, code, status) { with (process) { %s } }
for (const [step, value, extra] of %s) {
  if (step === 'launch') root.launch(value, value);
  else if (step === 'tick') now += value;
  else if (step === 'exit') exited(processes[value], extra, 0);
  else if (step === 'window') { windows.push({ appId: value }); root.settleStarting(); }
}
console.log(JSON.stringify({ spawns, osd }));
''' % (guard, '\n'.join(function(name) for name in FUNCTIONS), exited, json.dumps(steps))


@unittest.skipUnless(shutil.which('node'), 'node is required to run the QML JavaScript')
class LaunchGuardTests(unittest.TestCase):
    guard = int(re.search(r'launchGuardMs: (\d+)', LIBRARY).group(1))

    def run_steps(self, *steps):
        result = subprocess.run(['node', '-e', harness(steps)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_taps_while_an_app_starts_spawn_it_once(self):
        seen = self.run_steps(['launch', 'firefox'], ['tick', 300], ['launch', 'firefox'],
                              ['tick', 300], ['launch', 'firefox'])
        self.assertEqual(seen['spawns'], ['uwsm-app -a firefox -- firefox'])
        # Each ignored tap says at once that the app is still starting.
        self.assertEqual(seen['osd'], ['appLibrary.stillStarting:firefox'] * 2)

    def test_a_clean_launcher_exit_keeps_the_guard(self):
        # uwsm-app returns as soon as the app runs in its scope.
        seen = self.run_steps(['launch', 'firefox'], ['exit', 0, 0], ['launch', 'firefox'])
        self.assertEqual(len(seen['spawns']), 1)

    def test_another_app_is_not_held_up(self):
        seen = self.run_steps(['launch', 'firefox'], ['launch', 'voidmoths'])
        self.assertEqual(seen['spawns'], ['uwsm-app -a firefox -- firefox', 'uwsm-app -a voidmoths -- voidmoths'])
        self.assertEqual(seen['osd'], [])

    def test_after_the_guard_a_launch_spawns_again(self):
        seen = self.run_steps(['launch', 'firefox'], ['tick', self.guard - 1], ['launch', 'firefox'],
                              ['tick', 1], ['launch', 'firefox'])
        self.assertEqual(len(seen['spawns']), 2)

    def test_a_failed_launch_clears_the_guard(self):
        seen = self.run_steps(['launch', 'firefox'], ['exit', 0, 1], ['launch', 'firefox'])
        self.assertEqual(len(seen['spawns']), 2)
        self.assertEqual(seen['osd'], [])

    def test_a_late_failure_leaves_a_newer_launch_guarded(self):
        seen = self.run_steps(['launch', 'firefox'], ['tick', self.guard], ['launch', 'firefox'],
                              ['exit', 0, 1], ['launch', 'firefox'])
        self.assertEqual(len(seen['spawns']), 2)

    def test_the_apps_window_ends_the_guard(self):
        # By desktop id, or by StartupWMClass in any case; another app's window doesn't count.
        seen = self.run_steps(['launch', 'firefox'], ['window', 'foot'], ['launch', 'firefox'],
                              ['window', 'firefox'], ['launch', 'firefox'],
                              ['launch', 'voidmoths'], ['window', 'voidmoths'], ['launch', 'voidmoths'])
        self.assertEqual(len(seen['spawns']), 4)


if __name__ == '__main__':
    unittest.main()
