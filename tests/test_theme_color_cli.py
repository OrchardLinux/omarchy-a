from pathlib import Path
import os
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
OMARCHY = PROJECT / 'desktop/shell/bin/omarchy'
COLOR_SET = PROJECT / 'desktop/shell/bin/omarchy-theme-color-set'


class ThemeColorCliTest(unittest.TestCase):
    def test_scripts_pass_bash_syntax_check(self):
        for script in (OMARCHY, COLOR_SET):
            res = subprocess.run(['bash', '-n', str(script)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_omarchy_theme_list_and_current(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'themes/nord').mkdir(parents=True)
            (root / 'themes/cosmos').mkdir(parents=True)
            state = root / 'home/.local/state/omarchy/current'
            state.mkdir(parents=True)
            (state / 'theme.name').write_text('cosmos\n', encoding='utf-8')
            env = {**os.environ, 'OMARCHY_PATH': str(root), 'HOME': str(root / 'home')}

            listed = subprocess.run(['bash', str(OMARCHY), 'theme', 'list'], env=env, capture_output=True, text=True)
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertEqual(listed.stdout.splitlines(), ['cosmos', 'nord'])

            current = subprocess.run(['bash', str(OMARCHY), 'theme', 'current'], env=env, capture_output=True, text=True)
            self.assertEqual(current.returncode, 0, current.stderr)
            self.assertEqual(current.stdout.strip(), 'cosmos')

    def test_color_set_rejects_bad_key_or_hex(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            active = root / 'home/.local/state/omarchy/current/theme'
            active.mkdir(parents=True)
            (active / 'colors.toml').write_text('accent = "#c2aaf4"\n', encoding='utf-8')
            env = {**os.environ, 'OMARCHY_PATH': str(root), 'HOME': str(root / 'home')}

            bad_key = subprocess.run(['bash', str(COLOR_SET), 'bogus', '#ffffff'], env=env, capture_output=True, text=True)
            self.assertEqual(bad_key.returncode, 2)

            bad_hex = subprocess.run(['bash', str(COLOR_SET), 'accent', 'not-a-hex'], env=env, capture_output=True, text=True)
            self.assertEqual(bad_hex.returncode, 2)


if __name__ == '__main__':
    unittest.main()
