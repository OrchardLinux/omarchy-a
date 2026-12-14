"""New images trim their storage weekly with util-linux's fstrim.timer (test_package: installed tablets)."""
from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parents[1]


class Fstrim(unittest.TestCase):
    def test_a_new_image_enables_the_timer(self):
        lines = (PROJECT / 'system/assemble-rootfs').read_text().replace('\\\n', ' ').splitlines()
        self.assertTrue(any('systemctl --root' in line and ' enable ' in line and 'fstrim.timer' in line
                            for line in lines))
        self.assertIn("('timers.target.wants/fstrim.timer', 'fstrim.timer')",
                      (PROJECT / 'release/public_root.py').read_text())


if __name__ == '__main__':
    unittest.main()
