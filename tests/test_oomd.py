"""systemd-oomd closes an app when memory runs out, never the login session."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unittest

PROJECT = Path(__file__).resolve().parents[1]
OVERLAY = PROJECT / 'system/overlay/usr/lib/systemd/system'
ASSEMBLE = PROJECT / 'system/assemble-rootfs'
INSTALL = PROJECT / 'system/overlay/usr/lib/omarchy-a/package-install'
SLICE = OVERLAY / '-.slice.d/10-omarchy-a-oomd.conf'
USER = OVERLAY / 'user@.service.d/10-omarchy-a-oomd.conf'
SESSION = OVERLAY / 'session-.scope.d/10-omarchy-a-oomd.conf'
USER_ROOT = OVERLAY.parent / 'user/-.slice.d/10-omarchy-a-oomd.conf'


class Oomd(unittest.TestCase):
    def test_the_root_slice_is_killed_when_swap_fills(self):
        text = SLICE.read_text()
        self.assertIn('[Slice]', text)
        self.assertIn('ManagedOOMSwap=kill', text)

    def test_a_user_session_is_killed_at_sixty_percent_pressure(self):
        text = USER.read_text()
        self.assertIn('[Service]', text)
        self.assertIn('ManagedOOMMemoryPressure=kill', text)
        self.assertIn('ManagedOOMMemoryPressureLimit=60%', text)

    def test_the_login_session_is_passed_over_for_an_app(self):
        # labwc, the shell and the keyboard run in greetd's session scope;
        # the swap rule must close an app before it takes the desktop down.
        text = SESSION.read_text()
        self.assertIn('[Scope]', text)
        self.assertIn('ManagedOOMPreference=avoid', text)

    def test_systemds_own_unit_conditions_cover_kernels_without_psi(self):
        self.assertFalse((OVERLAY / 'systemd-oomd.service.d').exists())

    def test_a_new_image_enables_oomd(self):
        lines = [line for line in ASSEMBLE.read_text().splitlines()
                 if 'systemctl --root' in line and ' enable ' in line]
        self.assertTrue(any('systemd-oomd.service' in line for line in lines))
        # systemd-oomd is systemd's, not a unit this overlay ships, so
        # assemble-rootfs may enable it (see test_powerd).
        self.assertFalse((OVERLAY / 'systemd-oomd.service').exists())

    def test_an_upgrade_enables_oomd_when_psi_is_there(self):
        script = INSTALL.read_text()
        self.assertIn('systemctl enable --now systemd-oomd.service', script)
        self.assertIn('/proc/pressure/memory', script)

    def test_only_an_upgrade_from_before_it_enables_oomd(self):
        # An owner who turned it off keeps it off: the 0.4.10.rN nightlies
        # enabled it already, so an upgrade from one does not again.
        script = INSTALL.read_text()
        function = re.search(r'(?ms)^oomd_never_enabled\(\) \{.*?^\}', script).group(0)
        self.assertIn('if oomd_never_enabled "$old"; then\n    enable_oomd', script)
        # pacman's vercmp, for the versions here: numeric fields compared.
        vercmp = ('vercmp() { python3 -c \'import sys\n'
                  'k = lambda v: [int(x) for x in v.split(".")[:3]]\n'
                  'a, b = k(sys.argv[1]), k(sys.argv[2])\n'
                  'print((a > b) - (a < b))\' "$1" "$2"; }')
        for old, due in (('0.4.9', True), ('0.4.10', True), ('0.4.10.r3.g2aa53fb', False),
                         ('0.4.10.r258.g7b86ed4', False), ('0.4.11', False), ('0.4.11.r2.gabc', False),
                         ('', False)):
            with self.subTest(old=old):
                result = subprocess.run(['bash', '-c', f'{vercmp}\n{function}\noomd_never_enabled "$1"', '-', old])
                self.assertEqual(result.returncode == 0, due)


class UserReload(unittest.TestCase):
    """The user manager reports its root slice for the cgroup of user@.service (systemd issue 43174)."""

    @staticmethod
    def oom_settings(path):
        lines = (line.partition('=') for line in path.read_text().splitlines())
        return {key: value for key, _, value in lines if key.startswith('ManagedOOM')}

    def test_the_user_managers_root_slice_asks_for_the_same_as_the_user_service(self):
        self.assertIn('\n[Slice]\n', USER_ROOT.read_text())
        self.assertEqual(self.oom_settings(USER_ROOT), self.oom_settings(USER))

    @unittest.skipUnless(os.environ.get('OMARCHY_LIVE_OOMD'),
                         'reloads the running user manager; as root on a tablet or in a VM: OMARCHY_LIVE_OOMD=UID')
    def test_the_watch_outlives_a_user_reload(self):
        uid = os.environ['OMARCHY_LIVE_OOMD']
        unit = f'user@{uid}.service'

        def run(*command):
            return subprocess.run(command, check=True, capture_output=True, text=True, timeout=30).stdout

        def watched():
            time.sleep(1)
            return f'Path: /user.slice/user-{uid}.slice/{unit}\n' in run('oomctl')

        run('systemctl', 'daemon-reload')
        self.assertTrue(watched(), 'before any user reload')
        run('systemctl', '--user', f'--machine={uid}@.host', 'daemon-reload')
        self.assertTrue(watched(), 'after systemctl --user daemon-reload')
        run('systemctl', 'reload', unit)
        self.assertTrue(watched(), "after the reload pacman's hook does")
        rules = run('systemctl', 'show', '-P', 'OOMRules', unit)
        self.assertEqual(run('systemctl', '--user', f'--machine={uid}@.host', 'show', '-P', 'OOMRules', '--', '-.slice'), rules)


class Rules(unittest.TestCase):
    """The rules that can fire where 90% of swap or 60% pressure for 30 s do not."""

    GENERATOR = OVERLAY.parent / 'system-generators/omarchy-a-oom-rules'

    def rule(self, name):
        text = (OVERLAY.parent / f'oomd/rules.d/{name}.oomrule').read_text()
        self.assertIn('\n[Rule]\n', text)
        return dict(line.split('=', 1) for line in text.split('[Rule]\n')[1].splitlines())

    def generate(self, mib, scope):
        with tempfile.TemporaryDirectory() as temporary:
            meminfo, out = Path(temporary) / 'meminfo', Path(temporary) / 'out'
            meminfo.write_text(f'MemTotal:       {mib * 1024} kB\nMemFree:        1000 kB\n')
            out.mkdir()
            subprocess.run(['sh', str(self.GENERATOR), str(out)], check=True, timeout=10,
                           env={**os.environ, 'OMARCHY_MEMINFO': str(meminfo), 'SYSTEMD_SCOPE': scope})
            return {str(f.relative_to(out)): f.read_text() for f in out.rglob('*') if f.is_file()}

    def test_filling_swap_with_stalls_closes_an_app_of_any_size(self):
        # kill-by-swap passes over an app with less than 5% of the swap.
        self.assertEqual(self.rule('omarchy-a-swap'), {'SwapUsageMax': '50%', 'MemoryPressureAbove': '20%',
                                                       'LastingSec': '5s', 'Action': 'kill-by-pgscan'})

    def test_a_standstill_does_not_wait_for_swap(self):
        self.assertEqual(self.rule('omarchy-a-stall'), {'MemoryPressureAbove': '40%', 'LastingSec': '10s',
                                                        'Action': 'kill-by-pgscan'})

    def test_both_managers_name_the_rules_from_one_and_a_half_gib_up(self):
        shipped = sorted(f.stem for f in (OVERLAY.parent / 'oomd/rules.d').glob('*.oomrule'))
        for scope, unit, section in (('system', 'user@.service', 'Service'), ('user', '-.slice', 'Slice')):
            for mib in (480, 1000, 1535):
                self.assertEqual(self.generate(mib, scope), {}, (scope, mib))
            for mib in (1536, 1930, 2900, 3900):
                with self.subTest(scope=scope, mib=mib):
                    (path, text), = self.generate(mib, scope).items()
                    self.assertEqual(path, f'{unit}.d/50-omarchy-a-oom-rules.conf')
                    self.assertIn(f'\n[{section}]\nOOMRules=', text)
                    self.assertEqual(sorted(text.split('OOMRules=')[1].split()), shipped)

    def test_the_user_managers_generator_runs_the_same_one_for_its_side(self):
        user = OVERLAY.parent / 'user-generators' / self.GENERATOR.name
        self.assertIn(f'SYSTEMD_SCOPE=user exec /usr/lib/systemd/system-generators/{self.GENERATOR.name} "$@"', user.read_text())
        for generator in (user, self.GENERATOR):
            self.assertTrue(os.access(generator, os.X_OK), generator)

    def test_a_session_service_is_closed_after_the_apps(self):
        text = (OVERLAY.parent / 'user/service.d/10-omarchy-a-oomd.conf').read_text()
        self.assertIn('[Service]\nManagedOOMPreference=avoid\n', text)


class OomScores(unittest.TestCase):
    """The OOM killer ends an app before the session's daemons (omarchy-a#494)."""

    def test_the_user_manager_and_its_services_start_at_the_sessions_score(self):
        # systemd gives the user manager 100 and its services 200: a few-MB
        # PipeWire outranked a browser of hundreds of MB.
        unit = (OVERLAY / 'user@.service.d/20-omarchy-a-oom-score.conf').read_text()
        self.assertIn('[Service]\nOOMScoreAdjust=0\n', unit)
        manager = (OVERLAY.parent / 'user.conf.d/20-omarchy-a-oom-score.conf').read_text()
        self.assertIn('[Manager]\nDefaultOOMScoreAdjust=0\n', manager)

    def test_an_app_raises_its_own_score_before_either_launch_path(self):
        script = (PROJECT / 'desktop/shell/bin/uwsm-app').read_text()
        raise_score = script.index('(( oom_score < 200 ))')
        self.assertLess(raise_score, script.index('exec /usr/libexec/omarchy-uwsm-app'))
        self.assertLess(raise_score, script.index('systemd-run --user --scope'))

    def test_an_app_outlives_one_process_the_oom_killer_ended(self):
        # systemd's default stops the scope: the terminal closed with the
        # one program in it that took the memory.
        scope = (OVERLAY.parent / 'user/app-.scope.d/10-omarchy-a-oom-policy.conf').read_text()
        self.assertIn('[Scope]\nOOMPolicy=continue\n', scope)

    @unittest.skipUnless(Path('/proc/self/oom_score_adj').exists(), 'needs Linux /proc')
    def test_the_raised_score_reaches_the_app(self):
        env = dict(os.environ, OMARCHY_UWSM_FAST='0', XDG_RUNTIME_DIR='')
        result = subprocess.run(['bash', str(PROJECT / 'desktop/shell/bin/uwsm-app'), '--',
                                 'cat', '/proc/self/oom_score_adj'],
                                env=env, capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(result.stdout.strip(), str(max(200, int(Path('/proc/self/oom_score_adj').read_text()))))


if __name__ == '__main__':
    unittest.main()
