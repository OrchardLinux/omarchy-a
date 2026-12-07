import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
MENU = PROJECT / 'desktop/shell/default/omarchy/omarchy-menu.jsonc'


class BrowserMenu(unittest.TestCase):
    def setUp(self):
        self.entries = dict((name, json.loads(value)) for name, value in
                            re.findall(r'"((?:setup\.default|install)\.browser\.[^"]+)":\s*(\{[^\n]+\})',
                                       MENU.read_text()))

    def visible(self, name, present=(), x86=False, chrome_available=False):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            for command in present:
                (path / command).touch()
            env = {**os.environ, 'PRESENT': tmp, 'X86': 'yes' if x86 else 'no',
                   'CHROME_AVAILABLE': 'yes' if chrome_available or x86 else 'no'}
            script = ('omarchy-cmd-present() { test -f "$PRESENT/$1"; }\n'
                      'omarchy-hw-x86() { test "$X86" = yes; }\n' +
                      'omarchy-browser-yay-available() { test -f "$PRESENT/yay"; }\n'
                      'omarchy-browser-chrome-available() { test "$CHROME_AVAILABLE" = yes; }\n' +
                      self.entries[name].get('when', 'true'))
            return subprocess.run(['bash', '-c', script], env=env, timeout=5).returncode == 0

    def test_yay_choices_need_yay_unless_already_installed(self):
        for name, command in [('brave', 'brave'), ('brave-origin', 'brave-origin'),
                              ('zen', 'zen-browser'), ('edge', 'microsoft-edge-stable')]:
            with self.subTest(name=name):
                default = 'setup.default.browser.' + name
                install = 'install.browser.' + name
                self.assertFalse(self.visible(default))
                self.assertFalse(self.visible(install))
                self.assertTrue(self.visible(default, [command]))
                self.assertTrue(self.visible(default, ['yay'], x86=True))
                self.assertTrue(self.visible(install, ['yay'], x86=True))

    def test_chrome_is_available_on_supported_systems_and_if_installed(self):
        self.assertFalse(self.visible('install.browser.chrome'))
        self.assertFalse(self.visible('setup.default.browser.chrome'))
        self.assertTrue(self.visible('setup.default.browser.chrome', ['google-chrome-stable']))
        self.assertTrue(self.visible('install.browser.chrome', x86=True))
        self.assertTrue(self.visible('install.browser.chrome', chrome_available=True))
        self.assertTrue(self.visible('setup.default.browser.chrome', chrome_available=True))

    def test_chrome_gate_uses_architecture_and_omarchy_repo(self):
        gate = PROJECT / 'desktop/shell/bin/omarchy-browser-chrome-available'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, body in [('uname', 'echo "$MACHINE"'),
                               ('grep', 'test "$REPO" = yes')]:
                command = root / name
                command.write_text('#!/bin/sh\n' + body + '\n')
                command.chmod(0o755)
            for machine, repo, expected in [('x86_64', 'no', 0), ('aarch64', 'yes', 0),
                                             ('arm64', 'yes', 0), ('aarch64', 'no', 1),
                                             ('armv7l', 'yes', 1)]:
                with self.subTest(machine=machine, repo=repo):
                    env = {**os.environ, 'PATH': tmp, 'MACHINE': machine, 'REPO': repo}
                    result = subprocess.run(['/bin/sh', str(gate)], env=env, timeout=5)
                    self.assertEqual(result.returncode, expected)

    def test_distribution_browsers_remain_available(self):
        for name in ('firefox', 'chromium'):
            self.assertTrue(self.visible('install.browser.' + name))
            self.assertTrue(self.visible('setup.default.browser.' + name))

    def test_yay_gate_checks_helper_and_architecture(self):
        gate = PROJECT / 'desktop/shell/bin/omarchy-browser-yay-available'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uname = root / 'uname'
            uname.write_text('#!/bin/sh\necho "$MACHINE"\n')
            uname.chmod(0o755)
            yay = root / 'yay'
            env = {**os.environ, 'PATH': tmp}
            for machine, expected in [('aarch64', 0), ('x86_64', 0), ('armv7l', 1)]:
                yay.touch(mode=0o755)
                yay.chmod(0o755)
                result = subprocess.run(['/bin/sh', str(gate)], env={**env, 'MACHINE': machine}, timeout=5)
                self.assertEqual(result.returncode, expected)
            yay.unlink()
            result = subprocess.run(['/bin/sh', str(gate)], env={**env, 'MACHINE': 'aarch64'}, timeout=5)
            self.assertNotEqual(result.returncode, 0)
