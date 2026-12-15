from pathlib import Path
import shutil
import subprocess
import unittest

MENU = Path(__file__).resolve().parents[1] / 'desktop/shell/shell/plugins/menu/Menu.qml'


class MenuGuardDiffTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'node is required to exercise menu guard updates')
    def test_menu_only_replaces_guard_maps_that_changed(self):
        menu = MENU.read_text()
        self.assertIn('diffGuardResults: Quickshell.env("OMARCHY_MENU_GUARD_DIFF") !== "0"', menu)
        self.assertIn('if (root.opened && changed) root.rebuildDisplay()', menu)
        start = menu.index('  function mapsEqual(')
        functions = menu[start:menu.index('\n  }\n', menu.index('  function updateGuardResults(')) + 4]
        script = """
const assert = require('node:assert/strict')
const when = {a: false, b: true}, checked = {}, disabled = {x: false}
const root = {diffGuardResults: true, whenResults: when, checkedResults: checked, disabledResults: disabled}
assert.equal(updateGuardResults({b: true, a: false}, {}, {x: false}), false)
assert.equal(root.whenResults, when)
assert.equal(root.checkedResults, checked)
assert.equal(root.disabledResults, disabled)
assert.equal(updateGuardResults({a: true, b: true}, {}, {y: false}), true)
assert.deepEqual(root.whenResults, {a: true, b: true})
assert.deepEqual(root.disabledResults, {y: false})
assert.equal(root.checkedResults, checked)
root.diffGuardResults = false
assert.equal(updateGuardResults({a: true, b: true}, {}, {y: false}), true)
assert.notEqual(root.checkedResults, checked)
"""
        subprocess.run(['node', '-e', functions + script], check=True)


    def test_focus_switched_from_the_control_center_asks_the_guards_again(self):
        # The control center's Focus tile sets Do Not Disturb on the service; without this the
        # Settings row kept the old state.
        menu = MENU.read_text()
        watch = menu[menu.index('shell.firstPartyServiceFor("omarchy.notifications")'):]
        watch = watch[:watch.index('\n  }\n')]
        self.assertIn('function onDoNotDisturbChanged() { guardInputsChanged.restart() }', watch)
