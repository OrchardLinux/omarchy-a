"""A put-away keyboard stays away, and the shell's animations stay smooth.

A Qt Quick item keeps its focus while disabled and takes it back when it is
enabled again; a text field taking focus opens the on-screen keyboard
(desktop/configuration/keyboard.c, `field on`). So a field disabled for a
moment while something runs must stay disabled once its prompt has gone.
"""
from pathlib import Path
import re
import unittest

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell'
NETWORK = SHELL / 'plugins/panels/network/Panel.qml'
WEATHER = SHELL / 'plugins/panels/weather/Panel.qml'
AGENTS = SHELL / 'plugins/agents/Panel.qml'
CONTROL_CENTER = SHELL / 'controlcenter/ControlCenter.qml'
HOME = SHELL / 'plugins/home/Home.qml'
SEARCH = SHELL / 'plugins/home/Search.qml'
SHELL_QML = SHELL / 'shell.qml'
OVERVIEW_CHANGED = SHELL.parent / 'bin/omarchy-overview-changed'
BOTTOM_SWIPE = SHELL.parent / 'bin/omarchy-bottom-swipe'


def field(text, field_id):
    """The body of the TextField with FIELD_ID."""
    at = text.index('id: ' + field_id + '\n')
    start = text.rindex('TextField {', 0, at)
    depth = 0
    for j in range(start + len('TextField '), len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[start:j + 1]
    raise AssertionError(field_id)


class WifiKeyboardStaysAway(unittest.TestCase):
    def test_the_fields_are_off_once_the_prompt_closes(self):
        # Not only while connecting: as the connect ends the field would be
        # enabled again and take its focus back, and the keyboard with it.
        text = NETWORK.read_text()
        for name in ('pwField', 'idField'):
            body = field(text, name)
            self.assertIn('enabled: row.isPasswordOpen && !row.isBusy', body, name)

    def test_the_fields_take_focus_only_for_an_open_prompt(self):
        text = NETWORK.read_text()
        for name in ('pwField', 'idField'):
            body = field(text, name)
            for line in re.findall(r'(?:onVisibleChanged|Component\.onCompleted): .*', body):
                self.assertIn('row.isPasswordOpen', line, name)

    def test_the_keyboard_going_does_not_refocus_the_field(self):
        text = NETWORK.read_text()
        start = text.index('function onKeyboardVisibleChanged()')
        body = text[start:text.index('\n    }\n', start)]
        self.assertIn('if (!root.bar.shell.keyboardVisible) return', body)
        self.assertIn('target.visible && target.enabled', body)


class WeatherKeyboardStaysAway(unittest.TestCase):
    def test_the_search_field_is_off_once_editing_ends(self):
        body = field(WEATHER.read_text(), 'locationField')
        self.assertIn('enabled: root.editingLocation && !root.savingLocation', body)


class TodayFieldsGetTheKeyboard(unittest.TestCase):
    def test_home_takes_the_keyboard_only_while_typing_on_today(self):
        # Exclusive is never taken away from the home screen by a window, so
        # each of these has to let it go.
        text = HOME.read_text()
        start = text.index('readonly property bool typing:')
        body = text[start:text.index('WlrLayershell.keyboardFocus:', start)]
        for need in ('root.hasToday && pages.currentIndex === 0',
                     'focusItem.cursorPosition !== undefined && !focusItem.readOnly',
                     '!ToplevelManager.toplevels.values.some(function(window) { return !window.minimized })'):
            self.assertIn(need, body)
        # PanelWindow has no activeFocusItem of its own.
        self.assertIn('focusItem: pages.Window.activeFocusItem', text)
        self.assertIn('WlrLayershell.keyboardFocus: typing ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None', text)


class AgentFieldsKeepTheirKeys(unittest.TestCase):
    def test_the_panel_leaves_keys_to_its_fields(self):
        text = AGENTS.read_text()
        start = text.index('blocked: root.renaming')
        body = text[start:text.index('onActivateRequested', start)]
        # The fields live inside the AddView component, out of the key
        # catcher's reach: the add view says when one of them has focus.
        self.assertIn('addView.fieldFocused', body)
        add = text.index('component AddView')
        focused = text.index('readonly property bool fieldFocused:', add)
        body = text[focused:text.index('spacing:', focused)]
        for name in ('addNameField', 'pasteField'):
            self.assertIn('(%s.visible && %s.activeFocus)' % (name, name), body)

    def test_the_return_that_starts_an_add_stays_with_the_field(self):
        self.assertIn('onAccepted: Qt.callLater(root.startAdd, text.trim())',
                      field(AGENTS.read_text(), 'addNameField'))

    def test_the_return_that_finishes_a_rename_stays_with_the_field(self):
        self.assertIn('onAccepted: Qt.callLater(head.finishRename, true)',
                      field(AGENTS.read_text(), 'nameField'))


class ControlCenterTilesStay(unittest.TestCase):
    def test_the_tiles_are_not_remade_with_every_state(self):
        # As a model, every rebuilt list remade every tile, the keyboard
        # tile's as the control center animates out.
        text = CONTROL_CENTER.read_text()
        self.assertIn('model: root.toggles.length', text)
        self.assertIn('model: root.later.length', text)
        self.assertNotIn('model: root.toggles\n', text)
        self.assertNotIn('model: root.later\n', text)


class HomePagesStayBuilt(unittest.TestCase):
    def test_every_page_is_kept_built(self):
        text = HOME.read_text()
        self.assertIn('cacheBuffer: Math.max(0, width * (pageCount - 1))', text)

    def test_a_tablet_shows_today_cards_two_side_by_side(self):
        text = HOME.read_text()
        self.assertIn('readonly property real cardWidth: home.phone ? width : (width - spacing) / 2', text)
        self.assertIn('width: todayColumn.cardWidth', text)


class SearchClosesOnATapOutside(unittest.TestCase):
    def test_a_tap_beside_or_below_the_results_closes(self):
        text = SEARCH.read_text()
        for flick in ('recentFlick', 'resultsFlick'):
            self.assertIn('width: %s.width\n              height: %s.contentHeight\n'
                          '              onClicked: root.close()' % (flick, flick), text)
        # And outside the field and results: the margins, the gap above them.
        self.assertIn('enabled: root.opened\n        onClicked: root.close()', text)


class SearchWorksFromTheKeyboard(unittest.TestCase):
    """Arrows and Tab move through the home search, as in the launcher."""

    def test_tab_and_arrows_move_the_focus(self):
        text = SEARCH.read_text()
        self.assertIn('root.tabStep(event.key === Qt.Key_Backtab || (event.modifiers & Qt.ShiftModifier) ? -1 : 1)', text)
        for move in ('root.moveCursor(-1, 0)', 'root.moveCursor(1, 0)',
                     'root.moveCursor(0, -1)', 'root.moveCursor(0, 1)'):
            self.assertIn(move, text)

    def test_tab_visits_the_field_the_results_and_cancel(self):
        text = SEARCH.read_text()
        self.assertIn('var out = [{ zone: "search", index: 0 }]', text)
        self.assertIn('out.push({ zone: "cancel", index: 0 })', text)
        self.assertIn('selected: root.keyFocus("cancel", 0)', text)

    def test_every_result_and_recent_can_be_focused(self):
        text = SEARCH.read_text()
        self.assertIn('cursorIndex: (recentColumn.index === 0 ? 0 : root.recentAppRows.length) + index', text)
        self.assertIn('cursorIndex: resultGroup.modelData.start + index', text)
        self.assertEqual(text.count('readonly property bool keyed: root.keyFocus("body", cursorIndex)'), 2)

    def test_enter_runs_the_focused_row_or_the_best_match(self):
        text = SEARCH.read_text()
        self.assertIn('root.runRow((root.query.trim() ? root.resultRows : root.recentRows)[root.cursor])', text)
        self.assertIn('if (root.query.trim()) root.runRow(root.resultRows[root.topIndex])', text)


class HomeGesturesLeaveTheKeyboard(unittest.TestCase):
    """The keyboard opens for a tapped text field, not for a swipe or a pull."""

    def test_the_bottom_swipe_never_opens_the_keyboard(self):
        # labwc runs it when the overview cannot open (it is open already).
        script = BOTTOM_SWIPE.read_text()
        self.assertNotIn('omarchy-keyboard', script)

    def test_a_pull_on_a_touch_screen_does_not_focus_the_search_field(self):
        text = SEARCH.read_text()
        self.assertIn('root.focusOnOpen = byKey === true || !root.touch', text)
        self.assertIn('if (panel.contentRevealed && root.focusOnOpen) root.focusField()', text)
        self.assertIn('onContentRevealedChanged: if (contentRevealed && root.opened && root.focusOnOpen)', text)
        # A pull settles open through open() with no argument.
        self.assertIn('if (keep) root.open()\n', text)

    def test_super_space_still_types_at_once(self):
        self.assertIn('search.open(true)', HOME.read_text())

    def test_a_tap_on_the_search_field_focuses_it(self):
        text = SEARCH.read_text()
        self.assertIn('onClicked: root.focusField()', text)


class EmptyOverviewGoesHome(unittest.TestCase):
    def test_the_shell_hears_the_overview_open_and_close(self):
        changed = OVERVIEW_CHANGED.read_text()
        self.assertIn('omarchy-shell -q omarchy.overview opened', changed)
        self.assertIn('omarchy-shell -q omarchy.overview closed', changed)

    def test_no_window_left_goes_home(self):
        text = SHELL_QML.read_text()
        self.assertIn('target: "omarchy.overview"', text)
        self.assertIn('readonly property int openWindowCount: ToplevelManager.toplevels.values.length', text)
        self.assertIn('onOpenWindowCountChanged: if (overviewOpen && openWindowCount === 0', text)
        self.assertIn('interval: 2000', text)
        self.assertIn('if (shell.openWindowCount === 0) overviewEmpty.restart()', text)


if __name__ == '__main__':
    unittest.main()
