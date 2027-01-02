"""The warm-restart loader and the service and hook that run it (orchard#972)."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'system/overlay/usr/lib/omarchy-a/orchard-warm-load'
UNIT = PROJECT / 'system/overlay/usr/lib/systemd/system/orchard-warm-load.service'


class WarmLoad(unittest.TestCase):
    def run_script(self, modules=None, *argv, symbol=True, tries=1, boot=None, entries=None, loader_conf=None, release=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kallsyms = root / 'kallsyms'
            kallsyms.write_text('c000 apple_sio 0 [apple_sio]\n' + ('c100 apple_sio_shutdown\n' if symbol else ''))
            cmdline = root / 'cmdline'
            cmdline.write_text('console=tty0 root=/dev/asp0n1p2\n')
            calls = root / 'calls'
            calls.write_text('')
            kexec = root / 'kexec'
            kexec.write_text(f'#!/bin/sh\necho "$*" >> {calls}\n')
            kexec.chmod(0o755)
            env = {'PATH': '/usr/bin:/bin', 'WARM_KALLSYMS': str(kallsyms),
                   'WARM_CMDLINE': str(cmdline), 'WARM_KEXEC': str(kexec), 'WARM_TRIES': str(tries)}
            if modules is not None:
                env['WARM_MODULES'] = str(modules)
            if boot is not None:
                env['WARM_BOOT'] = str(boot)
            if entries is not None:
                env['WARM_ENTRIES'] = str(entries)
            if loader_conf is not None:
                env['WARM_LOADER_CONF'] = str(loader_conf)
            if release is not None:
                env['WARM_RELEASE'] = str(release)
            result = subprocess.run(['bash', str(SCRIPT), *argv], env=env, text=True, capture_output=True, check=True)
            return calls.read_text().splitlines(), result

    def modules(self, root):
        modules = root / 'modules'
        for release, vmlinuz in (('7.4.0-a', 'old'), ('7.4.0-b', 'new')):
            d = modules / release
            d.mkdir(parents=True)
            (d / 'vmlinuz').write_text(vmlinuz)
            (d / 'initrd').write_text('initrd')
        kept = modules / '7.4.0-kept'
        kept.mkdir(parents=True)
        (kept / 'vmlinuz').write_text('kept')
        (kept / 'initrd').write_text('initrd')
        (kept / '.orchard-kept').write_text('')
        # Make 7.4.0-b newer than 7.4.0-a and 7.4.0-kept newest of all.
        old = 1_000_000_000
        for i, d in enumerate((modules / '7.4.0-a', modules / '7.4.0-kept', modules / '7.4.0-b')):
            (d / 'vmlinuz').touch()
        import os
        os.utime(modules / '7.4.0-kept/vmlinuz', (old + 20, old + 20))
        os.utime(modules / '7.4.0-a/vmlinuz', (old, old))
        os.utime(modules / '7.4.0-b/vmlinuz', (old + 10, old + 10))
        return modules

    def test_loads_the_running_kernel_with_its_initrd_and_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            modules = self.modules(Path(tmp))
            calls, result = self.run_script(modules, '--newest')
            self.assertEqual(calls[0], '-s -u')
            self.assertEqual(calls[1],
                             f'-s -l {modules}/7.4.0-b/vmlinuz --initrd={modules}/7.4.0-b/initrd '
                             '--append=console=tty0 root=/dev/asp0n1p2')
            self.assertIn('Loaded 7.4.0-b', result.stdout)

    def test_unload_only_forgets_the_loaded_kernel(self):
        with tempfile.TemporaryDirectory() as tmp:
            modules = self.modules(Path(tmp))
            calls, result = self.run_script(modules, '--unload')
            self.assertEqual(calls, ['-s -u'])
            self.assertIn('No kernel loaded.', result.stdout)

    def test_a_kernel_without_linux617_is_not_loaded_and_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            modules = self.modules(Path(tmp))
            calls, result = self.run_script(modules, '--newest', symbol=False)
            self.assertEqual(calls, ['-s -u'])
            self.assertIn('linux#617', result.stderr)

    def test_missing_kernel_files_are_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            modules = self.modules(Path(tmp))
            (modules / '7.4.0-b/initrd').unlink()
            with self.assertRaises(subprocess.CalledProcessError) as caught:
                self.run_script(modules, '--newest')
            self.assertIn('7.4.0-b/initrd is missing', caught.exception.stderr)

    def test_the_unit_loads_at_shutdown_and_the_image_enables_it(self):
        unit = UNIT.read_text()
        # The image and initrd stay allocated while loaded: load at shutdown
        # (when the unit stops), not at start, so nothing is held while the
        # tablet is in use (omarchy-a#625).
        self.assertIn('RemainAfterExit=yes', unit)
        self.assertIn('ExecStart=/bin/true', unit)
        self.assertIn('ExecStop=/usr/lib/omarchy-a/orchard-warm-load --default --if-rebooting', unit)
        self.assertNotIn('ExecStart=/usr/lib/omarchy-a/orchard-warm-load', unit)
        self.assertIn('ConditionPathExists=/sys/kernel/kexec_loaded', unit)
        self.assertIn('ConditionPathExists=/usr/bin/kexec', unit)
        self.assertFalse((PROJECT / 'system/overlay/usr/share/libalpm/hooks/96-orchard-warm-load.hook').exists())
        # The unit is in the overlay, which joins the root later: assemble-rootfs
        # cannot enable it (public_root's wants and package-install do).
        lines = (PROJECT / 'system/assemble-rootfs').read_text().replace('\\\n', ' ').splitlines()
        self.assertFalse(any('systemctl --root' in line and ' enable ' in line and 'orchard-warm-load.service' in line
                             for line in lines))
        self.assertIn("'orchard-warm-load.service'", (PROJECT / 'release/public_root.py').read_text())
        # A plain Restart takes the kernel loaded at shutdown: reboot.target's
        # final action is kexec (without a loaded kernel it falls back to a
        # normal reboot in systemd-shutdown).
        reboot = (PROJECT / 'system/overlay/etc/systemd/system/systemd-reboot.service.d/'
                  '10-orchard-warm-load.conf').read_text()
        self.assertIn('SuccessAction=kexec-force', reboot)


if __name__ == '__main__':
    unittest.main()


class WarmLoadEntries(unittest.TestCase):
    """Loader entries (/boot/loader/entries/*.conf) as warm-restart kernels."""

    OLD = 1_000_000_000

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.boot = self.root / 'boot'
        self.modules = self.root / 'modules'
        self.entries = self.boot / 'loader' / 'entries'
        self.entries.mkdir(parents=True)
        self.modules.mkdir()
        self.kallsyms = self.root / 'kallsyms'
        self.kallsyms.write_text('c100 apple_sio_shutdown\n')
        self.cmdline = self.root / 'cmdline'
        self.cmdline.write_text('console=tty0 root=/dev/asp0n1p2\n')
        self.calls = self.root / 'calls'
        self.calls.write_text('')
        self.initrd_seen = self.root / 'initrd-seen'
        kexec = self.root / 'kexec'
        kexec.write_text('#!/bin/sh\n'
                         f'echo "$*" >> {self.calls}\n'
                         'for a; do\n'
                         '  case $a in --initrd=*) cat "${a#--initrd=}" >> '
                         f'{self.initrd_seen} ;; esac\n'
                         'done\n')
        kexec.chmod(0o755)
        self.env = {'PATH': '/usr/bin:/bin',
                    'WARM_MODULES': str(self.modules), 'WARM_BOOT': str(self.boot),
                    'WARM_KALLSYMS': str(self.kallsyms), 'WARM_CMDLINE': str(self.cmdline),
                    'WARM_KEXEC': str(kexec), 'WARM_TRIES': '1'}
        self.add_module('7.4.0-sys')

    def run_script(self, *argv):
        result = subprocess.run(['bash', str(SCRIPT), *argv], env=self.env, text=True,
                                capture_output=True)
        return self.calls.read_text().splitlines(), result

    def kernel_file(self, path, mtime, content='x'):
        p = self.boot / path.lstrip('/')
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        os.utime(p, (mtime, mtime))
        return p

    def add_module(self, name, mtime=OLD):
        d = self.modules / name
        d.mkdir(parents=True, exist_ok=True)
        for f in ('vmlinuz', 'initrd'):
            (d / f).write_text(f)
        os.utime(d / 'vmlinuz', (mtime, mtime))

    def add_entry(self, name, linux, initrds, mtime=OLD, version=None, options=None,
                  extra=()):
        """Write linux and its initrd files (contents 'linux', 'initrd0', ...)."""
        self.kernel_file(linux, mtime, 'linux')
        lines = [f'title {name}', f'linux {linux}']
        for i, initrd in enumerate(initrds):
            self.kernel_file(initrd, mtime, f'initrd{i}')
            lines.append(f'initrd {initrd}')
        if version:
            lines.append(f'version {version}')
        lines.extend(extra)
        if options:
            lines.append(f'options {options}')
        conf = self.entries / f'{name}.conf'
        conf.write_text('\n'.join(lines) + '\n')
        return conf

    def dev_entry(self, name='dev-entry', mtime=OLD + 10, **kw):
        kw.setdefault('version', '7.4.0-dev')
        kw.setdefault('options', 'console=tty0 root=/dev/asp0n1p2')
        kw.setdefault('extra', ('devicetree /dev/t7000-j97.dtb',))
        return self.add_entry(name, '/dev/linux', ['/dev/initrd'], mtime=mtime, **kw)

    def test_newest_takes_a_newer_entry_over_a_module(self):
        self.dev_entry()
        calls, result = self.run_script('--newest')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[0], '-s -u')
        self.assertEqual(calls[1], f'-s -l {self.boot}/dev/linux --initrd={self.boot}/dev/initrd '
                                   '--append=console=tty0 root=/dev/asp0n1p2')
        self.assertIn('Loaded 7.4.0-dev', result.stdout)
        self.assertEqual(self.initrd_seen.read_text(), 'initrd0')

    def test_newest_takes_a_newer_module_over_an_entry(self):
        self.dev_entry(mtime=self.OLD)
        self.add_module('7.4.0-new', self.OLD + 20)
        calls, result = self.run_script('--newest')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(calls[1].startswith(f'-s -l {self.modules}/7.4.0-new/vmlinuz'), calls)
        self.assertIn('Loaded 7.4.0-new', result.stdout)

    def test_newest_skips_an_entry_whose_kernel_is_missing(self):
        self.dev_entry(mtime=self.OLD + 20)
        (self.boot / 'dev/linux').unlink()
        calls, result = self.run_script('--newest')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(calls[1].startswith(f'-s -l {self.modules}/7.4.0-sys/vmlinuz'), calls)

    def test_default_takes_the_entry_loader_conf_names(self):
        self.dev_entry(mtime=self.OLD + 20)
        self.add_entry('sys-entry', '/sys/linux', ['/sys/initrd'], mtime=self.OLD,
                       version='7.4.0-sys')
        (self.boot / 'loader' / 'loader.conf').write_text('default sys-entry\n')
        calls, result = self.run_script('--default')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[1], f'-s -l {self.boot}/sys/linux --initrd={self.boot}/sys/initrd '
                                   '--append=console=tty0 root=/dev/asp0n1p2')
        self.assertIn('Loaded 7.4.0-sys', result.stdout)

    def test_default_takes_the_newest_of_a_glob(self):
        self.add_entry('dev-a', '/a/linux', ['/a/initrd'], mtime=self.OLD)
        self.add_entry('dev-b', '/b/linux', ['/b/initrd'], mtime=self.OLD + 10)
        (self.boot / 'loader' / 'loader.conf').write_text('default dev-*\n')
        calls, result = self.run_script('--default')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(calls[1].startswith(f'-s -l {self.boot}/b/linux'), calls)

    def test_default_without_loader_conf_takes_the_newest(self):
        self.dev_entry()
        calls, result = self.run_script('--default')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(calls[1].startswith(f'-s -l {self.boot}/dev/linux'), calls)

    def test_entry_takes_the_named_entry(self):
        self.dev_entry(mtime=self.OLD)
        self.add_entry('other', '/other/linux', ['/other/initrd'], mtime=self.OLD + 20)
        calls, result = self.run_script('--entry', 'dev-entry')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(calls[1].startswith(f'-s -l {self.boot}/dev/linux'), calls)

    def test_entry_takes_the_newest_of_a_glob(self):
        self.add_entry('dev-a', '/a/linux', ['/a/initrd'], mtime=self.OLD)
        self.add_entry('dev-b', '/b/linux', ['/b/initrd'], mtime=self.OLD + 10)
        calls, result = self.run_script('--entry', 'dev-*')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(calls[1].startswith(f'-s -l {self.boot}/b/linux'), calls)

    def test_no_matching_entry_is_an_error(self):
        calls, result = self.run_script('--entry', 'nosuch')
        self.assertEqual(result.returncode, 1)
        self.assertIn("no loader entry matches 'nosuch'", result.stderr)

    def test_entry_options_replace_the_running_command_line(self):
        self.dev_entry(options='console=tty1 root=/dev/other ro')
        calls, result = self.run_script('--entry', 'dev-entry')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--append=console=tty1 root=/dev/other ro', calls[1])

    def test_entry_without_options_takes_the_running_command_line(self):
        self.dev_entry(options=None)
        calls, result = self.run_script('--entry', 'dev-entry')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--append=console=tty0 root=/dev/asp0n1p2', calls[1])

    def test_multiple_initrds_are_concatenated(self):
        self.kernel_file('/mk/initrd1', self.OLD, 'A')
        self.kernel_file('/mk/initrd2', self.OLD, 'B')
        self.kernel_file('/mk/linux', self.OLD, 'linux')
        (self.entries / 'multi.conf').write_text(
            'title multi\nlinux /mk/linux\ninitrd /mk/initrd1\ninitrd /mk/initrd2\n'
            'options root=/dev/asp0n1p2\n')
        calls, result = self.run_script('--entry', 'multi')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--initrd=', calls[1])
        self.assertEqual(self.initrd_seen.read_text(), 'AB')

    def test_entry_tolerates_whitespace_and_comments(self):
        self.kernel_file('/mk/linux', self.OLD, 'linux')
        self.kernel_file('/mk/initrd', self.OLD, 'initrd')
        (self.entries / 'ws.conf').write_text(
            '# a comment\n'
            'title ws\n'
            'linux    /mk/linux\n'
            'initrd\t/mk/initrd\n'
            'options   console=tty0  root=/dev/asp0n1p2   \n')
        calls, result = self.run_script('--entry', 'ws')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[1], f'-s -l {self.boot}/mk/linux --initrd={self.boot}/mk/initrd '
                                   '--append=console=tty0  root=/dev/asp0n1p2')

    def test_a_missing_loader_path_is_an_error(self):
        self.dev_entry()
        (self.boot / 'dev/initrd').unlink()
        calls, result = self.run_script('--entry', 'dev-entry')
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'{self.boot}/dev/initrd is missing', result.stderr)

    def test_newest_loads_the_chosen_entrys_own_initrd_and_options(self):
        # select_newest reads every conf in glob order; the newest one is not
        # the last parsed, so its initrd and options must not come from there.
        self.kernel_file('/a/linux', self.OLD + 20, 'linux')
        self.kernel_file('/a/initrd', self.OLD + 20, 'A')
        self.kernel_file('/z/linux', self.OLD, 'linux')
        self.kernel_file('/z/initrd', self.OLD, 'Z')
        (self.entries / 'a-new.conf').write_text(
            'title a\nlinux /a/linux\ninitrd /a/initrd\noptions root=/dev/a\n')
        (self.entries / 'z-old.conf').write_text(
            'title z\nlinux /z/linux\ninitrd /z/initrd\noptions root=/dev/z\n')
        calls, result = self.run_script('--newest')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[1], f'-s -l {self.boot}/a/linux --initrd={self.boot}/a/initrd '
                                   '--append=root=/dev/a')
        self.assertEqual(self.initrd_seen.read_text(), 'A')

    def add_systemctl(self, jobs):
        stub = self.root / 'systemctl'
        stub.write_text(f'#!/bin/sh\nprintf %s\\n "{jobs}"\n')
        stub.chmod(0o755)
        self.env['WARM_SYSTEMCTL'] = str(stub)

    def test_the_service_runs_default_not_newest(self):
        self.assertIn('--default --if-rebooting', UNIT.read_text())
        self.assertNotIn('ExecStop=/usr/lib/omarchy-a/orchard-warm-load --newest', UNIT.read_text())

    def test_service_loads_when_a_reboot_is_queued(self):
        self.add_systemctl(' 12 reboot.target                                     start   waiting')
        self.dev_entry(mtime=self.OLD + 10)
        calls, result = self.run_script('--default', '--if-rebooting')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(calls[0], '-s -u')
        self.assertTrue(calls[1].startswith(f'-s -l {self.boot}/dev/linux'), calls)

    def test_service_does_not_load_on_stop_or_poweroff(self):
        self.dev_entry()
        for jobs in ('', ' 45 orchard-warm-load.service                           stop    running',
                     ' 46 poweroff.target                                   start   waiting'):
            with self.subTest(jobs=jobs):
                self.add_systemctl(jobs)
                calls, result = self.run_script('--default', '--if-rebooting')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(calls, [])
                self.assertIn('not rebooting; nothing loaded', result.stdout + result.stderr)

    def test_loading_another_kernel_names_the_running_one(self):
        self.dev_entry(version='7.4.0-new')
        self.env['WARM_RUNNING'] = '7.4.0-old'
        calls, result = self.run_script('--entry', 'dev-entry')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Loaded 7.4.0-new (running 7.4.0-old): Restart now returns to Linux.', result.stdout)

    def test_loading_the_running_kernel_does_not_repeat_it(self):
        self.dev_entry(version='7.4.0-same')
        self.env['WARM_RUNNING'] = '7.4.0-same'
        calls, result = self.run_script('--entry', 'dev-entry')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Loaded 7.4.0-same: Restart now returns to Linux.', result.stdout)
        self.assertNotIn('(running', result.stdout)
