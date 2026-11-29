"""An empty battery sleeps the tablet and keeps it asleep; it never powers it off."""
import configparser
import importlib.machinery
import importlib.util
from pathlib import Path
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
CONF = PROJECT / 'system/overlay/etc/UPower/UPower.conf.d/60-omarchy-a.conf'
DAEMON = PROJECT / 'system/overlay/usr/libexec/omarchy-powerd'
loader = importlib.machinery.SourceFileLoader('omarchy_powerd_low_battery', str(DAEMON))
spec = importlib.util.spec_from_loader(loader.name, loader)
powerd = importlib.util.module_from_spec(spec)
loader.exec_module(powerd)


def supply(root, name, **fields):
    path = Path(root) / name
    path.mkdir()
    for key, value in fields.items():
        (path / key).write_text(f'{value}\n')


class UPowerAction(unittest.TestCase):
    def test_an_empty_battery_suspends_never_powers_off(self):
        conf = configparser.ConfigParser()
        conf.read_string(CONF.read_text())
        self.assertEqual(conf['UPower']['CriticalPowerAction'], 'Suspend')
        # upower refuses a suspend as its action without this.
        self.assertEqual(conf['UPower']['AllowRiskyCriticalPowerAction'], 'true')


class BatteryEmpty(unittest.TestCase):
    def test_empty_only_at_the_action_level_and_discharging(self):
        for status, capacity, empty in (('Discharging', 0, True), ('Discharging', 2, True),
                                        ('Discharging', 3, False), ('Charging', 0, False),
                                        ('Not charging', 1, False)):
            with self.subTest(status=status, capacity=capacity), tempfile.TemporaryDirectory() as root:
                supply(root, 'lightning', type='USB', online=1)
                supply(root, 'battery', type='Battery', status=status, capacity=capacity)
                self.assertEqual(powerd.battery_empty(Path(root)), empty)

    def test_no_battery_is_never_empty(self):
        with tempfile.TemporaryDirectory() as root:
            supply(root, 'lightning', type='USB', online=1)
            self.assertFalse(powerd.battery_empty(Path(root)))


class Machine(unittest.TestCase):
    def asleep(self):
        machine = powerd.Machine()
        machine.handle('power')                 # dark and locking
        machine.handle('lock-ok')
        machine.handle('settle')                # asleep
        self.assertEqual(machine.state, powerd.SUSPENDING)
        return machine

    def test_an_empty_battery_keeps_power_and_home_from_lighting(self):
        for key in ('power', 'home'):
            with self.subTest(key=key):
                machine = self.asleep()
                machine.empty = True
                self.assertEqual(machine.handle(key), [])
                self.assertEqual(machine.state, powerd.SUSPENDING)
                # The sleep the press ended settles again, dark.
                self.assertNotIn('light', machine.handle('sleep-ended'))
                self.assertEqual(machine.state, powerd.SETTLING)
                self.assertEqual(machine.handle(key), [])

    def test_a_charger_still_wakes_it(self):
        machine = self.asleep()
        machine.empty = True
        self.assertIn('light', machine.handle('wake'))

    def test_with_charge_a_press_lights_as_ever(self):
        machine = self.asleep()
        self.assertIn('light', machine.handle('power'))


if __name__ == '__main__':
    unittest.main()
