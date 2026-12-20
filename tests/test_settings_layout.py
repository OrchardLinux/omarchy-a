"""Settings places every menu entry, and its rows read the menu as the menu does."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'desktop/shell'


@unittest.skipUnless(shutil.which('node'), 'node is required for the Settings model')
class SettingsLayoutTests(unittest.TestCase):
    def run_node(self, body):
        script = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const root = process.argv[1];
const MM = require(root + '/shell/plugins/menu/MenuModel.js');
const L = require(root + '/shell/settings/SettingsLayout.js');
const M = require(root + '/shell/settings/SettingsModel.js');
const menu = MM.mergeMenuSources(MM.parseMenuJsonc(fs.readFileSync(root + '/default/omarchy/omarchy-menu.jsonc', 'utf8')), [], 'Go');
const ctx = (extra) => Object.assign({ items: menu.items, itemOrder: menu.itemOrder, whenResults: {}, checkedResults: {}, disabledResults: {}, values: {}, missing: {} }, extra || {});
''' + body
        result = subprocess.run(['node', '-e', script, str(ROOT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_every_menu_entry_has_a_place(self):
        # An upstream update that adds a menu entry fails here until the entry
        # is given a place in Settings, or named as living elsewhere.
        self.run_node(r'''
assert.deepEqual(M.unplaced(L.SECTIONS, L.ELSEWHERE, menu.items, menu.itemOrder), []);
for (const s of L.SECTIONS) for (const g of s.groups) for (const r of g.rows)
  for (const id of [].concat(r.entry || [], r.toggle || [])) assert.ok(menu.items[id], s.id + ' places ' + id + ', which the menu does not have');
''')

    def test_a_pair_is_one_switch_that_runs_the_shown_entry(self):
        self.run_node(r'''
const spec = { toggle: ['trigger.toggle.maximize-windows-on', 'trigger.toggle.maximize-windows-off'], label: 'x' };
// Maximized: only "Off" is shown, so the switch is on and runs "Off".
let row = M.resolveRow(spec, ctx({ whenResults: { 'trigger.toggle.maximize-windows-on': false, 'trigger.toggle.maximize-windows-off': true } }), {});
assert.equal(row.kind, 'switch');
assert.equal(row.on, true);
assert.equal(row.entry.id, 'trigger.toggle.maximize-windows-off');
row = M.resolveRow(spec, ctx({ whenResults: { 'trigger.toggle.maximize-windows-on': true, 'trigger.toggle.maximize-windows-off': false } }), {});
assert.equal(row.on, false);
assert.equal(row.entry.id, 'trigger.toggle.maximize-windows-on');
// Neither shown: the switch does not apply here.
assert.equal(M.resolveRow(spec, ctx({ whenResults: { 'trigger.toggle.maximize-windows-on': false, 'trigger.toggle.maximize-windows-off': false } }), {}), null);
// A submenu's X On / X Off children become one switch too.
const specs = M.menuSpecs(ctx(), 'appearance.top-bar.indicators');
assert.deepEqual(specs[0], { toggle: ['appearance.top-bar.indicators.battery-percentage-on', 'appearance.top-bar.indicators.battery-percentage-off'] });
''')

    def test_a_command_checked_under_labwc_is_not_taken_for_hyprland(self):
        # omarchy-bar mentions Hyprland (a glassy bar's blur) but works here.
        import json
        import os
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            command = Path(directory) / 'omarchy-bar'
            command.write_text('#!/bin/sh\nhyprctl reload\n')
            command.chmod(0o755)
            env = dict(os.environ, PATH=directory, HYPRLAND_INSTANCE_SIGNATURE='')
            raw = subprocess.check_output([sys.executable, ROOT / 'shell/services/shell-facts.py',
                                           'commands', 'omarchy-bar', 'omarchy-absent'], env=env)
            result = json.loads(raw)
            self.assertEqual(result['hyprland'], {})
            self.assertEqual(result['missing'], {'omarchy-absent': True})

    def test_a_page_whose_rows_are_all_hidden_is_dimmed(self):
        # Touchpad Haptics on anything but a Dell XPS: every level's guard says no.
        self.run_node(r'''
const id = 'trigger.hardware.touchpad-haptics';
const kids = menu.itemOrder.filter(k => menu.items[k].parent === id);
assert.ok(kids.length > 0);
const hidden = {}; for (const k of kids) hidden[k] = false;
assert.equal(M.resolveRow({ entry: id }, ctx({ whenResults: hidden }), {}).available, false);
// Unanswered yet, or with one level shown, it opens.
assert.equal(M.resolveRow({ entry: id }, ctx(), {}).available, true);
hidden[kids[0]] = true;
assert.equal(M.resolveRow({ entry: id }, ctx({ whenResults: hidden }), {}).available, true);
''')

    def test_a_row_whose_command_is_missing_is_dimmed_and_tagged(self):
        self.run_node(r'''
const gaps = { toggle: ['appearance.windows.gaps-on', 'appearance.windows.gaps-off'] };
const commands = M.commandsIn(menu.items['appearance.windows.gaps-on'].action);
const missing = {}; for (const c of commands) missing[c] = true;
const row = M.resolveRow(gaps, ctx({ missing }), {});
assert.equal(row.available, commands.length === 0);
// A choice shows its current option as its value.
const corners = M.resolveRow({ entry: 'appearance.windows.corners' }, ctx({ checkedResults: { 'appearance.windows.corners.sharp': true } }), {});
assert.equal(corners.kind, 'choice');
assert.equal(corners.value, menu.items['appearance.windows.corners.sharp'].label);
assert.deepEqual(M.commandsIn('a=$(omarchy-foo x); omarchy-bar-set "$a" | grep omarchy'), ['omarchy-bar-set', 'omarchy-foo']);
''')

    def test_display_and_security_hold_the_idle_and_pin_controls(self):
        self.run_node(r'''
const I = require(root + '/shell/settings/IdleSettingsModel.js');
const t = k => k;
// Defaults: lock after 5 minutes, the screen off with it, PIN required.
const empty = {};
assert.equal(I.lockSeconds(empty), 300);
assert.equal(I.screenOffSeconds(empty), 0);
assert.equal(I.screenOffLabel(empty, t), 'settings.screenOffWithLock');
assert.equal(I.lockLabel(empty, t), 'settings.minutes5');
assert.equal(I.requirePin(empty), true);
// Screen off: only the times before the lock, then "when it locks" again.
assert.deepEqual(I.screenOffChoices(empty), [30, 60, 120, 0]);
assert.equal(I.nextScreenOff(empty), 30);
assert.equal(I.nextScreenOff({ idle: { blank: 120 } }), 0);
// A screen-off time not before the lock is the lock, as powerd reads it.
assert.equal(I.screenOffSeconds({ idle: { blank: 600, lock: 300 } }), 0);
assert.equal(I.screenOffLabel({ idle: { blank: 600, lock: 300 } }, t), 'settings.screenOffWithLock');
assert.equal(I.screenOffLabel({ idle: { blank: 120, lock: 300 } }, t), 'settings.minutes2');
// Lock after Never: every screen-off time, and Never for none.
assert.deepEqual(I.screenOffChoices({ idle: { lock: 0 } }), [30, 60, 120, 300, 600, 1800, 0]);
assert.equal(I.screenOffLabel({ idle: { lock: 0 } }, t), 'settings.never');
assert.equal(I.screenOffLabel({ idle: { lock: 0, blank: 1800 } }, t), 'settings.minutes30');
// Lock after cycles its list; a hand-edited time goes to the next above it.
assert.equal(I.nextLock(empty), 600);
assert.equal(I.nextLock({ idle: { lock: 1800 } }), 0);
assert.equal(I.nextLock({ idle: { lock: 150 } }), 300);
assert.equal(I.lockLabel({ idle: { lock: 45 } }, t), '45 s');
// Read as the idle service reads them.
assert.equal(I.secondsFromConfig(undefined, 300), 300);
assert.equal(I.secondsFromConfig('60', 300), 60);
assert.equal(I.secondsFromConfig(-1, 300), 300);
const cfg = {};
I.setRequirePin(cfg, false);
assert.equal(I.requirePin(cfg), false);
assert.equal(I.requirePin({ security: { requirePin: true } }), true);
I.setIdleSeconds(cfg, 'blank', 120);
assert.deepEqual(cfg.idle, { blank: 120 });
I.setIdleSeconds(cfg, 'lock', 600);
assert.deepEqual(cfg.idle, { blank: 120, lock: 600 });
assert.equal(cfg.security.requirePin, false);
// The rows live where asked: PIN under Security, Always on display under Display.
const lock = L.SECTIONS.find(s => s.id === 'security');
assert.ok(lock.groups.some(g => g.rows.some(r => r.page === 'lock')));
const display = L.SECTIONS.find(s => s.id === 'display');
assert.equal(display.page, 'display');
assert.equal(M.route('security/lock', L.SECTIONS, ctx()).page.page, 'lock');
''')
        settings = ROOT / 'shell/settings'
        display = (settings / 'DisplayPage.qml').read_text()
        self.assertIn('settings.alwaysOnDisplay', display)
        self.assertIn('settings.screenOffAfter', display)
        # Always on display is the idle service's Stay Awake, as the menu's.
        self.assertIn('page.idleService.setIdleEnabled(page.alwaysOn)', display)
        self.assertIn('Model.setIdleSeconds(cfg, "blank", next)', display)
        self.assertIn('usable: !page.alwaysOn', display)
        lock = (settings / 'LockPage.qml').read_text()
        self.assertIn('settings.requirePin', lock)
        self.assertIn('settings.lockAfter', lock)
        self.assertIn('usable: !page.alwaysOn', lock)
        content = (settings / 'SettingsContent.qml').read_text()
        self.assertIn('lock: "Lock"', content)
        # The labels are readable even if a catalog lags behind the page, and
        # the English catalog carries every new Settings string.
        self.assertIn('Commons.I18n.t("settings.alwaysOnDisplay", "Always on display")', display)
        self.assertIn('Commons.I18n.t("settings.screenOffAfter", "Screen off after")', display)
        self.assertIn('Commons.I18n.t("settings.requirePin", "Require PIN on wake")', lock)
        self.assertIn('Commons.I18n.t("settings.lockAfter", "Lock after")', lock)
        import json
        import re
        catalog = json.loads((ROOT / 'default/i18n/en/shell.json').read_text())
        model = (settings / 'IdleSettingsModel.js').read_text()
        keys = set(re.findall(r'"(settings\.[A-Za-z0-9]+)"', display + lock + model))
        keys -= {'settings.brightness', 'settings.rotationLock', 'settings.autoBrightness'}
        for key in sorted(keys):
            self.assertIn(key, catalog)

    def test_deep_links_and_state(self):
        self.run_node(r'''
// Every native page has a link of its own: Date & Time, Keyboard Shortcuts.
assert.deepEqual(M.route('datetime', L.SECTIONS, ctx()), { section: 'general', page: { kind: 'native', page: 'datetime', titleKey: 'settings.dateTime' } });
assert.deepEqual(M.route('keyboard/shortcuts', L.SECTIONS, ctx()).page.page, 'shortcuts');
assert.deepEqual(M.route('appearance/theme', L.SECTIONS, ctx()), { section: 'appearance', page: { kind: 'native', page: 'theme' } });
assert.deepEqual(M.route('setup.security', L.SECTIONS, ctx()), { section: 'security', page: { kind: 'menu', id: 'setup.security' } });
assert.deepEqual(M.route('nowhere', L.SECTIONS, ctx()), { section: '', page: null });
// A command that is here but Hyprland's: dimmed and tagged outside Hyprland.
const corners = M.resolveRow({ entry: 'appearance.windows.corners' }, ctx({ hyprland: Object.fromEntries(M.commandsIn(menu.items['appearance.windows.corners.sharp'].action).map(c => [c, true])) }), {});
assert.equal(corners.available, false);
assert.equal(corners.tag, 'Hyprland');
const found = M.search('wallpaper', L.SECTIONS, ctx(), {}, k => k);
assert.equal(found[0].key, 'appearance.background');
assert.equal(found[0].section, 'appearance');
''')


class SettingsPageHoldTests(unittest.TestCase):
    def test_a_page_with_data_to_read_slides_in_once_it_has_it(self):
        # Pages that read what they show (About, Theme, Wi-Fi network...)
        # say so with `ready`; Settings holds the page off screen until it
        # is loaded and ready, or half a second on.
        settings = ROOT / 'shell/settings'
        content = (settings / 'SettingsContent.qml').read_text()
        self.assertIn('nativeLoader.item.ready !== false', content)
        self.assertIn('if (win.holdPage) { win.navHeld = true; return }', content)
        self.assertIn('Timer { id: readyCap; interval: 500;', content)
        pages = [p.name for p in settings.glob('*Page.qml') if 'property bool ready' in p.read_text()]
        self.assertGreaterEqual(len(pages), 5, pages)


if __name__ == '__main__':
    unittest.main()
