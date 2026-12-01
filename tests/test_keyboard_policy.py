from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
import unittest
from session_replay import replay

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'desktop/shell/bin/omarchy-keyboard'

TAP = 'release 80 2'
DRAG = 'release 600 140'
LONG_PRESS = 'release 900 3'


def load():
    loader = SourceFileLoader('omarchy_keyboard', str(SCRIPT))
    module = module_from_spec(spec_from_loader('omarchy_keyboard', loader))
    loader.exec_module(module)
    return module


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class KeyboardPolicyTests(unittest.TestCase):
    """When the on-screen keyboard opens and closes on its own (omarchy-keyboard listen)."""

    def setUp(self):
        self.clock = Clock()
        self.shown = False
        self.calls = []

        self.send = replay(self, 'keyboard')

    def event(self, line):
        action, hardware = self.send(f'{self.clock()} {int(self.shown)} {line}').split()
        self.hardware = bool(int(hardware))
        if action != '-':
            self.calls.append(action)
            self.shown = action == 'show'

    def person(self, action):
        self.event('person ' + action)

    def facts(self, *lines):
        for line in lines:
            self.event(line)

    def wait(self, seconds):
        self.clock.t += seconds
        self.event('tick')

    # Programs moving focus

    def test_an_app_focusing_its_field_on_start_does_not_open_it(self):
        self.facts('field on 2', 'show')           # omactivity's search, Qt asking by itself
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_a_version_1_app_focusing_a_field_by_itself_does_not_open_it(self):
        self.facts('field on 1')                   # Firefox's address bar on start
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_a_panel_focusing_its_search_after_a_tap_elsewhere_does_not(self):
        self.facts('press', TAP, 'field on 2')     # the Apps row; the drawer focuses its search, asking nothing
        self.wait(1)
        self.assertEqual(self.calls, [])

    # The control center over an app

    def test_the_control_center_opening_over_a_typing_app_keeps_the_keyboard(self):
        self.facts('field on 2', 'press', TAP, 'show')   # typing in foot
        self.person('hold')                       # the control center takes the keyboard
        self.facts('field off')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])
        self.person('release')                    # closed: the app's field comes back
        self.facts('field on 2')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])

    def test_closing_the_control_center_with_no_field_back_puts_it_away(self):
        self.facts('field on 2', 'press', TAP, 'show')
        self.person('hold')
        self.facts('field off')
        self.person('release')
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide'])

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

    def test_a_request_long_after_a_tap_is_not(self):
        self.facts('press', TAP)
        self.wait(1)
        self.facts('show', 'field on 2')          # an app asking by itself later
        self.assertEqual(self.calls, [])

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
        self.person('quiet')
        self.facts('field on 1')
        self.assertEqual(self.calls, [])
        # A tap in that window still opens it.
        self.wait(1)
        self.facts('press', TAP)
        self.assertEqual(self.calls, ['show'])

    def test_a_tap_that_moves_focus_off_a_version_1_field_does_not(self):
        self.facts('field on 1', 'press', 'field off', TAP)
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_selecting_text_by_dragging_does_not_open_it(self):
        self.facts('field on 1', 'press', DRAG)
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_a_long_press_does_not_open_it(self):
        self.facts('field on 1', 'press', LONG_PRESS)
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_a_drag_does_not_let_a_late_field_open_it(self):
        self.facts('press', DRAG, 'field on 1', 'show')
        self.assertEqual(self.calls, [])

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

    def test_the_app_can_close_it(self):
        self.facts('field on 2', 'press', 'show', 'hide')
        self.wait(0.3)
        self.assertEqual(self.calls, ['show', 'hide'])

    def test_a_tap_after_the_person_put_it_away_opens_it_again(self):
        # Qt is not told of the swipe; the field asks hide-then-show to be heard.
        self.facts('field on 2', 'press', 'show')
        self.person('hide')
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

    def test_a_field_focused_after_the_finger_lifts_does_not_open_it(self):
        self.facts('press', TAP, 'field on 2')     # a click handler focusing a field
        self.wait(1)
        self.assertEqual(self.calls, [])

    def test_hide_then_show_at_once_does_not_blink_an_open_keyboard(self):
        self.facts('field on 2', 'press', 'show')
        self.facts('press', 'hide', 'show')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])  # still up, not shown twice

    def test_one_the_person_opened_stays_when_the_field_goes(self):
        self.facts('field on 2')
        self.person('show')
        self.facts('field off')
        self.wait(1)
        self.facts('hide')
        self.assertEqual(self.calls, [])

    def test_one_the_person_put_away_stays_away_until_the_next_tap(self):
        self.facts('field on 2', 'press', 'show')
        self.person('hide')
        self.shown = False  # the swipe put it away
        self.wait(1)
        self.facts('show', 'field off', 'field on 2')
        self.wait(1)
        self.assertEqual(self.calls, ['show'])
        self.facts('press', 'show')
        self.assertEqual(self.calls, ['show', 'show'])

    # A physical keyboard

    def test_typing_on_a_physical_keyboard_closes_it_and_taps_stop_opening_it(self):
        self.facts('keyboards 1', 'field on 2', 'press', 'show', 'key')
        self.assertEqual(self.calls, ['show', 'hide'])
        self.facts('press', 'show', 'field on 1', 'press', TAP)
        self.wait(1)
        self.assertEqual(self.calls, ['show', 'hide'])

    def test_a_connected_keyboard_alone_changes_nothing(self):
        self.facts('keyboards 1', 'field on 2', 'press', 'show')
        self.assertEqual(self.calls, ['show'])

    def test_opening_it_by_hand_ends_physical_typing(self):
        self.facts('keyboards 1', 'field on 2', 'key')
        self.person('show')
        self.facts('press', 'show')
        self.assertEqual(self.calls, ['show'])
        self.assertFalse(self.hardware)

    def test_no_physical_keyboard_left_ends_physical_typing(self):
        self.facts('keyboards 1', 'field on 2', 'key', 'keyboards 0', 'press', 'show')
        self.assertEqual(self.calls, ['show'])

    def test_keys_without_a_physical_keyboard_change_nothing(self):
        self.facts('keyboards 0', 'field on 2', 'press', 'show', 'key')
        self.assertEqual(self.calls, ['show'])

    def test_a_bad_line_is_ignored(self):
        self.facts('field on x', 'keyboards', 'release 5', 'release a b', 'nonsense', '')
        self.assertEqual(self.calls, [])


class PhoneLayoutTests(unittest.TestCase):
    """A phone-width screen starts the keyboard with the phone layers."""

    def phone(self, width, height, scale):
        module = load()
        import json
        import subprocess
        output = [{'name': 'DSI-1', 'enabled': True, 'scale': scale,
                   'modes': [{'width': width, 'height': height, 'current': True}]}]
        from unittest import mock
        result = subprocess.CompletedProcess([], 0, stdout=json.dumps(output))
        with mock.patch.object(module.subprocess, 'run', return_value=result):
            return module.phone()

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
        self.assertIn('"-l", "phone,phonenum,phonesym"', SCRIPT.read_text())


if __name__ == '__main__':
    unittest.main()
