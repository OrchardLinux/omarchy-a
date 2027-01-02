"""The warm-restart loader and the service and hook that run it (orchard#972)."""
from pathlib import Path
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'system/overlay/usr/lib/omarchy-a/orchard-warm-load'
UNIT = PROJECT / 'system/overlay/usr/lib/systemd/system/orchard-warm-load.service'


class WarmLoad(unittest.TestCase):
    def run_script(self, modules, *argv, symbol=True, tries=1):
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
            env = {'PATH': '/usr/bin:/bin', 'WARM_MODULES': str(modules), 'WARM_KALLSYMS': str(kallsyms),
                   'WARM_CMDLINE': str(cmdline), 'WARM_KEXEC': str(kexec), 'WARM_TRIES': str(tries)}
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
        self.assertIn('ExecStop=/usr/lib/omarchy-a/orchard-warm-load --newest', unit)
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
