"""xdg-terminal-exec is pointed at foot, so Terminal=true entries have a terminal."""
from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parents[1]
LIST = PROJECT / 'system/overlay/etc/xdg/xdg-terminals.list'


class XdgTerminals(unittest.TestCase):
    def test_the_system_list_names_foot(self):
        text = LIST.read_text()
        names = [line.strip() for line in text.splitlines()
                 if line.strip() and not line.lstrip().startswith('#')]
        self.assertEqual(names, ['foot.desktop'])

    def test_the_package_installs_the_list(self):
        import sys
        sys.path.insert(0, str(PROJECT))
        from package_tree import system_files
        files = system_files()
        self.assertIn('etc/xdg/xdg-terminals.list', files)
        self.assertEqual(files['etc/xdg/xdg-terminals.list'][0], LIST.read_bytes())
        self.assertEqual(files['etc/xdg/xdg-terminals.list'][1], 0o644)


if __name__ == '__main__':
    unittest.main()
