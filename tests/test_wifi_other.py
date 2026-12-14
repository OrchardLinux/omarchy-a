"""Settings > Wi-Fi: Other… joins a hidden network, and WPA3-only networks a
chip without SAE cannot join are marked (omarchy-a#468)."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

PROJECT = Path(__file__).resolve().parents[1]
MODEL = PROJECT / 'desktop/shell/shell/plugins/panels/network/Model.js'
SETTINGS = PROJECT / 'desktop/shell/shell/settings'


def node(script):
    result = subprocess.run(['node', '-e', 'const m = require(process.argv[1]);' + script, str(MODEL)],
                            capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


@unittest.skipUnless(shutil.which('node'), 'needs node')
class Wpa3(unittest.TestCase):
    def test_which_chips_join_sae(self):
        out = node('''console.log(JSON.stringify([
  m.canJoinSae("Wiphy phy0\\n\\tDevice supports SAE with AUTHENTICATE command\\n"),
  m.canJoinSae("\\tSupported extended features:\\n\\t\\t* [ SAE_OFFLOAD ]: SAE offload support\\n"),
  m.canJoinSae("\\tSupported AKM suites:\\n\\t\\t* 00-0f-ac:8\\n"),
  m.canJoinSae("\\t\\t* [ SAE_OFFLOAD_AP ]: SAE offload support in AP mode\\n\\t* 00-0f-ac:2\\n"),
  m.canJoinSae("")]))''')
        self.assertEqual(out, [True, True, True, False, False])

    def test_only_networks_without_a_wpa2_way_in_are_wpa3_only(self):
        listing = '\\n'.join([
            'Home:(none):pair_ccmp group_ccmp psk',
            'Transition:(none):pair_ccmp group_ccmp psk sae',
            'Office\\\\:5G:(none):pair_ccmp group_ccmp sae',
            'Mesh:(none):pair_ccmp sae',
            'Mesh:(none):pair_ccmp psk',
            'Corp:(none):pair_ccmp group_ccmp 802.1X',
            ':(none):pair_ccmp sae',
            'Cafe:(none):(none)',
        ])
        self.assertEqual(node(f'console.log(JSON.stringify(m.wpa3OnlySsids("{listing}")))'), ['Office:5G'])


class Pages(unittest.TestCase):
    def test_other_opens_its_page_with_what_the_chip_can_join(self):
        text = (SETTINGS / 'WifiPage.qml').read_text()
        self.assertIn('withOther: true', text)
        self.assertIn('page: "wifiother"', text)
        self.assertIn('canSae: page.canSae', text)
        self.assertIn('command: ["iw", "phy"]', text)
        self.assertIn('"SSID,WPA-FLAGS,RSN-FLAGS"', text)
        # Asked only where the chip cannot join them.
        self.assertIn('if (page.canSae) return', text)
        self.assertIn('readonly property bool unjoinable: entry.model.wpa3Only && !page.canSae', text)
        self.assertIn('usable: !unjoinable', text)
        self.assertIn('wifiother: "WifiOther"', (SETTINGS / 'SettingsContent.qml').read_text())

    def test_the_hidden_join_keeps_the_passphrase_out_of_argv(self):
        other = (SETTINGS / 'WifiOtherPage.qml').read_text()
        self.assertIn('NetModel.hiddenConnectScript, "nmcli-hidden", nameField.text, page.security]', other)
        self.assertIn('.filter(function(s) { return s.key !== "sae" || page.canSae })', other)
        script = MODEL.read_text()
        start = script.index('var hiddenConnectScript')
        body = script[start:script.index('\n\n', start)]
        self.assertIn('IFS= read -r pw', body)
        self.assertIn('802-11-wireless.hidden yes', body)
        self.assertIn('nmcli connection edit uuid', body)
        self.assertIn('nmcli connection delete uuid', body)

    @unittest.skipUnless(shutil.which('bash'), 'needs bash')
    def test_the_hidden_join_script_runs_nmcli_as_intended(self):
        import os
        import tempfile
        script = node('console.log(JSON.stringify(m.hiddenConnectScript))')
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'log'
            for name, body in (('nmcli', f'echo "nmcli $*" >>{log}; [ "$1" = connection ] && [ "$2" = edit ] && cat >>{log}; exit 0'),
                               ('uuidgen', 'echo U1')):
                path = Path(tmp) / name
                path.write_text('#!/bin/sh\n' + body + '\n')
                path.chmod(0o755)
            env = {**os.environ, 'PATH': f'{tmp}:{os.environ["PATH"]}'}
            subprocess.run(['bash', '-c', script, 'x', 'My Net', 'sae'], input='secret pass\n', text=True,
                           env=env, check=True, timeout=10)
            lines = log.read_text()
            self.assertIn('802-11-wireless.hidden yes wifi-sec.key-mgmt sae', lines)
            self.assertIn('set 802-11-wireless-security.psk secret pass', lines)
            self.assertIn('nmcli -w 30 connection up uuid U1', lines)
            self.assertNotIn('secret', [l for l in lines.splitlines() if l.startswith('nmcli')][0])
            log.unlink()
            subprocess.run(['bash', '-c', script, 'x', 'Open', 'none'], input='\n', text=True, env=env,
                           check=True, timeout=10)
            self.assertNotIn('edit', log.read_text())
            self.assertNotIn('key-mgmt', log.read_text())
