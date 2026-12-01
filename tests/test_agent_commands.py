"""The agents panel's own commands: opening an agent in a terminal, signing
in, and the usage records the panel reads."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
BIN = PROJECT / 'desktop/shell/bin'
HELD = PROJECT / 'desktop/upstream-commands-held'


def write(path, text, executable=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if executable:
        path.chmod(0o755)


@unittest.skipUnless(shutil.which('bash'), 'the commands are bash')
class AgentCommands(unittest.TestCase):
    def test_the_panels_commands_ship(self):
        held = [line.split('\t')[0] for line in HELD.read_text().splitlines() if line and not line.startswith('#')]
        for command in ('omarchy-agent', 'omarchy-agent-account-add', 'omarchy-agent-usage-update'):
            self.assertNotIn(command, held)
        # The starter prompts are still to be checked here.
        self.assertIn('omarchy-agent-make', held)

    def test_a_terminal_app_opens_in_foot(self):
        # Upstream's goes through uwsm-app and xdg-terminal-exec, which this
        # desktop doesn't have.
        code = [line for line in (BIN / 'omarchy-launch-tui').read_text().splitlines() if not line.startswith('#')]
        self.assertFalse([line for line in code if 'uwsm' in line or 'xdg-terminal-exec' in line])
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp)
            write(fake / 'setsid', '#!/bin/bash\nprintf "%s\\n" "$@"\n')
            env = dict(os.environ, PATH=f'{fake}:{os.environ["PATH"]}')
            run = lambda *args: subprocess.run(['bash', str(BIN / 'omarchy-launch-tui'), *args], env=env,
                                               capture_output=True, text=True, check=True).stdout.splitlines()
            self.assertEqual(run('--app-id=org.omarchy.agent', 'codex', '--approve-for-me'),
                             ['-f', 'foot', '--app-id=org.omarchy.agent', '-e', 'codex', '--approve-for-me'])
            # Without one, the app id is named after the command, as upstream's.
            self.assertEqual(run('/usr/bin/btop')[:3], ['-f', 'foot', '--app-id=org.omarchy.btop'])

    def usage_update(self, jobs):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            omarchy = root / 'omarchy'
            log = root / 'running.log'
            # Each collector notes how many are running while it does.
            collector = f'''#!/bin/bash
lock={root}/count
exec 9>"$lock.lock"; flock 9; n=$(( $(cat "$lock" 2>/dev/null || echo 0) + 1 )); echo $n >"$lock"; echo $n >>{log}; flock -u 9
sleep 0.2
flock 9; echo $(( $(cat "$lock") - 1 )) >"$lock"; flock -u 9
echo '{{"ok": true}}'
'''
            names = ['alpha', 'beta', 'gamma', 'delta', 'epsilon', 'zeta']
            for name in names:
                write(omarchy / f'bin/omarchy-agent-usage-{name}', collector)
            env = dict(os.environ, OMARCHY_PATH=str(omarchy), XDG_STATE_HOME=str(root / 'state'),
                       OMARCHY_AGENT_USAGE_JOBS=str(jobs))
            subprocess.run(['bash', str(BIN / 'omarchy-agent-usage-update')], env=env, check=True)
            records = sorted(p.stem for p in (root / 'state/omarchy/agents/usage').glob('*.json'))
            return records, max(int(n) for n in log.read_text().split()), names

    @unittest.skipUnless(shutil.which('flock'), 'the test collectors count with flock')
    def test_usage_collectors_run_a_few_at_a_time_on_a_small_device(self):
        records, most, names = self.usage_update(2)
        self.assertEqual(records, sorted(names))
        self.assertLessEqual(most, 2)
        # Unlimited, as upstream, where there's memory for it.
        records, most, names = self.usage_update(0)
        self.assertEqual(records, sorted(names))
        self.assertGreater(most, 2)

    def test_a_small_device_is_one_under_2_gb(self):
        script = (BIN / 'omarchy-agent-usage-update').read_text()
        self.assertIn("($2 < 2 * 1024 * 1024) ? 2 : 0", script)


if __name__ == '__main__':
    unittest.main()
