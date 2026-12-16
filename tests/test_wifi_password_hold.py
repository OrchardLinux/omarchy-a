"""The Wi-Fi list holds still while a passphrase is typed (#110, #273)."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / 'desktop/shell/shell/plugins/panels/network/Panel.qml'
SETTINGS = ROOT / 'desktop/shell/shell/settings/WifiPage.qml'


def block(text, start):
    """The braced body that follows START."""
    at = text.index(start)
    depth, i = 0, text.index('{', at)
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise AssertionError(start)


class WifiPasswordHold(unittest.TestCase):
    def test_the_list_is_not_replaced_while_the_prompt_is_open(self):
        text = PANEL.read_text()
        body = block(text, 'function rebuildWifiRows()')
        hold = body.index('if (passwordSsid !== "") return')
        # Connect results are still seen, and the hold comes before the list is replaced.
        self.assertLess(body.index('checkActionCompletion(network)'), hold)
        self.assertLess(hold, body.index('wifiNetworks = nets'))

    def test_the_list_catches_up_when_the_prompt_closes(self):
        body = block(PANEL.read_text(), 'onPasswordSsidChanged:')
        self.assertRegex(body, re.compile(r'if \(passwordSsid === ""\) rebuildWifiRows\(\)'))

    def test_a_scan_replaces_the_list_once_not_per_network(self):
        text = PANEL.read_text()
        self.assertIn('onWifiNetworkObjectsChanged: listChanged.start()', text)
        self.assertIn('onWifiStateKeyChanged: listChanged.start()', text)


class WifiSettingsPasswordHold(unittest.TestCase):
    """Settings → Wi-Fi: the same hold as the control center's (#273)."""

    def test_the_groups_are_built_from_the_held_rows(self):
        text = SETTINGS.read_text()
        self.assertIn('readonly property var known: shownRows.filter(', text)
        self.assertIn('readonly property var others: shownRows.filter(', text)

    def test_the_rows_follow_a_scan_only_when_no_password_is_asked_for(self):
        text = SETTINGS.read_text()
        follow = re.compile(r'if \(page\.askingSsid === ""\) page\.shownRows = page\.rows')
        self.assertRegex(text, re.compile(r'onRowsChanged: ' + follow.pattern))
        # And catch up once the prompt closes.
        self.assertRegex(text, re.compile(r'onAskingSsidChanged: ' + follow.pattern))

    def test_the_page_starts_with_the_rows(self):
        body = block(SETTINGS.read_text(), 'Component.onCompleted:')
        self.assertIn('page.shownRows = page.rows', body)

    def test_network_box_does_not_shadow_settings_box_rows(self):
        body = block(SETTINGS.read_text(), 'component NetworkBox: SettingsBox')
        self.assertNotRegex(body, re.compile(r'\bproperty\s+var\s+rows\b'))


if __name__ == '__main__':
    unittest.main()
