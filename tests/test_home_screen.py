"""The phone home screen: where it shows, what it holds, and how it reaches the rest of the shell."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SHELL = PROJECT / 'desktop/shell/shell'
HOME = SHELL / 'plugins/home'
CONFIG = PROJECT / 'desktop/shell/config/omarchy/shell.json'

# Logical sizes: iPhone 6/7/8, iPhone SE (1st), iPad mini/Air (portrait), a laptop.
IPHONE, IPHONE_SE, IPAD, LAPTOP = (375, 667), (320, 568), (768, 1024), (1920, 1080)


def node(script, *args):
    result = subprocess.run(['node', '-e', script, *map(str, args)], capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(result.stdout + result.stderr)
    return json.loads(result.stdout)


@unittest.skipUnless(shutil.which('node'), 'node is required for home model validation')
class HomeModel(unittest.TestCase):
    def model(self, expression):
        return node('const m = require(process.argv[1]); console.log(JSON.stringify(' + expression + '))',
                    HOME / 'HomeModel.js')

    def test_it_shows_on_touch_screens_of_a_phones_size_only(self):
        shown = self.model('[%s].map(([w, h, t]) => m.shownOn(t, w, h))' % ', '.join(
            json.dumps([w, h, touch]) for (w, h) in (IPHONE, IPHONE_SE, IPAD, LAPTOP, IPHONE[::-1])
            for touch in (True, False)))
        self.assertEqual(shown, [True, False, True, False, False, False, False, False, True, False])

    def test_a_phone_is_what_the_launcher_calls_one(self):
        launcher = (SHELL / 'launcher/LauncherModel.js').read_text()
        self.assertIn('var PHONE_WIDTH = %d' % self.model('m.PHONE_WIDTH'), launcher)

    def test_the_users_home_config_wins_over_the_default(self):
        config = self.model('m.homeConfig({home: {dock: ["a"]}}, {home: {dock: ["b"]}})')
        self.assertEqual(config, {'dock': ['a']})
        self.assertEqual(self.model('m.homeConfig({bar: {}}, {home: {dock: ["b"]}})'), {'dock': ['b']})
        self.assertEqual(self.model('m.homeConfig(null, null)'), {})

    def test_the_dock_is_one_row_of_distinct_desktop_ids(self):
        ids = self.model('m.dockIds({dock: ["foot.desktop", "foot", " firefox ", "a", "b", "c"]}, 4)')
        self.assertEqual(ids, ['foot', 'firefox', 'a', 'b'])
        self.assertEqual(self.model('m.dockIds({}, 4)'), [])

    def test_pages_are_the_users_or_every_app_cut_to_size(self):
        self.assertIsNone(self.model('m.pageIds({})'))
        self.assertEqual(self.model('m.pageIds({pages: [["a", "a.desktop"], "junk", []]})'), [['a'], []])
        self.assertEqual(self.model('m.paginate([1, 2, 3, 4, 5], 2)'), [[1, 2], [3, 4], [5]])
        self.assertEqual(self.model('m.paginate([], 16)'), [])

    def test_today_is_agents_weather_and_the_calendar_unless_the_user_says(self):
        self.assertEqual(self.model('m.todayIds({})'), ['omarchy.agents', 'omarchy.weather', 'omarchy.clock'])
        self.assertEqual(self.model('m.todayIds({today: ["omarchy.weather", "omarchy.weather", " "]})'),
                         ['omarchy.weather'])
        self.assertEqual(self.model('m.todayIds({today: []})'), [])

    def test_home_is_the_page_after_today(self):
        self.assertEqual(self.model('[m.homeIndex(true), m.pageCount(true, 2)]'), [1, 4])
        self.assertEqual(self.model('[m.homeIndex(false), m.pageCount(false, 0)]'), [0, 1])

    def test_an_iphone_page_holds_four_rows(self):
        # 667 high, less the bar (26), the dock, the dots and their margins.
        self.assertEqual(self.model('m.rowsFor(523, 90, 18, 20)'), 4)
        self.assertEqual(self.model('m.rowsFor(10, 90, 18, 20)'), 1)


class HomePlugin(unittest.TestCase):
    def test_it_is_a_first_party_service_on_by_default(self):
        manifest = json.loads((HOME / 'manifest.json').read_text())
        self.assertEqual(manifest['id'], 'omarchy.home')
        self.assertEqual(manifest['kinds'], ['service'])
        self.assertTrue((HOME / manifest['entryPoints']['service']).is_file())
        config = json.loads(CONFIG.read_text())
        self.assertNotIn('omarchy.home', config['disabledPlugins'])
        self.assertIn('omarchy.home', (SHELL / 'plugins/README.md').read_text())

    def test_the_screen_rule_is_the_models(self):
        home = (HOME / 'Home.qml').read_text()
        self.assertIn('HomeModel.shownOn(root.touchMode, all[i].width, all[i].height)', home)
        self.assertIn('Quickshell.env("OMARCHY_TOUCH_MODE") === "1"', home)

    def test_the_default_dock_is_in_the_default_config(self):
        dock = json.loads(CONFIG.read_text())['home']['dock']
        self.assertIn('org.omarchy.settings', dock)
        self.assertLessEqual(len(dock), 4)

    def test_search_is_the_launchers(self):
        home = (HOME / 'Home.qml').read_text()
        self.assertIn('launcher.openSearch()', home)
        self.assertIn('function openSearch()', (SHELL / 'launcher/Launcher.qml').read_text())

    def test_today_hosts_the_agents_panel_as_the_control_center_hosts_pages(self):
        agents = (SHELL / 'plugins/agents/Panel.qml').read_text()
        self.assertIn('readonly property Component pageContent: panel.content', agents)
        # Hosted, its popup never opens and the IPC target stays the bar's.
        self.assertIn('open: root.popupOpen', agents)
        self.assertIn('target: root.hosted ? "" : root.ipcTarget', agents)
        self.assertIn('registry.entryPointUrl(manifest, "barWidget")', (HOME / 'Home.qml').read_text())

    def test_weather_and_the_calendar_can_be_hosted_on_today(self):
        for name in ('weather', 'clock'):
            panel = (SHELL / 'plugins/panels' / name / 'Panel.qml').read_text()
            # Each gives Today its own small card; the popup is unchanged.
            self.assertIn('readonly property Component pageContent: Component {', panel, name)
            self.assertIn('open: root.popupOpen', panel, name)
        weather = (SHELL / 'plugins/panels/weather/Panel.qml').read_text()
        self.assertIn('target: root.hosted ? "" : root.ipcTarget', weather)

    def test_weather_and_the_calendar_cards_show_the_forecast_and_month(self):
        weather = (SHELL / 'plugins/panels/weather/Panel.qml').read_text()
        self.assertIn('model: root.forecastDays', weather)
        clock = (SHELL / 'plugins/panels/clock/Panel.qml').read_text()
        self.assertIn('Model.monthGrid(root.today.getFullYear(), root.today.getMonth()', clock)

    def test_today_has_no_dock_and_scrolls_to_the_bottom(self):
        home = (SHELL / 'plugins/home/Home.qml').read_text()
        self.assertIn('opacity: 1 - home.todayAmount', home)
        self.assertIn('HomeModel.rowsFor(home.appAreaHeight', home)


class HomeButton(unittest.TestCase):
    """One press of Home, with the shell and the keyboard stood in for."""

    def press(self, home_active):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            calls = tmp / 'calls'
            bin_dir = tmp / 'bin'
            bin_dir.mkdir()
            stubs = {
                'omarchy-shell': 'echo "omarchy-shell $*" >>"%s"\n'
                                 '[[ "$*" == *"omarchy.home active"* ]] && echo %s\n'
                                 '[[ "$*" == "lock status" ]] && echo \'{"secure":false}\'\n'
                                 'exit 0' % (calls, 'true' if home_active else 'false'),
                'omarchy-keyboard': 'echo "omarchy-keyboard $*" >>"%s"' % calls,
                'labwc': 'echo "labwc $*" >>"%s"' % calls,
            }
            for name, body in stubs.items():
                stub = bin_dir / name
                stub.write_text('#!/bin/bash\n' + body + '\n')
                stub.chmod(0o755)
            env = dict(os.environ, PATH='%s:%s' % (bin_dir, os.environ['PATH']), XDG_RUNTIME_DIR=str(tmp))
            subprocess.run(['bash', str(PROJECT / 'desktop/shell/bin/omarchy-home-button')], env=env, check=True, timeout=10)
            # The keyboard is hidden in the background; give it a moment to log.
            for _ in range(50):
                if not home_active or 'omarchy-keyboard hide' in calls.read_text():
                    break
                subprocess.run(['sleep', '0.05'])
            return calls.read_text().splitlines()

    def test_one_press_goes_home_where_a_home_screen_shows(self):
        calls = self.press(home_active=True)
        self.assertIn('omarchy-shell -q omarchy.home goHome', calls)
        self.assertIn('omarchy-keyboard hide', calls)
        self.assertNotIn('omarchy-shell omarchy.dock apps', calls)

    def test_one_press_opens_the_launcher_elsewhere(self):
        calls = self.press(home_active=False)
        self.assertEqual(calls[-1], 'omarchy-shell omarchy.dock apps')
        self.assertFalse([call for call in calls if 'goHome' in call or 'keyboard' in call])


if __name__ == '__main__':
    unittest.main()
