"""Orchard's platform button service and omarchy-powerd: one owner per button."""
from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parents[1]


class Handoff(unittest.TestCase):
    def test_orchards_button_service_never_runs_beside_the_daemon(self):
        """One owner per button: orchard's platform layer enables orchard-buttons on every system;
        where omarchy-powerd is installed, the package's drop-in keeps it from starting."""
        from package_tree import system_files
        name = 'usr/lib/systemd/system/orchard-buttons.service.d/omarchy.conf'
        files = system_files()
        self.assertIn(name, files)
        dropin = (PROJECT / 'system/overlay' / name).read_text().splitlines()
        unit = (PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-powerd.service').read_text()
        daemon = next(line.split('=', 1)[1] for line in unit.splitlines() if line.startswith('ExecStart='))
        self.assertIn('[Unit]', dropin)
        self.assertIn('ConditionPathExists=!' + daemon, dropin)
        self.assertEqual(files[daemon.lstrip('/')][1], 0o755)
        # No Conflicts= between the two: a conflict inside one boot transaction lets systemd drop either.
        self.assertNotIn('orchard-buttons', unit)
        self.assertIn("'usr/lib/systemd/system/orchard-buttons.service.d/omarchy.conf' not in hashes",
                      (PROJECT / 'release/audit.py').read_text())

    def test_orchards_console_keyboard_never_runs_under_the_desktop(self):
        """orchard's platform layer enables its console touch keyboard on every system; Omarchy A's
        drop-in keeps it from starting, with the same condition as the buttons'."""
        from package_tree import system_files
        name = 'usr/lib/systemd/system/orchard-keyboard.service.d/omarchy.conf'
        self.assertIn(name, system_files())
        dropin = (PROJECT / 'system/overlay' / name).read_text().splitlines()
        self.assertIn('[Unit]', dropin)
        self.assertIn('ConditionPathExists=!/usr/libexec/omarchy-powerd', dropin)
        self.assertIn("'usr/lib/systemd/system/orchard-keyboard.service.d/omarchy.conf' not in hashes",
                      (PROJECT / 'release/audit.py').read_text())


if __name__ == '__main__':
    unittest.main()
