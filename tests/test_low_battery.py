"""An empty battery sleeps the tablet and keeps it asleep; it never powers it off."""
import atexit
import configparser
import functools
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
CONF = PROJECT / 'system/overlay/etc/UPower/UPower.conf.d/60-omarchy-a.conf'
SOURCE = PROJECT / 'desktop/configuration/powerd.c'


@functools.lru_cache(maxsize=1)
def compiled_binary():
    tmp = Path(tempfile.mkdtemp(prefix='omarchy-powerd-test-'))
    atexit.register(shutil.rmtree, tmp, True)
    binary = tmp / 'omarchy-powerd'
    cc = os.environ.get('CC', 'cc')
    pkg = subprocess.run(['pkg-config', '--cflags', '--libs', 'libsystemd'],
                         capture_output=True, text=True)
    extra = ['-DHAVE_SD_BUS', *shlex.split(pkg.stdout)] if pkg.returncode == 0 else []
    subprocess.run(
        [cc, '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99', str(SOURCE),
         *extra, '-lpthread', '-lm', '-o', str(binary)],
        check=True,
    )
    return binary


def setUpModule():
    # powerd.c builds against Linux headers (linux/input.h, netlink); a Mac
    # has none of them, so the binary is tested on Linux only.
    if not sys.platform.startswith('linux'):
        raise unittest.SkipTest('powerd.c needs Linux headers')
    compiled_binary()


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
    def battery_empty(self, root):
        res = subprocess.run(
            [str(compiled_binary()), '--test'],
            input=f'battery_empty {root}\n',
            capture_output=True, text=True, check=True, timeout=5,
        )
        return res.stdout.strip() == 'VAL 1'

    def test_empty_only_at_the_action_level_and_discharging(self):
        for status, capacity, empty in (('Discharging', 0, True), ('Discharging', 2, True),
                                        ('Discharging', 3, False), ('Charging', 0, False),
                                        ('Not charging', 1, False)):
            with self.subTest(status=status, capacity=capacity), tempfile.TemporaryDirectory() as root:
                supply(root, 'lightning', type='USB', online=1)
                supply(root, 'battery', type='Battery', status=status, capacity=capacity)
                self.assertEqual(self.battery_empty(root), empty)

    def test_no_battery_is_never_empty(self):
        with tempfile.TemporaryDirectory() as root:
            supply(root, 'lightning', type='USB', online=1)
            self.assertFalse(self.battery_empty(root))


class CMachine:
    def __init__(self):
        self._proc = subprocess.Popen(
            [str(compiled_binary()), '--test'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        self.state = 'ON'
        self.lock_ok = self.settle_due = self.inflight = self.playing = False
        self.no_suspend = self.hold_release = self.empty = False
        self.locking = self.wake_due = False
        self.aborts = 0

    def _sync_set(self):
        self._proc.stdin.write(
            f'm_set {self.state} {int(self.lock_ok)} {int(self.settle_due)} '
            f'{int(self.inflight)} {int(self.playing)} {int(self.no_suspend)} '
            f'{int(self.hold_release)} {self.aborts} {int(self.empty)} '
            f'{int(self.locking)} {int(self.wake_due)}\n'
        )
        self._proc.stdin.flush()
        assert self._proc.stdout.readline().strip() == 'OK'

    def handle(self, event):
        self._sync_set()
        self._proc.stdin.write(f'm_handle {event}\n')
        self._proc.stdin.flush()
        reply = self._proc.stdout.readline().strip()
        left, right = reply.split('|', 1)
        parts = left.split()
        self.state = parts[1]
        self.lock_ok = parts[2] == '1'
        self.settle_due = parts[3] == '1'
        self.inflight = parts[4] == '1'
        self.playing = parts[5] == '1'
        self.no_suspend = parts[6] == '1'
        self.hold_release = parts[7] == '1'
        self.aborts = int(parts[8])
        self.empty = parts[9] == '1'
        self.locking = parts[10] == '1'
        self.wake_due = parts[11] == '1'
        return right.split()

    def close(self):
        if self._proc.stdin and not self._proc.stdin.closed:
            self._proc.stdin.close()
        if self._proc.stdout and not self._proc.stdout.closed:
            self._proc.stdout.close()
        self._proc.wait(timeout=5)


class Machine(unittest.TestCase):
    def asleep(self):
        machine = CMachine()
        self.addCleanup(machine.close)
        machine.handle('power')                 # dark and locking
        machine.handle('lock-ok')
        machine.handle('settle')                # asleep
        self.assertEqual(machine.state, 'SUSPENDING')
        return machine

    def test_an_empty_battery_keeps_power_and_home_from_lighting(self):
        for key in ('power', 'home'):
            with self.subTest(key=key):
                machine = self.asleep()
                machine.empty = True
                self.assertEqual(machine.handle(key), [])
                self.assertEqual(machine.state, 'SUSPENDING')
                # The sleep the press ended settles again, dark.
                self.assertNotIn('light', machine.handle('sleep-ended'))
                self.assertEqual(machine.state, 'SETTLING')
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
