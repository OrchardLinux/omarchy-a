"""The Taptic Engine's per-board data: xr-hapticsd's settings files and feedbackd's board themes."""
import json
from pathlib import Path
import re
import unittest

SHARE = Path(__file__).resolve().parent.parent / 'system/overlay/usr/share'
CONF = SHARE / 'xr-hapticsd'
THEMES = SHARE / 'feedbackd/themes'
SOURCE = Path(__file__).resolve().parent.parent / 'desktop/configuration/xr-hapticsd.c'
# xr-hapticsd's limits (main(): the level stops at -3 dBFS, the carrier must lie in 40-500 Hz,
# a fade takes at most 8 periods).
RANGES = {'freq': (40, 500), 'level': (-60, -3), 'idle': (0.001, 600), 'fade': (0, 8)}


def settings(path):
    """{key: value} of a settings file, the way board_conf_load() reads it."""
    values = {}
    for line in path.read_text().splitlines():
        line = line.split('#', 1)[0].strip()
        if line:
            match = re.fullmatch(r'([a-z]+)\s*=\s*(-?[0-9.]+)', line)
            if not match:
                raise ValueError(f'{path.name}: not "key = value": {line}')
            values[match[1]] = float(match[2])
    return values


class BoardSettingsTests(unittest.TestCase):
    def test_settings_files_use_known_keys_within_range(self):
        files = sorted(CONF.glob('*.conf'))
        self.assertTrue(files)
        for path in files:
            for key, value in settings(path).items():
                self.assertIn(key, RANGES, path.name)
                low, high = RANGES[key]
                self.assertTrue(low <= value <= high, f'{path.name}: {key} = {value}')

    def test_daemon_reads_the_directory_and_keys(self):
        source = SOURCE.read_text()
        self.assertIn('#define BOARD_CONF_DIR\t"/usr/share/xr-hapticsd"', source)
        for key in RANGES:
            self.assertIn(f'!strcmp(key, "{key}")', source)

    def test_each_board_with_settings_has_a_theme_of_its_own(self):
        # A board whose actuator needs settings of its own also gets feedbackd's patterns for it,
        # found the same way: by the device tree compatible, in the system's theme directory.
        # A board that only sets the frequency and the fade keeps feedbackd's default patterns.
        for path in CONF.glob('*.conf'):
            if set(settings(path)) <= {'freq', 'fade'}:
                continue
            theme = json.loads((THEMES / f'{path.stem}.json').read_text())
            self.assertEqual(theme['name'], path.stem)
            self.assertEqual(theme['parent-name'], 'default')

    def test_board_themes_repeat_without_underflow(self):
        # feedbackd plays a VibraRumble as COUNT pulses of DURATION / COUNT - PAUSE ms in unsigned
        # arithmetic: a duration below COUNT * PAUSE wraps to a pulse of about 65 s.
        for path in CONF.glob('*.conf'):
            if not (THEMES / f'{path.stem}.json').is_file():
                continue
            theme = json.loads((THEMES / f'{path.stem}.json').read_text())
            for profile in theme['profiles']:
                for feedback in profile['feedbacks']:
                    if feedback['type'] == 'VibraRumble' and feedback.get('count', 1) > 1:
                        pulse = feedback['duration'] // feedback['count'] - feedback.get('pause', 0)
                        self.assertGreater(pulse, 0, f'{path.stem}: {feedback["event-name"]}')


if __name__ == '__main__':
    unittest.main()
