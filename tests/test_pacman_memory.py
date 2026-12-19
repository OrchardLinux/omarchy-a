"""Low-RAM pacman protection (#511): pacman-memory guard/run, its 00- PreTransaction
ALPM hook, and omarchy-update-pacman scope/inhibitor hardening."""
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

from package_tree import mode, tree

PROJECT = Path(__file__).resolve().parents[1]
HELPER = PROJECT / 'system/overlay/usr/lib/omarchy-a/pacman-memory'
HOOK = PROJECT / 'system/overlay/usr/share/libalpm/hooks/00-omarchy-a-pacman-memory.hook'
UPDATE = PROJECT / 'desktop/shell/bin/omarchy-update-pacman'


def meminfo_text(mem_total_mib, mem_avail_mib, swap_total_mib=0, swap_free_mib=0):
    return (
        f'MemTotal:       {mem_total_mib * 1024} kB\n'
        f'MemFree:        {mem_avail_mib * 512} kB\n'
        f'MemAvailable:   {mem_avail_mib * 1024} kB\n'
        f'SwapTotal:      {swap_total_mib * 1024} kB\n'
        f'SwapFree:       {swap_free_mib * 1024} kB\n'
    )


def write_fake_proc_entry(proc, pid, comm, ppid, oom_score_adj='200'):
    entry = proc / str(pid)
    entry.mkdir(parents=True, exist_ok=True)
    (entry / 'comm').write_text(f'{comm}\n')
    (entry / 'stat').write_text(f'{pid} ({comm}) S {ppid} {pid} {pid} 0 -1 0 0 0\n')
    (entry / 'oom_score_adj').write_text(f'{oom_score_adj}\n')
    return entry / 'oom_score_adj'


def write_stub(directory, name, body):
    path = directory / name
    path.write_text('#!/bin/sh\n' + body + '\n')
    path.chmod(0o755)
    return path


class HookAndUnits(unittest.TestCase):
    def test_hook_orders_before_boot_entries_and_covers_install_and_upgrade_only(self):
        self.assertTrue(HOOK.is_file())
        self.assertLess(HOOK.name, '05-orchard-boot-entries-save.hook')
        text = HOOK.read_text()
        operations = re.findall(r'^Operation\s*=\s*(\S+)$', text, re.M)
        self.assertEqual(operations, ['Install', 'Upgrade'])
        self.assertNotIn('Remove', operations)
        self.assertIn('Type = Package', text)
        self.assertIn('Target = *', text)
        self.assertIn('When = PreTransaction', text)
        self.assertIn('Exec = /usr/lib/omarchy-a/pacman-memory guard', text)
        self.assertRegex(text, r'(?m)^AbortOnFail$')

    def test_helper_is_executable(self):
        self.assertTrue(os.access(HELPER, os.X_OK))

    @unittest.skipUnless(shutil.which('bash'), 'bash runs desktop/install-tree')
    def test_package_tree_ships_helper_and_hook(self):
        root = tree()
        self.assertEqual(mode(root / 'usr/lib/omarchy-a/pacman-memory'), 0o755)
        self.assertTrue((root / 'usr/share/libalpm/hooks/00-omarchy-a-pacman-memory.hook').is_file())


@unittest.skipUnless(shutil.which('bash'), 'bash runs pacman-memory')
class Guard(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.proc = self.root / 'proc'
        self.proc.mkdir()
        self.systemd = self.root / 'run/systemd/system'
        self.systemd.mkdir(parents=True)
        self.meminfo = self.proc / 'meminfo'
        self.meminfo.write_text(meminfo_text(1024, 512, 2048, 2048))
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        write_stub(self.bin, 'systemd-detect-virt', 'exit 1')

    def run_guard(self, **env):
        full_env = {
            **os.environ,
            'PATH': f'{self.bin}:{os.environ["PATH"]}',
            'OMARCHY_PACMAN_MEMORY_PROC': str(self.proc),
            'OMARCHY_PACMAN_MEMORY_SYSTEMD_DIR': str(self.systemd),
            'OMARCHY_PACMAN_MEMORY_MEMINFO': str(self.meminfo),
        }
        full_env.pop('OMARCHY_PACMAN_MEMORY_CHECK', None)
        full_env.update(env)
        return subprocess.run(['bash', str(HELPER), 'guard'], capture_output=True, text=True, timeout=15, env=full_env)

    def test_bypasses_outside_booted_systemd_or_in_chroot(self):
        score = write_fake_proc_entry(self.proc, 500, 'pacman', 1, '200')
        self.meminfo.write_text(meminfo_text(512, 8, 0, 0))

        # Missing /run/systemd/system
        res = self.run_guard(OMARCHY_PACMAN_MEMORY_SYSTEMD_DIR=str(self.root / 'missing'),
                             OMARCHY_PACMAN_MEMORY_PPID='500')
        self.assertEqual((res.returncode, res.stderr, score.read_text().strip()), (0, '', '200'))

        # Symlinked /run/systemd/system
        link = self.root / 'run/systemd/link'
        link.symlink_to(self.systemd)
        res = self.run_guard(OMARCHY_PACMAN_MEMORY_SYSTEMD_DIR=str(link),
                             OMARCHY_PACMAN_MEMORY_PPID='500')
        self.assertEqual((res.returncode, res.stderr, score.read_text().strip()), (0, '', '200'))

        # Inside a chroot (systemd-detect-virt --quiet --chroot exits 0)
        write_stub(self.bin, 'systemd-detect-virt', '[ "$1" = --quiet ] && [ "$2" = --chroot ] && exit 0; exit 1')
        res = self.run_guard(OMARCHY_PACMAN_MEMORY_PPID='500')
        self.assertEqual((res.returncode, res.stderr, score.read_text().strip()), (0, '', '200'))

    def test_lowers_ancestor_pacman_oom_score_and_preserves_stronger_protection(self):
        # Direct parent (level 1): 200 -> -500
        score = write_fake_proc_entry(self.proc, 200, 'pacman', 1, '200')
        res = self.run_guard(OMARCHY_PACMAN_MEMORY_PPID='200')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(score.read_text().strip(), '-500')

        # 0 -> -500
        score.write_text('0\n')
        res = self.run_guard(OMARCHY_PACMAN_MEMORY_PPID='200')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(score.read_text().strip(), '-500')

        # Stronger protection (-800) is preserved
        score.write_text('-800\n')
        res = self.run_guard(OMARCHY_PACMAN_MEMORY_PPID='200')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(score.read_text().strip(), '-800')

    def test_walks_up_to_four_ancestors_and_ignores_non_pacman_or_deeper_ancestors(self):
        # 4 levels: 404 (sh) -> 403 (weird (wrap)) -> 402 (alpm) -> 401 (pacman)
        pacman_score = write_fake_proc_entry(self.proc, 401, 'pacman', 1, '200')
        s402 = write_fake_proc_entry(self.proc, 402, 'alpm', 401, '150')
        s403 = write_fake_proc_entry(self.proc, 403, 'weird (wrap)', 402, '100')
        s404 = write_fake_proc_entry(self.proc, 404, 'sh', 403, '200')
        res = self.run_guard(OMARCHY_PACMAN_MEMORY_PPID='404')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(pacman_score.read_text().strip(), '-500')
        self.assertEqual((s402.read_text().strip(), s403.read_text().strip(), s404.read_text().strip()),
                         ('150', '100', '200'))

        # 5 levels away is beyond the 4-level walk
        pacman_score.write_text('200\n')
        write_fake_proc_entry(self.proc, 405, 'sh', 404, '200')
        res = self.run_guard(OMARCHY_PACMAN_MEMORY_PPID='405')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(pacman_score.read_text().strip(), '200')

    def test_headroom_thresholds_across_ram_tiers(self):
        cases = [
            # (label, total_mib, avail_mib, swap_total_mib, swap_free_mib, expected_rc)
            # 512 MB board (480 MiB MemTotal -> min_avail = 64 MiB)
            ('512mb-pass-floor', 480, 64, 960, 500, 0),
            ('512mb-fail-below-floor', 480, 63, 960, 500, 1),
            # 1 GB board (950 MiB MemTotal -> min_avail = 118 MiB)
            ('1gb-pass-floor', 950, 118, 1900, 1000, 0),
            ('1gb-fail-below-floor', 950, 117, 1900, 1000, 1),
            # 2 GB board (1944 MiB MemTotal -> min_avail = 243 MiB)
            ('2gb-pass-floor', 1944, 243, 3888, 2000, 0),
            ('2gb-fail-below-floor', 1944, 242, 3888, 2000, 1),
            # 4 GB board (4096 MiB MemTotal -> min_avail clamped to 256 MiB)
            ('4gb-pass-clamped-floor', 4096, 256, 4096, 2048, 0),
            ('4gb-fail-below-clamped-floor', 4096, 255, 4096, 2048, 1),
            # Critically exhausted swap (>= 90% used or >= 80% used with < 64 MiB free)
            # must abort even when MemAvailable >= 2 * min_avail
            ('exhausted-swap-zero-512mb-aborts', 475, 230, 950, 0, 1),
            ('exhausted-swap-zero-1gb-aborts', 950, 500, 1900, 0, 1),
            ('exhausted-swap-zero-2gb-aborts', 1944, 1000, 3888, 0, 1),
            ('critical-swap-90pct-aborts', 475, 230, 950, 95, 1),
            ('critical-swap-87pct-under-64mib-aborts', 480, 200, 512, 63, 1),
            ('high-swap-87pct-at-64mib-pass-double-ram', 480, 128, 512, 64, 0),
            # High swap (80-89% used with >= 64 MiB free) requires 2 * min_avail
            ('high-swap-80pct-fail-tight-ram', 480, 127, 1000, 200, 1),
            ('high-swap-85pct-fail-tight-ram', 950, 200, 1000, 150, 1),
            ('high-swap-85pct-pass-double-ram', 480, 128, 1000, 150, 0),
            ('swap-79pct-pass-normal-ram', 480, 64, 1000, 210, 0),
            # No swap uses proportional floor clamp(MemTotal * 35%, 128, 384) MiB
            ('no-swap-512mb-healthy-180-pass', 475, 180, 0, 0, 0),
            ('no-swap-512mb-healthy-230-pass', 475, 230, 0, 0, 0),
            ('no-swap-512mb-at-floor-pass', 475, 166, 0, 0, 0),
            ('no-swap-512mb-below-floor-fail', 475, 165, 0, 0, 1),
            ('no-swap-512mb-starved-60-fail', 475, 60, 0, 0, 1),
            ('no-swap-small-clamped-floor-fail', 320, 127, 0, 0, 1),
            ('no-swap-small-clamped-floor-pass', 320, 128, 0, 0, 0),
            ('no-swap-1gb-below-floor-fail', 950, 331, 0, 0, 1),
            ('no-swap-1gb-at-floor-pass', 950, 332, 0, 0, 0),
            ('no-swap-2gb-below-clamped-384-fail', 1944, 383, 0, 0, 1),
            ('no-swap-2gb-at-clamped-384-pass', 1944, 384, 0, 0, 0),
        ]
        for label, total, avail, swap_total, swap_free, expected in cases:
            with self.subTest(case=label):
                self.meminfo.write_text(meminfo_text(total, avail, swap_total, swap_free))
                res = self.run_guard()
                self.assertEqual(res.returncode, expected, f'{label}: stderr={res.stderr!r}')
                if expected == 1:
                    self.assertIn('cached downloads are kept', res.stderr)
                    self.assertIn('OMARCHY_PACMAN_MEMORY_CHECK=0', res.stderr)
                    self.assertIn('omarchy-update', res.stderr)

    def test_memory_check_override_still_protects_pacman(self):
        score = write_fake_proc_entry(self.proc, 600, 'pacman', 1, '200')
        self.meminfo.write_text(meminfo_text(480, 12, 0, 0))
        res = self.run_guard(OMARCHY_PACMAN_MEMORY_PPID='600', OMARCHY_PACMAN_MEMORY_CHECK='0')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(score.read_text().strip(), '-500')


@unittest.skipUnless(shutil.which('bash'), 'bash runs pacman-memory')
class Run(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.proc = self.root / 'proc'
        (self.proc / 'self').mkdir(parents=True)
        self.score = self.proc / 'self/oom_score_adj'
        self.score.write_text('200\n')

    def run_cmd(self, *args, **env):
        full_env = {**os.environ, 'OMARCHY_PACMAN_MEMORY_PROC': str(self.proc), **env}
        return subprocess.run(['bash', str(HELPER), *args], capture_output=True, text=True, timeout=15, env=full_env)

    def test_lowers_self_oom_score_and_execs_with_exact_exit_code(self):
        res = self.run_cmd('run', '--', 'sh', '-c', 'printf "%s|%s" "$1" "$2"; exit 42', '_', 'hello world', '--flag')
        self.assertEqual(res.returncode, 42)
        self.assertEqual(res.stdout, 'hello world|--flag')
        self.assertEqual(self.score.read_text().strip(), '-500')

    def test_preserves_lower_oom_score_and_tolerates_unwritable_procfs(self):
        self.score.write_text('-800\n')
        res = self.run_cmd('run', '--', 'true')
        self.assertEqual(res.returncode, 0)
        self.assertEqual(self.score.read_text().strip(), '-800')

        self.score.write_text('200\n')
        self.score.chmod(stat.S_IRUSR)
        try:
            res = self.run_cmd('run', '--', 'true')
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stderr, '')
        finally:
            self.score.chmod(stat.S_IRUSR | stat.S_IWUSR)

    def test_rejects_missing_command_or_unknown_subcommand(self):
        for args in ((), ('unknown',), ('run',), ('run', '--')):
            with self.subTest(args=args):
                res = self.run_cmd(*args)
                self.assertEqual(res.returncode, 2)


@unittest.skipUnless(shutil.which('bash'), 'bash runs omarchy-update-pacman')
class UpdateWrapper(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.calls = self.root / 'calls'
        self.calls.write_text('')
        self.systemd = self.root / 'run/systemd/system'
        self.systemd.mkdir(parents=True)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        write_stub(self.bin, 'sudo', f'echo "sudo $*" >> "{self.calls}"\nexec "$@"')
        write_stub(self.bin, 'systemd-detect-virt', 'exit 1')
        for tool in ('systemd-run', 'systemd-inhibit'):
            write_stub(self.bin, tool,
                       f'echo "{tool} $*" >> "{self.calls}"\n'
                       'while [ "${1#-}" != "$1" ]; do [ "$1" = -- ] && { shift; break; }; shift; done\n'
                       'exec "$@"')
        write_stub(self.bin, 'pacman-keyring', f'echo "keyring $*" >> "{self.calls}"')
        write_stub(self.bin, 'pacman-memory',
                   f'echo "memory $*" >> "{self.calls}"\n'
                   '[ "$1" = run ] && shift\n[ "$1" = -- ] && shift\nexec "$@"')
        write_stub(self.bin, 'pacman',
                   f'echo "pacman $*" >> "{self.calls}"\n'
                   f'echo "env:UPDATE=${{OMARCHY_UPDATE_PACMAN:-}}:CHECK=${{OMARCHY_PACMAN_MEMORY_CHECK:-}}:LC=${{LC_ALL:-}}" >> "{self.calls}"')

    def run_wrapper(self, *args, path=None, prefix=(), **env):
        self.calls.write_text('')
        full_env = {
            **os.environ,
            'PATH': path if path is not None else f'{self.bin}:{os.environ["PATH"]}',
            'OMARCHY_PACMAN_MEMORY_SYSTEMD_DIR': str(self.systemd),
            'OMARCHY_PACMAN_KEYRING': str(self.bin / 'pacman-keyring'),
            'OMARCHY_PACMAN_MEMORY': str(self.bin / 'pacman-memory'),
        }
        full_env.pop('OMARCHY_PACMAN_MEMORY_CHECK', None)
        full_env.update(env)
        res = subprocess.run([*prefix, 'bash', str(UPDATE), *args], capture_output=True, text=True, timeout=15, env=full_env)
        return res, self.calls.read_text().splitlines()

    def test_wraps_with_oomd_omit_scope_inhibit_and_pacman_memory(self):
        res, calls = self.run_wrapper('-Syu', '--noconfirm', OMARCHY_PACMAN_MEMORY_CHECK='0', LC_ALL='C')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn('keyring ready', calls)
        run_line = next(c for c in calls if c.startswith('systemd-run '))
        self.assertIn('--scope --quiet --collect --property=ManagedOOMPreference=omit', run_line)
        memory_line = next(c for c in calls if c.startswith('memory '))
        inhibit_line = next(c for c in calls if c.startswith('systemd-inhibit '))
        expected_inhibit = (
            'systemd-inhibit --what=sleep:shutdown --who=omarchy-update '
            '--why=Package transaction in progress --mode=block -- pacman -Syu --noconfirm'
        )
        # pacman-memory run must wrap systemd-inhibit so both systemd-inhibit
        # and pacman inherit oom_score_adj=-500 (avoiding FORK_DEATHSIG_SIGTERM).
        self.assertEqual(memory_line, f'memory run -- {expected_inhibit}')
        self.assertEqual(inhibit_line, expected_inhibit)
        self.assertLess(calls.index(run_line), calls.index(memory_line))
        self.assertLess(calls.index(memory_line), calls.index(inhibit_line))
        self.assertLess(calls.index(inhibit_line), calls.index('pacman -Syu --noconfirm'))
        self.assertIn('env:UPDATE=1:CHECK=0:LC=C', calls)

    def test_without_systemd_skips_scope_and_inhibit_but_keeps_memory_wrapper(self):
        res, calls = self.run_wrapper('-Syu', OMARCHY_PACMAN_MEMORY_SYSTEMD_DIR=str(self.root / 'no-systemd'))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(any(c.startswith(('systemd-run ', 'systemd-inhibit ')) for c in calls))
        self.assertIn('memory run -- pacman -Syu', calls)
        self.assertIn('pacman -Syu', calls)

    def test_without_systemd_inhibit_still_uses_scope_and_memory_wrapper(self):
        # Build a clean PATH that has our stubs except systemd-inhibit, plus minimal env/sh/bash
        no_inhibit_bin = self.root / 'bin-no-inhibit'
        no_inhibit_bin.mkdir()
        for name in ('sudo', 'systemd-detect-virt', 'systemd-run', 'pacman-keyring', 'pacman-memory', 'pacman'):
            shutil.copy2(self.bin / name, no_inhibit_bin / name)
        for tool in ('env', 'sh', 'bash'):
            resolved = shutil.which(tool)
            if resolved:
                (no_inhibit_bin / tool).symlink_to(resolved)
        res, calls = self.run_wrapper('-Syu', path=str(no_inhibit_bin))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(any(c.startswith('systemd-run ') for c in calls))
        self.assertFalse(any(c.startswith('systemd-inhibit ') for c in calls))
        self.assertIn('memory run -- pacman -Syu', calls)

    def test_skips_sudo_when_euid_is_zero(self):
        if os.geteuid() == 0:
            prefix = ()
        elif shutil.which('unshare'):
            probe = subprocess.run(['unshare', '-Ur', 'true'], capture_output=True, timeout=15)
            if probe.returncode != 0:
                self.skipTest('unshare -Ur is unavailable in this environment')
            prefix = ('unshare', '-Ur')
        else:
            self.skipTest('needs root or Linux unshare -Ur')
        res, calls = self.run_wrapper('-Syu', prefix=prefix)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(any(c.startswith('sudo ') for c in calls), calls)
        self.assertIn('keyring ready', calls)
        memory_line = next(c for c in calls if c.startswith('memory '))
        inhibit_line = next(c for c in calls if c.startswith('systemd-inhibit '))
        self.assertEqual(memory_line, f'memory run -- {inhibit_line}')
        self.assertTrue(inhibit_line.endswith(' -- pacman -Syu'), inhibit_line)
        self.assertIn('pacman -Syu', calls)


if __name__ == '__main__':
    unittest.main()
