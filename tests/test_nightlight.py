"""Night light: the gamma helper's colour maths, its packaging and the shell's wiring."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'desktop/configuration/nightlight.c'
SERVICE = PROJECT / 'desktop/shell/shell/plugins/services/nightlight/Service.qml'
MIGRATION = PROJECT / 'desktop/shell/migrations/1797201783.sh'
COMMAND = PROJECT / 'desktop/shell/bin/omarchy-toggle-nightlight'

HARNESS = r'''
#include "nightlight.c"

#include <assert.h>

int main(void)
{
	uint16_t table[3 * 257];
	double gain[3], last[3] = { 0, 0, 0 };
	int kelvin, c;

	/* Daylight changes nothing. */
	white_point(6500, gain);
	for (c = 0; c < 3; c++)
		assert(gain[c] == 1.0);

	/* Warmer: red stays, green and blue fall, blue furthest. */
	white_point(4000, gain);
	assert(gain[0] == 1.0);
	assert(fabs(gain[1] - 0.81) < 0.01);
	assert(fabs(gain[2] - 0.66) < 0.01);
	for (kelvin = KELVIN_MIN; kelvin <= KELVIN_DAY; kelvin += 100) {
		white_point(kelvin, gain);
		assert(gain[0] >= gain[1] && gain[1] >= gain[2]);
		for (c = 0; c < 3; c++)
			assert(gain[c] >= last[c] && gain[c] >= 0 && gain[c] <= 1);
		memcpy(last, gain, sizeof(last));
	}

	/* Three ramps, each from black to its channel's gain. */
	white_point(4000, gain);
	fill_ramps(table, 257, gain);
	assert(table[0] == 0 && table[256] == 65535);
	assert(table[257] == 0 && table[513] == (uint16_t)(65535.0 * gain[1] + 0.5));
	assert(table[514] == 0 && table[770] == (uint16_t)(65535.0 * gain[2] + 0.5));
	assert(table[128] == 32768);
	fill_ramps(table, 1, gain);
	assert(table[0] == 0);

	assert(parse_kelvin("4000", &kelvin) && kelvin == 4000);
	assert(!parse_kelvin("999", &kelvin));
	assert(!parse_kelvin("10001", &kelvin));
	assert(!parse_kelvin("4000K", &kelvin));
	assert(!parse_kelvin("", &kelvin));
	assert(!parse_kelvin(NULL, &kelvin));
	return 0;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'cc is required')
class NightlightMathsTests(unittest.TestCase):
    def test_white_point_ramps_and_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / 'harness.c'
            harness.write_text(HARNESS)
            subprocess.run([os.environ.get('CC', 'cc'), '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99',
                            '-DNIGHTLIGHT_TEST', '-I', str(SOURCE.parent), str(harness), '-lm',
                            '-o', str(Path(tmp) / 'harness')], check=True)
            subprocess.run([str(Path(tmp) / 'harness')], check=True)


@unittest.skipUnless(shutil.which('cc') and shutil.which('wayland-scanner') and
                     subprocess.run(['pkg-config', '--exists', 'wayland-client']).returncode == 0,
                     'cc, wayland-scanner and wayland-client are required')
class NightlightHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        subprocess.run(['make', '-C', str(PROJECT), f'BUILD={cls.tmp.name}', f'{cls.tmp.name}/omarchy-nightlight'],
                       check=True, stdout=subprocess.DEVNULL)
        cls.helper = Path(cls.tmp.name) / 'omarchy-nightlight'

    def run_helper(self, *args):
        env = {'XDG_RUNTIME_DIR': self.tmp.name}
        return subprocess.run([str(self.helper), *args], env=env, capture_output=True, text=True, timeout=10)

    def test_bad_arguments_are_refused(self):
        for args in ((), ('warm',), ('500',), ('4000', '5000')):
            with self.subTest(args=args):
                result = self.run_helper(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn('usage:', result.stderr)

    def test_without_a_display_it_fails_and_does_not_report_a_missing_gamma_table(self):
        for args in (('4000',), ('--check',)):
            with self.subTest(args=args):
                result = self.run_helper(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn('no Wayland display', result.stderr)


class NightlightShellTests(unittest.TestCase):
    def test_the_package_ships_the_helper(self):
        from package_tree import system_files
        self.assertEqual(system_files()['usr/libexec/omarchy-nightlight'][1], 0o755)

    def test_the_service_owns_the_helper_and_the_control_center_only_asks_it(self):
        service = SERVICE.read_text()
        self.assertIn('"/usr/libexec/omarchy-nightlight"', service)
        self.assertNotIn('hypr', service)
        # Exit status 2 is the helper's "no gamma table": the tile greys out.
        self.assertIn('if (exitCode === 2) root.available = false', service)
        # Greyed out until the helper has answered, which it is asked as the service loads.
        self.assertIn('property bool available: false', service)
        self.assertIn('Component.onCompleted: refresh()', service)
        center = (PROJECT / 'desktop/shell/shell/controlcenter/ControlCenter.qml').read_text()
        self.assertIn('shell.firstPartyServiceFor("omarchy.nightlight")', center)
        self.assertIn('root.nightlight.available === true', center)
        self.assertNotIn('omarchy-nightlight', center)

    def test_the_service_is_enabled_for_new_and_existing_users(self):
        defaults = json.loads((PROJECT / 'desktop/shell/config/omarchy/shell.json').read_text())
        self.assertNotIn('omarchy.nightlight', defaults['disabledPlugins'])
        with tempfile.TemporaryDirectory() as home:
            config = Path(home) / '.config/omarchy-ipad/shell.json'
            subprocess.run(['bash', str(MIGRATION)], env={**os.environ, 'HOME': home}, check=True,
                           stdout=subprocess.DEVNULL)
            self.assertFalse(config.exists())
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({'disabledPlugins': ['omarchy.media', 'omarchy.nightlight'], 'plugins': []}))
            subprocess.run(['bash', str(MIGRATION)], env={**os.environ, 'HOME': home}, check=True,
                           stdout=subprocess.DEVNULL)
            self.assertEqual(json.loads(config.read_text()), {'disabledPlugins': ['omarchy.media'], 'plugins': []})


@unittest.skipUnless(shutil.which('bash'), 'the command is bash')
class NightlightCommandTests(unittest.TestCase):
    """omarchy-toggle-nightlight, which the menu's and the Settings row's guards run."""

    def run_command(self, *args, shell_answer='printf \'{"enabled":true,"available":true}\\n\''):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'omarchy-shell'
            fake.write_text(f'#!/bin/bash\necho "$*" >> "{tmp}/calls"\n{shell_answer}\n')
            fake.chmod(0o755)
            result = subprocess.run(['bash', str(COMMAND), *args], capture_output=True, text=True,
                                    env={'PATH': f'{tmp}:{os.environ["PATH"]}'})
            calls = Path(tmp) / 'calls'
            return result, calls.read_text().splitlines() if calls.exists() else []

    def test_it_asks_the_shells_night_light_service(self):
        for args, call in (((), 'nightlight toggle'), (('toggle',), 'nightlight toggle'), (('on',), 'nightlight enable'),
                           (('off',), 'nightlight disable'), (('--status',), 'nightlight status')):
            with self.subTest(args=args):
                result, calls = self.run_command(*args)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(calls, [call])
        result, calls = self.run_command('warmer')
        self.assertEqual((result.returncode, calls), (1, []))

    def test_without_a_shell_the_status_is_off_and_unavailable(self):
        result, _ = self.run_command('--status', shell_answer='exit 1')
        self.assertEqual(json.loads(result.stdout), {'enabled': False, 'available': False})

    def test_the_package_ships_it_and_the_menu_offers_it_only_where_it_works(self):
        held = (PROJECT / 'desktop/upstream-commands-held').read_text()
        self.assertNotIn('omarchy-toggle-nightlight', held)
        menu = (PROJECT / 'desktop/shell/default/omarchy/omarchy-menu.jsonc').read_text()
        turn_on = next(line for line in menu.splitlines() if '"trigger.toggle.nightlight-on"' in line)
        self.assertIn('\'\\"available\\":false\'', turn_on)

    def test_the_menu_asks_again_when_the_night_light_changes_elsewhere(self):
        # The tile or the bar switching it must not leave the Settings row showing the old state.
        menu = (PROJECT / 'desktop/shell/shell/plugins/menu/Menu.qml').read_text()
        watch = menu[menu.index('shell.firstPartyServiceFor("omarchy.nightlight")'):]
        watch = watch[:watch.index('\n  }\n')]
        self.assertIn('function onEnabledChanged() { guardInputsChanged.restart() }', watch)
        self.assertIn('function onAvailableChanged() { guardInputsChanged.restart() }', watch)


if __name__ == '__main__':
    unittest.main()
