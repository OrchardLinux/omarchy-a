from pathlib import Path
import shutil
import subprocess
import unittest

MODEL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell/plugins/panels/network/Model.js'


@unittest.skipUnless(shutil.which('node'), 'node is required for the network model')
class WifiIconTests(unittest.TestCase):
    # A signal wavering at a bar's edge must not flip the bar's icon (and redraw it) each update.
    def test_the_shown_bars_hold_until_the_signal_is_5_past_their_band(self):
        script = r'''
const assert = require('assert');
const M = require(process.argv[1]);
for (const [s, l] of [[14, 0], [15, 1], [39, 1], [40, 2], [49, 2], [50, 3], [59, 3], [60, 4]])
  assert.equal(M.wifiLevel(s), l, `${s}%`);
assert.equal(M.wifiLevel(46, 3), 3);   // a dip held
assert.equal(M.wifiLevel(44, 3), 2);   // a drop shown
assert.equal(M.wifiLevel(54, 2), 2);
assert.equal(M.wifiLevel(55, 2), 3);
assert.equal(M.wifiLevel(64, 3), 3);
assert.equal(M.wifiLevel(65, 3), 4);
assert.equal(M.wifiLevel(-1, 3), 0);   // no Wi-Fi: no bars held
assert.equal(M.wifiLevel(62, -1), 4);
assert.equal(M.connectionIcon('wifi', 46, 'full', 3), M.wifiIconFor(55));
'''
        result = subprocess.run(['node', '-e', script, str(MODEL)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
