"""omarchy-app-memory: the app in front is closed last, and a closed one goes whole."""
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'desktop/shell/bin/omarchy-app-memory'
SERVICE = SCRIPT.parents[1] / 'shell/plugins/services/memory/Service.qml'
FIREFOX = 'app-firefox-0a1b2c3d.scope'
CLAUDE = r'app-claude\x2ddesktop-11112222.scope'
CLAUDE_MAIN = 'app-com.anthropic.Claude-4711.scope'


@unittest.skipUnless(shutil.which('bash') and Path('/proc').exists(), 'needs Linux')
class AppMemory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.slice, self.proc, self.calls = self.root / 'app.slice', self.root / 'proc', self.root / 'calls'
        # Claude's main process (4711) moved to a scope of its own; its child 101 stayed.
        for scope, pid in ((FIREFOX, 100), (CLAUDE, 101), (CLAUDE_MAIN, 4711)):
            (self.slice / scope).mkdir(parents=True)
            (self.slice / scope / 'cgroup.procs').write_text(f'{pid}\n')
            (self.proc / str(pid)).mkdir(parents=True)
            (self.proc / str(pid) / 'cgroup').write_text(f'0::/user.slice/app.slice/{scope}\n')
            (self.proc / str(pid) / 'oom_score_adj').write_text('200\n')
        stubs = self.root / 'bin'
        stubs.mkdir()
        for name in ('setfattr', 'systemctl', 'omarchy-notification-send'):
            (stubs / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "$CALLS"\n')
        (stubs / 'pgrep').write_text('#!/bin/sh\n[ "$*" != "-P 4711" ] || echo 101\n')
        (stubs / 'sleep').write_text('#!/bin/sh\n')
        (stubs / 'omarchy-i18n').write_text('#!/bin/sh\necho "$*"\n')
        for stub in stubs.iterdir():
            stub.chmod(0o755)
        apps = self.root / 'share/applications'
        apps.mkdir(parents=True)
        (apps / 'com.anthropic.Claude.desktop').write_text(
            '[Desktop Entry]\nName=Claude\nExec=claude-desktop %U\n[Desktop Action new]\nName=New\nExec=other\n')
        self.env = {**os.environ, 'PATH': f"{stubs}:{os.environ['PATH']}", 'CALLS': str(self.calls),
                    'OMARCHY_APP_SLICE': str(self.slice), 'XDG_RUNTIME_DIR': str(self.root), 'OMARCHY_PROC': str(self.proc),
                    'XDG_DATA_HOME': str(self.root / 'share'), 'XDG_DATA_DIRS': str(self.root / 'none')}

    def run_script(self, *args):
        self.calls.write_text('')
        subprocess.run(['bash', str(SCRIPT), *args], env=self.env, check=True, timeout=10)
        return self.calls.read_text().splitlines()

    def spared(self, calls):
        return {call.rsplit('/', 1)[1] for call in calls if call.startswith('setfattr -n user.oomd_avoid -v 1 ')}

    def test_both_scopes_of_the_app_in_front_are_spared_and_no_other(self):
        for ids in (('claude-desktop', ''), ('com.anthropic.Claude', '')):
            calls = self.run_script('front', *ids)
            self.assertEqual(self.spared(calls), {CLAUDE, CLAUDE_MAIN})
            self.assertIn(f'setfattr -x user.oomd_avoid {self.slice}/{FIREFOX}', calls)

    def test_the_kernels_oom_killer_takes_a_background_app_first_too(self):
        def scores():
            return [int((self.proc / pid / 'oom_score_adj').read_text()) for pid in ('100', '101', '4711')]
        for _ in range(2):
            self.run_script('front', 'com.anthropic.Claude')
            self.assertEqual(scores(), [700, 200, 200])
        self.run_script('front', 'firefox')
        self.assertEqual(scores(), [200, 700, 700])

    def test_a_window_without_a_scope_changes_nothing(self):
        self.assertEqual(self.run_script('front', 'imv', ''), [])

    def close(self, scope):
        shutil.rmtree(self.slice / scope)
        return self.run_script('closed', f'/user.slice/user@1000.service/app.slice/{scope}')

    def test_whichever_half_is_closed_the_other_ends_and_the_user_is_told_the_apps_name(self):
        for first, rest in ((CLAUDE, CLAUDE_MAIN), (CLAUDE_MAIN, CLAUDE)):
            with self.subTest(first=first):
                self.setUp()
                # Seen while both ran; another app has come to the front since.
                self.run_script('front', 'com.anthropic.Claude')
                self.run_script('front', 'firefox')
                calls = self.close(first)
                self.assertIn(f'systemctl --user --no-block stop {rest}', calls)
                # The stub stops nothing: an app that does not end is killed.
                self.assertIn(f'systemctl --user kill --signal=KILL {rest}', calls)
                self.assertFalse([call for call in calls if FIREFOX in call])
                self.assertIn('omarchy-notification-send appMemory.closed Claude appMemory.closedBody', calls)

    def test_a_second_window_program_of_the_same_app_stays(self):
        # Two terminals are two scopes with nothing in common but the name.
        other = 'app-firefox-99999999.scope'
        (self.slice / other).mkdir()
        self.run_script('front', 'firefox')
        self.assertFalse([call for call in self.close(FIREFOX) if other in call])

    def test_the_name_comes_from_the_desktop_file_that_starts_the_program(self):
        shutil.rmtree(self.slice / CLAUDE_MAIN)
        self.assertIn('omarchy-notification-send appMemory.closed Claude appMemory.closedBody', self.close(CLAUDE))

    def test_a_closed_service_is_not_announced(self):
        self.assertEqual(self.run_script('closed', '/system.slice/bluetooth.service'), [])


@unittest.skipUnless(shutil.which('setpriv'), 'needs util-linux')
class Waiting(unittest.TestCase):
    def test_the_wait_for_a_closed_app_ends_with_the_shell(self):
        command = json.loads(re.search(r'id: closedWait\n.*?command: (\[.*?\])', SERVICE.read_text(), re.S)[1])
        with tempfile.TemporaryDirectory() as temporary:
            busctl = Path(temporary) / 'busctl'
            busctl.write_text('#!/bin/sh\necho waiting\nexec sleep 20\n')
            busctl.chmod(0o755)
            # The shell's part: starts the command, then is killed. Its pipe
            # closes only once the command has ended too.
            shell = subprocess.Popen(['python3', '-c', 'import subprocess, sys; subprocess.run(sys.argv[1:])', *command],
                                     stdout=subprocess.PIPE, env={**os.environ, 'PATH': f"{temporary}:{os.environ['PATH']}"})
            self.addCleanup(shell.stdout.close)
            self.assertEqual(shell.stdout.readline(), b'waiting\n')
            shell.kill()
            shell.wait()
            self.assertTrue(select.select([shell.stdout], [], [], 5)[0], 'still waiting without the shell')
            self.assertEqual(shell.stdout.read(), b'')


if __name__ == '__main__':
    unittest.main()
