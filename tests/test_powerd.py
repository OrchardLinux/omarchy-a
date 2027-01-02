"""omarchy-powerd: the state machine (docs/power-and-lock.md), parsing, and real C99 daemon loop."""
import atexit
import functools
import json
import os
from pathlib import Path
import select
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET

import sealed  # noqa: F401: keeps the daemon away from the real session

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'desktop/configuration/powerd.c'

ON, GRACE, SETTLING, DARK, SUSPENDING = 'ON', 'GRACE', 'SETTLING', 'DARK', 'SUSPENDING'
STATES = (ON, GRACE, SETTLING, DARK, SUSPENDING)
EVENTS = ('power', 'home', 'wake', 'idle', 'settle', 'lock-ok', 'playing', 'not-playing',
          'suspend-refused', 'suspend-unavailable', 'suspend-blocked', 'suspend-busy', 'sleep-signal', 'sleep-ended',
          'sleep-aborted', 'timeout', 'grace-ended', 'lock')
ABORTS_BEFORE_DARK = 3
LOCK = ['block-input', 'dark', 'lock']
IDLE_GRACE_SECONDS = 8.0
SETTLE_SECONDS = 10.0
INPUT_EVENT = struct.Struct('llHHi')
EV_SYN, EV_KEY, EV_SW = 0, 1, 5
SYN_REPORT, SYN_DROPPED = 0, 3
SW_MACHINE_COVER = 0x10
KEY_POWER, KEY_WAKEUP, KEY_HOMEPAGE = 116, 143, 172
KEY_MUTE, KEY_VOLUMEDOWN, KEY_VOLUMEUP = 113, 114, 115


def input_event(event_type, code, value, when=None):
    when = time.monotonic() if when is None else when
    return INPUT_EVENT.pack(int(when), int(when % 1 * 1e6), event_type, code, value)


def key_capabilities(*codes):
    """Encode Linux input capability words for the architecture under test."""
    word_bits = struct.calcsize('@L') * 8
    words = [0] * (max(codes) // word_bits + 1)
    for code in codes:
        words[code // word_bits] |= 1 << (code % word_bits)
    return ' '.join(f'{word:x}' for word in reversed(words))


@functools.lru_cache(maxsize=1)
def libsystemd_flags():
    """The compiler flags for libsystemd (sd-bus), or None where it is missing.

    The package always builds powerd with sd-bus (the recipe's makedepends);
    a test machine without libsystemd's headers builds it without, and the
    D-Bus tests skip. CI sets OMARCHY_TEST_REQUIRE_SD_BUS so that never
    happens there unnoticed."""
    try:
        pkg = subprocess.run(['pkg-config', '--cflags', '--libs', 'libsystemd'],
                             capture_output=True, text=True)
    except FileNotFoundError:
        pkg = None
    if pkg is None or pkg.returncode != 0:
        if os.environ.get('OMARCHY_TEST_REQUIRE_SD_BUS'):
            raise AssertionError('libsystemd headers are missing (pkg-config libsystemd)')
        return None
    return shlex.split(pkg.stdout)


@functools.lru_cache(maxsize=1)
def compiled_binary():
    tmp = Path(tempfile.mkdtemp(prefix='omarchy-powerd-test-'))
    atexit.register(shutil.rmtree, tmp, True)
    binary = tmp / 'omarchy-powerd'
    cc = os.environ.get('CC', 'cc')
    flags = libsystemd_flags()
    extra = ['-DHAVE_SD_BUS', *flags] if flags is not None else []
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


class Harness:
    """Persistent `--test` subprocess for fast unit tests against the C99 binary."""

    def __init__(self):
        self._proc = subprocess.Popen(
            [str(compiled_binary()), '--test'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )

    def ask(self, cmd):
        self._proc.stdin.write(cmd + '\n')
        self._proc.stdin.flush()
        reply = self._proc.stdout.readline()
        if not reply:
            raise AssertionError('omarchy-powerd --test exited unexpectedly')
        return reply.rstrip('\n')

    def close(self):
        if self._proc.stdin and not self._proc.stdin.closed:
            self._proc.stdin.close()
        if self._proc.stdout and not self._proc.stdout.closed:
            self._proc.stdout.close()
        self._proc.wait(timeout=5)


_SHARED_HARNESS = None


def shared_harness():
    global _SHARED_HARNESS
    if _SHARED_HARNESS is None:
        _SHARED_HARNESS = Harness()
        atexit.register(_SHARED_HARNESS.close)
    return _SHARED_HARNESS


class Machine:
    def __init__(self):
        self.state = ON
        self.lock_ok = False
        self.settle_due = False
        self.inflight = False
        self.playing = False
        self.no_suspend = False
        self.hold_release = False
        self.aborts = 0
        self.empty = False
        self.locking = False
        self.wake_due = False

    def handle(self, event):
        h = shared_harness()
        assert h.ask(
            f'm_set {self.state} {int(self.lock_ok)} {int(self.settle_due)} '
            f'{int(self.inflight)} {int(self.playing)} {int(self.no_suspend)} '
            f'{int(self.hold_release)} {self.aborts} {int(self.empty)} '
            f'{int(self.locking)} {int(self.wake_due)}'
        ) == 'OK'
        reply = h.ask(f'm_handle {event}')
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


def run(machine, *events):
    actions = []
    for event in events:
        actions = machine.handle(event)
    return actions


def asleep():
    machine = Machine()
    run(machine, 'power', 'lock-ok', 'settle')
    return machine


class SupplyEvents(unittest.TestCase):
    def parse_supply_uevent(self, message):
        encoded = message.decode('latin1').replace('\0', '|')
        reply = shared_harness().ask('uevent ' + encoded)
        if reply == 'NONE':
            return None
        _, name, on = reply.split()
        return name, on == '1'

    def test_a_supplys_online_state_is_read_from_its_uevent(self):
        message = b'change@/devices/x/power_supply/lightning\0ACTION=change\0SUBSYSTEM=power_supply\0' \
                  b'POWER_SUPPLY_NAME=lightning\0POWER_SUPPLY_ONLINE=1\0'
        self.assertEqual(self.parse_supply_uevent(message), ('lightning', True))
        self.assertEqual(self.parse_supply_uevent(message.replace(b'ONLINE=1', b'ONLINE=0')), ('lightning', False))

    def test_other_uevents_are_ignored(self):
        self.assertIsNone(self.parse_supply_uevent(b'change@/x\0SUBSYSTEM=input\0POWER_SUPPLY_ONLINE=1\0'))
        self.assertIsNone(self.parse_supply_uevent(b'change@/x\0SUBSYSTEM=power_supply\0POWER_SUPPLY_NAME=battery\0'))

    def test_only_being_plugged_in_counts(self):
        h = shared_harness()
        h.ask('s_reset')
        self.assertEqual(h.ask('s_plug lightning 1'), 'VAL 1')
        self.assertEqual(h.ask('s_plug lightning 1'), 'VAL 0')
        self.assertEqual(h.ask('s_plug lightning 0'), 'VAL 0')
        self.assertEqual(h.ask('s_plug lightning 1'), 'VAL 1')


class Scenarios(unittest.TestCase):
    def test_power_darkens_at_once_and_sleeps_after_the_settle_time(self):
        machine = Machine()
        # Input is blocked first, in the same step as the dark, before the
        # shell is asked for the lock; it is let go once the lock holds.
        self.assertEqual(machine.handle('power'), LOCK + ['arm-settle'])
        self.assertEqual((machine.state, machine.locking), (SETTLING, True))
        self.assertEqual(machine.handle('lock-ok'), ['unblock-input'])
        self.assertFalse(machine.locking)
        self.assertEqual(machine.handle('settle'), ['suspend'])
        self.assertEqual(machine.state, SUSPENDING)

    def test_the_first_press_wakes(self):
        machine = asleep()
        self.assertEqual(machine.handle('power'), ['cancel-suspend', 'light', 'woke'])
        self.assertEqual(machine.state, ON)

    def test_home_wakes_too_but_never_darkens(self):
        machine = asleep()
        self.assertIn('light', machine.handle('home'))
        machine.handle('sleep-ended')
        self.assertEqual(machine.handle('home'), [])
        self.assertEqual(machine.state, ON)

    def test_a_press_after_the_panel_lit_is_a_command_even_while_the_sleep_finishes(self):
        machine = asleep()
        machine.handle('power')
        self.assertEqual(machine.handle('power'), LOCK + ['arm-settle'])
        run(machine, 'lock-ok')
        self.assertEqual(machine.handle('settle'), [])
        self.assertEqual(machine.state, SETTLING)
        self.assertEqual(machine.handle('sleep-ended'), ['take-inhibitor', 'suspend'])
        self.assertEqual(machine.state, SUSPENDING)

    def test_quick_presses_light_the_lock_screen_once_the_lock_holds(self):
        machine = Machine()
        for _ in range(5):
            self.assertIn('dark', machine.handle('power'))
            self.assertEqual(machine.state, SETTLING)
            # Before the lock holds a press lights nothing: it is kept.
            self.assertEqual(machine.handle('power'), [])
            self.assertEqual((machine.state, machine.wake_due), (SETTLING, True))
            self.assertEqual(machine.handle('home'), [])
            self.assertEqual(machine.handle('lock-ok'), ['unblock-input', 'cancel-settle', 'light', 'woke'])
            self.assertEqual((machine.state, machine.wake_due), (ON, False))
            # Once it holds, a press lights at once.
            machine.handle('power')
            machine.handle('lock-ok')
            self.assertEqual(machine.handle('power'), ['cancel-settle', 'light', 'woke'])

    def test_no_sleep_before_the_lock_is_confirmed(self):
        machine = Machine()
        run(machine, 'power', 'settle')
        self.assertEqual(machine.state, SETTLING)
        self.assertEqual(machine.handle('lock-ok'), ['unblock-input', 'suspend'])

    def test_a_lock_that_never_holds_stays_dark_and_blocked_whatever_is_pressed(self):
        # A hung shell: no answer ever comes. Nothing lights, nothing sleeps,
        # input stays blocked; there is no failed lock to light the desktop on.
        self.assertNotIn('lock-failed', EVENTS)
        machine = Machine()
        machine.handle('power')
        for event in ('power', 'home', 'wake', 'settle', 'power', 'playing', 'not-playing', 'home'):
            actions = machine.handle(event)
            self.assertNotIn('light', actions)
            self.assertNotIn('suspend', actions)
            self.assertNotIn('unblock-input', actions)
            self.assertNotEqual(machine.state, ON)
            self.assertTrue(machine.locking)
        self.assertIn('light', machine.handle('lock-ok'))

    def test_a_wake_without_a_button_stays_dark_and_sleeps_again(self):
        machine = asleep()
        self.assertEqual(machine.handle('sleep-ended'), ['take-inhibitor', 'arm-settle'])
        self.assertEqual(machine.state, SETTLING)
        self.assertEqual(machine.handle('settle'), ['suspend'])

    def test_touch_and_volume_are_not_inputs_of_the_dark_states(self):
        self.assertNotIn('touch', EVENTS)
        self.assertNotIn('volume', EVENTS)

    def test_playback_stays_dark_and_running_then_sleeps_when_it_stops(self):
        machine = Machine()
        run(machine, 'power', 'lock-ok')
        self.assertEqual(machine.handle('playing'), ['cancel-settle'])
        self.assertEqual(machine.state, DARK)
        self.assertEqual(machine.handle('not-playing'), ['arm-settle'])
        self.assertEqual(machine.state, SETTLING)
        self.assertEqual(machine.handle('settle'), ['suspend'])

    def test_a_block_inhibitor_found_at_the_last_moment_is_playback(self):
        machine = asleep()
        machine.handle('suspend-blocked')
        self.assertEqual((machine.state, machine.playing, machine.inflight), (DARK, True, False))
        self.assertEqual(machine.handle('not-playing'), ['arm-settle'])

    def test_a_refused_sleep_is_asked_for_again_dark_and_locked(self):
        machine = asleep()
        self.assertEqual(machine.handle('suspend-refused'), ['take-inhibitor', 'arm-retry'])
        self.assertEqual((machine.state, machine.inflight, machine.no_suspend), (SETTLING, False, False))
        self.assertEqual(machine.handle('settle'), ['suspend'])
        self.assertEqual(machine.handle('suspend-refused'), ['take-inhibitor', 'arm-retry'])
        self.assertIn('light', machine.handle('power'))

    def test_a_board_that_cannot_sleep_stays_dark_until_pressed_without_asking_again(self):
        machine = asleep()
        self.assertEqual(machine.handle('suspend-unavailable'), ['take-inhibitor'])
        self.assertEqual((machine.state, machine.inflight, machine.no_suspend), (DARK, False, True))
        self.assertEqual(run(machine, 'settle', 'playing', 'not-playing'), [])
        self.assertEqual(machine.state, DARK)
        self.assertIn('light', machine.handle('power'))
        self.assertEqual(run(machine, 'power', 'lock-ok', 'settle'), ['suspend'])

    def test_a_board_whose_suspend_keeps_aborting_backs_off_dark_and_locked(self):
        machine = asleep()
        for _ in range(ABORTS_BEFORE_DARK - 1):
            self.assertEqual(machine.handle('sleep-aborted'), ['take-inhibitor', 'arm-settle'])
            self.assertEqual(machine.handle('settle'), ['suspend'])
        self.assertEqual(machine.handle('sleep-aborted'), ['take-inhibitor', 'arm-backoff'])
        self.assertEqual((machine.state, machine.inflight), (SETTLING, False))
        self.assertEqual(machine.handle('settle'), ['suspend'])
        self.assertEqual(machine.handle('sleep-aborted'), ['take-inhibitor', 'arm-backoff'])
        run(machine, 'playing')
        self.assertEqual(machine.handle('not-playing'), ['arm-backoff'])
        self.assertIn('light', machine.handle('home'))
        self.assertEqual(machine.aborts, 0)
        self.assertEqual(run(machine, 'power', 'lock-ok', 'settle'), ['suspend'])

    def test_a_sleep_that_happened_ends_the_backoff(self):
        machine = asleep()
        for _ in range(ABORTS_BEFORE_DARK):
            run(machine, 'sleep-aborted', 'settle')
        self.assertEqual(machine.handle('sleep-ended'), ['take-inhibitor', 'arm-settle'])
        self.assertEqual(machine.aborts, 0)

    def test_a_cancelled_suspend_cannot_swallow_presses_for_ever(self):
        machine = asleep()
        machine.handle('power')
        self.assertEqual(machine.handle('timeout'), ['take-inhibitor'])
        self.assertIn('dark', machine.handle('power'))

    def test_a_suspend_that_did_not_happen_is_tried_again(self):
        for event in ('timeout', 'suspend-busy'):
            machine = asleep()
            self.assertEqual(machine.handle(event), ['take-inhibitor', 'arm-settle'])
            self.assertEqual(machine.state, SETTLING)

    def test_the_lock_screens_blank_timeout_leads_to_sleep(self):
        machine = Machine()
        run(machine, 'power', 'lock-ok', 'power', 'sleep-ended')
        self.assertEqual(machine.handle('idle'), ['dark', 'arm-grace'])
        run(machine, 'grace-ended', 'lock-ok')
        self.assertEqual(machine.handle('settle'), ['suspend'])

    def test_a_suspend_from_elsewhere_locks_and_darkens_before_it_is_let_through(self):
        machine = Machine()
        self.assertEqual(machine.handle('sleep-signal'), LOCK)
        self.assertEqual(machine.state, SUSPENDING)
        self.assertEqual(machine.handle('lock-ok'), ['unblock-input', 'release-inhibitor'])

    def test_a_suspend_this_daemon_asked_for_needs_nothing_more_from_the_signal(self):
        machine = asleep()
        self.assertEqual(machine.handle('sleep-signal'), [])


class IdleGrace(unittest.TestCase):
    def test_idle_waits_eight_seconds_before_requesting_lock(self):
        machine = Machine()
        self.assertEqual(machine.handle('idle'), ['dark', 'arm-grace'])
        self.assertEqual(machine.state, GRACE)
        self.assertEqual(machine.handle('settle'), [])
        self.assertEqual(machine.handle('playing'), [])
        self.assertEqual(machine.handle('grace-ended'), LOCK + ['arm-settle'])
        self.assertEqual(machine.state, SETTLING)
        self.assertIn('DEFAULT_IDLE_GRACE_SECONDS  8.0', SOURCE.read_text())

    def test_the_grace_is_no_lock_and_blocks_no_input(self):
        machine = Machine()
        actions = machine.handle('idle')
        self.assertNotIn('block-input', actions)
        self.assertFalse(machine.locking)

    def test_quick_wake_never_requests_lock_or_suspend(self):
        for event in ('power', 'home', 'wake'):
            machine = Machine()
            machine.handle('idle')
            self.assertEqual(machine.handle(event), ['cancel-grace', 'light', 'woke'])
            self.assertEqual(machine.handle('grace-ended'), [])
            self.assertEqual(machine.state, ON)

    def test_explicit_power_and_external_suspend_bypass_grace(self):
        machine = Machine()
        self.assertIn('lock', machine.handle('power'))
        machine = Machine()
        machine.handle('idle')
        actions = machine.handle('sleep-signal')
        self.assertIn('cancel-grace', actions)
        self.assertIn('lock', actions)
        self.assertNotIn('release-inhibitor', actions)
        self.assertEqual(machine.handle('lock-ok'), ['unblock-input', 'release-inhibitor'])

    def test_menu_lock_locks_at_once_also_during_grace(self):
        machine = Machine()
        self.assertEqual(machine.handle('lock'), LOCK + ['arm-settle'])
        self.assertEqual(machine.state, SETTLING)
        machine = Machine()
        machine.handle('idle')
        self.assertEqual(machine.handle('lock'), ['cancel-grace'] + LOCK + ['arm-settle'])
        self.assertEqual(machine.state, SETTLING)
        self.assertEqual(machine.handle('lock'), [])


class Exhaustive(unittest.TestCase):
    """Every input in every reachable state keeps the invariants."""

    def walk(self):
        start = Machine()
        seen, todo = {}, [(start, False)]
        def key(machine, dark):
            return (*sorted(vars(machine).items()), dark)
        seen[key(start, False)] = True
        while todo:
            machine, dark = todo.pop()
            for event in EVENTS:
                after = Machine()
                vars(after).update(vars(machine))
                actions = after.handle(event)
                now_dark = dark
                for action in actions:
                    if action == 'dark':
                        now_dark = True
                    elif action == 'light':
                        now_dark = False
                        yield 'light', event, machine, after, now_dark
                    elif action == 'suspend':
                        yield 'suspend', event, machine, after, now_dark
                    elif action == 'release-inhibitor':
                        yield 'release', event, machine, after, now_dark
                yield 'state', event, machine, after, now_dark
                if key(after, now_dark) not in seen:
                    seen[key(after, now_dark)] = True
                    todo.append((after, now_dark))

    def test_invariants(self):
        states = set()
        for kind, event, before, after, dark in self.walk():
            context = (event, vars(before), vars(after))
            states.add(after.state)
            if kind == 'state':
                self.assertIn(after.state, STATES, context)
                self.assertEqual(dark, after.state != ON, context)
                if after.state == SUSPENDING:
                    self.assertTrue(after.inflight, context)
                if after.state == DARK:
                    self.assertTrue(after.playing or after.no_suspend, context)
            elif kind == 'suspend':
                self.assertTrue(dark, context)
                self.assertTrue(after.lock_ok, context)
                self.assertEqual(after.state, SUSPENDING, context)
                self.assertIn(before.state, (SETTLING,), context)
            elif kind == 'light':
                # Never lit while a lock waits: no desktop before the lock holds.
                self.assertFalse(after.locking, context)
                self.assertTrue(event != 'lock-ok' or before.wake_due, context)
            if kind == 'state':
                # A lock that waits is always behind a dark screen.
                self.assertTrue(not after.locking or after.state != ON, context)
        self.assertEqual(states, set(STATES))

    def test_a_lock_blocks_input_before_it_asks_and_lets_go_only_when_it_holds(self):
        for kind, event, before, after, dark in self.walk():
            if kind != 'state':
                continue
            actions = Machine()
            vars(actions).update(vars(before))
            got = actions.handle(event)
            context = (event, vars(before), got)
            if 'lock' in got:
                self.assertIn('block-input', got, context)
                self.assertLess(got.index('block-input'), got.index('lock'), context)
                self.assertTrue(after.locking, context)
            if 'unblock-input' in got:
                self.assertEqual(event, 'lock-ok', context)
                self.assertFalse(after.locking, context)
            if before.locking and event != 'lock-ok':
                self.assertNotIn('unblock-input', got, context)
                self.assertTrue(after.locking, context)

    def test_power_and_home_always_light_a_dark_screen_once_the_lock_holds(self):
        for kind, event, before, after, dark in self.walk():
            if kind == 'state' and event in ('power', 'home') and before.state != ON:
                if before.locking:
                    self.assertEqual((after.state, after.wake_due), (before.state, True), (event, vars(before)))
                    lit = Machine()
                    vars(lit).update(vars(after))
                    self.assertIn('light', lit.handle('lock-ok'), (event, vars(before)))
                else:
                    self.assertEqual(after.state, ON, (event, vars(before)))

    def test_home_never_darkens(self):
        for kind, event, before, after, dark in self.walk():
            if kind == 'state' and event == 'home':
                # While a lock waits it is kept for the lock screen instead.
                self.assertEqual(after.state, before.state if before.locking else ON, vars(before))


class SmartCover(unittest.TestCase):
    def test_a_device_reports_the_cover_from_its_switch_bitmap(self):
        h = shared_harness()
        self.assertEqual(h.ask('reports_cover 10000'), 'VAL 1')
        self.assertEqual(h.ask('reports_cover 0 10001'), 'VAL 1')
        self.assertEqual(h.ask('reports_cover 1'), 'VAL 0')
        self.assertEqual(h.ask('reports_cover 0'), 'VAL 0')
        self.assertEqual(h.ask('reports_cover'), 'VAL 0')

    def test_power_and_home_come_from_any_device_that_has_them(self):
        h = shared_harness()
        self.assertEqual(h.ask('reports_keys ' + key_capabilities(116)), 'VAL 1')
        self.assertEqual(h.ask('reports_keys ' + key_capabilities(172)), 'VAL 1')
        self.assertEqual(h.ask('reports_keys ' + key_capabilities(114)), 'VAL 1')
        self.assertEqual(h.ask('reports_keys 30400 1f0000 0 0 0 0'), 'VAL 0')
        self.assertEqual(h.ask('reports_keys 1f0000 0 0 0 0'), 'VAL 0')
        self.assertEqual(h.ask('reports_keys'), 'VAL 0')

    def test_a_touchscreen_is_watched_if_it_reports_wakeup(self):
        h = shared_harness()
        word_bits = struct.calcsize('L') * 8

        def bitmap(*codes):
            words = [0] * (max(codes) // word_bits + 1)
            for code in codes:
                words[code // word_bits] |= 1 << (code % word_bits)
            return ' '.join(f'{word:x}' for word in reversed(words))

        self.assertEqual(h.ask(f'reports_keys {bitmap(330)}'), 'VAL 0')  # BTN_TOUCH
        self.assertEqual(h.ask(f'reports_keys {bitmap(330, KEY_WAKEUP)}'), 'VAL 1')

    def test_closing_locks_once_and_opening_wakes_once_across_both_sensors(self):
        h = shared_harness()
        h.ask('c_reset')
        self.assertEqual(h.ask('c_change 1 1'), 'VAL lock')
        self.assertEqual(h.ask('c_change 2 1'), 'VAL none')
        self.assertEqual(h.ask('c_change 1 0'), 'VAL none')
        self.assertEqual(h.ask('c_change 2 0'), 'VAL wake')
        self.assertEqual(h.ask('c_change 2 0'), 'VAL none')

    def test_a_lost_sensor_does_not_keep_the_cover_closed(self):
        h = shared_harness()
        h.ask('c_reset')
        h.ask('c_change 1 1')
        h.ask('c_forget 1')
        self.assertEqual(h.ask('c_change 2 1'), 'VAL lock')

    def test_closing_darkens_and_locks_and_opening_lights(self):
        machine = Machine()
        self.assertEqual(machine.handle('lock'), LOCK + ['arm-settle'])
        self.assertEqual(machine.handle('wake'), [])
        self.assertEqual(machine.handle('lock-ok'), ['unblock-input', 'cancel-settle', 'light', 'woke'])
        self.assertEqual(machine.state, ON)


class InputEventRecords(unittest.TestCase):
    @staticmethod
    def event(code, value, seconds=10):
        return INPUT_EVENT.pack(seconds, 123456, 1, code, value)

    def test_every_partial_record_boundary_is_reassembled(self):
        h = shared_harness()
        payload = self.event(116, 1) + self.event(116, 0)
        for split in range(1, INPUT_EVENT.size):
            with self.subTest(split=split):
                self.assertEqual(h.ask('i_reset'), 'OK')
                self.assertEqual(h.ask('i_feed ' + payload[:split].hex()), f'I 0 {split}')
                self.assertEqual(h.ask('i_feed ' + payload[split:].hex()),
                                 'I 2 0 1:116:1 1:116:0')
                self.assertEqual(h.ask('i_finish'), 'OK')

    def test_one_read_can_finish_a_partial_record_and_carry_more_records(self):
        h = shared_harness()
        events = [self.event(116, 1), self.event(116, 0), self.event(172, 1), self.event(114, 1)]
        payload = b''.join(events)
        split = INPUT_EVENT.size // 2
        self.assertEqual(h.ask('i_reset'), 'OK')
        self.assertEqual(h.ask('i_feed ' + payload[:split].hex()), f'I 0 {split}')
        tail = payload[split:-split]
        self.assertEqual(h.ask('i_feed ' + tail.hex()),
                         f'I 3 {INPUT_EVENT.size - split} 1:116:1 1:116:0 1:172:1')
        self.assertEqual(h.ask('i_feed ' + payload[-split:].hex()), 'I 1 0 1:114:1')

    def test_eof_rejects_and_clears_a_truncated_record(self):
        h = shared_harness()
        payload = self.event(116, 1)
        self.assertEqual(h.ask('i_reset'), 'OK')
        self.assertEqual(h.ask('i_feed ' + payload[:-1].hex()), f'I 0 {INPUT_EVENT.size - 1}')
        self.assertEqual(h.ask('i_finish'), 'ERR')
        self.assertEqual(h.ask('i_finish'), 'OK')

    def test_malformed_hex_and_an_oversized_batch_are_refused(self):
        h = shared_harness()
        self.assertEqual(h.ask('i_reset'), 'OK')
        for value in ('0', 'zz'):
            self.assertEqual(h.ask('i_feed ' + value), 'ERR')
        oversized = self.event(116, 1) * 65
        self.assertEqual(h.ask('i_feed ' + oversized.hex()), 'ERR')


class Buttons(unittest.TestCase):
    def test_evdev_mask_keeps_only_the_watched_keys_and_drops_motion(self):
        self.assertEqual(shared_harness().ask('input_masks'), 'MASK 1:113,114,115,116,143,172, 3: 4: 2:')

    def edge(self, name, down, when, lit=True):
        reply = shared_harness().ask(f'b_edge {name} {int(down)} {when} {int(lit)}')
        _, res, in_combo, woke = reply.split()
        self.home_in_combo = in_combo == '1'
        self.home_woke = woke == '1'
        return None if res == 'none' else res

    def events(self, edges, lit=True):
        shared_harness().ask('b_reset')
        out = []
        for name, down, when in edges:
            ev = self.edge(name, down, when, lit)
            if ev:
                out.append(ev)
        return out

    def test_a_short_press_on_a_lit_screen_darkens_on_release(self):
        shared_harness().ask('b_reset')
        self.assertIsNone(self.edge('power', True, 1.0, True))
        self.assertEqual(self.edge('power', False, 1.2, True), 'power')

    def test_power_with_home_held_does_nothing_for_dfu_and_restart(self):
        for edges in ([('power', True, 1.0), ('home', True, 1.1), ('home', False, 11), ('power', False, 11)],
                      [('home', True, 1.0), ('power', True, 1.1), ('power', False, 3.0), ('home', False, 3.1)],
                      [('power', True, 1.0), ('home', True, 1.1)]):
            with self.subTest(edges=edges):
                self.assertEqual(self.events(edges), ['home'])

    def test_a_short_home_and_power_press_takes_one_screenshot_on_release(self):
        for edges in ([('power', True, 1.0), ('home', True, 1.1), ('power', False, 1.3), ('home', False, 1.4)],
                      [('home', True, 1.0), ('power', True, 1.05), ('home', False, 1.3), ('power', False, 1.35)]):
            with self.subTest(edges=edges):
                self.assertEqual(self.events(edges), ['home', 'screenshot'])

    def test_a_screenshot_press_does_not_count_as_a_home_press(self):
        shared_harness().ask('b_reset')
        for name, down, when in (('power', True, 1.0), ('home', True, 1.1), ('home', False, 1.3), ('power', False, 1.4)):
            self.edge(name, down, when, True)
        self.assertTrue(self.home_in_combo)
        self.edge('home', True, 5.0, True)
        self.assertFalse(self.home_in_combo)

    def test_a_short_volume_down_and_power_press_takes_one_screenshot(self):
        for edges in ([('power', True, 1.0), ('volume-down', True, 1.1), ('power', False, 1.3), ('volume-down', False, 1.4)],
                      [('volume-down', True, 1.0), ('power', True, 1.05), ('volume-down', False, 1.3), ('power', False, 1.35)]):
            with self.subTest(edges=edges):
                self.assertEqual(self.events(edges), ['screenshot'])

    def test_volume_down_and_power_held_do_nothing(self):
        edges = [('volume-down', True, 1.0), ('power', True, 1.1), ('power', False, 11), ('volume-down', False, 11)]
        self.assertEqual(self.events(edges), [])

    def test_volume_down_alone_is_no_event(self):
        self.assertEqual(self.events([('volume-down', True, 1.0), ('volume-down', False, 1.1)]), [])
        edges = [('volume-down', True, 1.0), ('volume-down', False, 1.1), ('power', True, 2.0), ('power', False, 2.1)]
        self.assertEqual(self.events(edges), ['power'])

    def test_volume_down_and_power_is_no_home_combination(self):
        shared_harness().ask('b_reset')
        for name, down, when in (('power', True, 1.0), ('volume-down', True, 1.1), ('volume-down', False, 1.3), ('power', False, 1.4)):
            self.edge(name, down, when, True)
        self.assertFalse(self.home_in_combo)
        self.assertEqual(self.events([('home', True, 3.0), ('home', False, 3.1)]), ['home', 'home-up'])

    def test_the_volume_keys_device_is_read(self):
        width = struct.calcsize('L') * 8
        words = [0] * 4
        words[-1 - 114 // width] |= 1 << (114 % width)
        self.assertEqual(shared_harness().ask('reports_keys ' + ' '.join('%x' % w for w in words)), 'VAL 1')

    def test_volume_keys_step_on_the_press_and_its_repeats(self):
        h = shared_harness()
        h.ask('b_reset')
        self.assertEqual(h.ask('v_keys volume-up 1'), 'VAL 1')
        self.assertEqual(h.ask('v_keys volume-up 2'), 'VAL 1')
        self.assertEqual(h.ask('v_keys volume-up 0'), 'VAL 0')
        self.assertEqual(h.ask('v_keys volume-down 1'), 'VAL -1')
        self.assertEqual(h.ask('v_keys volume-down 2'), 'VAL -1')
        self.assertEqual(h.ask('v_keys volume-down 0'), 'VAL 0')
        self.assertEqual(h.ask('v_keys power 1'), 'VAL 0')

    def test_volume_down_while_power_is_held_is_the_screenshot_not_a_step(self):
        h = shared_harness()
        h.ask('b_reset')
        self.edge('power', True, 1.0, True)
        self.assertEqual(h.ask('v_keys volume-down 1'), 'VAL 0')
        self.edge('volume-down', True, 1.1, True)
        self.assertEqual(h.ask('v_keys volume-down 2'), 'VAL 0')
        # Volume Up is no chord here: it still steps.
        self.assertEqual(h.ask('v_keys volume-up 1'), 'VAL 1')
        self.edge('power', False, 1.3, True)
        self.edge('volume-down', False, 1.4, True)
        # Pressed first, Volume Down steps; Power after it takes the screenshot.
        self.assertEqual(h.ask('v_keys volume-down 1'), 'VAL -1')

    def test_volume_steps_land_on_multiples_of_five_within_the_range(self):
        h = shared_harness()
        for percent, steps, expected in ((45, 1, 50), (12, 1, 15), (12, -1, 10), (45, -1, 40), (98, 1, 100),
                                         (3, -1, 0), (100, 3, 100), (0, -2, 0), (12, 3, 25), (12, -3, 0),
                                         (150, -1, 100), (50, 0, 50)):
            with self.subTest(percent=percent, steps=steps):
                self.assertEqual(h.ask(f'v_step {percent} {steps}'), f'VAL {expected}')

    def test_wpctls_volume_is_read_in_percent_with_its_mute(self):
        # As a percent of the slider (Commons/VolumeCurve.js).
        h = shared_harness()
        self.assertEqual(h.ask('v_parse Volume: 0.59'), 'VAL 45 0')
        self.assertEqual(h.ask('v_parse Volume: 0.26 [MUTED]'), 'VAL 13 1')
        self.assertEqual(h.ask('v_parse Volume: 1.00'), 'VAL 100 0')
        for bad in ('nothing', 'Volume: x', 'Volume: -1'):
            self.assertEqual(h.ask('v_parse ' + bad), 'ERR')

    def test_the_side_switchs_mute_is_no_mute_key(self):
        h = shared_harness()
        for name, phys, switch in (('gpio-keys', 'gpio-keys/input0', 1), ('keys', 'gpio-keys/input0', 1),
                                   ('Apple SMC power/lid events', '', 1), ('SMC input', 'macsmc-input (0)', 1),
                                   ('USB Keyboard', 'usb-1/input0', 0), ('Magic Keyboard', '', 0)):
            with self.subTest(name=name):
                self.assertEqual(h.ask(f'v_switch {name}|{phys}'), f'VAL {switch}')

    def test_a_home_press_that_wakes_the_screen_opens_nothing(self):
        shared_harness().ask('b_reset')
        self.assertEqual(self.edge('home', True, 1.0, False), 'home')
        self.assertIsNone(self.edge('home', False, 1.1, True))
        self.assertTrue(self.home_woke)
        self.edge('home', True, 5.0, True)
        self.assertFalse(self.home_woke)

    def test_home_let_go_after_a_press_alone_is_the_home_action(self):
        self.assertEqual(self.events([('home', True, 1.0), ('home', False, 1.1)]), ['home', 'home-up'])
        self.assertEqual(self.events([('home', False, 1.1)]), [])

    def test_power_alone_still_darkens_after_a_screenshot(self):
        edges = [('power', True, 1.0), ('home', True, 1.1), ('home', False, 1.3), ('power', False, 1.4),
                 ('power', True, 3.0), ('power', False, 3.2)]
        self.assertEqual(self.events(edges), ['home', 'screenshot', 'power'])

    def hold(self, when):
        _, res, _, _ = shared_harness().ask(f'b_hold {when}').split()
        return None if res == 'none' else res

    def test_holding_power_opens_the_menu_while_still_held(self):
        shared_harness().ask('b_reset')
        self.assertIsNone(self.edge('power', True, 1.0, True))
        self.assertIsNone(self.hold(1.8))                  # not yet
        self.assertEqual(self.hold(2.0), 'power-long')     # 1 s in, still down
        self.assertIsNone(self.hold(3.0))                  # once
        self.assertIsNone(self.edge('power', False, 4.0, True))  # letting go does nothing more

    def test_a_long_hold_the_timer_missed_acts_on_release(self):
        self.assertEqual(self.events([('power', True, 1.0), ('power', False, 2.6)]), ['power-long'])

    def test_holding_power_with_home_or_volume_down_opens_no_menu(self):
        shared_harness().ask('b_reset')
        self.edge('power', True, 1.0, True)
        self.edge('volumedown', True, 1.1, True)
        self.assertIsNone(self.hold(3.0))

    def test_a_dark_screen_wakes_on_the_press(self):
        self.assertEqual(self.events([('power', True, 1.0), ('power', False, 1.1)], lit=False), ['power'])

    def test_only_a_running_playback_stream_counts(self):
        h = shared_harness()
        def node(media, state):
            return {'info': {'state': state, 'props': {'media.class': media}}}
        self.assertEqual(h.ask('streams ' + json.dumps([node('Stream/Output/Audio', 'running')])), 'VAL 1')
        for nodes in ([node('Stream/Output/Audio', 'idle')], [node('Stream/Input/Audio', 'running')],
                      [node('Audio/Sink', 'running')], [{'type': 'PipeWire:Interface:Core'}], []):
            self.assertEqual(h.ask('streams ' + json.dumps(nodes)), 'VAL 0')
        self.assertEqual(h.ask('streams not json'), 'VAL 0')

    def test_monitor_updates_carry_only_what_changed(self):
        # pw-dump --monitor: first the whole graph, then only changed objects,
        # and "info": null for an object that is gone.
        h = shared_harness()
        def node(ident, state=None, media=None):
            info = {}
            if state is not None:
                info['state'] = state
            if media is not None:
                info['props'] = {'media.class': media}
            return {'id': ident, 'type': 'PipeWire:Interface:Node', 'info': info}
        h.ask('monitor_reset')
        graph = [{'id': 0, 'type': 'PipeWire:Interface:Core', 'info': {'name': 'pipewire-0'}},
                 node(40, 'suspended', 'Audio/Sink'), node(70, 'idle', 'Stream/Output/Audio')]
        self.assertEqual(h.ask('monitor ' + json.dumps(graph)), 'VAL 0')
        self.assertEqual(h.ask('monitor ' + json.dumps([node(70, 'running')])), 'VAL 1')
        self.assertEqual(h.ask('monitor ' + json.dumps([node(40, 'running', 'Audio/Sink')])), 'VAL 1')
        self.assertEqual(h.ask('monitor ' + json.dumps([node(70, 'idle', 'Stream/Output/Audio')])), 'VAL 0')
        self.assertEqual(h.ask('monitor ' + json.dumps([node(71, 'running', 'Stream/Output/Audio')])), 'VAL 1')
        self.assertEqual(h.ask('monitor ' + json.dumps([{'id': 71, 'info': None}])), 'VAL 0')
        self.assertEqual(h.ask('monitor ' + json.dumps([node(72, 'running', 'Stream/Input/Audio')])), 'VAL 0')
        self.assertEqual(h.ask('monitor []'), 'VAL 0')
        self.assertEqual(h.ask('monitor not json'), 'ERR')


class Integration(unittest.TestCase):
    def test_labwc_leaves_power_to_the_daemon_and_keeps_volume_on_the_lock_screen(self):
        tree = ET.fromstring((PROJECT / 'desktop/shell/labwc-rc.xml').read_bytes())
        self.assertEqual(tree.findall("./keyboard/keybind[@key='XF86PowerOff']"), [])
        home = tree.find("./keyboard/keybind[@key='XF86HomePage']")
        self.assertIsNone(home.get('allowWhenLocked'))
        for key in ('XF86AudioRaiseVolume', 'XF86AudioLowerVolume', 'XF86AudioMute'):
            self.assertEqual(tree.find(f"./keyboard/keybind[@key='{key}']").get('allowWhenLocked'), 'yes')

    def test_a_held_key_on_the_lock_screen_wakes_once(self):
        view = (PROJECT / 'desktop/shell/shell/plugins/lock/LockView.qml').read_text()
        start = view.index('Keys.onPressed')
        indent = start - view.rindex('\n', 0, start) - 1
        keys = view[start:]
        keys = keys[:keys.index('\n' + ' ' * indent + '}\n')]
        self.assertIn('if (!event.isAutoRepeat) root.wakeRequested()', keys)
        self.assertEqual(keys.count('wakeRequested()'), 1)

    def test_every_way_to_dark_uses_the_same_client_and_the_decided_times(self):
        client = '/usr/libexec/omarchy-powerctl'
        lock = (PROJECT / 'desktop/shell/shell/plugins/lock/Service.qml').read_text()
        idle = (PROJECT / 'desktop/shell/shell/plugins/services/idle/Service.qml').read_text()
        self.assertIn(f'["{client}", "idle"]', lock)
        # The idle lock is the daemon's own timer: the shell only sends the
        # user's timeout and holds it off for idle inhibitors. It never sends
        # `idle` or locks itself, so nothing can lock twice.
        self.assertIn(f'["{client}",\n      (root.powerdHeld ? "active " : "idle-config ") + root.powerdIdleSeconds + " " + root.powerdScreenOffSeconds]', idle)
        # The screen-off time (Settings › Display) is the daemon's too, and an
        # inhibitor holds off whichever of the two comes first.
        self.assertIn('secondsFromConfig(idleConfig.blank, defaultScreenOffSeconds)', idle)
        self.assertIn('enabled: root.powerdFirstSeconds > 0', idle)
        self.assertNotIn('blank-config', idle)
        self.assertNotIn('"idle"]', idle)
        self.assertNotIn('omarchy-system-lock', idle)
        self.assertNotIn(' dim"', idle)
        self.assertIn('"1" ? 30000 : 5000', lock)
        self.assertIn('DEFAULT_SETTLE_SECONDS      10.0', SOURCE.read_text())

    def test_a_new_installs_first_lock_stays_lit_ten_minutes_until_its_first_unlock(self):
        lock = (PROJECT / 'desktop/shell/shell/plugins/lock/Service.qml').read_text()
        self.assertIn('readonly property int firstLockMs: 600000', lock)
        self.assertIn('stateHome + "/omarchy/first-lock-done"', lock)
        self.assertIn('path: root.startLocked ? root.firstLockMark : ""', lock)
        self.assertIn('firstLock ? Math.max(interval, firstLockMs) : interval', lock)
        unlock = lock[lock.index('function finishUnlock()'):]
        self.assertIn('firstLockDone.running = true', unlock[:unlock.index('\n  }\n')])

    def test_the_daemon_is_enabled_and_executable(self):
        from package_tree import system_files
        self.assertIn("'omarchy-powerd.service'", (PROJECT / 'release/public_root.py').read_text())
        files = system_files()
        self.assertEqual(files['usr/libexec/omarchy-powerd'][1], 0o755)
        self.assertEqual(files['usr/libexec/omarchy-powerctl'][1], 0o755)
        self.assertEqual(files['usr/lib/systemd/system/omarchy-powerd.service'][1], 0o644)
        self.assertIn("multi-user.target.wants/omarchy-powerd.service", (PROJECT / 'release/audit.py').read_text())

    def test_the_daemon_is_never_killed_for_memory_goes_first_and_stays_in_ram(self):
        unit = (PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-powerd.service').read_text().splitlines()
        self.assertIn('OOMScoreAdjust=-1000', unit)
        self.assertIn('Nice=-10', unit)
        self.assertIn('LimitMEMLOCK=infinity', unit)
        # No realtime policy: a spinning thread could starve the system.
        self.assertFalse([line for line in unit if line.startswith('CPUScheduling')])
        source = SOURCE.read_text()
        self.assertIn('mlockall(MCL_CURRENT | MCL_FUTURE | MCL_ONFAULT)', source)
        # Its children run at the normal priority.
        self.assertEqual(source.count('child_normal_priority();'), 3)

    def test_assemble_enables_no_unit_of_the_overlay_which_joins_the_root_later(self):
        lines = [line for line in (PROJECT / 'system/assemble-rootfs').read_text().splitlines()
                 if 'systemctl --root' in line and ' enable ' in line]
        self.assertTrue(lines)
        overlay = PROJECT / 'system/overlay/usr/lib/systemd/system'
        for line in lines:
            for word in line.split():
                if word.endswith(('.service', '.socket', '.timer')):
                    self.assertFalse((overlay / word).exists(), word)
        unit = PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-powerd.service'
        self.assertIn('ExecStart=/usr/libexec/omarchy-powerd', unit.read_text())


class Brightness(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.panel = self.work / 'backlight/panel'
        self.panel.mkdir(parents=True)
        (self.panel / 'brightness').write_text('20\n')
        (self.panel / 'max_brightness').write_text('2000\n')
        self.power = self.panel / 'bl_power'
        self.remembered = self.work / 'state/brightness'
        self.sock = self.work / 'ctl'
        self.init_bl(0.0)

    def init_bl(self, fade):
        shared_harness().ask(f'bl_init {self.work / "backlight"} {self.remembered} {self.sock} {fade}')

    def level(self):
        return int((self.panel / 'brightness').read_text())

    def test_the_first_boot_without_a_remembered_level_is_full_bright(self):
        self.power.write_text('4\n')
        shared_harness().ask('bl_restore')
        self.assertEqual(self.level(), 2000)
        self.assertEqual(self.power.read_text(), '0\n')

    def test_dark_and_boot_restore_work_without_bl_power(self):
        (self.panel / 'brightness').write_text('1200\n')
        shared_harness().ask('bl_dark 10.0')
        self.assertEqual(self.level(), 0)
        self.assertEqual(self.remembered.read_text(), '1200\n')
        self.init_bl(0.0)
        shared_harness().ask('bl_restore')
        self.assertEqual(self.level(), 1200)
        self.assertFalse(self.power.exists())

    def test_a_remembered_level_too_dim_to_see_is_raised(self):
        self.remembered.parent.mkdir()
        self.remembered.write_text('3\n')
        shared_harness().ask('bl_restore')
        self.assertEqual(self.level(), 100)

    def test_fade_is_eased_interruptible_and_keeps_requested_brightness(self):
        (self.panel / 'brightness').write_text('1200\n')
        self.power.write_text('0\n')
        self.init_bl(0.24)
        shared_harness().ask('bl_dark 10.0')
        self.assertEqual(self.level(), 1200)
        shared_harness().ask('bl_tick 10.12')
        self.assertAlmostEqual(self.level(), 600, delta=1)
        shared_harness().ask('bl_light 10.12')
        reply = shared_harness().ask('bl_tick 10.36')
        self.assertEqual(self.level(), 1200)
        self.assertEqual(reply, 'VAL 0 1200')
        self.assertEqual(self.power.read_text(), '0\n')

    def test_dark_fade_blanks_at_zero_and_light_unblanks_before_fading_up(self):
        (self.panel / 'brightness').write_text('1200\n')
        self.power.write_text('0\n')
        self.init_bl(0.24)
        shared_harness().ask('bl_dark 10.0')
        shared_harness().ask('bl_tick 10.12')
        self.assertGreater(self.level(), 0)
        self.assertEqual(self.power.read_text(), '0\n')
        shared_harness().ask('bl_tick 10.25')
        self.assertEqual(self.level(), 0)
        self.assertEqual(self.power.read_text(), '4\n')
        (self.panel / 'brightness').write_text('800\n')
        shared_harness().ask('bl_light 11.0')
        self.assertEqual(self.power.read_text(), '0\n')
        self.assertEqual(self.level(), 0)
        shared_harness().ask('bl_tick 11.12')
        self.assertAlmostEqual(self.level(), 600, delta=1)
        shared_harness().ask('bl_tick 11.25')
        self.assertEqual(self.level(), 1200)
        self.assertEqual(self.remembered.read_text(), '1200\n')

    def test_dark_blanks_even_if_brightness_is_already_zero(self):
        (self.panel / 'brightness').write_text('0\n')
        self.power.write_text('0\n')
        self.init_bl(0.24)
        shared_harness().ask('bl_dark 10.0')
        self.assertEqual(self.level(), 0)
        self.assertEqual(self.power.read_text(), '4\n')

    def test_dark_fade_blanks_when_a_frame_rounds_to_zero_before_the_end(self):
        (self.panel / 'brightness').write_text('10\n')
        self.power.write_text('0\n')
        self.init_bl(1.0)
        shared_harness().ask('bl_dark 10.0')
        self.assertEqual(shared_harness().ask('bl_tick 10.5'), 'VAL 1 10')
        self.assertEqual(self.level(), 5)
        self.assertEqual(self.power.read_text(), '0\n')
        self.assertEqual(shared_harness().ask('bl_tick 10.9'), 'VAL 0 10')
        self.assertEqual(self.level(), 0)
        self.assertEqual(self.power.read_text(), '4\n')

    def test_suspend_finishes_a_dark_transition_before_freezing(self):
        self.power.write_text('0\n')
        self.init_bl(0.24)
        shared_harness().ask('bl_dark 10.0')
        self.assertEqual(shared_harness().ask('bl_finish_dark'), 'VAL 0')
        self.assertEqual(self.level(), 0)
        self.assertEqual(self.power.read_text(), '4\n')

    def test_shutdown_keeps_a_changed_level_but_never_a_dark_panel(self):
        (self.panel / 'brightness').write_text('700\n')
        shared_harness().ask('bl_stop')
        self.assertEqual(self.remembered.read_text(), '700\n')
        (self.panel / 'brightness').write_text('0\n')
        shared_harness().ask('bl_stop')
        self.assertEqual(self.remembered.read_text(), '700\n')

    def test_a_restart_while_dimmed_leaves_the_users_level_for_the_next_daemon(self):
        (self.panel / 'brightness').write_text('1000\n')
        shared_harness().ask('bl_set_dim 1600 1000')
        shared_harness().ask('bl_stop')
        self.assertEqual(self.level(), 1600)
        self.assertEqual(self.remembered.read_text(), '1600\n')

    def test_a_restart_in_the_dark_or_mid_fade_comes_back_lit_at_the_users_level(self):
        self.sock.write_text('')
        for fade in (0.0, 0.24):
            with self.subTest(fade=fade):
                (self.panel / 'brightness').write_text('1200\n')
                self.power.write_text('0\n')
                self.init_bl(fade)
                shared_harness().ask('bl_dark 10.0')
                shared_harness().ask('bl_tick 10.05')
                shared_harness().ask('bl_stop')
                self.assertEqual(self.level(), 0)
                self.assertEqual(self.power.read_text(), '4\n')
                # A manual brightness change while blanked doesn't unblank.
                (self.panel / 'brightness').write_text('500\n')
                self.init_bl(0.0)
                shared_harness().ask('bl_start_lit')
                self.assertEqual(self.level(), 1200)
                self.assertEqual(self.power.read_text(), '0\n')


class EventLoopFixture(unittest.TestCase):
    """The real compiled C99 event loop with fake sysfs, pipes, and control socket."""

    def setUp(self):
        self._prepare()
        self._start_daemon()

    def _prepare(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.panel = self.work / 'backlight/panel'
        self.panel.mkdir(parents=True)
        (self.panel / 'brightness').write_text('1563\n')
        (self.panel / 'max_brightness').write_text('3000\n')
        self.power = self.panel / 'bl_power'
        self.power.write_text('0\n')
        self.stats = self.work / 'stats'
        self.stats.mkdir()
        self.set_stats(3, 0)
        (self.work / 'wakeup_count').write_text('7\n')
        self.remembered = self.work / 'state/brightness'
        self.remembered.parent.mkdir()
        self.remembered.write_text('1563\n')
        self.socket_path = self.work / 'ctl'
        self.daemon_log = self.work / 'powerd.log'
        self.req_log = self.work / 'requests.log'
        self.unit_state_file = self.work / 'unit_state'
        self.unit_state_file.write_text('activating\n')
        self.spawn_log = self.work / 'spawn.log'
        self.evdev_log = self.work / 'evdev.log'
        self.proc_dir = self.work / 'proc'
        self.proc_dir.mkdir()
        self.logind_run = self.work / 'logind'
        (self.logind_run / 'sessions').mkdir(parents=True)
        self.pacman_lock = self.work / 'db.lck'
        self.dev_dir = self.work / 'fake-dev'
        self.dev_dir.mkdir()

        bin_dir = self.work / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'busctl').write_text(
            '#!/bin/sh\n'
            f'echo "busctl $*" >> "{self.req_log}"\n'
            'case "$*" in *CanSuspend*) echo \'s "yes"\';; *) echo \'s ""\';; esac\n'
        )
        (bin_dir / 'busctl').chmod(0o755)
        (bin_dir / 'systemctl').write_text(
            '#!/bin/sh\n'
            f'echo "systemctl $*" >> "{self.req_log}"\n'
            f'case "$*" in *ActiveState*) cat "{self.unit_state_file}";; esac\n'
        )
        (bin_dir / 'systemctl').chmod(0o755)
        # The shell and the screenshot tool are not there to answer; a test
        # that wants them to writes its own.
        for name in ('omarchy-shell', 'omasnap'):
            (bin_dir / name).write_text('#!/bin/sh\nexit 127\n')
            (bin_dir / name).chmod(0o755)

        self.key_read, self.key_write = os.pipe()
        self.monitor_read, self.monitor_write = os.pipe()
        for fd in (self.key_read, self.key_write, self.monitor_read, self.monitor_write):
            self.addCleanup(os.close, fd)
        self.bin_dir = bin_dir
        self.extra_fds = ()

    def _start_daemon(self, extra_env=None):
        env = {
            **os.environ,
            'PATH': f'{self.bin_dir}:{os.environ.get("PATH", "/usr/bin:/bin")}',
            'OMARCHY_POWERD_SOCKET': str(self.socket_path),
            'OMARCHY_POWERD_STATS': str(self.stats),
            'OMARCHY_POWERD_WAKEUP_COUNT': str(self.work / 'wakeup_count'),
            'OMARCHY_POWERD_BACKLIGHTS': str(self.work / 'backlight'),
            'OMARCHY_POWERD_BRIGHTNESS': str(self.remembered),
            'OMARCHY_POWERD_USB_DEVICES': str(self.work / 'usb'),
            'OMARCHY_POWERD_UDC_DIR': str(self.work / 'udc'),
            'OMARCHY_POWERD_POWER_SUPPLIES': str(self.work / 'supplies'),
            'OMARCHY_POWERD_PROC': str(self.proc_dir),
            'OMARCHY_POWERD_LOGIND_RUN': str(self.logind_run),
            'OMARCHY_POWERD_PACMAN_LOCK': str(self.pacman_lock),
            'OMARCHY_POWERD_DEV': str(self.dev_dir),
            'OMARCHY_POWERD_SETTLE_SECONDS': '0.1',
            'OMARCHY_POWERD_FADE_SECONDS': '0',
            'OMARCHY_POWERD_IDLE_GRACE_SECONDS': '0.1',
            'OMARCHY_POWERD_NO_DBUS': '1',
            'OMARCHY_POWERD_NO_CHOWN': '1',
            'OMARCHY_POWERD_NO_SCAN': '1',
            'OMARCHY_POWERD_NO_SESSION': '1',
            'OMARCHY_POWERD_KEY_FD': str(self.key_read),
            'OMARCHY_POWERD_MONITOR_FD': str(self.monitor_read),
            'OMARCHY_POWERD_FAKE_EVDEV': str(self.evdev_log),
            **(extra_env or {}),
        }
        env = {key: value for key, value in env.items() if value is not None}
        # The daemon's command helpers redirect stdout/stderr. Give them a
        # separate inherited fd so EOF tells us they have finished too.
        children_read, children_write = os.pipe()
        self.addCleanup(os.close, children_read)
        try:
            with self.daemon_log.open('wb') as log:
                self.proc = subprocess.Popen(
                    [str(compiled_binary())],
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    pass_fds=(self.key_read, self.monitor_read, children_write, *self.extra_fds),
                    start_new_session=True,
                )
        finally:
            os.close(children_write)
        self.addCleanup(self._stop_daemon, children_read)
        self.wait(lambda: self.socket_path.exists())

    def _stop_daemon(self, children_read):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=3)
            if select.select([children_read], [], [], 3)[0]:
                return
        except subprocess.TimeoutExpired:
            pass

        # The process group belongs to this test, including any helper whose
        # parent has already exited.
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait(timeout=3)
        self.assertTrue(select.select([children_read], [], [], 3)[0], 'powerd helpers still running')

    def set_stats(self, success, fail):
        for name, value in (('fail', fail), ('success', success)):
            (self.stats / 'new').write_text(f'{value}\n')
            os.replace(self.stats / 'new', self.stats / name)

    def requests(self):
        return self.req_log.read_text().splitlines() if self.req_log.exists() else []

    def state_tuple(self):
        parts = self.ask('test-state').split()
        return {
            'state': parts[0],
            'inflight': parts[1] == '1',
            'sleep_begun': parts[2] == '1',
            'logind_asleep': parts[3] == '1',
            'home_in_combo': parts[4] == '1',
            'lit_at': float(parts[5]),
        }

    def press(self, code=KEY_POWER, when=None):
        when = time.monotonic() if when is None else when
        os.write(self.key_write, input_event(EV_KEY, code, 1, when) +
                 input_event(EV_KEY, code, 0, when + 0.05))

    def wait(self, condition, seconds=3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.01)
        self.fail(f'not reached; requests={self.requests()}')

    def brightness(self):
        # The daemon writes this file as it writes sysfs: open with O_TRUNC,
        # then write. A sysfs attribute is never empty in between, but this
        # plain file is, so a read that lands there is read again.
        deadline = time.monotonic() + 1
        while True:
            value = (self.panel / 'brightness').read_text().strip()
            if value or time.monotonic() >= deadline:
                return value
            time.sleep(0.001)

    def ask(self, request):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(2)
            connection.connect(str(self.socket_path))
            connection.sendall(request.encode() + b'\n')
            return connection.recv(128).decode().strip()


class VolumeKeys(EventLoopFixture):
    """Volume and Mute keys: changed by the daemon itself, the OSD sent to the shell's socket."""

    def setUp(self):
        self._prepare()
        self.level = self.work / 'level'
        self.level.write_text('0.59\n')  # 45 % of the slider (Commons/VolumeCurve.js)
        self.wpctl_log = self.work / 'wpctl.log'
        wpctl = self.work / 'bin/wpctl'
        wpctl.write_text(f"""#!/bin/sh
echo "$*" >> "{self.wpctl_log}"
case $1 in
  get-volume) if [ -e "{self.work}/muted" ]; then echo "Volume: $(cat "{self.level}") [MUTED]"; else echo "Volume: $(cat "{self.level}")"; fi ;;
  set-volume) awk -v v="$3" 'BEGIN {{ printf "%.2f\\n", v }}' > "{self.level}" ;;
  set-mute) if [ "$3" = 1 ]; then touch "{self.work}/muted"; else rm -f "{self.work}/muted"; fi ;;
esac
""")
        wpctl.chmod(0o755)
        runtime = self.work / 'runtime/1000'
        runtime.mkdir(parents=True)
        self.shell = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(self.shell.close)
        self.shell.bind(str(runtime / 'omarchy-shell-display-wayland-1.sock'))
        self.shell.listen(4)
        self.shell.settimeout(3)
        self._start_daemon({'OMARCHY_POWERD_NO_SESSION': None, 'OMARCHY_POWERD_TEST_USER': 'tablet',
                            'OMARCHY_POWERD_WPCTL': str(wpctl),
                            'OMARCHY_POWERD_USER_RUNTIME': str(self.work / 'runtime')})

    def key(self, code, value=None):
        values = (1, 0) if value is None else (value,)
        os.write(self.key_write, b''.join(input_event(EV_KEY, code, v) for v in values))

    def calls(self):
        return [line for line in (self.wpctl_log.read_text().splitlines() if self.wpctl_log.exists() else [])
                if not line.startswith('get-volume')]

    def osd(self):
        connection, _ = self.shell.accept()
        with connection:
            connection.settimeout(3)
            data = b''
            while not data.endswith(b'\x1e'):
                chunk = connection.recv(512)
                if not chunk:
                    break
                data += chunk
        fields = data.rstrip(b'\x1e').decode().split('\x1f')
        self.assertEqual(fields[:3], ['shell', 'summon', 'omarchy.osd'])
        return json.loads(fields[3])

    def test_volume_up_and_down_change_the_volume_then_show_the_osd(self):
        self.key(KEY_VOLUMEUP)
        self.assertEqual(self.osd()['progressText'], '50%')
        self.assertEqual(self.calls(), ['set-volume @DEFAULT_AUDIO_SINK@ 0.6300'])
        self.key(KEY_VOLUMEDOWN)
        payload = self.osd()
        self.assertEqual((payload['value'], payload['icon'], payload['max']), ('45', 'volume-high', '100'))
        self.assertEqual(self.calls()[-1], 'set-volume @DEFAULT_AUDIO_SINK@ 0.5872')
        # A volume key is no machine event: the screen stays as it was.
        self.assertEqual(self.state_tuple()['state'], ON)

    def test_mute_toggles_and_the_osd_shows_it(self):
        self.key(KEY_MUTE)
        self.assertEqual(self.osd()['icon'], 'volume-muted')
        self.key(KEY_MUTE)
        self.assertEqual(self.osd()['icon'], 'volume-high')
        self.assertEqual(self.calls(), ['set-mute @DEFAULT_AUDIO_SINK@ 1', 'set-mute @DEFAULT_AUDIO_SINK@ 0'])

    def test_a_held_volume_key_steps_until_it_is_let_go(self):
        # The side buttons send one press and one release, no repeats.
        self.key(KEY_VOLUMEUP, 1)
        self.wait(lambda: float(self.level.read_text() or 0) >= 0.71)  # 60 %
        self.key(KEY_VOLUMEUP, 0)
        time.sleep(0.3)
        level = self.level.read_text()
        time.sleep(0.5)
        self.assertEqual(self.level.read_text(), level)

    def test_a_short_press_is_one_step(self):
        self.key(KEY_VOLUMEUP, 1)
        time.sleep(0.15)
        self.key(KEY_VOLUMEUP, 0)
        time.sleep(0.7)
        self.assertEqual(self.level.read_text().strip(), '0.63')  # 50 %

    def test_a_device_that_repeats_by_itself_is_not_repeated_twice(self):
        self.key(KEY_VOLUMEUP, 1)
        self.key(KEY_VOLUMEUP, 2)
        time.sleep(0.8)
        self.assertEqual(self.level.read_text().strip(), '0.67')  # 55 %
        self.key(KEY_VOLUMEUP, 0)

    def test_volume_down_held_into_the_screenshot_chord_stops_stepping(self):
        self.key(KEY_VOLUMEDOWN, 1)
        self.key(KEY_POWER, 1)
        time.sleep(0.8)
        self.key(KEY_POWER, 0)
        self.key(KEY_VOLUMEDOWN, 0)
        self.assertEqual(self.level.read_text().strip(), '0.54')  # 40 %

    def test_volume_down_with_power_held_takes_the_screenshot_and_keeps_the_volume(self):
        self.key(KEY_POWER, 1)
        self.key(KEY_VOLUMEDOWN, 1)
        self.key(KEY_VOLUMEDOWN, 0)
        self.key(KEY_POWER, 0)
        self.key(KEY_VOLUMEUP)
        self.assertEqual(self.osd()['value'], '50')
        self.assertEqual(self.calls(), ['set-volume @DEFAULT_AUDIO_SINK@ 0.6300'])

    def test_a_volume_key_works_on_a_dark_screen_and_lights_nothing(self):
        self.press(KEY_POWER)
        self.wait(lambda: self.state_tuple()['state'] != ON)
        before = self.state_tuple()['state']
        self.key(KEY_VOLUMEDOWN)
        self.assertEqual(self.osd()['value'], '40')
        self.assertEqual(self.state_tuple()['state'], before)
        self.assertEqual(self.brightness(), '0')

    def test_a_shell_that_never_answers_does_not_hold_up_the_next_press(self):
        # Nobody accepts: the OSD requests wait in the backlog, the volume moves on.
        for _ in range(3):
            self.key(KEY_VOLUMEUP)
            time.sleep(0.2)
        self.wait(lambda: self.level.read_text().strip() == '0.71')  # 60 %


class EventLoop(EventLoopFixture):
    def test_an_input_record_split_across_kernel_reads_is_reassembled(self):
        when = time.monotonic()
        up = when + 0.05
        payload = (INPUT_EVENT.pack(int(when), int(when % 1 * 1e6), 1, 116, 1) +
                   INPUT_EVENT.pack(int(up), int(up % 1 * 1e6), 1, 116, 0))
        split = INPUT_EVENT.size - 1

        os.write(self.key_write, payload[:split])
        self.assertEqual(self.ask('input'), 'lit')
        os.write(self.key_write, payload[split:])

        self.wait(lambda: self.brightness() == '0')

    def test_idle_dim_halves_the_range_and_any_input_restores_the_level(self):
        self.assertEqual(self.ask('dim'), 'ok')
        self.assertEqual(self.brightness(), '1500')
        self.assertEqual(self.ask('als-state'), 'dark')
        self.assertEqual(self.ask('brightness panel 600 1500'), 'held')
        self.power.write_text('4\n')
        self.ask('undim')
        self.assertEqual(self.brightness(), '1563')
        self.assertEqual(self.power.read_text(), '0\n')
        self.ask('dim')
        (self.panel / 'brightness').write_text('700\n')
        self.ask('undim')
        self.assertEqual(self.brightness(), '1563')

    def test_undim_unblanks_before_restoring_brightness(self):
        self.assertEqual(self.ask('dim'), 'ok')
        # Alias the two fake attributes so the last write determines the value.
        self.power.unlink()
        self.power.hardlink_to(self.panel / 'brightness')
        self.assertEqual(self.ask('undim'), 'ok')
        self.assertEqual(self.brightness(), '1563')

    def test_idle_dim_never_brightens_a_panel_already_at_half_or_below(self):
        (self.panel / 'brightness').write_text('900\n')
        self.assertEqual(self.ask('dim'), 'ok')
        self.assertEqual(self.brightness(), '900')
        self.ask('undim')
        self.assertEqual(self.brightness(), '900')

    def test_the_idle_dim_comes_ten_seconds_before_the_lock(self):
        self.assertIn('#define IDLE_DIM_AHEAD_SECONDS      10.0', SOURCE.read_text())

    def test_automatic_brightness_obeys_power_state_and_manual_changes(self):
        self.assertEqual(self.ask('brightness panel 1800 1563'), 'ok')
        self.assertEqual(self.brightness(), '1800')
        self.assertEqual(self.ask('brightness panel 1900 1563'), 'held')
        self.assertEqual(self.brightness(), '1800')
        for request in ('brightness panel 0 1800', 'brightness panel 3001 1800',
                        'brightness other 1900 1800', 'brightness panel ² 1800'):
            self.assertEqual(self.ask(request), 'held')
            self.assertEqual(self.brightness(), '1800')
        self.press()
        self.wait(lambda: self.brightness() == '0')
        self.assertEqual(self.ask('brightness panel 1800 0'), 'held')
        self.assertEqual(self.brightness(), '0')

    def test_press_sleep_wake(self):
        self.assertEqual(self.ask('input'), 'lit')
        self.press()
        self.wait(lambda: self.brightness() == '0')
        self.assertEqual(self.ask('input'), 'dark')
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertEqual(self.state_tuple()['state'], SUSPENDING)
        self.assertEqual(self.power.read_text(), '4\n')
        (self.panel / 'brightness').write_text('800\n')
        self.press()
        self.wait(lambda: self.brightness() == '1563')
        self.assertEqual(self.power.read_text(), '0\n')
        (self.panel / 'brightness').write_text('1600\n')
        st = self.state_tuple()
        self.assertEqual((st['state'], st['inflight']), (ON, True))
        self.press(when=st['lit_at'] - 0.5)
        self.set_stats(4, 0)
        self.unit_state_file.write_text('inactive\n')
        self.wait(lambda: not self.state_tuple()['inflight'])
        self.assertEqual((self.state_tuple()['state'], self.brightness()), (ON, '1600'))
        self.press()
        self.wait(lambda: self.brightness() == '0')

    def test_a_wake_without_a_button_stays_dark(self):
        self.press()
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.set_stats(4, 0)
        self.unit_state_file.write_text('inactive\n')
        self.wait(lambda: not self.state_tuple()['inflight'])
        self.assertEqual(self.brightness(), '0')
        self.assertIn(self.state_tuple()['state'], (SETTLING, SUSPENDING))

    def test_wakeup_key_lights_the_dark_panel_and_is_ignored_while_on(self):
        (self.work / 'wakeup_count').unlink()
        self.press()
        self.wait(lambda: self.state_tuple()['state'] == DARK)
        self.assertEqual(self.brightness(), '0')

        self.press(code=KEY_WAKEUP)
        self.wait(lambda: self.brightness() == '1563')
        self.assertEqual(self.power.read_text(), '0\n')
        self.assertEqual(self.state_tuple()['state'], ON)

        self.press(code=KEY_WAKEUP)
        self.assertEqual(self.state_tuple()['state'], ON)
        self.assertEqual(self.brightness(), '1563')

    def test_wakeup_key_lights_while_resume_is_in_flight(self):
        self.press()
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertEqual(self.state_tuple()['state'], SUSPENDING)
        self.assertEqual(self.brightness(), '0')

        self.press(code=KEY_WAKEUP)
        self.wait(lambda: self.brightness() == '1563')
        self.assertEqual(self.state_tuple()['state'], ON)
        self.set_stats(4, 0)
        self.unit_state_file.write_text('inactive\n')
        self.wait(lambda: not self.state_tuple()['inflight'])
        self.assertEqual(self.state_tuple()['state'], ON)
        self.assertEqual(self.requests().count('systemctl suspend'), 1)

    def test_wakeup_consumes_a_power_press_that_arrived_in_the_same_wake(self):
        (self.work / 'wakeup_count').unlink()
        self.press()
        self.wait(lambda: self.state_tuple()['state'] == DARK)
        when = time.monotonic() - 0.05
        os.write(self.key_write, input_event(EV_KEY, KEY_WAKEUP, 1, when) +
                 input_event(EV_KEY, KEY_POWER, 1, when))
        self.wait(lambda: self.state_tuple()['state'] == ON)
        log_offset = self.daemon_log.stat().st_size
        # A Home press is logged after the Power release from the same pipe.
        # Waiting for it ensures the release ran before we check the state.
        os.write(self.key_write, input_event(EV_KEY, KEY_POWER, 0) +
                 input_event(EV_KEY, KEY_HOMEPAGE, 1))
        self.wait(lambda: b' home: ' in self.daemon_log.read_bytes()[log_offset:])
        log = self.daemon_log.read_bytes()[log_offset:].decode()
        self.assertIn('home: ON -> ON -', log)
        self.assertNotIn('power:', log)
        self.assertNotIn('power-long:', log)
        self.assertNotIn('screenshot', log)
        self.assertNotIn('systemctl suspend', self.requests())
        self.assertEqual(self.state_tuple()['state'], ON)
        self.assertEqual(self.brightness(), '1563')

    def test_wakeup_leaves_a_pending_power_press_and_chord_alone(self):
        when = time.monotonic()
        os.write(self.key_write, input_event(EV_KEY, KEY_POWER, 1, when))
        self.press(code=KEY_WAKEUP, when=when + 0.01)
        os.write(self.key_write, input_event(EV_KEY, KEY_POWER, 0, when + 0.1))
        self.wait(lambda: self.brightness() == '0')

        self.press()
        self.wait(lambda: self.state_tuple()['state'] == ON)
        os.write(self.key_write, input_event(EV_KEY, KEY_POWER, 1) +
                 input_event(EV_KEY, KEY_HOMEPAGE, 1))
        self.wait(lambda: self.state_tuple()['home_in_combo'])
        self.press(code=KEY_WAKEUP)
        self.assertTrue(self.state_tuple()['home_in_combo'])
        self.assertEqual(self.state_tuple()['state'], ON)

    def test_dropped_key_events_are_ignored_through_the_next_report(self):
        (self.work / 'wakeup_count').unlink()
        self.press()
        self.wait(lambda: self.state_tuple()['state'] == DARK)

        os.write(self.key_write, input_event(EV_SYN, SYN_DROPPED, 0))
        self.assertEqual(self.state_tuple()['state'], DARK)
        self.press(code=KEY_WAKEUP)
        self.assertEqual(self.state_tuple()['state'], DARK)
        os.write(self.key_write, input_event(EV_SYN, SYN_REPORT, 0))
        self.press(code=KEY_WAKEUP)
        self.wait(lambda: self.brightness() == '1563')

    def test_a_kernel_without_suspend_stays_dark_without_retrying(self):
        # The iPhone 5's kernel has no /sys/power/wakeup_count: the dark
        # screen stays dark and locked, and no suspend is tried again every
        # settle period (from Berkay Kösebay's 7addc5e).
        (self.work / 'wakeup_count').unlink()
        self.press()
        self.wait(lambda: self.brightness() == '0')
        self.wait(lambda: self.state_tuple()['state'] == DARK)
        time.sleep(0.5)  # five settle periods
        self.assertEqual(self.state_tuple()['state'], DARK)
        self.assertNotIn('systemctl suspend', self.requests())
        self.assertFalse(any('CanSuspend' in line for line in self.requests()))
        self.assertFalse((self.work / 'wakeup_count').exists())
        self.press()
        self.wait(lambda: self.brightness() == '1563')

    def test_a_board_without_suspend_leaves_the_wakeup_count_unarmed(self):
        # Writing wakeup_count turns the kernel's wakeup check on for the
        # boot: armed for a suspend logind then can't do, the next key press
        # made every later suspend fail with EBUSY (omarchy-a#175).
        (self.bin_dir / 'busctl').write_text(
            '#!/bin/sh\n'
            f'echo "busctl $*" >> "{self.req_log}"\n'
            'case "$*" in *CanSuspend*) echo \'s "na"\';; *) echo \'s ""\';; esac\n'
        )
        count = self.work / 'wakeup_count'
        before = count.stat().st_mtime_ns
        time.sleep(0.02)
        self.press()
        self.wait(lambda: any('CanSuspend' in line for line in self.requests()))
        self.wait(lambda: self.state_tuple()['state'] == DARK)
        time.sleep(0.3)
        self.assertNotIn('systemctl suspend', self.requests())
        self.assertEqual(count.stat().st_mtime_ns, before)
        self.press()
        self.wait(lambda: self.brightness() == '1563')

    def test_a_failed_kernel_attempt_is_not_the_end_of_the_sleep(self):
        self.press()
        self.wait(lambda: 'systemctl suspend' in self.requests())
        count = self.work / 'wakeup_count'
        before = count.stat().st_mtime_ns
        time.sleep(0.02)
        self.set_stats(3, 1)
        self.wait(lambda: count.stat().st_mtime_ns > before)
        time.sleep(0.2)
        st = self.state_tuple()
        self.assertEqual((st['state'], st['inflight']), (SUSPENDING, True))
        self.press()
        self.wait(lambda: self.brightness() == '1563')
        st = self.state_tuple()
        self.assertEqual((st['state'], st['inflight']), (ON, True))
        self.set_stats(4, 1)
        self.unit_state_file.write_text('inactive\n')
        self.wait(lambda: not self.state_tuple()['inflight'])

    def test_a_press_after_it_lit_darkens_while_the_sleep_finishes(self):
        self.press()
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.press()
        self.wait(lambda: self.brightness() == '1563')
        self.press(when=time.monotonic() + 0.01)
        self.wait(lambda: self.brightness() == '0')
        self.assertTrue(self.state_tuple()['inflight'])

    def test_a_suspend_from_elsewhere_arms_the_wakeup_count_and_a_press_lights(self):
        count = self.work / 'wakeup_count'
        count.write_text('9\n')
        before = count.stat().st_mtime_ns
        time.sleep(0.02)
        os.write(self.monitor_write, (json.dumps({'member': 'PrepareForSleep', 'payload': {'data': [True]}}) + '\n').encode())
        self.wait(lambda: self.brightness() == '0')
        self.assertGreater(count.stat().st_mtime_ns, before)
        self.press()
        self.wait(lambda: self.brightness() == '1563')
        self.assertEqual(self.state_tuple()['state'], ON)

    def test_idle_through_the_socket_and_a_press_during_the_settle_time(self):
        self.assertEqual(self.ask('idle'), 'ok')
        self.wait(lambda: self.power.read_text() == '4\n')
        self.press()
        self.wait(lambda: self.brightness() == '1563')
        self.assertEqual(self.power.read_text(), '0\n')
        time.sleep(0.25)
        self.assertNotIn('systemctl suspend', self.requests())
        self.assertEqual(self.state_tuple()['state'], ON)

    def test_a_sleep_logind_announced_ends_with_loginds_end_also_after_a_wake_press(self):
        def prepare_for_sleep(sleeping):
            os.write(self.monitor_write, (json.dumps({'member': 'PrepareForSleep',
                                                      'payload': {'data': [sleeping]}}) + '\n').encode())
        self.unit_state_file.write_text('inactive\n')
        self.press()
        self.wait(lambda: 'systemctl suspend' in self.requests())
        prepare_for_sleep(True)
        self.wait(lambda: self.state_tuple()['sleep_begun'] and self.state_tuple()['logind_asleep'])
        time.sleep(0.3)
        self.assertTrue(self.state_tuple()['inflight'])
        self.unit_state_file.write_text('activating\n')
        self.set_stats(4, 0)
        self.press()
        self.wait(lambda: self.brightness() == '1563')
        st = self.state_tuple()
        self.assertEqual((st['state'], st['inflight']), (ON, True))
        prepare_for_sleep(False)
        self.wait(lambda: not self.state_tuple()['inflight'])
        self.assertFalse(self.state_tuple()['logind_asleep'])


class CoverChargerWake(EventLoopFixture):
    """A charger plugged in lights a dark screen when open, but keeps it dark
    while a Smart Cover is closed."""

    def setUp(self):
        self._prepare()
        self.cover_read, self.cover_write = os.pipe()
        self.uevent_read, self.uevent_write = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        for fd in (self.cover_read, self.cover_write):
            self.addCleanup(os.close, fd)
        self.addCleanup(self.uevent_read.close)
        self.addCleanup(self.uevent_write.close)
        self.extra_fds = (self.cover_read, self.uevent_read.fileno())

    def start(self, **env):
        self._start_daemon({
            'OMARCHY_POWERD_COVER_FD': str(self.cover_read),
            'OMARCHY_POWERD_UEVENT_FD': str(self.uevent_read.fileno()),
            **env,
        })

    def set_cover(self, closed):
        os.write(self.cover_write,
                 input_event(EV_SW, SW_MACHINE_COVER, 1 if closed else 0) +
                 input_event(EV_SYN, SYN_REPORT, 0))

    def send_supply(self, name, online):
        msg = (
            f'change@/devices/x/power_supply/{name}\0ACTION=change\0'
            f'SUBSYSTEM=power_supply\0POWER_SUPPLY_NAME={name}\0'
            f'POWER_SUPPLY_ONLINE={1 if online else 0}\0'
        ).encode()
        self.uevent_write.send(msg)

    def test_charger_wakes_the_dark_screen_while_the_cover_is_open(self):
        self.start(OMARCHY_POWERD_SETTLE_SECONDS='5')
        self.press()
        self.wait(lambda: self.state_tuple()['state'] == SETTLING and self.brightness() == '0')
        self.send_supply('usb', True)
        self.wait(lambda: self.state_tuple()['state'] == ON and self.brightness() == '1563')

    def test_charger_keeps_the_screen_dark_while_the_cover_is_closed(self):
        self.start(OMARCHY_POWERD_SETTLE_SECONDS='0.2')
        self.set_cover(True)
        self.wait(lambda: self.state_tuple()['state'] == SETTLING and self.brightness() == '0')
        self.send_supply('usb', True)
        self.wait(lambda: 'cover is closed: stays dark' in self.daemon_log.read_text())
        self.assertEqual(self.brightness(), '0')
        # The settle timer continues undisturbed into suspend.
        self.wait(lambda: self.state_tuple()['state'] == SUSPENDING)
        self.assertEqual(self.brightness(), '0')
        # A charger plug-in arriving while SUSPENDING also keeps the screen dark.
        self.send_supply('usb', False)
        self.send_supply('usb', True)
        self.wait(lambda: self.daemon_log.read_text().count('cover is closed: stays dark') >= 2)
        self.assertEqual(self.state_tuple()['state'], SUSPENDING)
        self.assertEqual(self.brightness(), '0')
        # Kernel resumed for the charger with no user wake: back to SETTLING, still dark.
        os.write(self.monitor_write, b'PrepareForSleep false\n')
        self.wait(lambda: self.state_tuple()['state'] == SETTLING)
        self.assertEqual(self.brightness(), '0')

    def test_charger_while_closed_tracks_supply_state_and_opening_cover_wakes(self):
        self.start(OMARCHY_POWERD_SETTLE_SECONDS='5')
        self.set_cover(True)
        self.wait(lambda: self.state_tuple()['state'] == SETTLING and self.brightness() == '0')
        self.send_supply('usb', True)
        self.wait(lambda: 'cover is closed: stays dark' in self.daemon_log.read_text())
        self.assertEqual(self.brightness(), '0')
        # Opening the cover wakes the screen cleanly.
        self.set_cover(False)
        self.wait(lambda: self.state_tuple()['state'] == ON and self.brightness() == '1563')
        # Locking again and receiving another ONLINE=1 uevent for the already-plugged
        # charger does not falsely look like a new plug-in.
        self.press()
        self.wait(lambda: self.state_tuple()['state'] == SETTLING and self.brightness() == '0')
        self.send_supply('usb', True)
        self.ask('test-state')
        self.assertEqual(self.state_tuple()['state'], SETTLING)
        self.assertEqual(self.brightness(), '0')
        # Unplugging and re-plugging while open still wakes as usual.
        self.send_supply('usb', False)
        self.send_supply('usb', True)
        self.wait(lambda: self.state_tuple()['state'] == ON and self.brightness() == '1563')

    def test_charger_while_closed_and_locking_does_not_queue_a_wake(self):
        secure = self.work / 'secure'
        shell = self.bin_dir / 'omarchy-shell'
        shell.write_text(f"""#!/bin/sh
[ "$1" = -q ] && shift
case "$1 $2" in
  "lock lock") echo ok ;;
  "lock status") if [ -e "{secure}" ]; then echo '{{"secure":true}}'; else echo '{{"secure":false}}'; fi ;;
esac
""")
        shell.chmod(0o755)
        self.start(
            OMARCHY_POWERD_NO_SESSION=None,
            OMARCHY_POWERD_TEST_USER='tablet',
            OMARCHY_POWERD_SETTLE_SECONDS='5',
        )
        self.set_cover(True)
        self.wait(lambda: self.ask('test-state').split()[7] == '1')
        self.send_supply('usb', True)
        self.wait(lambda: 'cover is closed: stays dark' in self.daemon_log.read_text())
        secure.touch()
        self.wait(lambda: self.ask('test-state').split()[7] == '0')
        self.assertEqual(self.state_tuple()['state'], SETTLING)
        self.assertEqual(self.brightness(), '0')


class InstantLockFixture(EventLoopFixture):
    """A lock blocks every input device at once, before the shell is asked, and
    lets go only once the session lock holds; the idle lock is the daemon's own.

    The input devices are pipes and FIFOs (OMARCHY_POWERD_FAKE_EVDEV): the
    daemon writes its grabs and releases to evdev.log instead of EVIOCGRAB."""

    def setUp(self):
        self._prepare()
        self.shell_log = self.work / 'shell.log'
        self.shell_up = self.work / 'shell-up'
        self.secure = self.work / 'secure'
        self.shell_warns = self.work / 'shell-warns'
        self.shell_up.touch()
        self.secure.touch()
        # The session's shell: answers `lock lock` while up, reports `secure`
        # while that file exists. Each request records how many devices were
        # already held when it came.
        shell = self.bin_dir / 'omarchy-shell'
        shell.write_text(f"""#!/bin/sh
[ "$1" = -q ] && shift
echo "$* held=$(grep -c '^grab' "{self.evdev_log}" 2>/dev/null)" >> "{self.shell_log}"
case "$1 $2" in
  "lock lock") [ -e "{self.shell_up}" ] || exit 1
    [ -e "{self.shell_warns}" ] && echo "  WARN: Detected locale \"C\" ... Qt depends on a UTF-8 locale, LANG=$LANG"
    echo ok ;;
  "lock status") if [ -e "{self.secure}" ]; then echo '{{"secure":true}}'; else echo '{{"secure":false}}'; fi ;;
esac
""")
        shell.chmod(0o755)
        self.touch_read, self.touch_write = os.pipe()
        for fd in (self.touch_read, self.touch_write):
            self.addCleanup(os.close, fd)
        self.extra_fds = (self.touch_read,)

    def start(self, **env):
        self._start_daemon({'OMARCHY_POWERD_NO_SESSION': None, 'OMARCHY_POWERD_TEST_USER': 'tablet',
                            'OMARCHY_POWERD_INPUT_FD': str(self.touch_read), **env})

    def evdev(self):
        return self.evdev_log.read_text().splitlines() if self.evdev_log.exists() else []

    def shell_calls(self):
        return self.shell_log.read_text().splitlines() if self.shell_log.exists() else []

    def touch(self):
        os.write(self.touch_write, input_event(EV_KEY, 330, 1) + input_event(EV_SYN, SYN_REPORT, 0))

    def blocked(self):
        return self.ask('test-state').split()[6] == '1'

    def lift(self):
        os.write(self.touch_write, input_event(EV_KEY, 330, 0) + input_event(EV_SYN, SYN_REPORT, 0))


class InstantLock(InstantLockFixture):

    def test_input_is_blocked_before_the_shell_is_asked_and_let_go_when_the_lock_holds(self):
        self.secure.unlink()
        self.start()
        self.press()
        self.wait(lambda: any(line.startswith('lock lock') for line in self.shell_calls()))
        self.assertEqual(sorted(self.evdev()), ['grab fake', 'grab fake-touch'])
        # Both devices were held before the shell heard of the lock.
        self.assertEqual(self.shell_calls()[0], 'lock lock held=2')
        self.assertTrue(self.blocked())
        self.assertEqual(self.brightness(), '0')
        # The compositor confirms the lock: key devices are let go while non-key
        # inputs (touchscreen) stay held while the screen is dark until wake.
        self.secure.touch()
        self.wait(lambda: not self.blocked())
        self.assertEqual(self.evdev()[2:], ['release fake'])
        self.wait(lambda: 'systemctl suspend' in self.requests())

    def test_a_warning_printed_before_the_shells_answer_is_not_a_refusal(self):
        # Qt prints a locale warning ahead of the answer (omarchy-a#444): the
        # answer is the last line, so the lock holds on the first ask.
        self.shell_warns.touch()
        self.start()
        self.press()
        self.wait(lambda: not self.blocked())
        self.assertEqual(len([c for c in self.shell_calls() if c.startswith('lock lock')]), 1)

    def test_a_hung_shell_keeps_the_tablet_dark_with_input_blocked_until_the_lock_holds(self):
        self.shell_up.unlink()
        self.start()
        self.press()
        self.wait(lambda: self.brightness() == '0')
        self.wait(lambda: sum(line.startswith('lock lock') for line in self.shell_calls()) >= 3)
        # A press neither lights the desktop nor lets input through.
        self.press()
        time.sleep(0.3)
        state = self.ask('test-state').split()
        self.assertNotEqual(state[0], ON)
        self.assertEqual(state[6:9], ['1', '1', '1'])  # blocked, locking, wake due
        self.assertEqual(self.brightness(), '0')
        self.assertFalse(any(line.startswith('release') for line in self.evdev()))
        self.assertNotIn('systemctl suspend', self.requests())
        self.assertNotIn('Unable to lock', self.daemon_log.read_text())
        # The shell comes back: the lock holds, input is let go, and the
        # press it kept lights the lock screen.
        self.shell_up.touch()
        self.wait(lambda: self.brightness() == '1563')
        self.assertFalse(self.blocked())
        self.assertEqual(self.state_tuple()['state'], ON)
        self.assertIn('release fake-touch', self.evdev())

    def _shell_socket(self, age):
        """The shell's display socket, made AGE seconds ago (its start)."""
        runtime = self.work / 'runtime/1000'
        runtime.mkdir(parents=True, exist_ok=True)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        path = runtime / 'omarchy-shell-display-wayland-1.sock'
        sock.bind(str(path))
        then = time.time() - age
        os.utime(path, (then, then))
        return runtime.parent

    def _recovering(self, age, started=2.0):
        # pkill as a fake: the test must kill nothing on the machine running it
        (self.bin_dir / 'pkill').write_text(f'#!/bin/sh\necho "pkill $*" >> "{self.req_log}"\n')
        (self.bin_dir / 'pkill').chmod(0o755)
        self.greetd_run = self.work / 'greetd.run'
        self.greetd_run.touch()
        self.start(OMARCHY_POWERD_USER_RUNTIME=str(self._shell_socket(age)) if age is not None
                   else str(self.work / 'runtime'),
                   OMARCHY_POWERD_LOCK_SHELL_STARTED_SECONDS=str(started),
                   OMARCHY_POWERD_LOCK_RECOVER_SECONDS='0.5',
                   OMARCHY_POWERD_GREETD_RUN=str(self.greetd_run))

    def test_a_broken_shell_gets_a_new_desktop_session_and_the_screen_lights(self):
        # A shell that has run for a while and never takes the lock (hung, its
        # GPU lost): the tablet would stay dark for good. The desktop session
        # starts again, as after boot, and the new shell's lock holds.
        self.shell_up.unlink()
        self._recovering(age=120)
        self.press()
        self.wait(lambda: 'systemctl restart greetd' in self.requests())
        self.assertFalse(self.greetd_run.exists())
        # The old shell and compositor are killed first: a hung one may never end.
        self.assertIn('pkill -KILL -u 1000 -x quickshell', self.requests())
        self.assertIn('pkill -KILL -u 1000 -x labwc', self.requests())
        self.assertLess(self.requests().index('pkill -KILL -u 1000 -x labwc'),
                        self.requests().index('systemctl restart greetd'))
        self.assertEqual(self.brightness(), '0')
        self.assertTrue(self.blocked())
        self.assertEqual(self.requests().count('systemctl restart greetd'), 1)
        self.shell_up.touch()
        self.press()
        self.wait(lambda: self.brightness() == '1563')
        self.assertFalse(self.blocked())

    def test_no_shell_at_all_gets_a_new_desktop_session_too(self):
        self.shell_up.unlink()
        self._recovering(age=None, started=1.0)
        self.press()
        self.wait(lambda: 'systemctl restart greetd' in self.requests())

    def test_a_starting_shell_is_waited_for(self):
        # After boot the shell takes tens of seconds to start: no restart then.
        self.shell_up.unlink()
        self._recovering(age=0, started=30.0)
        self.press()
        self.wait(lambda: sum(line.startswith('lock lock') for line in self.shell_calls()) >= 4)
        time.sleep(1.0)
        self.assertNotIn('systemctl restart greetd', self.requests())

    def test_the_idle_lock_is_the_daemons_own(self):
        self.start()
        self.assertEqual(self.ask('idle-config 2'), 'ok')
        # Input keeps it lit; nobody sends `idle`.
        for _ in range(10):
            self.touch()
            time.sleep(0.3)
        self.assertEqual(self.state_tuple()['state'], ON)
        self.assertEqual(self.evdev(), [])
        # No input: the dim (which holds the touchscreen), idle (dark), then
        # after the grace the lock, which blocks input like any lock (the
        # keys too); keys are let go once the lock holds while touch stays held
        # until wake.
        self.wait(lambda: 'grab fake' in self.evdev(), seconds=6)
        self.assertEqual(self.brightness(), '0')
        self.wait(lambda: 'release fake' in self.evdev())
        self.assertNotIn('release fake-touch', self.evdev())
        self.assertIn('idle: no input', self.daemon_log.read_text())

    def test_the_shell_holds_the_idle_off_while_an_inhibitor_lasts_and_sets_its_time(self):
        self.start()
        self.assertEqual(self.ask('active 2'), 'ok')
        for _ in range(10):
            self.assertEqual(self.ask('active'), 'ok')
            time.sleep(0.3)
        self.assertEqual(self.state_tuple()['state'], ON)
        # Stay Awake: never idle.
        self.assertEqual(self.ask('idle-config 0'), 'ok')
        time.sleep(2.5)
        self.assertEqual(self.state_tuple()['state'], ON)
        self.assertEqual(self.ask('idle-config x'), 'unknown')

    def test_the_idle_dim_comes_ten_seconds_before_and_any_input_takes_it_back(self):
        self.start()
        self.assertEqual(self.ask('idle-config 11'), 'ok')
        self.wait(lambda: self.brightness() == '1500', seconds=3)
        self.assertEqual(self.ask('test-state').split()[9], '1')
        self.touch()
        self.wait(lambda: self.brightness() == '1563')
        self.assertEqual(self.state_tuple()['state'], ON)

    def test_the_tap_that_takes_the_dim_back_reaches_no_app(self):
        self.start()
        self.assertEqual(self.ask('idle-config 11'), 'ok')
        self.wait(lambda: self.brightness() == '1500', seconds=3)
        # Dimmed: the touchscreen is held, the daemon's own keys are not.
        self.assertEqual(self.evdev(), ['grab fake-touch'])
        self.touch()
        self.wait(lambda: self.brightness() == '1563')
        # Lit again, but the waking touch is still down: still held.
        time.sleep(0.3)
        self.assertEqual(self.evdev(), ['grab fake-touch'])
        # The finger lifts: the next touch goes to the session again.
        self.lift()
        self.wait(lambda: 'release fake-touch' in self.evdev())
        self.assertEqual(self.state_tuple()['state'], ON)

    def test_the_screen_goes_off_unlocked_at_its_own_time_and_a_tap_lights_it(self):
        # Settings › Display › Screen off after, with Lock after Never.
        self.start()
        self.assertEqual(self.ask('idle-config 0 2'), 'ok')
        self.wait(lambda: self.state_tuple()['state'] == GRACE, seconds=4)
        self.assertEqual(self.brightness(), '0')
        # Held as in the dim: the tap that lights it reaches no app.
        self.assertEqual(self.evdev(), ['grab fake-touch'])
        # No lock is ever due: it stays off, awake and unlocked.
        time.sleep(2.0)
        self.assertEqual(self.state_tuple()['state'], GRACE)
        self.assertFalse(any(line.startswith('lock lock') for line in self.shell_calls()))
        self.touch()
        self.wait(lambda: self.state_tuple()['state'] == ON)
        self.wait(lambda: self.brightness() == '1563')
        self.assertEqual(self.evdev(), ['grab fake-touch'])
        self.lift()
        self.wait(lambda: 'release fake-touch' in self.evdev())
        self.assertFalse(any(line.startswith('lock lock') for line in self.shell_calls()))
        self.assertIn('screen off: no lock', self.daemon_log.read_text())

    def test_a_panel_too_low_to_dim_is_held_when_the_screen_goes_off(self):
        self.start()
        (self.panel / 'brightness').write_text('900\n')
        self.assertEqual(self.ask('idle-config 0 2'), 'ok')
        self.wait(lambda: self.state_tuple()['state'] == GRACE, seconds=4)
        self.assertEqual(self.evdev(), ['grab fake-touch'])

    def test_after_the_screen_off_the_lock_comes_at_its_own_time(self):
        self.start(OMARCHY_POWERD_IDLE_GRACE_SECONDS='1')
        self.assertEqual(self.ask('idle-config 5 2'), 'ok')
        self.wait(lambda: self.state_tuple()['state'] == GRACE, seconds=4)
        # The usual one-second grace is not the end: the lock waits for its time.
        time.sleep(1.5)
        self.assertEqual(self.state_tuple()['state'], GRACE)
        self.assertFalse(any(line.startswith('lock lock') for line in self.shell_calls()))
        self.wait(lambda: any(line.startswith('lock lock') for line in self.shell_calls()), seconds=4)
        self.assertIn('screen off: locks in', self.daemon_log.read_text())

    def test_a_screen_off_time_not_before_the_lock_is_the_lock(self):
        self.start(OMARCHY_POWERD_IDLE_GRACE_SECONDS='1')
        self.assertEqual(self.ask('idle-config 2 5'), 'ok')
        self.wait(lambda: any(line.startswith('lock lock') for line in self.shell_calls()), seconds=6)
        self.assertNotIn('(screen off)', self.daemon_log.read_text())
        self.assertNotIn('screen off: locks in', self.daemon_log.read_text())
        self.assertEqual(self.ask('idle-config 2 x'), 'unknown')
        self.assertEqual(self.ask('active 2 1'), 'ok')

    def test_a_tap_during_the_idle_grace_lights_without_a_lock(self):
        self.start(OMARCHY_POWERD_IDLE_GRACE_SECONDS='5')
        self.assertEqual(self.ask('idle'), 'ok')
        self.wait(lambda: self.state_tuple()['state'] == GRACE)
        self.touch()
        self.wait(lambda: self.state_tuple()['state'] == ON)
        self.assertEqual(self.evdev(), [])
        self.assertFalse(any(line.startswith('lock lock') for line in self.shell_calls()))


class HotPlug(InstantLockFixture):
    """A device that appears while input is blocked is held as it appears."""

    def test_a_device_that_appears_while_locked_is_grabbed(self):
        sys_input = self.work / 'sys'
        dev_input = self.work / 'dev'
        sys_input.mkdir()
        dev_input.mkdir()
        self.secure.unlink()
        self.start(OMARCHY_POWERD_NO_SCAN=None, OMARCHY_POWERD_SCAN_SECONDS='0.05',
                   OMARCHY_POWERD_SYS_INPUT=str(sys_input), OMARCHY_POWERD_DEV_INPUT=str(dev_input))
        self.press()
        self.wait(lambda: 'grab fake-touch' in self.evdev())
        # A keyboard connects while the lock waits.
        node = dev_input / 'event7'
        os.mkfifo(node)
        writer = os.open(node, os.O_RDWR | os.O_NONBLOCK)
        self.addCleanup(os.close, writer)
        caps = sys_input / 'event7/device/capabilities'
        caps.mkdir(parents=True)
        (caps / 'key').write_text(key_capabilities(30) + '\n')  # KEY_A
        (caps / 'ev').write_text('3\n')  # EV_SYN, EV_KEY
        self.wait(lambda: f'grab {node}' in self.evdev())
        self.secure.touch()
        self.wait(lambda: not self.blocked())
        # Non-wake input stays held while dark and is released when woken.
        self.assertNotIn(f'release {node}', self.evdev())
        self.press()
        self.wait(lambda: f'release {node}' in self.evdev())

    def test_a_device_sleeps_only_with_a_key_that_wakes_it(self):
        # A TV stick has no button: asleep, nothing would wake it again.
        h = shared_harness()
        for code in (116, 172, 114, 143):  # KEY_POWER, HOMEPAGE, VOLUMEDOWN, WAKEUP
            self.assertEqual(h.ask('reports_wake_key ' + key_capabilities(code)), 'VAL 1')
        self.assertEqual(h.ask('reports_wake_key ' + key_capabilities(115, 113)), 'VAL 0')  # volume up, mute
        self.assertEqual(h.ask('reports_wake_key ' + key_capabilities(30)), 'VAL 0')  # KEY_A

    def test_an_accelerometer_or_a_switch_alone_is_no_input(self):
        h = shared_harness()
        self.assertEqual(h.ask('gives_input 3|0'), 'VAL 1')
        self.assertEqual(h.ask('gives_input 3'), 'VAL 1')
        self.assertEqual(h.ask('gives_input b|40'), 'VAL 0')  # INPUT_PROP_ACCELEROMETER
        self.assertEqual(h.ask('gives_input 9|0'), 'VAL 0')  # EV_ABS without keys
        self.assertEqual(h.ask('gives_input 21|0'), 'VAL 0')  # EV_SW: a cover sensor


FAKE_LOGIND = r"""
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <systemd/sd-bus.h>

static FILE *out;
static int held[64];
static int nheld;

static int inhibit(sd_bus_message *m, void *userdata, sd_bus_error *error)
{
	(void)userdata; (void)error;
	const char *what, *who, *why, *mode;
	int r = sd_bus_message_read(m, "ssss", &what, &who, &why, &mode);
	if (r < 0)
		return r;
	int p[2];
	if (pipe2(p, O_CLOEXEC) < 0)
		return -errno;
	if (nheld < 64)
		held[nheld++] = p[1];
	else
		close(p[1]);
	fprintf(out, "Inhibit %s %s %s\n", what, who, mode);
	r = sd_bus_reply_method_return(m, "h", p[0]);
	close(p[0]);
	return r;
}

static int can_suspend(sd_bus_message *m, void *userdata, sd_bus_error *error)
{
	(void)userdata; (void)error;
	fprintf(out, "CanSuspend\n");
	return sd_bus_reply_method_return(m, "s", "yes");
}

static int block_inhibited(sd_bus *bus, const char *path, const char *interface, const char *property,
			   sd_bus_message *reply, void *userdata, sd_bus_error *error)
{
	(void)bus; (void)path; (void)interface; (void)property; (void)userdata; (void)error;
	fprintf(out, "BlockInhibited\n");
	return sd_bus_message_append(reply, "s", "");
}

static const sd_bus_vtable manager[] = {
	SD_BUS_VTABLE_START(0),
	SD_BUS_METHOD("Inhibit", "ssss", "h", inhibit, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_METHOD("CanSuspend", "", "s", can_suspend, SD_BUS_VTABLE_UNPRIVILEGED),
	SD_BUS_PROPERTY("BlockInhibited", "s", block_inhibited, 0, 0),
	SD_BUS_SIGNAL("PrepareForSleep", "b", 0),
	SD_BUS_VTABLE_END
};

/* Inhibitors whose other end the client still holds open. */
static int count_held(void)
{
	int n = 0;
	for (int i = 0; i < nheld; i++) {
		struct pollfd p = { .fd = held[i], .events = 0 };
		if (poll(&p, 1, 0) == 0)
			n++;
	}
	return n;
}

int main(int argc, char **argv)
{
	if (argc != 2)
		return 2;
	out = fopen(argv[1], "a");
	if (!out)
		return 1;
	setvbuf(out, NULL, _IOLBF, 0);
	sd_bus *bus = NULL;
	sd_bus_slot *slot = NULL;
	if (sd_bus_open_system(&bus) < 0 ||
	    sd_bus_add_object_vtable(bus, &slot, "/org/freedesktop/login1",
				     "org.freedesktop.login1.Manager", manager, NULL) < 0 ||
	    sd_bus_request_name(bus, "org.freedesktop.login1", 0) < 0)
		return 1;
	fprintf(out, "ready\n");
	char line[64];
	size_t len = 0;
	for (;;) {
		while (sd_bus_process(bus, NULL) > 0)
			;
		struct pollfd p[2] = {
			{ .fd = sd_bus_get_fd(bus), .events = POLLIN },
			{ .fd = 0, .events = POLLIN },
		};
		poll(p, 2, 50);
		if (!(p[1].revents & (POLLIN | POLLHUP)))
			continue;
		char c;
		ssize_t n = read(0, &c, 1);
		if (n <= 0)
			return 0;
		if (c != '\n') {
			if (len < sizeof(line) - 1)
				line[len++] = c;
			continue;
		}
		line[len] = '\0';
		len = 0;
		if (strcmp(line, "sleep 1") == 0 || strcmp(line, "sleep 0") == 0)
			sd_bus_emit_signal(bus, "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
					   "PrepareForSleep", "b", line[6] == '1');
		else if (strcmp(line, "held") == 0)
			fprintf(out, "held %d\n", count_held());
		sd_bus_flush(bus);
	}
}
"""

BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <listen>unix:path={path}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow own="*"/>
    <allow send_destination="*" eavesdrop="true"/>
    <allow receive_sender="*"/>
    <allow eavesdrop="true"/>
  </policy>
</busconfig>
"""


@functools.lru_cache(maxsize=1)
def fake_logind_binary():
    tmp = Path(tempfile.mkdtemp(prefix='omarchy-powerd-logind-'))
    atexit.register(shutil.rmtree, tmp, True)
    source = tmp / 'fake-logind.c'
    source.write_text(FAKE_LOGIND)
    binary = tmp / 'fake-logind'
    subprocess.run([os.environ.get('CC', 'cc'), '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99',
                    str(source), *libsystemd_flags(), '-o', str(binary)], check=True)
    return binary


class PlaybackMonitor(EventLoopFixture):
    """While dark, one long-running pw-dump --monitor reports playback."""

    def setUp(self):
        self._prepare()
        self.flag = self.work / 'stop-playing'
        self.starts = self.work / 'monitor-starts'
        monitor = self.bin_dir / 'pw-dump-monitor'
        running = json.dumps([{'id': 70, 'type': 'PipeWire:Interface:Node',
                               'info': {'state': 'running', 'props': {'media.class': 'Stream/Output/Audio'}}}],
                             indent=2)
        idle = json.dumps([{'id': 70, 'type': 'PipeWire:Interface:Node', 'info': {'state': 'idle'}}], indent=2)
        monitor.write_text(
            '#!/bin/sh\n'
            f'echo started >> "{self.starts}"\n'
            f"printf '%s\\n' '{running}'\n"
            f'while [ ! -e "{self.flag}" ]; do sleep 0.05; done\n'
            f"printf '%s\\n' '{idle}'\n"
            'exec sleep 60\n'
        )
        monitor.chmod(0o755)
        self._start_daemon({'OMARCHY_POWERD_PLAYBACK_MONITOR': str(monitor),
                            'OMARCHY_POWERD_SETTLE_SECONDS': '1'})

    def test_playback_keeps_the_screen_dark_and_awake_until_it_stops(self):
        self.press()
        self.wait(lambda: self.state_tuple()['state'] == DARK)
        time.sleep(1.5)
        self.assertNotIn('systemctl suspend', self.requests())
        self.assertEqual(self.starts.read_text().splitlines(), ['started'])
        self.flag.write_text('')
        self.wait(lambda: 'systemctl suspend' in self.requests())
        # One monitor the whole time, not a pw-dump per second.
        self.assertEqual(self.starts.read_text().splitlines(), ['started'])


class UsbHost(EventLoopFixture):
    """A sleep with a USB host still there turns the gadget's wake off for that sleep."""

    def setUp(self):
        self._prepare()
        self.udc = self.work / 'udc/20c100000.usbdev'
        self.udc.mkdir(parents=True)
        (self.udc / 'state').write_text('configured\n')
        self._start_daemon()

    def udc_wake(self, value):
        wakeup = self.udc / 'device/power/wakeup'
        wakeup.parent.mkdir(parents=True, exist_ok=True)
        wakeup.write_text(f'{value}\n')
        return wakeup

    def test_a_sleep_with_the_host_still_there_turns_its_wake_off_until_it_ends(self):
        # Seen on the iPhone 6 Plus: each packet from the host woke it, ~13 s
        # apart, until its 163rd suspend never came back.
        wakeup = self.udc_wake('enabled')
        self.assertEqual(self.ask('idle'), 'ok')
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertEqual(wakeup.read_text().strip(), 'disabled')
        self.assertIn("usb-host: 20c100000.usbdev: the host's wake is off for this sleep",
                      self.daemon_log.read_text())
        self.set_stats(4, 0)
        self.unit_state_file.write_text('inactive\n')
        self.wait(lambda: wakeup.read_text().strip() == 'enabled')
        self.assertIn("usb-host: the host's wake is on again", self.daemon_log.read_text())

    def test_a_wake_the_kernel_left_off_stays_off(self):
        wakeup = self.udc_wake('disabled')
        self.assertEqual(self.ask('idle'), 'ok')
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.set_stats(4, 0)
        self.unit_state_file.write_text('inactive\n')
        self.wait(lambda: not self.state_tuple()['inflight'])
        self.assertEqual(wakeup.read_text().strip(), 'disabled')
        self.assertNotIn("the host's wake", self.daemon_log.read_text())

    def test_without_a_host_the_wake_is_left_alone(self):
        (self.udc / 'state').write_text('not attached\n')
        wakeup = self.udc_wake('enabled')
        self.assertEqual(self.ask('idle'), 'ok')
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertEqual(wakeup.read_text().strip(), 'enabled')
        self.assertNotIn("the host's wake", self.daemon_log.read_text())

    def test_on_a_suspended_bus_the_wake_is_left_alone(self):
        # Moved to a charger: `state` stays "configured", the bus is suspended.
        (self.udc / 'gadget').mkdir()
        (self.udc / 'gadget/suspended').write_text('1\n')
        wakeup = self.udc_wake('enabled')
        self.assertEqual(self.ask('idle'), 'ok')
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertEqual(wakeup.read_text().strip(), 'enabled')
        self.assertNotIn('usb-host', self.daemon_log.read_text())

    def test_without_a_udc_directory_it_suspends_as_before(self):
        shutil.rmtree(self.work / 'udc')
        self.press()
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertNotIn('usb-host', self.daemon_log.read_text())


class LogindOverDbus(EventLoopFixture):
    """The daemon against logind on a private system bus, through sd-bus as on a tablet.

    The other loop tests feed logind's signals through a pipe and answer its
    calls with a busctl stub; these cover the sd-bus code itself: the delay
    inhibitor, the sleep signal and the questions asked before a suspend.
    """

    def setUp(self):
        if libsystemd_flags() is None:
            self.skipTest('libsystemd headers missing: powerd is built without sd-bus')
        daemon = shutil.which('dbus-daemon')
        if daemon is None:
            if os.environ.get('OMARCHY_TEST_REQUIRE_SD_BUS'):
                self.fail('dbus-daemon is missing')
            self.skipTest('dbus-daemon missing')
        self._prepare()
        config = self.work / 'bus.conf'
        config.write_text(BUS_CONFIG.format(path=self.work / 'system_bus_socket'))
        self.bus = subprocess.Popen([daemon, f'--config-file={config}', '--nofork', '--print-address'],
                                    stdout=subprocess.PIPE, text=True)
        self.addCleanup(self._stop, self.bus)
        self.address = self.bus.stdout.readline().strip()
        self.assertTrue(self.address, 'dbus-daemon printed no address')
        self.logind_log = self.work / 'logind.log'
        self.logind = self._start_logind()
        self._start_daemon({'OMARCHY_POWERD_NO_DBUS': None, 'DBUS_SYSTEM_BUS_ADDRESS': self.address})

    def _start_logind(self):
        before = self.logind_lines().count('ready')
        proc = subprocess.Popen([str(fake_logind_binary()), str(self.logind_log)], stdin=subprocess.PIPE,
                                env={**os.environ, 'DBUS_SYSTEM_BUS_ADDRESS': self.address}, text=True)
        self.addCleanup(self._stop, proc)
        self.wait(lambda: self.logind_lines().count('ready') > before)
        return proc

    @staticmethod
    def _stop(proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        for stream in (proc.stdin, proc.stdout):
            if stream and not stream.closed:
                stream.close()

    def logind_lines(self):
        return self.logind_log.read_text().splitlines() if self.logind_log.exists() else []

    def tell_logind(self, command):
        self.logind.stdin.write(command + '\n')
        self.logind.stdin.flush()

    def inhibitors_held(self):
        count = len([line for line in self.logind_lines() if line.startswith('held ')])
        self.tell_logind('held')
        self.wait(lambda: len([line for line in self.logind_lines() if line.startswith('held ')]) > count)
        return int([line for line in self.logind_lines() if line.startswith('held ')][-1].split()[1])

    def wait_held(self, count, seconds=5):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.inhibitors_held() == count:
                return
            time.sleep(0.05)
        self.fail(f'{count} inhibitors not reached; logind={self.logind_lines()}')

    def test_the_daemon_holds_a_delay_inhibitor_for_sleep(self):
        self.wait(lambda: 'Inhibit sleep omarchy-powerd delay' in self.logind_lines())
        self.wait_held(1)

    def test_a_suspend_from_elsewhere_darkens_first_then_lets_the_sleep_through(self):
        self.wait_held(1)
        self.tell_logind('sleep 1')
        self.wait(lambda: self.brightness() == '0')
        self.wait_held(0)
        self.wait(lambda: self.state_tuple()['logind_asleep'])
        self.tell_logind('sleep 0')
        self.wait(lambda: not self.state_tuple()['logind_asleep'])
        self.press()
        self.wait(lambda: self.brightness() == '1563')
        self.assertEqual(self.state_tuple()['state'], ON)
        self.wait_held(1)

    def test_its_own_suspend_asks_logind_over_the_bus_and_ends_with_loginds_signal(self):
        self.wait_held(1)
        self.unit_state_file.write_text('inactive\n')
        self.press()
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertIn('CanSuspend', self.logind_lines())
        self.assertFalse([r for r in self.requests() if r.startswith('busctl')], self.requests())
        self.tell_logind('sleep 1')
        self.wait(lambda: self.state_tuple()['sleep_begun'] and self.state_tuple()['logind_asleep'])
        self.set_stats(4, 0)
        self.tell_logind('sleep 0')
        self.wait(lambda: not self.state_tuple()['inflight'])
        self.assertFalse(self.state_tuple()['logind_asleep'])

    def test_a_restarted_logind_gets_the_inhibitor_again(self):
        self.wait_held(1)
        self._stop(self.logind)
        taken = self.logind_lines().count('Inhibit sleep omarchy-powerd delay')
        self.logind = self._start_logind()
        self.wait(lambda: self.logind_lines().count('Inhibit sleep omarchy-powerd delay') > taken)
        self.wait_held(1)


def write_fake_proc(proc_root, pid, comm, state='S', ppid=1):
    d = proc_root / str(pid)
    d.mkdir(exist_ok=True)
    (d / 'stat').write_text(f'{pid} ({comm}) {state} {ppid} 1 1 0 -1 0 0 0 0 0 0 0 0 20 0 1 0 100\n')
    (d / 'comm').write_text(f'{comm}\n')


SESSION_IDLE_SECONDS = 600


def touch_ago(path, seconds):
    """Make path look last read and written `seconds` ago, as the kernel
    stamps a terminal or pipe on each read and write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text('')
    when = time.time() - seconds
    os.utime(path, (when, when))
    return path


def give_fds(proc_root, pid, target):
    """A fake process's stdin, stdout and stderr, all on target (its terminal or pipe)."""
    fd_dir = proc_root / str(pid) / 'fd'
    fd_dir.mkdir(parents=True, exist_ok=True)
    for fd in ('0', '1', '2'):
        link = fd_dir / fd
        if link.is_symlink():
            link.unlink()
        link.symlink_to(target)


def write_supply(supplies, name, status, capacity):
    d = supplies / name
    d.mkdir(parents=True, exist_ok=True)
    (d / 'type').write_text('Battery\n')
    (d / 'status').write_text(f'{status}\n')
    (d / 'capacity').write_text(f'{capacity}\n')


class SleepInhibit(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.proc = self.work / 'proc'
        self.proc.mkdir()
        self.logind = self.work / 'logind'
        (self.logind / 'sessions').mkdir(parents=True)
        self.lock = self.work / 'db.lck'
        self.dev = self.work / 'dev'
        self.dev.mkdir()
        # Every terminal used just now unless a test says otherwise.
        for tty in ('ttyGS0', 'tty1', 'pts/0'):
            touch_ago(self.dev / tty, 0)

    def add_session(self, name, **fields):
        body = ''.join(f'{k}={v}\n' for k, v in fields.items())
        (self.logind / 'sessions' / name).write_text(body)

    def check(self):
        return shared_harness().ask(f'inhibit_check {self.proc}|{self.logind}|{self.lock}|{self.dev}')

    def ssh_session(self, pid=300, used_ago=0):
        """dropbear listener 100, its connection 200, and the session's shell on /dev/pts/0."""
        write_fake_proc(self.proc, 100, 'dropbear', 'S', ppid=1)
        write_fake_proc(self.proc, 200, 'dropbear', 'S', ppid=100)
        write_fake_proc(self.proc, pid, 'sh', 'S', ppid=200)
        give_fds(self.proc, pid, touch_ago(self.dev / 'pts/0', used_ago))

    def test_empty_system_is_not_inhibited(self):
        self.assertEqual(self.check(), 'VAL none')

    def test_dropbear_requires_authenticated_child_process(self):
        write_fake_proc(self.proc, 100, 'dropbear', 'S', ppid=1)
        self.assertEqual(self.check(), 'VAL none')

        write_fake_proc(self.proc, 200, 'dropbear', 'Z', ppid=100)
        self.assertEqual(self.check(), 'VAL none')

        # Unauthenticated Dropbear child has no spawned session process yet.
        write_fake_proc(self.proc, 201, 'dropbear', 'S', ppid=100)
        self.assertEqual(self.check(), 'VAL none')

        write_fake_proc(self.proc, 300, 'sh', 'Z', ppid=201)
        self.assertEqual(self.check(), 'VAL none')

        write_fake_proc(self.proc, 301, 'sh', 'S', ppid=201)
        give_fds(self.proc, 301, self.dev / 'pts/0')
        self.assertEqual(self.check(), 'VAL dropbear')

    def test_ssh_session_used_within_ten_minutes_holds(self):
        self.ssh_session(used_ago=SESSION_IDLE_SECONDS - 30)
        self.assertEqual(self.check(), 'VAL dropbear')

    def test_ssh_session_idle_for_ten_minutes_does_not_hold(self):
        self.ssh_session(used_ago=SESSION_IDLE_SECONDS + 30)
        self.assertEqual(self.check(), 'VAL none')
        # Typing or output in it again holds again.
        touch_ago(self.dev / 'pts/0', 5)
        self.assertEqual(self.check(), 'VAL dropbear')

    def test_ssh_session_without_any_files_does_not_hold(self):
        self.ssh_session()
        shutil.rmtree(self.proc / '300' / 'fd')
        self.assertEqual(self.check(), 'VAL none')

    def test_ssh_command_without_terminal_counts_its_pipes(self):
        # ssh HOST CMD, scp, sftp: the command's stdin, stdout and stderr are pipes.
        write_fake_proc(self.proc, 100, 'dropbear', 'S', ppid=1)
        write_fake_proc(self.proc, 200, 'dropbear', 'S', ppid=100)
        write_fake_proc(self.proc, 300, 'sftp-server', 'S', ppid=200)
        fd_dir = self.proc / '300' / 'fd'
        fd_dir.mkdir()
        old = SESSION_IDLE_SECONDS + 60
        (fd_dir / '0').symlink_to(touch_ago(self.work / 'pipe-in', old))
        (fd_dir / '1').symlink_to(touch_ago(self.work / 'pipe-out', old))
        (fd_dir / '2').symlink_to(touch_ago(self.work / 'pipe-err', old))
        self.assertEqual(self.check(), 'VAL none')
        touch_ago(self.work / 'pipe-out', 10)
        self.assertEqual(self.check(), 'VAL dropbear')

    def test_dropbear_with_non_dropbear_parent_does_not_inhibit(self):
        write_fake_proc(self.proc, 100, 'bash', 'S', ppid=1)
        write_fake_proc(self.proc, 200, 'dropbear', 'S', ppid=100)
        write_fake_proc(self.proc, 300, 'sh', 'S', ppid=200)
        self.assertEqual(self.check(), 'VAL none')

    def test_comm_with_spaces_and_parentheses_parses_after_last_paren(self):
        write_fake_proc(self.proc, 100, 'dropbear', 'S', ppid=1)
        write_fake_proc(self.proc, 150, 'app (with spaces) (2)', 'S', ppid=100)
        write_fake_proc(self.proc, 250, 'sh', 'S', ppid=150)
        write_fake_proc(self.proc, 151, 'dropbear (sub)', 'S', ppid=100)
        write_fake_proc(self.proc, 251, 'sh', 'S', ppid=151)
        write_fake_proc(self.proc, 152, 'x) (dropbear', 'S', ppid=100)
        write_fake_proc(self.proc, 252, 'sh', 'S', ppid=152)
        self.assertEqual(self.check(), 'VAL none')

        write_fake_proc(self.proc, 200, 'dropbear', 'S', ppid=100)
        self.assertEqual(self.check(), 'VAL none')

        write_fake_proc(self.proc, 300, 'bash (login)', 'S', ppid=200)
        give_fds(self.proc, 300, self.dev / 'pts/0')
        self.assertEqual(self.check(), 'VAL dropbear')

    def test_pacman_requires_both_lock_and_live_process(self):
        self.lock.write_text('')
        self.assertEqual(self.check(), 'VAL none')

        self.lock.unlink()
        write_fake_proc(self.proc, 300, 'pacman', 'S', ppid=1)
        self.assertEqual(self.check(), 'VAL none')

        self.lock.write_text('')
        self.assertEqual(self.check(), 'VAL pacman')

        write_fake_proc(self.proc, 300, 'pacman', 'Z', ppid=1)
        self.assertEqual(self.check(), 'VAL none')

    def test_logind_sessions_filter_desktop_manager_closing_and_ref(self):
        self.add_session('1', CLASS='user', STATE='active', SEAT='seat0', REMOTE='0', TTY='tty1')
        self.add_session('2', CLASS='manager', STATE='active', REMOTE='1')
        self.add_session('3', CLASS='user', STATE='closing', REMOTE='1')
        self.add_session('4.ref', CLASS='user', STATE='active', REMOTE='1')
        self.assertEqual(self.check(), 'VAL none')

        self.add_session('4', CLASS='user', STATE='active', REMOTE='1', TTY='pts/0')
        self.assertEqual(self.check(), 'VAL session')

        (self.logind / 'sessions' / '4').unlink()
        self.add_session('5', CLASS='user', STATE='active', TTY='ttyGS0')
        self.assertEqual(self.check(), 'VAL session')

        self.add_session('5', CLASS='user', STATE='active', SEAT='', TTY='ttyGS0')
        self.assertEqual(self.check(), 'VAL session')

    def test_serial_login_used_within_ten_minutes_holds(self):
        touch_ago(self.dev / 'ttyGS0', SESSION_IDLE_SECONDS - 30)
        self.add_session('5', CLASS='user', STATE='active', TTY='ttyGS0')
        self.assertEqual(self.check(), 'VAL session')

    def test_serial_login_idle_for_ten_minutes_does_not_hold(self):
        touch_ago(self.dev / 'ttyGS0', SESSION_IDLE_SECONDS + 30)
        self.add_session('5', CLASS='user', STATE='active', TTY='ttyGS0')
        self.assertEqual(self.check(), 'VAL none')
        touch_ago(self.dev / 'ttyGS0', 0)
        self.assertEqual(self.check(), 'VAL session')

    def test_remote_session_without_terminal_counts_its_leaders_files(self):
        self.add_session('6', CLASS='user', STATE='active', REMOTE='1', LEADER='700')
        write_fake_proc(self.proc, 700, 'sshd-session', 'S', ppid=1)
        pipe = touch_ago(self.work / 'pipe', SESSION_IDLE_SECONDS + 30)
        give_fds(self.proc, 700, pipe)
        self.assertEqual(self.check(), 'VAL none')
        touch_ago(pipe, 1)
        self.assertEqual(self.check(), 'VAL session')

    def test_pacman_holds_however_long_it_is_quiet(self):
        # No ten minutes for pacman: a running transaction always holds.
        self.ssh_session(used_ago=SESSION_IDLE_SECONDS * 3)
        write_fake_proc(self.proc, 400, 'pacman', 'S', ppid=1)
        give_fds(self.proc, 400, touch_ago(self.work / 'pacman-out', SESSION_IDLE_SECONDS * 3))
        self.lock.write_text('')
        self.assertEqual(self.check(), 'VAL pacman')

    def test_holds_let_go_only_under_ten_percent_discharging(self):
        supplies = self.work / 'supplies'
        def low():
            return shared_harness().ask(f'hold_battery_low {supplies}')
        self.assertEqual(low(), 'VAL 0')  # no battery at all
        write_supply(supplies, 'battery', 'Discharging', 10)
        self.assertEqual(low(), 'VAL 0')
        write_supply(supplies, 'battery', 'Discharging', 9)
        self.assertEqual(low(), 'VAL 1')
        write_supply(supplies, 'battery', 'Charging', 9)
        self.assertEqual(low(), 'VAL 0')
        write_supply(supplies, 'battery', 'Full', 5)
        self.assertEqual(low(), 'VAL 0')

    def test_logind_user_early_root_sessions_inhibit(self):
        self.add_session('1', CLASS='user-early', STATE='active', SEAT='seat0', REMOTE='0', TTY='tty1')
        self.add_session('2', CLASS='manager-early', STATE='active', TTY='ttyGS0')
        self.assertEqual(self.check(), 'VAL none')

        self.add_session('3', CLASS='user-early', STATE='active', TTY='ttyGS0')
        self.assertEqual(self.check(), 'VAL session')

        (self.logind / 'sessions' / '3').unlink()
        self.add_session('4', CLASS='user-early', STATE='active', REMOTE='1', TTY='pts/0')
        self.assertEqual(self.check(), 'VAL session')


class SleepInhibitionLoop(EventLoopFixture):
    def setUp(self):
        self._prepare()
        self._start_daemon({
            'OMARCHY_POWERD_SETTLE_SECONDS': '0.15',
            'OMARCHY_POWERD_PLAYBACK_RECHECK_SECONDS': '1',
        })

    def _assert_held_then_suspends(self, reason, release):
        wakeup = self.work / 'wakeup_count'
        mtime_before = wakeup.stat().st_mtime_ns
        self.press()
        self.wait(lambda: self.state_tuple()['state'] == DARK)
        time.sleep(0.4)
        self.assertEqual(self.state_tuple()['state'], DARK)
        self.assertNotIn('systemctl suspend', self.requests())
        self.assertEqual(wakeup.stat().st_mtime_ns, mtime_before)
        lines = self.daemon_log.read_text().splitlines()
        self.assertEqual(lines.count(f'sleep inhibited: {reason}'), 1)

        release()
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertEqual(self.state_tuple()['state'], SUSPENDING)

    def _ssh_session(self, used_ago=0):
        write_fake_proc(self.proc_dir, 100, 'dropbear', 'S', ppid=1)
        write_fake_proc(self.proc_dir, 200, 'dropbear', 'S', ppid=100)
        write_fake_proc(self.proc_dir, 300, 'sh', 'S', ppid=200)
        pts = touch_ago(self.dev_dir / 'pts/0', used_ago)
        give_fds(self.proc_dir, 300, pts)
        return pts

    def test_dropbear_session_holds_dark_until_disconnect(self):
        self._ssh_session()
        self._assert_held_then_suspends('dropbear', lambda: shutil.rmtree(self.proc_dir / '300'))

    def test_dropbear_session_holds_dark_until_ten_minutes_unused(self):
        pts = self._ssh_session(used_ago=SESSION_IDLE_SECONDS - 60)
        self._assert_held_then_suspends('dropbear', lambda: touch_ago(pts, SESSION_IDLE_SECONDS + 1))

    def test_idle_dropbear_session_does_not_keep_the_tablet_awake(self):
        self._ssh_session(used_ago=SESSION_IDLE_SECONDS + 60)
        self.press()
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertEqual(self.state_tuple()['state'], SUSPENDING)
        self.assertNotIn('sleep inhibited:', self.daemon_log.read_text())

    def test_serial_session_holds_dark_until_logout(self):
        touch_ago(self.dev_dir / 'ttyGS0', 0)
        session = self.logind_run / 'sessions' / '4'
        session.write_text('CLASS=user\nSTATE=active\nTTY=ttyGS0\n')
        self._assert_held_then_suspends('session', session.unlink)

    def test_serial_session_holds_dark_until_ten_minutes_unused(self):
        tty = touch_ago(self.dev_dir / 'ttyGS0', 0)
        (self.logind_run / 'sessions' / '4').write_text('CLASS=user\nSTATE=active\nTTY=ttyGS0\n')
        self._assert_held_then_suspends('session', lambda: touch_ago(tty, SESSION_IDLE_SECONDS + 1))

    def test_remote_session_holds_dark_until_logout(self):
        touch_ago(self.dev_dir / 'pts/1', 0)
        session = self.logind_run / 'sessions' / '5'
        session.write_text('CLASS=user\nSTATE=active\nREMOTE=1\nTTY=pts/1\n')
        self._assert_held_then_suspends('session', session.unlink)

    def test_under_ten_percent_discharging_nothing_of_ours_holds(self):
        self._ssh_session()
        touch_ago(self.dev_dir / 'ttyGS0', 0)
        (self.logind_run / 'sessions' / '4').write_text('CLASS=user\nSTATE=active\nTTY=ttyGS0\n')
        write_fake_proc(self.proc_dir, 400, 'pacman', 'S', ppid=1)
        self.pacman_lock.write_text('')
        supplies = self.work / 'supplies'
        write_supply(supplies, 'battery', 'Discharging', 10)
        # At 10 % they still hold; at 9 % discharging the tablet sleeps.
        self._assert_held_then_suspends(
            'dropbear', lambda: write_supply(supplies, 'battery', 'Discharging', 9))

    def test_pacman_transaction_holds_dark_until_completion(self):
        write_fake_proc(self.proc_dir, 300, 'pacman', 'S', ppid=1)
        self.pacman_lock.write_text('')
        def finish():
            self.pacman_lock.unlink()
            shutil.rmtree(self.proc_dir / '300')
        self._assert_held_then_suspends('pacman', finish)

    def test_late_blocker_before_suspend_blocks_without_arming_wakeup(self):
        trigger = self.work / 'inject-late-blocker'
        trigger.write_text('')
        (self.bin_dir / 'busctl').write_text(
            '#!/bin/sh\n'
            f'echo "busctl $*" >> "{self.req_log}"\n'
            'case "$*" in\n'
            '  *CanSuspend*)\n'
            f'    if [ -e "{trigger}" ]; then\n'
            f'      rm -f "{trigger}"\n'
            f'      mkdir -p "{self.proc_dir}/300"\n'
            f'      printf "300 (pacman) S 1 1 1 0 -1 0 0 0 0 0 0 0 0 20 0 1 0 100\\n" > "{self.proc_dir}/300/stat"\n'
            f'      printf "pacman\\n" > "{self.proc_dir}/300/comm"\n'
            f'      : > "{self.pacman_lock}"\n'
            '    fi\n'
            '    echo \'s "yes"\';;\n'
            '  *) echo \'s ""\';;\n'
            'esac\n'
        )
        (self.bin_dir / 'busctl').chmod(0o755)

        wakeup = self.work / 'wakeup_count'
        mtime_before = wakeup.stat().st_mtime_ns
        self.press()
        self.wait(lambda: 'suspend-blocked' in self.daemon_log.read_text())
        self.wait(lambda: self.state_tuple()['state'] == DARK)
        time.sleep(0.35)
        self.assertEqual(self.state_tuple()['state'], DARK)
        self.assertNotIn('systemctl suspend', self.requests())
        self.assertEqual(wakeup.stat().st_mtime_ns, mtime_before)
        self.assertIn('sleep inhibited: pacman', self.daemon_log.read_text())

        self.pacman_lock.unlink()
        shutil.rmtree(self.proc_dir / '300')
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertEqual(self.state_tuple()['state'], SUSPENDING)

    def test_empty_battery_retry_bypasses_local_inhibitors_until_user_wake(self):
        def prepare_for_sleep(sleeping):
            payload = json.dumps({'member': 'PrepareForSleep', 'payload': {'data': [sleeping]}}) + '\n'
            os.write(self.monitor_write, payload.encode())

        write_fake_proc(self.proc_dir, 100, 'dropbear', 'S', ppid=1)
        write_fake_proc(self.proc_dir, 200, 'dropbear', 'S', ppid=100)
        write_fake_proc(self.proc_dir, 300, 'sh', 'S', ppid=200)
        give_fds(self.proc_dir, 300, touch_ago(self.dev_dir / 'pts/0', 0))
        touch_ago(self.dev_dir / 'ttyGS0', 0)
        (self.logind_run / 'sessions' / '4').write_text('CLASS=user-early\nSTATE=active\nTTY=ttyGS0\n')
        write_fake_proc(self.proc_dir, 400, 'pacman', 'S', ppid=1)
        self.pacman_lock.write_text('')

        prepare_for_sleep(True)
        self.wait(lambda: self.state_tuple()['state'] == SUSPENDING and self.state_tuple()['logind_asleep'])

        # Kernel wake without a button press: retry must bypass local inhibitors.
        self.set_stats(4, 0)
        prepare_for_sleep(False)
        self.wait(lambda: 'systemctl suspend' in self.requests())
        self.assertEqual(self.state_tuple()['state'], SUSPENDING)
        self.assertNotIn('sleep inhibited:', self.daemon_log.read_text())

        # Real wake clears urgent sleep priority so normal sleep is inhibited again.
        self.press()
        self.wait(lambda: self.state_tuple()['state'] == ON)
        self.set_stats(5, 0)
        self.unit_state_file.write_text('inactive\n')
        self.wait(lambda: not self.state_tuple()['inflight'])

        self.press()
        self.wait(lambda: self.state_tuple()['state'] == DARK)
        time.sleep(0.35)
        self.assertEqual(self.state_tuple()['state'], DARK)
        self.assertEqual(self.requests().count('systemctl suspend'), 1)
        self.assertIn('sleep inhibited: dropbear', self.daemon_log.read_text())


class SleepInhibitionRecheckClamp(EventLoopFixture):
    def setUp(self):
        self._prepare()
        (self.bin_dir / 'busctl').write_text(
            '#!/bin/sh\n'
            f'echo "busctl $*" >> "{self.req_log}"\n'
            'case "$*" in *CanSuspend*) echo \'s "yes"\';; *BlockInhibited*) echo \'s "sleep"\';; *) echo \'s ""\';; esac\n'
        )
        (self.bin_dir / 'busctl').chmod(0o755)
        self._start_daemon({
            'OMARCHY_POWERD_SETTLE_SECONDS': '0.15',
            'OMARCHY_POWERD_PLAYBACK_RECHECK_SECONDS': '0',
        })

    def test_zero_recheck_interval_clamps_to_at_least_one_second(self):
        self.press()
        self.wait(lambda: self.state_tuple()['state'] == DARK)
        time.sleep(0.45)
        checks = [r for r in self.requests() if 'BlockInhibited' in r]
        self.assertEqual(len(checks), 1, checks)


class LockedUsb(unittest.TestCase):
    def test_plugged_usb_devices_are_off_while_locked_and_on_after_unlock(self):
        # 2 is the kernel's "hard-wired ports only": a device plugged in is
        # refused, the Wi-Fi on an internal port comes back from sleep.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for host in ('usb1', 'usb2'):
                (root / host).mkdir()
                (root / host / 'authorized_default').write_text('1')
            shared_harness().ask(f'usb 0 {root}')
            self.assertEqual({(root / h / 'authorized_default').read_text() for h in ('usb1', 'usb2')}, {'2'})
            shared_harness().ask(f'usb 1 {root}')
            self.assertEqual({(root / h / 'authorized_default').read_text() for h in ('usb1', 'usb2')}, {'1'})

    def test_the_lock_screen_reports_the_unlock(self):
        service = (PROJECT / 'desktop/shell/shell/plugins/lock/Service.qml').read_text()
        self.assertIn('"/usr/libexec/omarchy-powerctl", "unlocked"', service)
        self.assertIn('strcmp(req, "unlocked") == 0', SOURCE.read_text())


if __name__ == '__main__':
    unittest.main()
