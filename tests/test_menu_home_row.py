import json
from pathlib import Path
import shutil
import subprocess
import unittest

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell'
MENU = SHELL / 'shell/plugins/menu/Menu.qml'
HOME = SHELL / 'shell/plugins/home/Home.qml'


class MenuHomeRowTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'node reads the menu as the menu does')
    def test_the_row_that_goes_home_is_named_home_and_left_out_at_home(self):
        menu = MENU.read_text()
        start = menu.index('  function isVisible(')
        visible = menu[start:menu.index('\n  }\n', start) + 4]
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const [shell, code] = process.argv.slice(1);
const MenuModel = require(shell + '/shell/plugins/menu/MenuModel.js');
const merged = MenuModel.mergeMenuSources(MenuModel.parseMenuJsonc(fs.readFileSync(shell + '/default/omarchy/omarchy-menu.jsonc', 'utf8')), [], 'Go');
const root = {items: merged.items, itemOrder: merged.itemOrder, whenResults: {}, homeInFront: false};
const isVisible = eval('(' + JSON.parse(code).trim() + ')');
const row = merged.items.apps;
assert.equal(row.label, 'Home');
assert.equal(row.title, 'Apps', 'the app list and its search results keep their name');
assert.equal(isVisible(row), true, 'shown over an app');
root.homeInFront = true;
assert.equal(isVisible(row), false, 'left out with Home in front');
assert.equal(isVisible(merged.items.system), true, 'other rows stay');
assert.equal(isVisible({...row, action: '', kind: 'menu'}), true, 'a row a user turned into a list stays');
"""
        result = subprocess.run(['node', '-e', script, str(SHELL), json.dumps(visible)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_home_is_in_front_only_with_nothing_over_it(self):
        home = HOME.read_text()
        start = home.index('readonly property bool inFront:')
        condition = home[start:home.index('\n\n', start)]
        self.assertIn('root.active', condition)
        self.assertIn('!(root.shell && root.shell.overviewOpen)', condition)
        self.assertIn('!window.minimized', condition)
        self.assertIn('root.homeService && root.homeService.inFront', MENU.read_text())

    def test_search_results_name_apps_by_the_title(self):
        self.assertIn('root.entry("apps").title || root.entry("apps").label', (SHELL / 'shell/plugins/home/Search.qml').read_text())
        self.assertIn('root.items.apps.title || root.items.apps.label', MENU.read_text())


if __name__ == '__main__':
    unittest.main()
