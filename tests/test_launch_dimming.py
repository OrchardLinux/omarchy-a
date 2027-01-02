"""A tapped icon stays dimmed until the app's window shows (AppLibrary.qml, Home.qml)."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell'
LIBRARY = (SHELL / 'services/AppLibrary.qml').read_text()


def function(name):
    start = LIBRARY.index('function %s(' % name)
    end = LIBRARY.index('{', start) + 1
    depth = 1
    while depth:
        depth += {'{': 1, '}': -1}.get(LIBRARY[end], 0)
        end += 1
    return 'root.%s = %s;' % (name, LIBRARY[start:end])


HARNESS = '''
const timer = () => ({ running: false, restart() { this.running = true }, stop() { this.running = false } });
const launchDelay = timer(), launchTimeout = timer(), windows = [], seen = [];
const DesktopEntries = { byId: (id) => id === 'gone' ? null : { id, command: ['x'] } };
const ToplevelManager = { activeToplevel: null, toplevels: { values: windows } };
const I18n = { t: (key) => ({ arg: () => key }) };
const Quickshell = { execDetached() {} };
const root = { launchingId: '', launchSerial: 0, launchToplevelCount: 0, launchActiveToplevel: null, launchOsdOpen: false };
%s
const look = () => seen.push(root.launchingId);
root.launch('firefox', 'Firefox'); look();
root.maybeFinishLaunchFeedback(); look();
const first = root.launchSerial;
root.launch('foot', 'Foot'); look();
root.closeLaunchFeedback(first); look();
windows.push({}); root.maybeFinishLaunchFeedback(); look();
root.launch('gone', 'Gone'); look();
console.log(JSON.stringify(seen));
'''


class LaunchDimming(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'node is required to run the QML JavaScript')
    def test_the_app_being_started_is_known_until_its_window_shows(self):
        names = ('launch', 'toplevelCount', 'beginLaunchFeedback', 'closeLaunchFeedback', 'maybeFinishLaunchFeedback')
        result = subprocess.run(['node', '-e', HARNESS % '\n'.join(map(function, names))],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Tapped, still starting, another app tapped, the first one's timeout, the window, an app that is gone.
        self.assertEqual(json.loads(result.stdout), ['firefox', 'firefox', 'foot', 'foot', '', ''])

    def test_home_dims_that_icon_only(self):
        home = (SHELL / 'plugins/home/Home.qml').read_text()
        self.assertIn('root.appLibrary.launchingId === String(cell.entry.id || "")', home)
        self.assertIn('opacity: cell.launching ? 0.45 : 1', home)


if __name__ == '__main__':
    unittest.main()
