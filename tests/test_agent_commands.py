"""The agents panel's own commands: opening an agent in a terminal, signing
in, and the usage records the panel reads."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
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

    @unittest.skipUnless(shutil.which('node'), 'node runs the panel and ShellFacts bindings')
    def test_the_starters_show_only_once_omarchy_agent_make_is_known_installed(self):
        # While it is held, a starter would run nothing (#405). Runs the
        # binding and ShellFacts' own code on shell-facts.py's real answers.
        shell = PROJECT / 'desktop/shell/shell'
        facts_qml = (shell / 'Commons/ShellFacts.qml').read_text()
        panel = (shell / 'plugins/agents/Panel.qml').read_text()
        pick = lambda text, start, end: text[text.index(start) + len(start):text.index(end, text.index(start))]
        code = {
            'shown': pick(panel, 'readonly property bool starterShown:', '\n\n'),
            'hasCommand': pick(facts_qml, 'function hasCommand(name) {', '}\n'),
            'hasReader': pick(facts_qml, 'function hasReader(name) {', '}\n'),
            'onExited': pick(facts_qml, 'onExited: function(code) {', '\n    }\n'),
        }
        answers = []
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, PATH=tmp, HYPRLAND_INSTANCE_SIGNATURE='')
            run = lambda: subprocess.check_output([sys.executable, shell / 'services/shell-facts.py', 'commands'],
                                                  env=env, text=True)
            answers.append(run())
            write(Path(tmp) / 'omarchy-agent-make', '#!/bin/sh\n')
            answers.append(run())
        script = r"""
const assert = require('node:assert/strict');
const [code, absent, present] = JSON.parse(process.argv[1]);
const facts = { settled: false, probed: false, unavailableReaders: {}, missing: {}, hyprland: {}, dirty: false,
                hardware: null, updated() {} };
const inFacts = (args, body) => new Function('root', ...args, 'with (root) {' + body + '}').bind(null, facts);
facts.hasCommand = inFacts(['name'], code.hasCommand);
facts.hasReader = inFacts(['name'], code.hasReader);
const result = { text: '' };
const exited = new Function('root', 'result', 'Qt', 'code', code.onExited).bind(null, facts, result, { callLater() {} });
const shown = (ready) => new Function('ShellFacts', 'addStage', 'blankSlate', 'starterAgentReady',
                                      'return ' + code.shown)(facts, '', false, ready);
assert.equal(shown(true), false, 'shown before ShellFacts has answered');
exited(1);
assert.equal(facts.hasReader('omarchy-agent-make'), true, 'the other panels still assume present on a failed probe');
assert.equal(shown(true), false, 'shown after a failed probe');
result.text = absent; exited(0);
assert.equal(shown(true), false, 'shown without omarchy-agent-make');
result.text = present; exited(0);
assert.equal(shown(true), true, 'hidden with omarchy-agent-make installed');
assert.equal(shown(false), false, 'shown with no agent to take the task');
"""
        result = subprocess.run(['node', '-e', script, json.dumps([code, *answers])], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'node reads the menu as the menu does')
    def test_the_menu_offers_make_something_only_where_omarchy_agent_make_is_installed(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const root = process.argv[1];
const MM = require(root + '/shell/plugins/menu/MenuModel.js');
const menu = MM.mergeMenuSources(MM.parseMenuJsonc(fs.readFileSync(root + '/default/omarchy/omarchy-menu.jsonc', 'utf8')), [], 'Go');
const makes = menu.itemOrder.filter(id => /\bomarchy-agent-make\b/.test(menu.items[id].action || ''));
assert.ok(makes.length > 0);
const guards = {};
for (const id of makes) {
  assert.equal(menu.items[id].when, 'omarchy-cmd-present omarchy-agent-make', id);
  guards[id] = false;
}
// The guards fail where it is missing: Make something goes too, rather than open empty.
assert.equal(MM.isVisible(menu.items, menu.itemOrder, guards, menu.items['agent.make']), false);
assert.equal(MM.isVisible(menu.items, menu.itemOrder, {}, menu.items['agent.make']), true);
"""
        result = subprocess.run(['node', '-e', script, str(PROJECT / 'desktop/shell')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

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

    def usage_update(self, jobs=None):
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
            env = dict(os.environ, OMARCHY_PATH=str(omarchy), XDG_STATE_HOME=str(root / 'state'))
            env.pop('OMARCHY_AGENT_USAGE_JOBS', None)
            if jobs is not None:
                env['OMARCHY_AGENT_USAGE_JOBS'] = str(jobs)
            subprocess.run(['bash', str(BIN / 'omarchy-agent-usage-update')], env=env, check=True, timeout=15)
            records = sorted(p.stem for p in (root / 'state/omarchy/agents/usage').glob('*.json'))
            return records, max(int(n) for n in log.read_text().split()), names

    @unittest.skipUnless(shutil.which('flock'), 'the test collectors count with flock')
    def test_usage_collectors_default_to_two(self):
        records, most, names = self.usage_update()
        self.assertEqual(records, sorted(names))
        self.assertLessEqual(most, 2)

    @unittest.skipUnless(shutil.which('flock'), 'the test collectors count with flock')
    def test_usage_collector_limit_override(self):
        records, most, names = self.usage_update(1)
        self.assertEqual(records, sorted(names))
        self.assertEqual(most, 1)
        # An explicit zero still allows all collectors to run together.
        records, most, names = self.usage_update(0)
        self.assertEqual(records, sorted(names))
        self.assertGreater(most, 2)

    def rested(self, record, *args, before=None):
        """Whether a second refresh leaves out a collector that printed
        `record` in the first."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / 'home'
            for name in ('.config', '.local/share'):
                (home / name).mkdir(parents=True)
            old = time.time() - 60
            for path in (home, home / '.config', home / '.local/share'):
                os.utime(path, (old, old))
            write(root / 'omarchy/bin/omarchy-agent-usage-alpha',
                  f'#!/bin/bash\necho run >>{root}/runs\necho {shlex.quote(json.dumps(record))}\n')
            env = dict(os.environ, HOME=str(home), OMARCHY_PATH=str(root / 'omarchy'), XDG_STATE_HOME=str(root / 'state'))
            for name in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME'):
                env.pop(name, None)
            refresh = lambda *given: subprocess.run(['bash', str(BIN / 'omarchy-agent-usage-update'), *given],
                                                    env=env, check=True, timeout=15)
            refresh()
            written = root / 'state/omarchy/agents/usage/alpha.json'
            self.assertEqual(json.loads(written.read_text()), record)
            if before:
                before(home, written)
            refresh(*args)
            return (root / 'runs').read_text().count('run') == 1

    UNUSED = {'id': 'alpha', 'ready': False, 'tierLabel': '', 'usageStatusText': '', 'authHelpText': '', 'limits': [],
              'todayPrompts': 0, 'todaySessions': 0, 'todayTotalTokens': 0, 'totalPrompts': 0, 'totalSessions': 0,
              'activeDays': 0}

    def test_the_timer_rests_a_collector_that_found_nothing(self):
        self.assertTrue(self.rested(self.UNUSED))
        for asked in ('--force', '--limits-only', 'alpha'):
            self.assertFalse(self.rested(self.UNUSED, asked), asked)

    def test_today_coming_into_view_rests_it_too(self):
        self.assertTrue(self.rested(self.UNUSED, '--limits-only', '--rest'))
        self.assertFalse(self.rested(self.UNUSED, '--rest', 'alpha'))
        self.assertFalse(self.rested({**self.UNUSED, 'ready': True}, '--limits-only', '--rest'))

    def test_a_collector_with_something_to_say_never_rests(self):
        for field, value in {'ready': True, 'totalPrompts': 3, 'activeDays': 1, 'limits': [{'percent': 4}],
                             'accounts': [{'id': 'a'}], 'balance': {'amount': 1}, 'spend': {'total': 1},
                             'authHelpText': 'Sign in', 'usageStatusText': 'Offline', 'retryAdvised': True}.items():
            self.assertFalse(self.rested({**self.UNUSED, field: value}), field)

    def test_a_rest_ends_with_time_or_a_new_agent_directory(self):
        def aged(seconds):
            def change(home, written):
                when = time.time() + seconds
                os.utime(written, (when, when))
            return change

        def appears(name):
            def change(home, written):
                aged(-10)(home, written)
                (home / name).mkdir()
            return change

        self.assertTrue(self.rested(self.UNUSED, before=aged(-30)))
        self.assertFalse(self.rested(self.UNUSED, before=aged(-3 * 3600)))
        self.assertFalse(self.rested(self.UNUSED, before=aged(3600)))
        for name in ('.claude', '.config/cursor', '.local/share/opencode'):
            self.assertFalse(self.rested(self.UNUSED, before=appears(name)), name)

    def collector_affinity(self, allowed, capacities, *, jobs=None, taskset_status=0):
        # Exercise the real refresh against a private proc/sys view. Neither
        # the test process nor the machine running it changes CPU affinity.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            status = root / 'status'
            write(status, f'Name:\ttest\nCpus_allowed_list:\t{allowed}\n', executable=False)
            for cpu, value in capacities.items():
                write(root / f'cpu{cpu}/cpu_capacity', f'{value}\n', executable=False)
            script = (BIN / 'omarchy-agent-usage-update').read_text()
            script = script.replace('/proc/self/status', str(status)).replace('/sys/devices/system/cpu/', f'{root}/')
            refresh = root / 'refresh'
            write(refresh, script)
            write(root / 'taskset', '#!/bin/bash\n'
                  '[[ $1 == -pc && $3 == "$PPID" ]] || exit 40\n'
                  f'echo "$2" > "{root}/requested"\nexit {taskset_status}\n')
            write(root / 'bin/omarchy-agent-usage-local', '#!/bin/bash\necho \'{"ok": true}\'\n')
            env = dict(os.environ, PATH=f'{root}:{os.environ["PATH"]}', OMARCHY_PATH=str(root),
                       XDG_STATE_HOME=str(root / 'state'))
            env.pop('OMARCHY_AGENT_USAGE_JOBS', None)
            if jobs is not None:
                env['OMARCHY_AGENT_USAGE_JOBS'] = str(jobs)
            subprocess.run(['bash', str(refresh)], env=env, timeout=5, check=True)
            self.assertTrue((root / 'state/omarchy/agents/usage/local.json').is_file())
            return (root / 'requested').read_text().strip() if (root / 'requested').exists() else None

    def test_refresh_uses_the_lowest_capacity_in_its_existing_mask(self):
        cores = {0: 431, 1: 431, 2: 431, 3: 431, 4: 1024, 5: 1024}
        self.assertEqual(self.collector_affinity('0-5', cores), '0,1,2,3')
        self.assertEqual(self.collector_affinity('1,3-5', cores), '1,3')
        self.assertEqual(self.collector_affinity('2-4,37', {2: 900, 3: 600, 4: 1024, 37: 600}), '3,37')
        self.assertIsNone(self.collector_affinity('4,5', cores))

    def test_refresh_falls_back_without_complete_capacity_data_or_affinity(self):
        self.assertIsNone(self.collector_affinity('0-2', {0: 431, 1: 1024}))
        self.assertIsNone(self.collector_affinity('0-1', {0: 0, 1: 1024}))
        self.assertIsNone(self.collector_affinity('0-1', {0: 'unknown', 1: 1024}))
        self.assertIsNone(self.collector_affinity('0-1', {0: 431, 1: 1024}, jobs=0))
        self.assertEqual(self.collector_affinity('0-1', {0: 431, 1: 1024}, taskset_status=1), '0')


if __name__ == '__main__':
    unittest.main()
