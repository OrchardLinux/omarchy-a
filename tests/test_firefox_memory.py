#!/usr/bin/env python3
"""Firefox's memory defaults: firefox.cfg and the policy file the package ships."""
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
        # One spare content process instead of three; the home page's
        # privileged process is neither preloaded nor kept once unused.
        self.assertEqual(self.prefs['dom.ipc.processPrelaunch.fission.number'], 1)
        self.assertIs(self.prefs['browser.newtab.preload'], False)
        self.assertEqual(self.prefs['dom.ipc.keepProcessesAlive.privilegedabout'], 0)
        self.assertLessEqual(self.prefs['browser.sessionhistory.max_total_viewers'], 2)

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


if __name__ == '__main__':
    unittest.main()
