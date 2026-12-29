"""systemd does not hold up the start to print its progress on the serial console."""
from pathlib import Path
import configparser
import unittest

PROJECT = Path(__file__).resolve().parents[1]
DROP_IN = PROJECT / 'system/overlay/usr/lib/systemd/system.conf.d/20-omarchy-a-show-status.conf'


class ShowStatus(unittest.TestCase):
    def test_only_errors_reach_the_console(self):
        # Not "false": a unit that fails at start still says so there.
        config = configparser.ConfigParser()
        config.optionxform = str
        config.read_string(DROP_IN.read_text())
        self.assertEqual(config['Manager']['ShowStatus'], 'error')


if __name__ == '__main__':
    unittest.main()
