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

    def test_it_shows_on_every_touch_screen(self):
        shown = self.model('[%s].map(([w, h, t]) => m.shownOn(t, w, h))' % ', '.join(
            json.dumps([w, h, touch]) for (w, h) in (IPHONE, IPHONE_SE, IPAD, LAPTOP, IPHONE[::-1])
            for touch in (True, False)))
        # Phones and tablets alike, held either way; never on a mouse-driven screen.
        self.assertEqual(shown, [True, False, True, False, True, False, True, False, True, False])

    def test_a_phone_is_what_the_launcher_calls_one(self):
        launcher = (SHELL / 'plugins/home/GridModel.js').read_text()
        self.assertIn('var PHONE_WIDTH = %d' % self.model('m.PHONE_WIDTH'), launcher)

    def test_the_users_home_config_wins_over_the_default(self):
        config = self.model('m.homeConfig({home: {dock: ["a"]}}, {home: {dock: ["b"]}})')
        self.assertEqual(config, {'dock': ['a']})
        self.assertEqual(self.model('m.homeConfig({bar: {}}, {home: {dock: ["b"]}})'), {'dock': ['b']})
        self.assertEqual(self.model('m.homeConfig(null, null)'), {})

    def test_the_dock_is_one_row_of_distinct_desktop_ids(self):
        ids = self.model('m.dockIds({dock: ["foot.desktop", "foot", " firefox ", "a", "b", "c"]}, 4)')
        self.assertEqual(ids, ['foot', 'firefox', 'a', 'b'])
        # An empty home.dock is the user's choice: no dock.
        self.assertEqual(self.model('m.dockIds({dock: []}, 4)'), [])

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
        self.assertEqual(self.model('[m.homeIndex(true), m.pageCount(true, 2)]'), [1, 3])
        self.assertEqual(self.model('[m.homeIndex(false), m.pageCount(false, 0)]'), [0, 1])

    def test_recent_sits_between_today_and_the_app_pages(self):
        # Today, Recent, then the app pages; each comes and goes on its own.
        self.assertEqual(self.model('[m.recentIndex(true, true), m.firstAppIndex(true, true), m.pageCount(true, 2, true)]'),
                         [1, 2, 4])
        self.assertEqual(self.model('[m.recentIndex(false, true), m.firstAppIndex(false, true), m.pageCount(false, 0, true)]'),
                         [0, 1, 2])
        # No recent apps (a new device, cleared state): no Recent page.
        self.assertEqual(self.model('[m.recentIndex(true, false), m.firstAppIndex(true, false), m.pageCount(true, 2, false)]'),
                         [-1, 1, 3])

    def test_home_lands_on_recent_unless_home_start_says_apps(self):
        self.assertEqual(self.model('m.startPage({})'), 'recent')
        self.assertEqual(self.model('m.startPage({start: "apps"})'), 'apps')
        self.assertEqual(self.model('m.startPage({start: "junk"})'), 'recent')
        self.assertEqual(self.model('[m.homeIndex(true, true, "recent"), m.homeIndex(false, true, "recent")]'), [1, 0])
        # "apps": the first app page, with Recent still shown before it.
        self.assertEqual(self.model('[m.homeIndex(true, true, "apps"), m.homeIndex(false, true, "apps")]'), [2, 1])
        # Without recent apps Home lands on the first app page as before.
        self.assertEqual(self.model('[m.homeIndex(true, false, "recent"), m.homeIndex(false, false, "recent")]'), [1, 0])

    def test_recent_holds_installed_apps_newest_first_one_page_of_them(self):
        rows = json.dumps([{'id': 'foot', 'time': 9}, {'id': 'gone', 'time': 8}, {'id': 'folio.desktop', 'time': 7},
                           {'id': 'folio', 'time': 6}, {'id': '', 'time': 5}, {'id': 'omacalc', 'time': 4},
                           {'id': 'firefox', 'time': 3}])
        installed = '(id) => id !== "gone"'
        self.assertEqual(self.model('m.recentIds(%s, %s)' % (rows, installed)),
                         ['foot', 'folio.desktop', 'omacalc', 'firefox'])
        # As many as fit one page: rows times columns, as an app page.
        self.assertEqual(self.model('m.recentIds(%s, %s, 3)' % (rows, installed)), ['foot', 'folio.desktop', 'omacalc'])
        self.assertEqual(self.model('m.recentIds([], %s, 16)' % installed), [])
        self.assertEqual(self.model('m.recentIds(null, %s, 16)' % installed), [])

    def test_recent_keeps_the_order_it_was_shown_in(self):
        # An app launched from Recent moves to the front of the store, not of
        # the page; one forgotten or uninstalled leaves it, the rest stay put.
        self.assertEqual(self.model('m.heldOrder(["a", "b", "c"], ["b", "a", "c"])'), ['a', 'b', 'c'])
        self.assertEqual(self.model('m.heldOrder(["a", "b", "c"], ["c", "a"])'), ['a', 'c'])
        # A new app waits for the next time the order is taken.
        self.assertEqual(self.model('m.heldOrder(["a", "b"], ["new", "b", "a"])'), ['a', 'b'])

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

    def test_a_settings_file_without_a_dock_gets_the_default(self):
        dock = HomeModel().model('m.dockIds({}, 4)')
        self.assertEqual(dock, HomeModel().model('m.DOCK'))
        self.assertIn('org.omarchy.settings', dock)

    def test_the_default_dock_is_in_the_default_config(self):
        dock = json.loads(CONFIG.read_text())['home']['dock']
        self.assertIn('org.omarchy.settings', dock)
        self.assertLessEqual(len(dock), 4)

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

    def test_today_panels_stop_drawing_while_the_screen_is_locked(self):
        # A Today card left shown under the lock kept the GPU and the display
        # awake while the screen was dark (omarchy-a#562): the lock service
        # publishes its state and Today's panels are shown only while unlocked.
        home = (HOME / 'Home.qml').read_text()
        self.assertIn('item.hostShown = Qt.binding(function() { return root.todayShown && !SessionStatus.screenLocked })',
                      home)
        self.assertIn('property bool screenLocked: false', (SHELL / 'Commons/SessionStatus.qml').read_text())
        lock = (SHELL / 'plugins/lock/Service.qml').read_text()
        self.assertRegex(lock, r'Binding \{\s*target: SessionStatus\s*property: "screenLocked"\s*value: root\.locked\s*\}')

    def test_recent_is_the_searchs_store_shown_in_a_held_order(self):
        home = (HOME / 'Home.qml').read_text()
        search = (HOME / 'Search.qml').read_text()
        # One store, the search's, so two never write the same state file.
        self.assertIn('readonly property alias recentApps: recentAppStamps', search)
        self.assertEqual(home.count('RecentApps {'), 0)
        self.assertIn('search.recentApps.rows', home)
        # Taken when the page comes up or Home is pressed, held while shown.
        self.assertIn('HomeModel.heldOrder(home.recentHeld, root.recentIds)', home)
        self.assertIn('function takeRecent()', home)
        self.assertIn('HomeModel.homeIndex(root.hasToday, root.hasRecent, HomeModel.startPage(root.config))', home)

    def test_an_icon_on_recent_can_be_removed_from_it(self):
        menu = (HOME / 'AppMenu.qml').read_text()
        self.assertIn('Commons.I18n.t("home.removeFromRecent")', menu)
        self.assertIn('root.recent.forget(', menu)
        self.assertIn('recent: homeRecent', (HOME / 'Home.qml').read_text())
        strings = json.loads((PROJECT / 'desktop/shell/default/i18n/en/shell.json').read_text())
        self.assertEqual(strings['home.removeFromRecent'], 'Remove from Recent')
        self.assertEqual(strings['home.recent'], 'Recent')

    def test_the_default_config_lands_on_recent(self):
        self.assertEqual(json.loads(CONFIG.read_text())['home']['start'], 'recent')


if __name__ == '__main__':
    unittest.main()
