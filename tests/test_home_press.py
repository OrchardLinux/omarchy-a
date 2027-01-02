"""Two presses of Home open the overview, also when the second is slow to arrive.

Runs shell.qml's own home() and homePress under node, on a clock of the test's.
"""
from pathlib import Path
import re
import shutil
import subprocess
import unittest

SHELL_QML = (Path(__file__).resolve().parents[1] / 'desktop/shell/shell/shell.qml').read_text()


def block(start):
    """The braced body that opens at or after START."""
    end = SHELL_QML.index('{', start) + 1
    first = end
    depth = 1
    while depth:
        depth += {'{': 1, '}': -1}.get(SHELL_QML[end], 0)
        end += 1
    return SHELL_QML[first:end - 1]


def harness(presses, result='opened'):
    """Run PRESSES, (time pressed, time it reaches the shell) in ms."""
    timer = SHELL_QML.index('id: homePress\n')
    interval = int(re.search(r'interval: (\d+)', SHELL_QML[timer:]).group(1))
    fired = block(SHELL_QML.index('onTriggered:', timer))
    home = block(SHELL_QML.index('function home(overview: string'))
    return '''
let now = 0, due = null;
const opened = [];
const Quickshell = { execDetached: (args) => opened.push(args[1] + '@' + now) };
const pages = [];
const IpcRegistry = { call: (target, method) => pages.push(target + '.' + method) };
const center = () => ({ opened: false, close() {} });
const hidden = [];
const shell = { homeLocked: () => false, controlCenter: center(), notificationCenter: center(),
  openPanelIds: { 'omarchy.menu': true, 'omarchy.wifiqr': true },
  hide(id) { hidden.push(id + '@' + now); delete this.openPanelIds[id]; } };
const homePress = { stamp: 0, dismissedCenter: false,
  get running() { return due !== null },
  restart() { due = now + %d }, stop() { due = null } };
function triggered() { with (homePress) { %s } }
function home(overview, timestamp) { %s }
function until(time) {
  if (due !== null && due <= time) { now = due; due = null; triggered(); }
  now = time;
}
for (const [pressed, arrives] of %s) { until(arrives); home('0', String(1000000 + pressed)); }
until(100000);
console.log(%s.join(' '));
''' % (interval, fired, home, [list(p) for p in presses], result)


@unittest.skipUnless(shutil.which('node'), 'node is required to run the QML JavaScript')
class HomePressTests(unittest.TestCase):
    def opened(self, *presses):
        result = subprocess.run(['node', '-e', harness(presses)], capture_output=True, text=True, check=True)
        return [entry.split('@')[0] for entry in result.stdout.split()]

    def test_a_double_press_opens_the_overview(self):
        self.assertEqual(self.opened((0, 100), (200, 300)), ['--overview'])

    def test_a_double_press_with_a_slow_second_call_opens_the_overview(self):
        # Pressed 200 ms apart; the second gets here after the wait has gone
        # home, and still counts as the double by the presses' own times.
        self.assertEqual(self.opened((0, 100), (200, 450)), ['--home', '--overview'])

    def test_a_third_press_after_a_double_is_a_new_press(self):
        self.assertEqual(self.opened((0, 100), (200, 450), (350, 500)), ['--home', '--overview', '--home'])

    def test_presses_further_apart_than_a_double_never_open_the_overview(self):
        for gap in (300, 320, 600):
            opened = self.opened((0, 100), (gap, 100 + gap))
            self.assertIn('--home', opened, gap)
            self.assertNotIn('--overview', opened, gap)

    def test_one_press_goes_home(self):
        self.assertEqual(self.opened((0, 100)), ['--home'])

    def test_one_press_asks_for_the_home_page_and_a_double_does_not(self):
        for presses, asked in ((((0, 100),), True), (((0, 100), (200, 300)), False)):
            result = subprocess.run(['node', '-e', harness(presses, 'pages')], capture_output=True, text=True, check=True)
            self.assertEqual('omarchy.home.homePage' in result.stdout.split(), asked)

    def test_every_press_puts_the_search_away_at_once(self):
        # Before the wait for a second press, as the centers; a double too, so
        # the overview does not open under it.
        for presses in (((0, 100),), ((0, 100), (200, 300))):
            result = subprocess.run(['node', '-e', harness(presses, 'pages')], capture_output=True, text=True, check=True)
            calls = result.stdout.split()
            self.assertEqual(calls[0], 'omarchy.home.closeSearch')
            self.assertEqual(calls.count('omarchy.home.closeSearch'), len(presses))

    def test_a_press_hides_every_summoned_panel_at_once(self):
        # The Omarchy menu, the Wi-Fi QR code and the like, on the press itself.
        result = subprocess.run(['node', '-e', harness(((0, 100),), 'hidden')], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.split(), ['omarchy.menu@100', 'omarchy.wifiqr@100'])


if __name__ == '__main__':
    unittest.main()
