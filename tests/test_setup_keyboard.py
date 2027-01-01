import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
COMMAND = PROJECT / 'desktop/shell/bin/omarchy-setup-keyboard'
RULES = '''! layout
  no              Norwegian
! variant
  mac             no: Norwegian (Macintosh)
  mac             us: English (Macintosh, ABC, ANSI)
  nodeadkeys      no: Norwegian (no dead keys)
! option
  mac             not a layout
'''


class SetupKeyboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.labwc = self.home / '.config/labwc'
        self.labwc.mkdir(parents=True)
        self.choice = self.labwc / 'environment.d/50-keyboard-layouts.env'
        rules = self.home / 'base.lst'
        rules.write_text(RULES)
        # The menu and the notification, written down instead of shown.
        stubs = self.home / 'bin'
        stubs.mkdir()
        for name in ('omarchy-menu-select', 'omarchy-notification-send', 'omarchy-i18n'):
            stub = stubs / name
            stub.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" | tee "$HOME/{name}.log"\n')
            stub.chmod(0o755)
        self.env = {**os.environ, 'HOME': str(self.home), 'OMARCHY_XKB_RULES': str(rules),
                    'PATH': f'{stubs}:{os.environ["PATH"]}'}
        self.env.pop('XDG_CONFIG_HOME', None)

    def run_command(self, *args):
        # Stand-in for labwc: SIGHUP ends a sleep.
        labwc = subprocess.Popen(['sleep', '30'])
        self.addCleanup(labwc.wait)
        self.addCleanup(labwc.kill)
        result = subprocess.run(['bash', str(COMMAND), *args], capture_output=True, text=True,
                                env={**self.env, 'LABWC_PID': str(labwc.pid)})
        if result.returncode == 0 and args:
            self.assertEqual(labwc.wait(5), -1)
        else:
            self.assertIsNone(labwc.poll())
        return result

    def apply(self, *labels):
        result = self.run_command('--apply', json.dumps(labels))
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def written(self):
        return dict(line.split('=', 1) for line in self.choice.read_text().splitlines())

    def test_one_layout_needs_no_shortcut(self):
        self.assertEqual(self.apply('Norwegian (Macintosh)'), ['Norwegian (Macintosh)'])
        self.assertEqual(self.written(), {'XKB_DEFAULT_LAYOUT': 'no', 'XKB_DEFAULT_VARIANT': 'mac',
                                          'XKB_DEFAULT_OPTIONS': ''})

    def test_several_layouts_switch_with_both_alt_keys(self):
        self.assertEqual(self.apply('Swedish', 'English (US)', 'Norwegian (Macintosh)'),
                         ['Swedish', 'English (US)', 'Norwegian (Macintosh)'])
        # Not grp:alts_toggle: that takes AltGr, and with it @ on a Swedish keyboard.
        self.assertEqual(self.written(), {'XKB_DEFAULT_LAYOUT': 'se,us,no', 'XKB_DEFAULT_VARIANT': ',,mac',
                                          'XKB_DEFAULT_OPTIONS': 'grp:alt_altgr_toggle'})
        # Back to one: the shortcut goes too.
        self.apply('Swedish')
        self.assertEqual(self.written()['XKB_DEFAULT_OPTIONS'], '')

    def test_us_leads_a_layout_without_latin_letters(self):
        self.assertEqual(self.apply('Greek'), ['English (US)', 'Greek'])
        self.assertEqual(self.written()['XKB_DEFAULT_LAYOUT'], 'us,gr')

    def test_the_persons_own_file_and_options_stay(self):
        own = self.labwc / 'environment'
        text = 'FOO=1\nXKB_DEFAULT_LAYOUT = de\nXKB_DEFAULT_OPTIONS=compose:caps,grp:ctrl_space_toggle\n'
        own.write_text(text)
        self.apply('Swedish', 'English (US)')
        self.assertEqual(own.read_text(), text)
        self.assertEqual(self.written()['XKB_DEFAULT_OPTIONS'], 'compose:caps,grp:ctrl_space_toggle')

    def test_a_later_file_wins_and_the_choice_is_put_back(self):
        self.apply('Swedish')
        before = self.choice.read_text()
        (self.choice.parent / '90-mine.env').write_text('XKB_DEFAULT_LAYOUT=de\n')
        result = self.run_command('--apply', '["Danish"]')
        self.assertEqual(result.returncode, 1)
        self.assertIn('input.keyboardLayoutOverride', result.stderr)
        self.assertEqual(self.choice.read_text(), before)

    def test_nothing_or_an_unknown_layout_changes_nothing(self):
        self.assertEqual(self.run_command('--apply', '[]').returncode, 1)
        self.assertEqual(self.run_command('--apply', '["Klingon"]').returncode, 2)
        self.assertFalse(self.choice.exists())

    def menu(self):
        result = self.run_command()
        self.assertEqual(result.returncode, 0, result.stderr)
        arguments = (self.home / 'omarchy-menu-select.log').read_text().splitlines()
        split = arguments.index('--')
        return arguments[1:split], arguments[split:]

    def test_the_menu_starts_with_the_layouts_in_use(self):
        rows, options = self.menu()
        self.assertEqual(rows[0], 'English (US)')
        self.assertEqual(options[options.index('--selected') + 1], 'English (US)')
        self.assertIn('Norwegian (Macintosh)', rows)
        self.assertNotIn('not a layout', rows)
        self.assertEqual(len(rows), len(set(rows)))
        self.assertEqual(json.loads(options[options.index('--on-change') + 1]), [str(COMMAND), '--apply'])

        # Set by hand, one of them not in the list: shown first, by its XKB name.
        (self.labwc / 'environment').write_text('XKB_DEFAULT_LAYOUT=no,xx\nXKB_DEFAULT_VARIANT=mac,abc\n')
        rows, options = self.menu()
        self.assertEqual(rows[:2], ['Norwegian (Macintosh)', 'xx:abc'])
        self.assertEqual(options.count('--selected'), 2)


if __name__ == '__main__':
    unittest.main()
