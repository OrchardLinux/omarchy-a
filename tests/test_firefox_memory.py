#!/usr/bin/env python3
"""Firefox's memory defaults and clean start: firefox.cfg and the policy file the package ships."""
import json
import re
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
CFG = PROJECT / 'desktop/configuration/firefox.cfg'
POLICY = PROJECT / 'desktop/configuration/firefox-policies.json'


class FirefoxMemory(unittest.TestCase):
    def setUp(self):
        # Top-level defaults only (no indentation): set on every board, and
        # as defaults, so the user's own about:config choice still wins and
        # an existing profile gets them without a migration.
        self.prefs = {name: json.loads(value) for name, value in
                      re.findall(r'^defaultPref\("([^"]+)", ([^)]+)\);$', CFG.read_text(), re.M)}
        self.policy = json.loads(POLICY.read_text())['policies']['Preferences']

    def test_no_idle_content_processes_are_kept(self):
        # No spare content process instead of three; the home page's
        # privileged process is neither preloaded nor kept once unused.
        self.assertIs(self.prefs['dom.ipc.processPrelaunch.enabled'], False)
        self.assertIs(self.prefs['browser.newtab.preload'], False)
        self.assertEqual(self.prefs['dom.ipc.keepProcessesAlive.privilegedabout'], 0)
        self.assertLessEqual(self.prefs['browser.sessionhistory.max_total_viewers'], 2)

    def test_fission_uses_high_value_isolation(self):
        # Strategy 2 (IsolateHighValue) isolates login/COOP sites while letting
        # ordinary cross-origin tabs share the small dom.ipc.processCount pool.
        self.assertEqual(self.prefs['fission.webContentIsolationStrategy'], 2)
        self.assertEqual(self.prefs['dom.ipc.processCount.webIsolated'], 1)

    def low_line_mib(self, total_kb):
        # Firefox calls memory low when MemAvailable is under the megabyte
        # value, or its whole percent of MemTotal is at or under the percent
        # value (AvailableMemoryWatcherLinux.cpp): whichever line is higher.
        percent = self.prefs['browser.low_commit_space_threshold_percent']
        self.assertGreater(percent, 0)
        return max(self.prefs['browser.low_commit_space_threshold_mb'], total_kb * (percent + 1) / 100 / 1024)

    def test_the_low_memory_line_sits_under_the_browsing_floor(self):
        # The iPad 5 (2 GB): under the lowest MemAvailable seen with the text
        # intact (117 MiB), with room for a dip between two samples.
        self.assertLess(self.low_line_mib(1974128), 117 - 32)

    def test_the_low_memory_line_has_a_floor_on_1_gb_boards(self):
        # A 1 GB board's percentage alone is under 40 MiB, too close to the
        # kernel's out-of-memory handling; the MiB value keeps a floor.
        self.assertGreaterEqual(self.low_line_mib(940000), 64)

    def test_tabs_are_unloaded_on_low_memory_after_a_minute(self):
        # Unloading a tab is the reaction wanted first, so it stays on and
        # may take any tab left alone for a minute.
        self.assertIs(self.policy['browser.tabs.unloadOnLowMemory']['Value'], True)
        self.assertLessEqual(self.prefs['browser.tabs.min_inactive_duration_before_unload'], 60000)


    def test_caches_are_smaller(self):
        self.assertLessEqual(self.prefs['browser.cache.memory.capacity'], 8192)
        self.assertLessEqual(self.prefs['image.mem.surfacecache.max_size_kb'], 32768)


class FirefoxStartsClean(unittest.TestCase):
    """Firefox's bundled extras are off on every board, in files the package
    owns (/usr/lib/firefox), so a Firefox installed or reinstalled later
    with pacman gets them too; nothing is written into a profile."""

    def setUp(self):
        self.policies = json.loads(POLICY.read_text())['policies']
        self.cfg = CFG.read_text()

    def test_telemetry_studies_pocket_and_feedback_are_off(self):
        for name in ('DisableTelemetry', 'DisableFirefoxStudies', 'DisablePocket',
                     'DisableFeedbackCommands', 'DontCheckDefaultBrowser'):
            self.assertIs(self.policies[name], True, name)

    def test_no_first_run_or_whats_new_pages(self):
        self.assertEqual(self.policies['OverrideFirstRunPage'], '')
        self.assertEqual(self.policies['OverridePostUpdatePage'], '')
        self.assertIn('defaultPref("datareporting.policy.firstRunURL", "");', self.cfg)
        messaging = self.policies['UserMessaging']
        self.assertIs(messaging['SkipOnboarding'], True)
        for name in ('WhatsNew', 'ExtensionRecommendations', 'FeatureRecommendations',
                     'UrlbarInterventions', 'MoreFromMozilla'):
            self.assertIs(messaging[name], False, name)

    def test_blank_home_and_new_tab_without_sponsored_content(self):
        self.assertEqual(self.policies['Homepage'], {'URL': 'about:blank', 'StartPage': 'none'})
        self.assertIs(self.policies['NewTabPage'], False)
        home = self.policies['FirefoxHome']
        for name in ('Search', 'TopSites', 'SponsoredTopSites', 'Highlights', 'Pocket',
                     'SponsoredPocket', 'Snippets'):
            self.assertIs(home[name], False, name)
        self.assertIs(home['Locked'], True)
        suggest = self.policies['FirefoxSuggest']
        for name in ('WebSuggestions', 'SponsoredSuggestions', 'ImproveSuggest'):
            self.assertIs(suggest[name], False, name)

    def test_existing_policies_are_kept(self):
        self.assertIn('@omafox', self.policies['ExtensionSettings'])
        for name in ('browser.tabs.unloadOnLowMemory', 'dom.ipc.processCount',
                     'network.prefetch-next', 'browser.sessionstore.interval'):
            self.assertIn(name, self.policies['Preferences'])

    def test_no_board_condition(self):
        # Every board: nothing keyed on the ABI or the RAM size, and the
        # process model is Firefox's own (extensions keep their process).
        self.assertNotIn('arm-', self.cfg)
        self.assertNotIn('memsize', self.cfg)
        self.assertNotIn('extensions.webextensions.remote', self.cfg)

    def test_the_package_puts_them_where_firefox_reads_them(self):
        tree = (PROJECT / 'desktop/install-tree').read_text()
        self.assertIn('$config/firefox-policies.json usr/lib/firefox/distribution/policies.json', tree)
        self.assertIn('$config/firefox-autoconfig.js usr/lib/firefox/defaults/pref/omarchy-a.js', tree)
        self.assertIn('$config/firefox.cfg usr/lib/firefox/omarchy-a.cfg', tree)


if __name__ == '__main__':
    unittest.main()
