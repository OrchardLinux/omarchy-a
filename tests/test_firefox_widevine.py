"""Widevine on ARM64 Linux: session MOZ_GMP_PATH export and per-site Firefox UA override."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SESSION = PROJECT / 'desktop/configuration/login-session'
FIREFOX_CFG = PROJECT / 'desktop/configuration/firefox.cfg'

GMP_DIR = '/var/lib/widevine/gmp-widevinecdm/system-installed'
# Set on every board, outside any condition (test_gpu_video_session,
# test_firefox_memory).
CODEC_PREFS = {
    'media.av1.enabled': False, 'media.mediasource.vp9.enabled': False,
    'dom.ipc.processPrelaunch.enabled': False, 'browser.newtab.preload': False,
    'dom.ipc.keepProcessesAlive.privilegedabout': 0,
    'fission.webContentIsolationStrategy': 2, 'dom.ipc.processCount.webIsolated': 1,
    'browser.sessionhistory.max_total_viewers': 2,
    'browser.cache.memory.capacity': 8192, 'image.mem.surfacecache.max_size_kb': 32768,
    'network.dns.disablePrefetch': True, 'network.predictor.enabled': False,
    'datareporting.policy.firstRunURL': '',
    'browser.low_commit_space_threshold_mb': 64, 'browser.low_commit_space_threshold_percent': 3,
    'browser.tabs.min_inactive_duration_before_unload': 60000,
}
DRM_UA = (
    'Mozilla/5.0 (X11; CrOS aarch64 15329.44.0) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/111.0.0.0 Safari/537.36'
)
START = '# Widevine CDM installed system-wide'
END = '# What an update changed'


def widevine_session_block():
    text = SESSION.read_text()
    block = text[text.index(START):text.index(END)]
    assert GMP_DIR in block
    return block.replace('-d ' + GMP_DIR, '-d "$FAKE"' + GMP_DIR)


class WidevineSession(unittest.TestCase):
    def run_block(self, create_dir=False, existing_gmp_path=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            if create_dir:
                (root / GMP_DIR.lstrip('/')).mkdir(parents=True)
            script = (
                'set -euo pipefail\n'
                + widevine_session_block()
                + '\nprintf "%s" "${MOZ_GMP_PATH-__UNSET__}"\n'
            )
            env = {'PATH': os.environ['PATH'], 'FAKE': str(root)}
            if existing_gmp_path is not None:
                env['MOZ_GMP_PATH'] = existing_gmp_path
            result = subprocess.run(
                ['bash', '-c', script], env=env, text=True, capture_output=True, check=True, timeout=15
            )
            return None if result.stdout == '__UNSET__' else result.stdout

    def test_absent_widevine_dir_leaves_moz_gmp_path_unset(self):
        self.assertIsNone(self.run_block(create_dir=False))

    def test_installed_widevine_dir_exports_moz_gmp_path(self):
        self.assertEqual(self.run_block(create_dir=True), GMP_DIR)

    def test_existing_moz_gmp_path_is_preserved_without_duplication(self):
        self.assertEqual(self.run_block(create_dir=True, existing_gmp_path='/custom/gmp'), '/custom/gmp:' + GMP_DIR)
        self.assertEqual(self.run_block(create_dir=True, existing_gmp_path=GMP_DIR), GMP_DIR)
        self.assertEqual(
            self.run_block(create_dir=True, existing_gmp_path=f'/a:{GMP_DIR}:/b'),
            f'/a:{GMP_DIR}:/b',
        )

    def test_login_session_imports_moz_gmp_path_to_user_manager(self):
        text = SESSION.read_text()
        self.assertIn('if [[ -n ${MOZ_GMP_PATH:-} ]]; then systemctl --user import-environment MOZ_GMP_PATH; fi', text)


NODE_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');

const cfgPath = process.argv[1];
const scenario = JSON.parse(fs.readFileSync(0, 'utf8'));
const cfgSource = fs.readFileSync(cfgPath, 'utf8');
// AutoConfig skips the first line.
const scriptText = cfgSource.split('\n').slice(1).join('\n');

const defaultPrefs = {};
const errors = [];
const observers = {};
const tabListeners = [];
const defaultUA = 'Mozilla/5.0 (X11; Linux x86_64; rv:161.0) Gecko/20100101 Firefox/161.0';
const existingFiles = new Set(scenario.files || []);

const Ci = {
  nsIStyleSheetService: 'nsIStyleSheetService',
  nsIFile: 'nsIFile',
  nsIHttpChannel: 'nsIHttpChannel',
  nsIHttpProtocolHandler: 'nsIHttpProtocolHandler',
  nsIContentPolicy: { TYPE_DOCUMENT: 6, TYPE_SUBDOCUMENT: 7, TYPE_SCRIPT: 2 },
  nsIWebProgressListener: { LOCATION_CHANGE_SAME_DOCUMENT: 1 },
};

const Cc = {
  '@mozilla.org/content/style-sheet-service;1': {
    getService() {
      return {
        USER_SHEET: 1,
        sheetRegistered() { return false; },
        loadAndRegisterSheet() {},
      };
    },
  },
  '@mozilla.org/file/local;1': {
    createInstance() {
      let filePath = '';
      return {
        initWithPath(p) { filePath = p; },
        exists() { return existingFiles.has(filePath); },
      };
    },
  },
  '@mozilla.org/network/protocol;1?name=http': {
    getService() {
      return { userAgent: defaultUA };
    },
  },
};

const Services = {
  io: { newURI(spec) { return { spec }; } },
  appinfo: scenario.throwAppinfo
    ? new Proxy({}, { get() { throw new Error('appinfo unavailable'); } })
    : { OS: scenario.os || 'Linux', XPCOMABI: scenario.abi || 'aarch64-gcc3' },
  obs: {
    addObserver(obs, topic) {
      observers[topic] = observers[topic] || [];
      observers[topic].push(obs);
    },
    removeObserver(obs, topic) {
      observers[topic] = (observers[topic] || []).filter((o) => o !== obs);
    },
    notify(subject, topic) {
      for (const obs of [...(observers[topic] || [])]) {
        obs.observe(subject, topic);
      }
    },
  },
};

const sandbox = {
  Cc,
  Ci,
  Cu: { reportError(e) { errors.push(String(e)); } },
  Services,
  getenv(name) { return (scenario.env || {})[name] || ''; },
  defaultPref(name, value) { defaultPrefs[name] = value; },
};
sandbox.globalThis = sandbox;

const ctx = vm.createContext(sandbox);
const runs = scenario.evalCount || 1;
for (let i = 0; i < runs; i++) {
  vm.runInContext(scriptText, ctx);
}

function makeURI(urlStr) {
  const u = new URL(urlStr);
  const scheme = u.protocol.replace(/:$/, '');
  return {
    spec: urlStr,
    schemeIs(s) { return scheme === s; },
    get host() {
      if (scheme === 'about' || scheme === 'file') throw new Error('NS_ERROR_FAILURE');
      return u.hostname;
    },
  };
}

function makeBC(initialUA = '', opts = {}) {
  const top = {
    isContent: opts.isContent !== undefined ? opts.isContent : true,
    isDiscarded: Boolean(opts.isDiscarded),
    customUserAgent: initialUA,
  };
  top.top = top;
  return top;
}

const bcs = {};
const results = [];

for (const action of scenario.actions || []) {
  if (action.kind === 'attach-window') {
    Services.obs.notify({
      gBrowser: {
        addTabsProgressListener(listener) { tabListeners.push(listener); },
      },
    }, 'browser-delayed-startup-finished');
  } else if (action.kind === 'http') {
    const bc = bcs[action.tab] || (bcs[action.tab] = makeBC(action.initialUA || '', action.bcOpts));
    const headers = { 'User-Agent': bc.customUserAgent || defaultUA };
    const channel = {
      URI: makeURI(action.url),
      loadInfo: {
        externalContentPolicyType: Ci.nsIContentPolicy[action.contentType || 'TYPE_DOCUMENT'],
        browsingContext: bc,
      },
      QueryInterface() { return this; },
      setRequestHeader(name, value) { headers[name] = value; },
    };
    Services.obs.notify(channel, 'http-on-modify-request');
    results.push({ customUserAgent: bc.customUserAgent, headerUA: headers['User-Agent'] });
  } else if (action.kind === 'location') {
    const bc = bcs[action.tab] || (bcs[action.tab] = makeBC(action.initialUA || '', action.bcOpts));
    const uri = makeURI(action.url);
    const webProgress = { isTopLevel: action.isTopLevel !== undefined ? action.isTopLevel : true };
    const flags = action.sameDocument ? Ci.nsIWebProgressListener.LOCATION_CHANGE_SAME_DOCUMENT : 0;
    for (const listener of tabListeners) {
      listener.onLocationChange({ browsingContext: bc }, webProgress, null, uri, flags);
    }
    results.push({ customUserAgent: bc.customUserAgent });
  } else if (action.kind === 'quit') {
    Services.obs.notify(null, 'quit-application');
  }
}

console.log(JSON.stringify({
  defaultPrefs,
  errors,
  observerCounts: Object.fromEntries(Object.entries(observers).map(([k, v]) => [k, v.length])),
  tabListenerCount: tabListeners.length,
  results,
  defaultUA,
}));
"""


class FirefoxWidevineConfig(unittest.TestCase):
    def run_cfg(self, scenario):
        if not shutil.which('node'):
            self.skipTest('node not available to execute firefox.cfg')
        result = subprocess.run(
            ['node', '-e', NODE_HARNESS, str(FIREFOX_CFG)],
            input=json.dumps(scenario),
            text=True,
            capture_output=True,
            check=True,
            timeout=15,
        )
        return json.loads(result.stdout)

    def test_structure_and_no_gmpwidevine_duplication(self):
        text = FIREFOX_CFG.read_text()
        self.assertTrue(text.startswith('//'))
        self.assertIn('customUserAgent', text)
        self.assertNotIn('general.useragent.override', text)
        # gmpwidevine.js already sets media.eme.enabled and media.gmp-widevinecdm.*.
        self.assertNotIn('defaultPref("media.eme.enabled"', text)
        self.assertNotIn('defaultPref("media.gmp-widevinecdm.', text)
        self.assertIn(DRM_UA, text)

    def test_inactive_without_aarch64_or_system_widevine(self):
        # Non-aarch64 architectures do nothing even if the Widevine path exists.
        for abi in ('x86_64-gcc3', 'arm-eabi-gcc3'):
            out = self.run_cfg({'abi': abi, 'files': ['/var/lib/widevine/libwidevinecdm.so']})
            self.assertEqual(out['defaultPrefs'], CODEC_PREFS)
            self.assertEqual(out['observerCounts'], {})
            self.assertEqual(out['errors'], [])
        # aarch64 without system-installed Widevine does nothing.
        out = self.run_cfg({'abi': 'aarch64-gcc3', 'files': []})
        self.assertEqual(out['defaultPrefs'], CODEC_PREFS)
        self.assertEqual(out['observerCounts'], {})
        self.assertEqual(out['errors'], [])

    def test_vp9_offered_with_a_hardware_vp9_decoder(self):
        # The login session found Asahi's AVD on a GPU desktop: VA-API on, VP9 left to Firefox's default.
        vaapi = {'MOZ_DISABLE_RDD_SANDBOX': '1', 'LIBVA_DRIVER_NAME': 'v4l2_request'}
        out = self.run_cfg({'files': [], 'env': {**vaapi, 'OMARCHY_HW_VP9': '1'}})
        expected = {key: value for key, value in CODEC_PREFS.items() if key != 'media.mediasource.vp9.enabled'}
        self.assertEqual(out['defaultPrefs'], {**expected, 'media.ffmpeg.vaapi.enabled': True,
                                               'media.hardware-video-decoding.force-enabled': True})
        # A decoder without VP9, or VP9 hardware Firefox can't reach (software desktop): no VP9.
        for env in (vaapi, {'OMARCHY_HW_VP9': '1'}):
            self.assertFalse(self.run_cfg({'files': [], 'env': env})['defaultPrefs']['media.mediasource.vp9.enabled'])

    def test_activates_for_either_widevine_path(self):
        for path in (
            '/var/lib/widevine/libwidevinecdm.so',
            '/var/lib/widevine/gmp-widevinecdm/system-installed/libwidevinecdm.so',
        ):
            out = self.run_cfg({'abi': 'aarch64-gcc3', 'files': [path]})
            self.assertEqual(out['defaultPrefs'], {**CODEC_PREFS, 'browser.eme.ui.enabled': True})
            self.assertEqual(out['observerCounts']['http-on-modify-request'], 1)
            self.assertEqual(out['observerCounts']['browser-delayed-startup-finished'], 1)
            self.assertEqual(out['observerCounts']['quit-application'], 1)
            self.assertEqual(out['errors'], [])

    def test_per_site_override_sets_on_drm_domains_and_clears_elsewhere(self):
        out = self.run_cfg({
            'abi': 'aarch64-gcc3',
            'files': ['/var/lib/widevine/libwidevinecdm.so'],
            'actions': [
                {'kind': 'http', 'tab': 'a', 'url': 'https://www.netflix.com/browse'},
                {'kind': 'http', 'tab': 'a', 'url': 'https://cdn.example.net/player.js', 'contentType': 'TYPE_SCRIPT'},
                {'kind': 'http', 'tab': 'a', 'url': 'https://example.com/'},
                {'kind': 'http', 'tab': 'b', 'url': 'https://evilnetflix.com/'},
                {'kind': 'http', 'tab': 'b', 'url': 'https://www.netflix.com/pixel.js', 'contentType': 'TYPE_SCRIPT'},
                {'kind': 'http', 'tab': 'c', 'url': 'https://www.amazon.com/dp/B000'},
                {'kind': 'http', 'tab': 'c', 'url': 'https://www.primevideo.com/detail/xyz'},
                {'kind': 'http', 'tab': 'd', 'url': 'https://www.disneyplus.com/home'},
                {'kind': 'http', 'tab': 'e', 'url': 'https://play.max.com/'},
                {'kind': 'http', 'tab': 'f', 'url': 'https://play.hbomax.com/'},
                {'kind': 'http', 'tab': 'g', 'url': 'https://www.hulu.com/hub/home'},
                {'kind': 'http', 'tab': 'h', 'url': 'https://tv.apple.com/'},
                {'kind': 'http', 'tab': 'rdm', 'initialUA': 'Custom-RDM-UA', 'url': 'https://example.com/'},
            ],
        })
        default_ua = out['defaultUA']
        r = out['results']
        # Tab a: Netflix sets override + header; non-DRM subresource keeps it; navigating away clears + restores header.
        self.assertEqual(r[0], {'customUserAgent': DRM_UA, 'headerUA': DRM_UA})
        self.assertEqual(r[1], {'customUserAgent': DRM_UA, 'headerUA': DRM_UA})
        self.assertEqual(r[2], {'customUserAgent': '', 'headerUA': default_ua})
        # Tab b: suffix lookalike stays stock; third-party Netflix subresource does not flip the tab.
        self.assertEqual(r[3], {'customUserAgent': '', 'headerUA': default_ua})
        self.assertEqual(r[4], {'customUserAgent': '', 'headerUA': default_ua})
        # Tab c: amazon.com shopping stays stock; primevideo.com gets DRM_UA.
        self.assertEqual(r[5], {'customUserAgent': '', 'headerUA': default_ua})
        self.assertEqual(r[6], {'customUserAgent': DRM_UA, 'headerUA': DRM_UA})
        # Listed streaming domains get DRM_UA; tv.apple.com stays stock.
        for idx in (7, 8, 9, 10):
            self.assertEqual(r[idx], {'customUserAgent': DRM_UA, 'headerUA': DRM_UA})
        self.assertEqual(r[11], {'customUserAgent': '', 'headerUA': default_ua})
        # Responsive Design Mode's own customUserAgent is never clobbered.
        self.assertEqual(r[12], {'customUserAgent': 'Custom-RDM-UA', 'headerUA': 'Custom-RDM-UA'})
        self.assertEqual(out['errors'], [])

    def test_location_change_handles_bfcache_and_non_http_navigations(self):
        out = self.run_cfg({
            'abi': 'aarch64-gcc3',
            'files': ['/var/lib/widevine/libwidevinecdm.so'],
            'actions': [
                {'kind': 'attach-window'},
                {'kind': 'http', 'tab': 'a', 'url': 'https://netflix.com/'},
                # Subframe and same-document location changes leave top-level override alone.
                {'kind': 'location', 'tab': 'a', 'url': 'https://example.com/frame', 'isTopLevel': False},
                {'kind': 'location', 'tab': 'a', 'url': 'https://example.com/#hash', 'sameDocument': True},
                # Top-level non-HTTP navigation clears the override.
                {'kind': 'location', 'tab': 'a', 'url': 'about:support'},
                # BFCache back into Netflix restores the override.
                {'kind': 'location', 'tab': 'a', 'url': 'https://www.netflix.com/watch/123'},
                # BFCache back into a normal site clears the override.
                {'kind': 'location', 'tab': 'a', 'url': 'https://example.com/'},
            ],
        })
        self.assertEqual(out['tabListenerCount'], 1)
        self.assertEqual(
            [item['customUserAgent'] for item in out['results']],
            [DRM_UA, DRM_UA, DRM_UA, '', DRM_UA, ''],
        )
        self.assertEqual(out['errors'], [])

    def test_idempotent_reeval_quit_cleanup_and_startup_safety(self):
        out = self.run_cfg({
            'abi': 'aarch64-gcc3',
            'files': ['/var/lib/widevine/libwidevinecdm.so'],
            'evalCount': 2,
            'actions': [{'kind': 'quit'}],
        })
        self.assertEqual(out['observerCounts'], {
            'http-on-modify-request': 0,
            'browser-delayed-startup-finished': 0,
            'quit-application': 0,
        })
        self.assertEqual(out['errors'], [])

        # A failure in XPCOM startup APIs is caught and never breaks Firefox startup.
        err_out = self.run_cfg({'throwAppinfo': True})
        self.assertEqual(len(err_out['errors']), 1)
        self.assertIn('appinfo unavailable', err_out['errors'][0])


if __name__ == '__main__':
    unittest.main()
