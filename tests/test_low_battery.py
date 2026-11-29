"""An empty battery turns the tablet off, never into sleep after sleep."""
import configparser
from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parents[1]
CONF = PROJECT / 'system/overlay/etc/UPower/UPower.conf.d/60-omarchy-a.conf'


class LowBattery(unittest.TestCase):
    def test_upower_powers_off_at_an_empty_battery(self):
        conf = configparser.ConfigParser()
        conf.read_string(CONF.read_text())
        self.assertEqual(conf['UPower']['CriticalPowerAction'], 'PowerOff')


if __name__ == '__main__':
    unittest.main()
