import atexit
import functools
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

import sealed  # noqa: F401: keeps the keyboard away from the real session

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'desktop/configuration/keyboard.c'

TAP = 'release 80 2'
DRAG = 'release 600 140'
LONG_PRESS = 'release 900 3'


def no_outputs(tmp):
    """A PATH on which wlr-randr finds no compositor."""
    tools = tmp / 'tools'
    tools.mkdir()
    (tools / 'wlr-randr').write_text('#!/bin/sh\nexit 1\n')
    (tools / 'wlr-randr').chmod(0o755)
    return f'{tools}:{os.environ.get("PATH", "/usr/bin:/bin")}'


@functools.lru_cache(maxsize=1)
def compiled_binary():
    tmp = Path(tempfile.mkdtemp(prefix='omarchy-keyboard-test-'))
    atexit.register(shutil.rmtree, tmp, True)
    binary = tmp / 'omarchy-keyboard'
    cc = os.environ.get('CC', 'cc')
    subprocess.run(
        [cc, '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99', str(SOURCE), '-o', str(binary)],
        check=True,
    )
    return binary


FAKE_WVKBD = r'''
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/signalfd.h>
#include <unistd.h>

int main(void)
{
	const char *state = getenv("WVKBD_STATE_FILE");
	sigset_t set;
	sigemptyset(&set);
	sigaddset(&set, SIGUSR1);
	sigaddset(&set, SIGUSR2);
	sigaddset(&set, SIGTERM);
	sigprocmask(SIG_BLOCK, &set, NULL);
	int fd = signalfd(-1, &set, 0);
	struct signalfd_siginfo info;
	while (read(fd, &info, sizeof(info)) == sizeof(info)) {
		if (info.ssi_signo == SIGTERM)
			return 0;
		FILE *f = fopen(state, "w");
		if (f) {
			fprintf(f, "%d\n", info.ssi_signo == SIGUSR2);
			fclose(f);
		}
	}
	return 1;
}
'''


@functools.lru_cache(maxsize=1)
def fake_wvkbd():
    """A stand-in for wvkbd: SIGUSR2 shows it, SIGUSR1 hides it, SIGTERM ends it."""
    tmp = Path(tempfile.mkdtemp(prefix='omarchy-keyboard-wvkbd-'))
    atexit.register(shutil.rmtree, tmp, True)
    source = tmp / 'wvkbd.c'
    source.write_text(FAKE_WVKBD)
    binary = tmp / 'wvkbd'
    subprocess.run([os.environ.get('CC', 'cc'), str(source), '-o', str(binary)], check=True)
    return binary


def setUpModule():
    # keyboard.c uses Linux socket flags (SOCK_NONBLOCK, SOCK_CLOEXEC) that
    # macOS lacks, so the binary is tested on Linux only.
    if not sys.platform.startswith('linux'):
        raise unittest.SkipTest('keyboard.c needs Linux headers')


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class CPolicy:
    def __init__(self, test):
        self._test = test
        self._proc = subprocess.Popen(
            [str(compiled_binary()), '--test-policy'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def _send(self, line):
        self._proc.stdin.write(line + '\n')
        self._proc.stdin.flush()
        out = []
        while True:
            reply = self._proc.stdout.readline()
            if not reply:
                raise AssertionError('omarchy-keyboard --test-policy exited unexpectedly')
            reply = reply.rstrip('\n')
            if reply == 'OK':
                return out
            if reply == 'CALL show':
                self._test.shown = True
                self._test.calls.append('show')
            elif reply == 'CALL hide':
                self._test.shown = False
                self._test.calls.append('hide')
            else:
                out.append(reply)

    def _sync(self):
        self._send(f'clock {self._test.clock.t:.9f}')
        self._send(f'visible {1 if self._test.shown else 0}')

    def fact(self, line):
        self._sync()
        self._send('fact ' + line if line else 'fact')

    def person(self, action):
        self._sync()
        self._send('person ' + action)

    def tick(self):
        self._sync()
        self._send('tick')

    @property
    def hardware(self):
        lines = self._send('state')
        for line in lines:
            if line.startswith('STATE '):
                for part in line.split()[1:]:
                    if part.startswith('hardware='):
                        return part.split('=', 1)[1] == '1'
        raise AssertionError(f'Missing STATE line: {lines!r}')

    def close(self):
        if self._proc.stdin:
            self._proc.stdin.close()
        if self._proc.stdout:
            self._proc.stdout.close()
        self._proc.wait(timeout=5)


class KeyboardPolicyTests(unittest.TestCase):
    """When the on-screen keyboard opens and closes on its own (omarchy-keyboard listen).

    Two states: enabled (off after a physical key; on again by the tile or a tap
    on a field that already has focus) and visible (shown whenever a field takes
    focus or asks for it while enabled; hidden with that field, a physical key,
    or the tile). No app opens or closes it.
    """

    def setUp(self):
        self.clock = Clock()
        self.shown = False
        self.calls = []
        self.policy = CPolicy(self)

    def tearDown(self):
        self.policy.close()

    def facts(self, *lines):
        for line in lines:
            self.policy.fact(line)

    def wait(self, seconds):
        self.clock.t += seconds
        self.policy.tick()

    # Fields taking focus by themselves, while enabled

    def test_an_app_focusing_its_field_on_start_opens_it(self):
        self.facts('field on 2', 'show')           # omactivity's search, Qt asking by itself
        self.assertEqual(self.calls, ['show'])

    def test_a_version_1_app_focusing_a_field_by_itself_opens_it(self):
        self.facts('field on 1')                   # Firefox's address bar on start
        self.assertEqual(self.calls, ['show'])

    def test_a_surface_focusing_its_search_after_a_drag_opens_it(self):
        self.facts('press', DRAG, 'field on 2')    # the home screen's search, pulled down
        self.assertEqual(self.calls, ['show'])

    def test_a_field_taking_focus_while_disabled_does_not_open_it(self):
        self.facts('keyboards 1', 'key', 'field on 2', 'show')
        self.wait(1)
        self.assertEqual(self.calls, [])

    # The home screen

    def test_going_home_puts_away_a_keyboard_a_field_opened(self):
        self.facts('field on 2', 'show')
        self.facts('home')                         # labwc: the windows went home
        self.assertEqual(self.calls, ['show', 'hide'])

    def test_going_home_puts_away_a_keyboard_the_person_opened(self):
        self.shown = True                          # the tile brought it up, in foot (no field)
        self.policy.person('show')
        self.facts('home')
        self.assertEqual(self.calls, ['hide'])

    def test_after_going_home_the_next_field_opens_it_again(self):
        self.facts('field on 2', 'show', 'home', 'field off')
        self.facts('field on 2')
        self.assertEqual(self.calls, ['show', 'hide', 'show'])

    # The overview: the keyboard is in its window's card

    def test_the_overview_keeps_the_keyboard_while_its_window_loses_focus(self):
        self.facts('field on 2', 'show', 'overview 1', 'field off', 'hide')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])

    def test_back_into_the_window_from_the_overview_keeps_it(self):
        self.facts('field on 2', 'show', 'overview 1', 'field off', 'overview 0', 'field on 2')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])

    def test_one_put_away_stays_away_when_the_overview_brings_its_window_back(self):
        self.facts('field on 2', 'press', 'show')
        self.policy.person('hide')                 # swiped away; the field keeps focus
        self.shown = False
        self.facts('overview 1', 'field off', 'overview 0', 'field on 2', 'show')
        self.wait(1)
        self.assertEqual(self.calls.count('show'), 1)

    def test_a_tap_on_the_field_after_the_overview_opens_it_again(self):
        self.facts('field on 2', 'press', 'show')
        self.policy.person('hide')
        self.shown = False
        self.facts('overview 1', 'field off', 'overview 0', 'field on 2')
        self.wait(1)
        self.facts('press', 'show')                # a tap on the focused field
        self.assertEqual(self.calls.count('show'), 2)

    def test_moving_a_window_does_not_open_it(self):
        self.facts('frame', 'field on 2', 'show')  # its title bar, then its field with the focus
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_a_tap_on_the_field_after_moving_opens_it(self):
        self.facts('frame', 'field on 2')
        self.wait(1)
        self.facts('press', 'show')
        self.assertEqual(self.calls, ['show'])

    def test_it_comes_back_with_the_window_it_went_with(self):
        self.facts('field on 2', 'show', 'overview 1', 'field off', 'home', 'overview 0')
        self.facts('restore')                      # labwc: that window in front again
        self.assertEqual(self.calls, ['show', 'hide', 'show'])

    def test_it_does_not_come_back_while_disabled(self):
        self.facts('keyboards 1', 'key', 'restore')
        self.assertEqual(self.calls, [])

    def test_another_window_from_the_overview_puts_it_away(self):
        self.facts('field on 2', 'show', 'overview 1', 'field off', 'overview 0')
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide'])

    # The control center over an app

    def test_the_control_center_opening_over_a_typing_app_keeps_the_keyboard(self):
        self.facts('field on 2', 'press', TAP, 'show')   # typing in foot
        self.policy.person('hold')                       # the control center takes the keyboard
        self.facts('field off')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])
        self.policy.person('release')                    # closed: the app's field comes back
        self.facts('field on 2')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])

    def test_closing_the_control_center_with_no_field_back_puts_it_away(self):
        self.facts('field on 2', 'press', TAP, 'show')
        self.policy.person('hold')
        self.facts('field off')
        self.policy.person('release')
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide'])

    # Each window keeps the keyboard as it left it (labwc: window ID)

    def put_away_in_window(self, window):
        """A tap on the window's field opened it; a swipe put it away (unseen)."""
        self.facts(f'window {window}', 'field on 2', 'press', TAP, 'show')
        self.shown = False
        self.wait(1)
        self.calls.clear()

    def test_the_control_center_does_not_bring_back_one_put_away(self):
        self.put_away_in_window(5)                 # Ladybird's address bar
        self.facts('field off')                    # the control center takes the focus
        self.policy.person('hold')
        self.wait(1)
        self.policy.person('release')
        self.facts('window 5', 'field on 2')       # closed: the address bar back
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_the_control_center_does_not_bring_it_back_whichever_is_told_first(self):
        self.put_away_in_window(5)
        self.policy.person('hold')
        self.facts('field off')
        self.wait(1)
        self.facts('window 5', 'field on 2')       # the field back before the release
        self.policy.person('release')
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_the_control_center_does_not_bring_it_back_after_a_drag_to_close_it(self):
        self.put_away_in_window(5)
        self.facts('field off')
        self.policy.person('hold')
        self.facts('press', DRAG)                  # swiped up to close it
        self.policy.person('release')
        self.facts('window 5', 'field on 2')
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_the_app_asking_by_itself_does_not_bring_back_one_put_away(self):
        self.put_away_in_window(5)
        self.facts('field off')
        self.wait(1)
        self.facts('window 5', 'field on 2', 'show')
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_a_tap_on_the_field_brings_back_one_put_away(self):
        self.put_away_in_window(5)
        self.facts('field off')
        self.wait(1)
        self.facts('window 5', 'field on 2')
        self.wait(1)
        self.facts('press', 'show')                # a tap on the address bar
        self.assertEqual(self.calls, ['show'])

    def test_one_up_comes_back_up_with_its_window(self):
        self.facts('window 5', 'field on 2', 'press', TAP, 'show')
        self.facts('field off')                    # a dialog takes the focus
        self.wait(1)                               # it goes with the field
        self.facts('window 5', 'field on 2')       # the dialog closed
        self.assertEqual(self.calls, ['show', 'hide', 'show'])

    def test_a_window_met_for_the_first_time_opens_it(self):
        self.put_away_in_window(5)
        self.facts('field off', 'window 7', 'field on 2')
        self.assertEqual(self.calls, ['show'])

    def test_each_window_keeps_its_own_when_focus_moves_straight_between_them(self):
        self.put_away_in_window(5)
        self.facts('window 7', 'field on 2')       # another window's field, met first
        self.assertEqual(self.calls, ['show'])
        self.facts('window 5', 'field on 2')       # back: put away there
        self.assertEqual(self.calls, ['show', 'hide'])
        self.facts('window 7', 'field on 2')       # and up again here
        self.assertEqual(self.calls, ['show', 'hide', 'show'])

    def test_moving_a_window_brings_back_the_keyboard_it_had(self):
        self.facts('window 5', 'field on 2', 'press', TAP, 'show')
        self.facts('field off')
        self.wait(1)
        self.facts('frame', 'window 5', 'field on 2')
        self.assertEqual(self.calls, ['show', 'hide', 'show'])

    def test_a_tap_focusing_a_version_1_field_brings_back_one_put_away(self):
        self.facts('window 3', 'field on 1', 'press', TAP)
        self.shown = False
        self.facts('field off')
        self.wait(1)
        self.calls.clear()
        self.facts('press', TAP, 'window 3', 'field on 1')   # Firefox: no request to make
        self.assertEqual(self.calls, ['show'])

    def test_a_version_1_field_back_by_itself_keeps_one_put_away(self):
        self.facts('window 3', 'field on 1', 'press', TAP)
        self.shown = False
        self.facts('field off')
        self.wait(1)
        self.calls.clear()
        self.facts('window 3', 'field on 1')
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_the_overview_does_not_bring_back_one_put_away_in_its_window(self):
        self.put_away_in_window(5)
        self.facts('overview 1', 'field off', 'overview 0', 'window 5', 'field on 2', 'show')
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_physical_typing_still_keeps_a_kept_window_from_opening_it(self):
        self.facts('window 5', 'field on 2', 'press', TAP, 'show', 'field off')
        self.wait(1)
        self.facts('keyboards 1', 'key', 'window 5', 'field on 2')
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide'])

    def test_a_second_surface_closing_first_leaves_the_first_one_holding_it(self):
        self.facts('field on 2', 'press', TAP, 'show')
        self.policy.person('hold')                 # the control center
        self.facts('field off')
        self.policy.person('hold')                 # a bar panel over it
        self.policy.person('release')              # the panel closes
        self.wait(1)
        self.assertEqual(self.calls, ['show'])
        self.policy.person('release')              # the control center closes, no field back
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide'])

    def test_the_notification_center_over_a_typing_app_keeps_the_keyboard(self):
        self.facts('window 5', 'field on 2', 'press', TAP, 'show')
        self.facts('field off')                    # told before its hold
        self.policy.person('hold')
        self.wait(1)
        self.policy.person('release')
        self.facts('window 5', 'field on 2')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])     # never hidden, never shown again

    # Taps on fields

    def test_an_app_asking_during_a_touch_opens_it(self):
        self.facts('field on 2', 'press', 'show')  # Qt on a press on a field that has focus
        self.assertEqual(self.calls, ['show'])

    def test_an_app_asking_right_after_a_tap_opens_it(self):
        self.facts('field on 2', 'press', TAP, 'show')
        self.assertEqual(self.calls, ['show'])

    def test_a_request_before_its_field_is_kept_a_moment(self):
        self.facts('press', TAP, 'show', 'field on 2')  # Folio: the path label becomes a field
        self.assertEqual(self.calls, ['show'])

    def test_a_request_long_after_a_tap_opens_it_too(self):
        self.facts('press', TAP)
        self.wait(1)
        self.facts('show', 'field on 2')          # an app asking by itself later
        self.assertEqual(self.calls, ['show'])

    def test_a_tap_in_a_version_1_field_opens_it(self):
        self.facts('field on 1', 'press', TAP)      # a terminal, or a field that kept focus
        self.assertEqual(self.calls, ['show'])

    def test_a_tap_that_focuses_a_version_1_field_opens_it(self):
        self.facts('press', 'field on 1', TAP)
        self.assertEqual(self.calls, ['show'])

    def test_a_version_1_field_coming_on_right_after_a_tap_opens_it(self):
        self.facts('press', TAP, 'field on 1')
        self.assertEqual(self.calls, ['show'])

    def test_a_window_opened_to_read_after_a_tap_does_not_open_it(self):
        # About: the menu tap starts a terminal whose text input comes on at once.
        self.facts('press', TAP)
        self.policy.person('quiet')
        self.facts('field on 1')
        self.assertEqual(self.calls, [])
        # A tap in that window still opens it.
        self.wait(1)
        self.facts('press', TAP)
        self.assertEqual(self.calls, ['show'])

    def test_a_tap_that_moves_focus_off_a_field_puts_it_away(self):
        self.facts('field on 1', 'press', 'field off', TAP)
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide'])

    def test_dragging_or_a_long_press_in_a_put_away_field_does_not_bring_it_back(self):
        self.facts('keyboards 1', 'field on 1', 'key', 'press', DRAG, 'press', LONG_PRESS)
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide'])

    # Closing

    def test_leaving_the_field_closes_it_shortly_after(self):
        self.facts('field on 2', 'press', 'show', 'field off')
        self.assertEqual(self.calls, ['show'])
        self.wait(0.3)
        self.assertEqual(self.calls, ['show', 'hide'])

    def test_moving_to_the_next_field_keeps_it_open(self):
        self.facts('field on 2', 'press', 'show', 'field off', 'field on 2')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])

    def test_the_previous_fields_late_hide_leaves_the_next_field_its_keyboard(self):
        self.facts('field on 1')                   # the lock screen's field
        self.facts('field off', 'field on 2', 'hide')  # unlocked as the search comes on
        self.wait(1)
        self.assertEqual(self.calls, ['show'])

    def test_the_app_can_close_it(self):
        self.facts('field on 2', 'press', 'show', 'hide')
        self.wait(0.3)
        self.assertEqual(self.calls, ['show', 'hide'])

    def test_a_tap_after_the_person_put_it_away_opens_it_again(self):
        # Qt is not told of the swipe; the field asks hide-then-show to be heard.
        self.facts('field on 2', 'press', 'show')
        self.policy.person('hide')
        self.shown = False  # the swipe put it away
        self.calls.clear()
        self.wait(1)
        self.facts('press', 'hide', 'show')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])

    def test_tapping_the_same_field_again_after_it_closed_on_its_own_opens_it(self):
        # Qt with the focus fix: tapping outside turns the field off; Qt still
        # thinks the keyboard is up and asks nothing on the next tap.
        self.facts('press', 'field on 2', TAP, 'show')
        self.facts('press', 'field off', TAP)
        self.wait(1)
        self.facts('press', 'field on 2', TAP)
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide', 'show'])

    def test_a_request_after_a_tap_opens_it_before_qt_enables_its_field(self):
        # Qt 6.12 on a field tapped again: show at once, the enable only with
        # the next press, and disabled again right after.
        self.facts('press', 'field on 2', TAP, 'show')
        self.facts('press', 'field off', TAP)
        self.wait(1)
        self.facts('press', TAP, 'show')
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide', 'show'])
        self.facts('press', 'field on 2', 'field off', TAP)
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide', 'show', 'hide'])

    def test_a_field_focused_after_the_finger_lifts_opens_it(self):
        self.facts('press', TAP, 'field on 2')     # a click handler focusing a field
        self.assertEqual(self.calls, ['show'])

    def test_hide_then_show_at_once_does_not_blink_an_open_keyboard(self):
        self.facts('field on 2', 'press', 'show')
        self.facts('press', 'hide', 'show')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])  # still up, not shown twice

    def test_one_the_person_opened_stays_when_the_field_goes(self):
        self.shown = True                          # the tile brought it up
        self.policy.person('show')
        self.facts('field on 2', 'field off')
        self.wait(1)
        self.facts('hide')
        self.assertEqual(self.calls, [])

    def test_one_put_away_by_its_own_key_comes_back_with_the_next_field(self):
        self.facts('field on 2', 'press', 'show')
        self.policy.person('hide')
        self.shown = False                         # its hide key put it away; still enabled
        self.wait(1)
        self.facts('field off', 'field on 2')
        self.assertEqual(self.calls, ['show', 'show'])

    def test_the_tile_turning_it_off_keeps_fields_from_opening_it(self):
        self.facts('field on 2')
        self.policy.person('disable')              # the tile, while it is up
        self.shown = False
        self.facts('field off', 'field on 2', 'show')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])
        self.assertTrue(self.policy.hardware)
        self.facts('press', TAP, 'show')           # a tap on the focused field turns it on
        self.assertEqual(self.calls, ['show', 'show'])

    # A physical keyboard

    def test_typing_on_a_physical_keyboard_closes_it_and_focusing_a_field_does_not_open_it(self):
        self.facts('keyboards 1', 'field on 2', 'press', 'show', 'key')
        self.assertEqual(self.calls, ['show', 'hide'])
        self.facts('field off', 'press', TAP, 'field on 1', 'show')   # a tap that moves focus to a field
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide'])
        self.assertTrue(self.policy.hardware)

    def test_a_tap_on_the_focused_field_after_physical_typing_opens_it(self):
        self.facts('keyboards 1', 'field on 2', 'press', 'show', 'key')
        self.facts('press', TAP, 'show')                              # the field already had focus
        self.assertEqual(self.calls, ['show', 'hide', 'show'])
        self.assertFalse(self.policy.hardware)

    def test_a_tap_elsewhere_while_a_field_has_focus_does_not_open_it(self):
        self.facts('keyboards 1', 'field on 1', 'key', 'press', TAP)   # Cancel, beside the field
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide'])
        self.assertTrue(self.policy.hardware)

    def test_a_connected_keyboard_alone_changes_nothing(self):
        self.facts('keyboards 1', 'field on 2', 'press', 'show')
        self.assertEqual(self.calls, ['show'])

    def test_opening_it_by_hand_ends_physical_typing(self):
        self.facts('keyboards 1', 'field on 2', 'key')
        self.policy.person('show')
        self.facts('press', 'show')
        self.assertEqual(self.calls, ['show', 'hide', 'show'])
        self.assertFalse(self.policy.hardware)

    def test_no_physical_keyboard_left_ends_physical_typing(self):
        self.facts('keyboards 1', 'field on 2', 'key', 'keyboards 0', 'press', 'show')
        self.assertEqual(self.calls, ['show', 'hide', 'show'])

    def test_keys_without_a_physical_keyboard_change_nothing(self):
        self.facts('keyboards 0', 'field on 2', 'press', 'show', 'key')
        self.assertEqual(self.calls, ['show'])

    def test_a_bad_line_is_ignored(self):
        self.facts('field on x', 'keyboards', 'release 5', 'release a b', 'nonsense', '')
        self.assertEqual(self.calls, [])


class PhoneLayoutTests(unittest.TestCase):
    """A phone-width screen starts the keyboard with the phone layers."""

    def phone(self, width, height, scale):
        output = [{'name': 'DSI-1', 'enabled': True, 'scale': scale,
                   'modes': [{'width': width, 'height': height, 'current': True}]}]
        result = subprocess.run(
            [str(compiled_binary()), '--test-phone'],
            input=json.dumps(output),
            text=True,
            capture_output=True,
            timeout=5,
        )
        return result.returncode == 0

    def test_phone_width_screens_are_phones(self):
        self.assertTrue(self.phone(640, 1136, 2))    # iPod touch 6
        self.assertTrue(self.phone(1334, 750, 2))    # iPhone 7, turned
        self.assertTrue(self.phone(1125, 2436, 3))   # iPhone X
        self.assertFalse(self.phone(1536, 2048, 2))  # iPad
        self.assertFalse(self.phone(750, 1334, 1))   # a phone at scale 1 is as wide as a small tablet

    def test_the_layers_exist_in_the_layout(self):
        layout = (PROJECT / 'desktop/keyboard/wvkbd-0.20-layout.patch').read_text()
        for name in ('phone', 'phonenum', 'phonesym'):
            self.assertIn('"latin", "%s"' % name, layout)
        source = SOURCE.read_text()
        self.assertIn('"-l"', source)
        self.assertIn('"phone,phonenum,phonesym"', source)


class ControllerIntegrationTests(unittest.TestCase):
    """End-to-end checks for colors.toml parsing, wvkbd exec, and listen IPC."""

    def test_run_parses_colors_and_execs_wvkbd(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home = tmp_path / 'home'
            runtime = tmp_path / 'runtime'
            omarchy = tmp_path / 'omarchy'
            runtime.mkdir()
            theme_dir = home / '.local/state/omarchy/current/theme'
            theme_dir.mkdir(parents=True)
            (theme_dir / 'colors.toml').write_text(
                'background = "#112233"\n'
                'lighter_background = "#223344"\n'
                'selection = "#334455"\n'
                'accent = "#445566"\n'
                'foreground = "#aabbcc"\n'
            )
            fake_wvkbd = omarchy / 'trials/wvkbd-mobintl-v0.20-font18-special15-state'
            fake_wvkbd.parent.mkdir(parents=True)
            out_file = tmp_path / 'args.txt'
            fake_wvkbd.write_text(
                '#!/bin/sh\n'
                f'printf "%s\\n" "$WVKBD_STATE_FILE" "$@" > "{out_file}"\n'
            )
            fake_wvkbd.chmod(0o755)
            env = {
                'PATH': no_outputs(tmp_path),
                'HOME': str(home),
                'XDG_RUNTIME_DIR': str(runtime),
                'OMARCHY_PATH': str(omarchy),
            }
            result = subprocess.run(
                [str(compiled_binary()), 'run'],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = out_file.read_text().splitlines()
            self.assertEqual(lines[0], str(runtime / 'omarchy-keyboard-visible'))
            args = lines[1:]
            self.assertEqual(args[:6], ['--hidden', '--no-popup', '-H', '270', '-L', '220'])
            pairs = dict(zip(args[6::2], args[7::2]))
            self.assertEqual(pairs['--bg'], '112233')
            self.assertEqual(pairs['--fg'], '223344')
            self.assertEqual(pairs['--fg-sp'], '334455')
            self.assertEqual(pairs['--press'], '445566')
            self.assertEqual(pairs['--press-sp'], '445566')
            self.assertEqual(pairs['--text'], 'aabbcc')
            self.assertEqual(pairs['--text-sp'], 'aabbcc')  # fallback to foreground
            self.assertEqual((runtime / 'omarchy-keyboard-visible').read_text().strip(), '0')
            self.assertTrue((runtime / 'omarchy-keyboard.pid').read_text().strip().isdigit())

    def test_listen_handles_ipc_and_exits_on_stdin_eof(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            env = {
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                'XDG_RUNTIME_DIR': str(runtime),
                'OMARCHY_PATH': str(runtime),
            }
            proc = subprocess.Popen(
                [str(compiled_binary()), 'listen'],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            try:
                sock_path = runtime / 'omarchy-keyboard.sock'
                for _ in range(50):
                    if sock_path.exists():
                        break
                    time.sleep(0.02)
                self.assertTrue(sock_path.exists())
                for cmd in ('quiet', 'hold', 'release'):
                    res = subprocess.run([str(compiled_binary()), cmd], env=env, timeout=5)
                    self.assertEqual(res.returncode, 0)
                proc.stdin.write(b'press\nrelease 80 2\n')
                proc.stdin.flush()
                proc.stdin.close()
                self.assertEqual(proc.wait(timeout=5), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream and not stream.closed:
                        stream.close()


def exe(pid):
    try:
        return os.readlink(f'/proc/{pid}/exe')
    except OSError:
        return None


class ReplacedKeyboardTests(unittest.TestCase):
    """An update replaces wvkbd's binary under the keyboard that runs it."""

    def setUp(self):
        tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix='omarchy-keyboard-replaced-')))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.runtime = tmp / 'runtime'
        self.runtime.mkdir()
        theme = tmp / 'home/.local/state/omarchy/current/theme'
        theme.mkdir(parents=True)
        (theme / 'colors.toml').write_text(
            'background = "#112233"\n'
            'lighter_background = "#223344"\n'
            'selection = "#334455"\n'
            'accent = "#445566"\n'
            'foreground = "#aabbcc"\n'
        )
        self.wvkbd = tmp / 'omarchy/trials/wvkbd-mobintl-v0.20-font18-special15-state'
        self.wvkbd.parent.mkdir(parents=True)
        shutil.copy(fake_wvkbd(), self.wvkbd)
        self.env = {
            'PATH': no_outputs(tmp),
            'HOME': str(tmp / 'home'),
            'XDG_RUNTIME_DIR': str(self.runtime),
            'OMARCHY_PATH': str(tmp / 'omarchy'),
        }
        self.addCleanup(self.stop_keyboards)

    def stop_keyboards(self):
        for pid in self.keyboards():
            os.kill(pid, signal.SIGKILL)

    def keyboards(self):
        names = (str(self.wvkbd), f'{self.wvkbd} (deleted)')
        return sorted(int(entry.name) for entry in Path('/proc').iterdir()
                      if entry.name.isdigit() and exe(entry.name) in names)

    def keyboard(self, action):
        result = subprocess.run(
            [str(compiled_binary()), action],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def pid(self):
        try:
            return int((self.runtime / 'omarchy-keyboard.pid').read_text())
        except ValueError:
            return None

    def shown(self):
        return (self.runtime / 'omarchy-keyboard-visible').read_text().strip() == '1'

    def wait_until(self, check, message):
        for _ in range(100):
            if check():
                return
            time.sleep(0.05)
        self.fail(message)

    def start(self):
        self.keyboard('show')
        self.wait_until(self.shown, 'the keyboard did not open')
        return self.pid()

    def replace_wvkbd(self):
        new = self.wvkbd.with_name(self.wvkbd.name + '.new')
        shutil.copy(fake_wvkbd(), new)
        os.replace(new, self.wvkbd)

    def test_hide_show_and_toggle_reach_it(self):
        pid = self.start()
        self.replace_wvkbd()
        self.assertEqual(exe(pid), f'{self.wvkbd} (deleted)')

        self.keyboard('hide')
        self.wait_until(lambda: not self.shown(), 'hide did not reach the keyboard')
        self.keyboard('show')
        self.wait_until(self.shown, 'show did not reach the keyboard')
        self.keyboard('toggle')
        self.wait_until(lambda: not self.shown(), 'toggle did not reach the keyboard')
        self.assertEqual(self.keyboards(), [pid])

    def test_hide_reaches_it_once_its_binary_is_gone(self):
        pid = self.start()
        self.wvkbd.unlink()

        self.keyboard('hide')
        self.wait_until(lambda: not self.shown(), 'hide did not reach the keyboard')
        self.assertEqual(self.keyboards(), [pid])

    def test_restart_replaces_it_with_the_new_binary(self):
        old = self.start()
        self.replace_wvkbd()

        self.keyboard('restart')
        self.wait_until(lambda: self.pid() != old and exe(self.pid()) == str(self.wvkbd),
                        'restart did not start the new keyboard')
        self.assertEqual(self.keyboards(), [self.pid()])

    def test_a_process_running_another_deleted_file_is_not_it(self):
        other = self.wvkbd.with_name(self.wvkbd.name + '-old')
        shutil.copy(fake_wvkbd(), other)
        other_state = self.runtime / 'other-visible'
        proc = subprocess.Popen([str(other)], env={**self.env, 'WVKBD_STATE_FILE': str(other_state)})
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        other.unlink()
        (self.runtime / 'omarchy-keyboard.pid').write_text(f'{proc.pid}\n')

        self.keyboard('hide')
        self.keyboard('restart')
        self.wait_until(lambda: self.pid() != proc.pid and exe(self.pid()) == str(self.wvkbd),
                        'restart did not start a keyboard')
        self.assertIsNone(proc.poll())
        self.assertFalse(other_state.exists())


if __name__ == '__main__':
    unittest.main()
