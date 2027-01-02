"""The omarchy-a package: what it holds, its version, its dependencies, and what its install does."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from release import audit, package
from package_tree import elf, mode, tree, upstream

PROJECT = Path(__file__).resolve().parents[1]
HOOK = PROJECT / 'system/overlay/usr/share/libalpm/hooks/omarchy-a-etc-overrides.hook'
OVERRIDE_SCRIPT = PROJECT / 'system/overlay/usr/share/libalpm/scripts/omarchy-a-etc-overrides'
INSTALL = PROJECT / 'system/overlay/usr/lib/omarchy-a/package-install'


OVERRIDES = ('etc/os-release', 'etc/bluetooth/main.conf')


def rpmvercmp(a, b):
    """pacman's version comparison (lib/libalpm/version.c rpmvercmp), for the test only."""
    if a == b:
        return 0
    i = j = 0
    while i < len(a) and j < len(b):
        start_i, start_j = i, j
        while i < len(a) and not a[i].isalnum():
            i += 1
        while j < len(b) and not b[j].isalnum():
            j += 1
        if i == len(a) or j == len(b):
            break
        if i - start_i != j - start_j:
            return -1 if i - start_i < j - start_j else 1
        start_i, start_j = i, j
        numeric = a[i].isdigit()
        kind = str.isdigit if numeric else str.isalpha
        while i < len(a) and kind(a[i]):
            i += 1
        while j < len(b) and kind(b[j]):
            j += 1
        one, two = a[start_i:i], b[start_j:j]
        if not two:
            return 1 if numeric else -1
        if numeric:
            one, two = one.lstrip('0'), two.lstrip('0')
            if len(one) != len(two):
                return 1 if len(one) > len(two) else -1
        if one != two:
            return 1 if one > two else -1
    rest_a, rest_b = a[i:], b[j:]
    if not rest_a and not rest_b:
        return 0
    if (not rest_a and not rest_b[0].isalpha()) or (rest_a and rest_a[0].isalpha()):
        return -1
    return 1


def vercmp(a, b):
    """pacman's vercmp for VERSION-PKGREL without an epoch."""
    (version_a, release_a), (version_b, release_b) = a.rsplit('-', 1), b.rsplit('-', 1)
    return rpmvercmp(version_a, version_b) or rpmvercmp(release_a, release_b)


@unittest.skipUnless(shutil.which('bash'), 'bash runs desktop/install-tree')
class Contents(unittest.TestCase):
    def test_first_boot_key_generation_can_finish_after_graphical_login_starts(self):
        unit = (tree() / 'usr/lib/systemd/system/omarchy-pacman-init.service').read_text().splitlines()
        for setting in ('WantedBy=multi-user.target', 'DefaultDependencies=no',
                        'After=local-fs.target sysinit.target time-set.target',
                        'Conflicts=shutdown.target', 'Nice=19', 'IOSchedulingClass=idle'):
            self.assertIn(setting, unit)
        self.assertEqual([line for line in unit if line.startswith('Before=')], ['Before=shutdown.target'])

    def test_first_boot_key_generation_resumes_after_an_interruption(self):
        # The skip condition is a marker written after the last step, not a file
        # the first step creates: a reboot halfway must not leave the keyring empty.
        unit = (tree() / 'usr/lib/systemd/system/omarchy-pacman-init.service').read_text().splitlines()
        marker = '/etc/pacman.d/gnupg/.omarchy-populated'
        self.assertIn(f'ConditionPathExists=!{marker}', unit)
        steps = [line for line in unit if line.startswith('ExecStart=')]
        self.assertEqual(steps, ['ExecStart=/usr/bin/pacman-key --init', 'ExecStart=/usr/bin/pacman-key --populate',
                                 f'ExecStart=/usr/bin/touch {marker}'])

    def test_the_package_is_the_payload_the_helpers_and_the_overlay(self):
        root = tree()
        self.assertEqual(os.readlink(root / 'usr/bin/omarchy-update'), '/usr/share/omarchy/bin/omarchy-update')
        self.assertEqual(mode(root / 'usr/libexec/omarchy-wtype'), 0o755)
        self.assertEqual(mode(root / 'usr/libexec/omarchy-bluetooth-pair'), 0o755)
        self.assertFalse((root / 'usr/lib/omarchy-bluetooth').exists())
        self.assertEqual(mode(root / 'etc/sudoers.d/90-tablet'), 0o440)
        self.assertEqual(mode(root / 'usr/libexec/omarchy-powerd'), 0o755)
        self.assertEqual(mode(root / 'usr/libexec/omarchy-powerprofilesd'), 0o755)
        self.assertEqual(mode(root / 'usr/bin/powerprofilesctl'), 0o755)
        self.assertEqual(mode(root / 'usr/share/libalpm/scripts/omarchy-a-etc-overrides'), 0o755)
        self.assertEqual(mode(root / 'usr/lib/omarchy-a/package-install'), 0o755)
        self.assertTrue((root / 'usr/share/libalpm/hooks/omarchy-a-etc-overrides.hook').is_file())
        self.assertFalse((root / 'home').exists())

    def test_the_agents_mise_setup_ships_at_the_upstream_pin(self):
        root = tree()
        self.assertEqual((root / 'usr/share/omarchy/default/bash/env-bootstrap').read_bytes(),
                         (upstream() / 'default/bash/env-bootstrap').read_bytes())
        for name in ('omarchy-tools.toml', 'omarchy-agent-accounts.toml', 'omarchy.toml'):
            with self.subTest(name=name):
                self.assertEqual((root / 'etc/mise/conf.d' / name).read_bytes(),
                                 (upstream() / 'etc/mise/conf.d' / name).read_bytes())
                self.assertEqual(mode(root / 'etc/mise/conf.d' / name), 0o644)

    def test_overlay_programs_stay_executable(self):
        # A program in system/overlay that is installed without its execute bit fails where it is run (a unit's
        # ExecStart= gets "Permission denied"), so every executable overlay file is installed executable.
        root = tree()
        overlay = PROJECT / 'system/overlay'
        programs = [path.relative_to(overlay).as_posix() for path in sorted(overlay.rglob('*'))
                    if path.is_file() and '__pycache__' not in path.parts and mode(path) & 0o111]
        self.assertIn('usr/lib/omarchy-a/big-cores-workqueue', programs)
        for name in programs:
            if name in OVERRIDES or name.startswith('etc/sudoers.d/'):
                continue
            with self.subTest(name=name):
                self.assertEqual(mode(root / name), 0o755)

    def test_files_another_package_owns_go_to_the_overrides(self):
        root = tree()
        for name in OVERRIDES:
            with self.subTest(name=name):
                self.assertFalse((root / name).exists())
                self.assertEqual((root / 'usr/share/omarchy/etc-overrides' / name).read_bytes(),
                                 (PROJECT / 'system/overlay' / name).read_bytes())

    def test_skel_marks_shipped_migrations_done_except_user_setup(self):
        root = tree()
        markers = root / 'etc/skel/.local/state/omarchy/migrations'
        scripts = sorted((PROJECT / 'desktop/shell/migrations').glob('*.sh'))
        # A migration that is a new user's first-login setup too says so, and
        # install-tree leaves exactly those pending, as the release audit expects.
        first_login = {p.name for p in scripts if audit.runs_at_first_login(p.read_bytes())}
        # Mise's is upstream's first-user setup as well as a migration: a new
        # user's first login runs it to build the account wrappers and lazy
        # shims, which /etc/skel cannot carry already made.
        self.assertEqual(first_login, {'1797779687.sh'})
        self.assertEqual(sorted(p.name for p in markers.iterdir()),
                         [p.name for p in scripts if p.name not in first_login])
        # The release audit accepts the tree as install-tree made it: the
        # package's files, the hook's overrides, and the tablet user made from /etc/skel.
        entries, hashes = {}, {}
        for path in root.rglob('*'):
            name = path.relative_to(root).as_posix()
            if path.is_file() and not path.is_symlink():
                entries[name] = {'type': 'file', 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                hashes[name] = entries[name]['sha256']
                hashes[name.removeprefix('usr/share/omarchy/etc-overrides/')] = entries[name]['sha256']
        for marker in markers.iterdir():
            hashes['home/tablet/.local/state/omarchy/migrations/' + marker.name] = hashes[
                marker.relative_to(root).as_posix()]
        shipped = {name.removeprefix(audit.MIGRATIONS) for name in entries
                   if name.startswith(audit.MIGRATIONS) and name.endswith('.sh')}
        self.assertTrue(shipped)
        audit.verify_package_setup(entries, hashes, {
            name for name in shipped if audit.runs_at_first_login((root / audit.MIGRATIONS / name).read_bytes())})
        self.assertEqual(mode(root / 'etc/skel/.local'), 0o700)
        self.assertEqual(mode(root / 'etc/skel'), 0o755)

    def test_skel_has_the_agent_skills_linked(self):
        # The migration that links them is marked done for a new user, so the
        # skel carries omarchy-agent-skills-link's links itself.
        root = tree()
        skills = sorted(p.name for p in (root / 'usr/share/omarchy/default/agents/skills').iterdir() if p.is_dir())
        self.assertIn('omarchy-a-app', skills)
        for harness in ('.agents/skills', '.claude/skills', '.codex/skills'):
            for name in skills:
                with self.subTest(harness=harness, skill=name):
                    link = root / 'etc/skel' / harness / name
                    self.assertTrue(link.is_symlink())
                    self.assertEqual(os.readlink(link), f'/usr/share/omarchy/default/agents/skills/{name}')

    def test_nothing_in_the_build_path_is_our_python(self):
        # The recipe runs make: the Makefile and install-tree are shell, and call no Python of ours.
        for path in (PROJECT / 'Makefile', PROJECT / 'desktop/install-tree'):
            self.assertNotIn('python', path.read_text().lower(), path.name)


class Version(unittest.TestCase):
    def described(self, output):
        with patch.dict(os.environ, {'OMARCHY_A_VERSION': ''}), \
                patch.object(package.subprocess, 'check_output', return_value=output + '\n') as git:
            value = package.version()
        self.assertIn('--long', git.call_args.args[0])
        return value

    def test_a_release_tag_is_the_release(self):
        self.assertEqual(self.described('v0.3.1-0-g0123abc'), '0.3.1')
        self.assertEqual(self.described('v0.4.0-rc1-0-g0123abc'), '0.4.0.rc1')

    def test_between_releases_the_version_counts_on_from_the_last(self):
        self.assertEqual(self.described('v0.3.8-12-gabc1234'), '0.3.8.r12.gabc1234')
        self.assertEqual(self.described('v0.4.0-rc1-3-gdef5678'), '0.4.0.rc1.r3.gdef5678')
        with self.assertRaises(ValueError):
            self.described('0123abc')

    def test_pacman_takes_a_build_of_main_over_its_release_and_the_next_release_over_it(self):
        # Oldest first, as pacman orders them (with their pkgrel, as the repositories list them).
        ordered = ['0.3.7-1', '0.3.8-1', '0.3.8.r1.g0000000-1', '0.3.8.r9.gfff0000-1', '0.3.8.r12.gabc1234-1',
                   '0.3.8.r100.g0000000-1', '0.3.9-1', '0.3.9.r1.gabc1234-1', '0.3.10-1']
        for older, newer in zip(ordered, ordered[1:]):
            with self.subTest(older=older, newer=newer):
                self.assertEqual(vercmp(older, newer), -1)
                self.assertEqual(vercmp(newer, older), 1)
        self.assertEqual(vercmp('0.3.8.r12.gabc1234-1', '0.3.8.r12.gabc1234-1'), 0)

    def test_the_recipe_names_its_version(self):
        with patch.dict(os.environ, {'OMARCHY_A_VERSION': '0.4.0'}):
            self.assertEqual(package.version(), '0.4.0')
        with patch.dict(os.environ, {'OMARCHY_A_VERSION': '0.4.0-rc1'}):
            self.assertEqual(package.version(), '0.4.0.rc1')
        for bad in ('0.4:1', '.4', '0 4'):
            with self.subTest(bad=bad), patch.dict(os.environ, {'OMARCHY_A_VERSION': bad}), self.assertRaises(ValueError):
                package.version()

    def test_no_release_tag_is_an_error_not_a_low_version(self):
        error = subprocess.CalledProcessError(128, 'git')
        with patch.dict(os.environ, {'OMARCHY_A_VERSION': ''}), \
                patch.object(package.subprocess, 'check_output', side_effect=error), \
                self.assertRaisesRegex(ValueError, 'OMARCHY_A_VERSION'):
            package.version()


class Recipe(unittest.TestCase):
    """The recipe is the Orchard package repository's; an image build runs it on a tarball of its checkout."""
    RECIPE = ("pkgname=omarchy-a\npkgver=0.4.0\npkgrel=1\n_commit=abc123\n"
              "source=(\"omarchy-a-${_commit}.tar.gz::${url}/archive/${_commit}.tar.gz\"\n"
              "        \"wvkbd-0.20.tar.gz::https://example/wvkbd.tar.gz\")\n"
              "sha256sums=('abc'\n            'def')\nbuild() {\n  make\n}\n")

    def test_the_checkout_is_the_first_source(self):
        text = package.local_recipe(self.RECIPE, '0.3.1', 'f' * 64)
        self.assertIn('pkgver=0.3.1\n', text)
        self.assertIn('_commit=checkout\n', text)
        self.assertIn('source=("omarchy-a-${_commit}.tar.gz"\n        "wvkbd-0.20.tar.gz::https://example/wvkbd.tar.gz")', text)
        self.assertIn("sha256sums=('" + 'f' * 64 + "'\n            'def')", text)
        with self.assertRaisesRegex(ValueError, 'first'):
            package.local_recipe(self.RECIPE.replace("sha256sums=('abc'\n", "sha256sums=('abc' 'x'\n"), '0.3.1', 'f')

    def test_the_tarball_is_the_tree_as_a_release_has_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / 'project'
            for name in ('Makefile', 'desktop/install-tree', 'out/x', '.git/HEAD', 'desktop/__pycache__/a.pyc'):
                (project / name).parent.mkdir(parents=True, exist_ok=True)
                (project / name).write_text(name)
            package.tarball(root / 'a.tar.gz', project)
            import tarfile
            with tarfile.open(root / 'a.tar.gz') as archive:
                names = {member.name for member in archive if member.isfile()}
            self.assertEqual(names, {'omarchy-a-checkout/Makefile', 'omarchy-a-checkout/desktop/install-tree'})

    def test_the_recipe_comes_from_a_checkout_or_the_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'checkout').mkdir()
            for name in package.RECIPE_FILES:
                (root / 'checkout' / name).write_text(name)
            path = package.recipe(root / 'recipe', root / 'checkout')
            self.assertEqual(path.read_text(), 'PKGBUILD')
            self.assertEqual((root / 'recipe/omarchy-a.install').read_text(), 'omarchy-a.install')
        self.assertEqual(package.RECIPE_URL,
                         'https://raw.githubusercontent.com/OrchardLinux/packages/main/packages/omarchy-a/arch/')

    def test_only_the_base_is_the_images_own(self):
        self.assertEqual([line for line in (PROJECT / 'system/packages.txt').read_text().splitlines()
                          if line and not line.startswith('#')], ['base', 'archlinuxarm-keyring', 'pacman'])
        self.assertFalse((PROJECT / 'package').exists())


@unittest.skipUnless(shutil.which('sh') and shutil.which('cmp'), 'sh and cmp are required')
class EtcOverrides(unittest.TestCase):
    def test_the_hook_watches_every_override(self):
        hook = HOOK.read_text()
        targets = set(re.findall(r'^Target = (.+)$', hook, re.M))
        self.assertLessEqual(set(OVERRIDES) | {'etc/greetd/config.toml', 'etc/skel/.bashrc'}, targets)
        self.assertIn('usr/share/omarchy/etc-overrides/*', targets)
        self.assertIn('When = PostTransaction', hook)
        self.assertIn('Exec = /usr/share/libalpm/scripts/omarchy-a-etc-overrides', hook)

    def test_overrides_replace_links_and_differing_files_and_leave_the_rest(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            overrides, root = base / 'overrides', base / 'root'
            (overrides / 'etc/skel').mkdir(parents=True)
            (overrides / 'etc/os-release').write_text('NAME="Omarchy"\n')
            (overrides / 'etc/skel/.bashrc').write_text('ours\n')
            (root / 'usr/lib').mkdir(parents=True)
            (root / 'etc/skel').mkdir(parents=True)
            (root / 'usr/lib/os-release').write_text('NAME="Arch Linux ARM"\n')
            (root / 'etc/os-release').symlink_to('../usr/lib/os-release')
            (root / 'etc/skel/.bashrc').write_text('ours\n')
            os.utime(root / 'etc/skel/.bashrc', (1, 1))
            result = subprocess.run(['sh', str(OVERRIDE_SCRIPT)], capture_output=True, text=True, check=True,
                                    env={**os.environ, 'OMARCHY_ETC_OVERRIDES': str(overrides),
                                         'OMARCHY_ETC_OVERRIDES_ROOT': str(root)})
            self.assertFalse((root / 'etc/os-release').is_symlink())
            self.assertEqual((root / 'etc/os-release').read_text(), 'NAME="Omarchy"\n')
            # Never written through the link into the other package's file.
            self.assertEqual((root / 'usr/lib/os-release').read_text(), 'NAME="Arch Linux ARM"\n')
            self.assertEqual((root / 'etc/skel/.bashrc').stat().st_mtime, 1)
            self.assertEqual(result.stdout, 'omarchy-a: /etc/os-release\n')


@unittest.skipUnless(shutil.which('bash'), 'bash is required')
class Install(unittest.TestCase):
    def test_first_install_clears_only_what_an_image_before_the_package_left(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            local = root / 'usr/local'
            (local / 'bin').mkdir(parents=True)
            (local / 'libexec').mkdir()
            (local / 'bin/omarchy-system').symlink_to('/home/tablet/.local/share/omarchy-ipad/bin/omarchy-system')
            (local / 'bin/mine').symlink_to('/opt/mine')
            (local / 'bin/omarchy-auto-brightness').write_text('old')
            (local / 'libexec/arch-ipad-login-session').write_text('old')
            (local / 'libexec/arch-ipad-scale-output').write_text('old')
            (root / 'arch-ipad-ui-manifest.json').write_text('{}')
            script = INSTALL.read_text().replace('/usr/local', str(local)).replace(
                '/arch-ipad-ui-manifest.json', str(root / 'arch-ipad-ui-manifest.json')).replace(
                '/run/systemd/system', str(root / 'no-systemd')).replace('/run/lock', str(root / 'no-run-lock'))
            path = root / 'package-install'
            path.write_text(script)
            subprocess.run(['bash', str(path), 'post-install', '1-1'], check=True)
            self.assertEqual(sorted(p.name for p in (local / 'bin').iterdir()), ['mine'])
            self.assertFalse((local / 'libexec').exists())
            self.assertFalse((root / 'arch-ipad-ui-manifest.json').exists())

    def run_hook(self, root, *argv, booted=True, chroot=False, systemctl_fails=False, psi=True, big_cores_done=False,
                 powerprofilesd_done=False, fstrim_done=False, warm_load_done=False, wifi_wake_done=True,
                 run_lock=False):
        """The hook with systemctl, systemd-detect-virt and pacman replaced; what systemctl was asked."""
        run = root / 'run-systemd'
        run.mkdir(exist_ok=True) if booted else shutil.rmtree(run, ignore_errors=True)
        bin_dir = root / 'bin'
        bin_dir.mkdir(exist_ok=True)
        calls = root / 'calls'
        calls.write_text('')
        (bin_dir / 'systemctl').write_text(
            f'#!/bin/sh\necho "$*" >> "{calls}"\nexit {1 if systemctl_fails else 0}\n')
        (bin_dir / 'systemd-detect-virt').write_text(f'#!/bin/sh\nexit {0 if chroot else 1}\n')
        # pacman's vercmp, for the versions these tests use.
        (bin_dir / 'vercmp').write_text(
            '#!/bin/sh\n[ "$1" = "$2" ] && { echo 0; exit; }\n'
            'first=$(printf \'%s\\n%s\\n\' "$1" "$2" | sort -V | head -n 1)\n'
            '[ "$first" = "$1" ] && echo -1 || echo 1\n')
        for tool in ('systemctl', 'systemd-detect-virt', 'vercmp'):
            (bin_dir / tool).chmod(0o755)
        ppd_stamp = root / 'powerprofilesd.enabled'
        if powerprofilesd_done:
            ppd_stamp.write_text('')
        else:
            ppd_stamp.unlink(missing_ok=True)
        stamp = root / 'big-cores.enabled'
        if big_cores_done:
            stamp.write_text('')
        else:
            stamp.unlink(missing_ok=True)
        fstrim_stamp = root / 'fstrim.enabled'
        if fstrim_done:
            fstrim_stamp.write_text('')
        else:
            fstrim_stamp.unlink(missing_ok=True)
        warm_load_stamp = root / 'warm-load.enabled'
        if warm_load_done:
            warm_load_stamp.write_text('')
        else:
            warm_load_stamp.unlink(missing_ok=True)
        (bin_dir / 'kexec').write_text('#!/bin/sh\nexit 0\n')
        (bin_dir / 'kexec').chmod(0o755)
        wifi_wake_stamp = root / 'wifi-wake.enabled'
        if wifi_wake_done:
            wifi_wake_stamp.write_text('')
        else:
            wifi_wake_stamp.unlink(missing_ok=True)
        psi_path = root / 'psi-memory'
        if psi:
            psi_path.write_text('some avg10=0.00\n')
        else:
            psi_path.unlink(missing_ok=True)
        script = INSTALL.read_text().replace('/run/systemd/system', str(run)).replace(
            '/var/lib/omarchy-greeter-theme', str(root / 'greeter-theme')).replace(
            '/usr/local', str(root / 'local')).replace(
            '/arch-ipad-ui-manifest.json', str(root / 'manifest.json')).replace(
            '/proc/pressure/memory', str(psi_path)).replace(
            '/var/lib/omarchy-a/big-cores.enabled', str(stamp)).replace(
            '/var/lib/omarchy-a/powerprofilesd.enabled', str(ppd_stamp)).replace(
            '/var/lib/omarchy-a/fstrim.enabled', str(fstrim_stamp)).replace(
            '/var/lib/omarchy-a/warm-load.enabled', str(warm_load_stamp)).replace(
            '/usr/bin/kexec', str(bin_dir / 'kexec')).replace(
            '/var/lib/omarchy-a/wifi-wake.enabled', str(wifi_wake_stamp)).replace(
            # The computer's own pacman.conf (an Arch one) would move it to edge.
            '/etc/pacman.conf', str(root / 'pacman.conf')).replace(
            # Passwordless sudo's marker, lock and grants: the computer's own are not touched.
            '/run/omarchy-sudo-passwordless-package-removing', str(root / 'passwordless-removing')).replace(
            '/run/lock', str(root / ('run-lock' if run_lock else 'no-run-lock'))).replace(
            '/etc/sudoers.d/', str(root / 'sudoers.d') + '/').replace(
            '/etc/tmpfiles.d/', str(root / 'tmpfiles.d') + '/')
        path = root / 'package-install'
        path.write_text(script)
        result = subprocess.run(['bash', str(path), *argv], capture_output=True, text=True, check=True,
                                env={**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}'})
        asked = calls.read_text().splitlines()
        self.memory_calls = [call for call in asked if call == 'daemon-reload' or self.of_memory(call)]
        return [call for call in asked if not self.of_memory(call)], result

    @staticmethod
    def of_memory(call):
        """systemd-oomd's rules, which have a test of their own."""
        return call.endswith(('is-active systemd-oomd.service', 'reload systemd-oomd.service'))

    def test_an_update_reads_the_memory_rules_before_the_reload_that_names_them(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'local/bin').mkdir(parents=True)
            self.run_hook(root, 'post-upgrade', '0.6.4-2', '0.6.4-1')
            self.assertEqual(self.memory_calls, [
                '--quiet is-active systemd-oomd.service', 'reload systemd-oomd.service', 'daemon-reload'])
            # systemd-oomd is off, or the board has no PSI.
            self.run_hook(root, 'post-upgrade', '0.6.4-2', '0.6.4-1', systemctl_fails=True)
            self.assertEqual(self.memory_calls, ['--quiet is-active systemd-oomd.service', 'daemon-reload'])
            self.run_hook(root, 'post-upgrade', '0.6.4-2', '0.6.4-1', booted=False)
            self.assertEqual(self.memory_calls, [])

    def test_an_update_restarts_the_running_power_daemon_only_on_a_running_system(self):
        # A logout restarts the session, not its system services: an old
        # omarchy-powerd's lock requests fail against the new shell (#101).
        restart = ['daemon-reload', '--no-block try-restart omarchy-powerd.service omarchy-powerprofilesd.service omarchy-nand-rootcheck.service']
        big_cores = ['enable --now omarchy-big-cores.service', 'enable --now fstrim.timer',
                     'enable --now orchard-warm-load.service']
        oomd = restart + ['enable --now systemd-oomd.service', 'enable omarchy-powerprofilesd.service'] + big_cores
        no_psi = restart + ['enable omarchy-powerprofilesd.service'] + big_cores
        for argv in (('post-install', '1-1'), ('post-upgrade', '0.4.11-1', '0.4.10-1')):
            with self.subTest(argv=argv), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / 'local/bin').mkdir(parents=True)
                self.assertEqual(self.run_hook(root, *argv)[0], oomd)
                self.assertEqual(self.run_hook(root, *argv, psi=False)[0], no_psi)
                self.assertEqual(self.run_hook(root, *argv, booted=False)[0], [])
                self.assertEqual(self.run_hook(root, *argv, chroot=True)[0], [])
                # A failed restart never fails the package's install.
                calls, result = self.run_hook(root, *argv, systemctl_fails=True)
                self.assertEqual(calls, oomd)
                self.assertIn('omarchy-powerd.service', result.stderr)

    def test_oomd_is_enabled_once_not_on_every_upgrade(self):
        # An owner who turned systemd-oomd off keeps it off across later upgrades.
        restart = ['daemon-reload', '--no-block try-restart omarchy-powerd.service omarchy-powerprofilesd.service omarchy-nand-rootcheck.service']
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'local/bin').mkdir(parents=True)
            kept = {'big_cores_done': True, 'powerprofilesd_done': True, 'fstrim_done': True, 'warm_load_done': True}
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.4.12-1', '0.4.11-1', **kept)[0], restart)
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.4.11-2', '0.4.11-1', **kept)[0], restart)

    def test_the_power_profiles_service_is_enabled_once_not_on_every_upgrade(self):
        # Tablets on any earlier release (0.5.0 too) get it enabled by the first
        # upgrade; an owner who turns it off afterwards keeps it off.
        restart = ['daemon-reload', '--no-block try-restart omarchy-powerd.service omarchy-powerprofilesd.service omarchy-nand-rootcheck.service']
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'local/bin').mkdir(parents=True)
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.5.1-1', '0.5.0-1', big_cores_done=True,
                                           fstrim_done=True, warm_load_done=True)[0],
                             restart + ['enable omarchy-powerprofilesd.service'])
            self.assertTrue((root / 'powerprofilesd.enabled').exists())
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.5.1-1', '0.5.0-1', big_cores_done=True,
                                           powerprofilesd_done=True, fstrim_done=True, warm_load_done=True)[0],
                             restart)

    def test_the_big_cores_service_is_enabled_once_not_on_every_upgrade(self):
        # Tablets from before omarchy-big-cores.service get it enabled by the
        # first upgrade; an owner who turns it off afterwards keeps it off.
        restart = ['daemon-reload', '--no-block try-restart omarchy-powerd.service omarchy-powerprofilesd.service omarchy-nand-rootcheck.service']
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'local/bin').mkdir(parents=True)
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.4.12-1', '0.4.11-1', powerprofilesd_done=True,
                                           fstrim_done=True, warm_load_done=True)[0],
                             restart + ['enable --now omarchy-big-cores.service'])
            self.assertTrue((root / 'big-cores.enabled').exists())
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.4.12-1', '0.4.11-1', big_cores_done=True,
                                           powerprofilesd_done=True, fstrim_done=True, warm_load_done=True)[0],
                             restart)

    def test_the_wifi_search_after_sleep_is_enabled_once_not_on_every_upgrade(self):
        restart = ['daemon-reload', '--no-block try-restart omarchy-powerd.service omarchy-powerprofilesd.service omarchy-nand-rootcheck.service']
        kept = {'big_cores_done': True, 'powerprofilesd_done': True, 'fstrim_done': True,
                'warm_load_done': True}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'local/bin').mkdir(parents=True)
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.6.5-1', '0.6.4-1', wifi_wake_done=False, **kept)[0],
                             restart + ['enable omarchy-wifi-wake.service'])
            self.assertTrue((root / 'wifi-wake.enabled').exists())
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.6.5-1', '0.6.4-1', **kept)[0], restart)

    def test_the_weekly_trim_is_enabled_once_not_on_every_upgrade(self):
        # Tablets installed before the image enabled fstrim.timer get it from
        # the first upgrade; an owner who turns it off afterwards keeps it off.
        restart = ['daemon-reload', '--no-block try-restart omarchy-powerd.service omarchy-powerprofilesd.service omarchy-nand-rootcheck.service']
        kept = {'big_cores_done': True, 'powerprofilesd_done': True, 'warm_load_done': True}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'local/bin').mkdir(parents=True)
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.6.1-1', '0.6.0-1', **kept)[0],
                             restart + ['enable --now fstrim.timer'])
            self.assertTrue((root / 'fstrim.enabled').exists())
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.6.1-1', '0.6.0-1', fstrim_done=True, **kept)[0],
                             restart)

    def test_the_warm_load_service_is_enabled_once_not_on_every_upgrade(self):
        # Tablets from before orchard-warm-load.service get it enabled by the
        # first upgrade; an owner who turns it off afterwards keeps it off.
        restart = ['daemon-reload', '--no-block try-restart omarchy-powerd.service omarchy-powerprofilesd.service omarchy-nand-rootcheck.service']
        kept = {'big_cores_done': True, 'powerprofilesd_done': True, 'fstrim_done': True}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'local/bin').mkdir(parents=True)
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.6.5-1', '0.6.4-1', **kept)[0],
                             restart + ['enable --now orchard-warm-load.service'])
            self.assertTrue((root / 'warm-load.enabled').exists())
            self.assertEqual(self.run_hook(root, 'post-upgrade', '0.6.5-1', '0.6.4-1', warm_load_done=True,
                                           **kept)[0], restart)

    @unittest.skipUnless(shutil.which('flock'), 'package-install takes the grant lock with util-linux flock')
    def test_an_update_lets_passwordless_sudo_grant_for_a_time_again(self):
        # The pacman hook revoked the timed grants and left its marker before
        # omarchy-a changed (#551); once the package is in place, a timed grant
        # can be had again without a restart. A permanent grant stays.
        kept = {'big_cores_done': True, 'powerprofilesd_done': True, 'fstrim_done': True, 'warm_load_done': True}
        for argv in (('post-install', '1-1'), ('post-upgrade', '0.6.4-1', '0.6.3-1')):
            with self.subTest(argv=argv), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / 'local/bin').mkdir(parents=True)
                (root / 'run-lock').mkdir()
                sudoers, tmpfiles = root / 'sudoers.d', root / 'tmpfiles.d'
                sudoers.mkdir()
                tmpfiles.mkdir()
                (sudoers / '99-omarchy-nopasswd-1000').write_text(
                    'tablet ALL=(ALL) NOTAFTER=20261223120000Z NOPASSWD: ALL\n')
                (sudoers / '99-omarchy-permanent-nopasswd-1000').write_text('tablet ALL=(ALL) NOPASSWD: ALL\n')
                (sudoers / '90-tablet').write_text('tablet ALL=(ALL:ALL) ALL\n')
                marker = root / 'passwordless-removing'
                marker.write_text('')
                # Without its boot cleanup no timed grant may be had: the marker stays.
                _, result = self.run_hook(root, *argv, run_lock=True, **kept)
                self.assertTrue(marker.exists())
                self.assertIn('timed passwordless sudo stays off', result.stderr)
                self.assertFalse((sudoers / '99-omarchy-nopasswd-1000').exists())
                (tmpfiles / 'omarchy-nopasswd-sudo.conf').write_text('r! /etc/sudoers.d/99-omarchy-nopasswd-*\n')
                _, result = self.run_hook(root, *argv, run_lock=True, **kept)
                self.assertFalse(marker.exists())
                self.assertNotIn('passwordless', result.stderr)
                self.assertEqual(sorted(p.name for p in sudoers.iterdir()),
                                 ['90-tablet', '99-omarchy-permanent-nopasswd-1000'])

    def test_an_image_build_has_no_passwordless_sudo_marker_to_clear(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'local/bin').mkdir(parents=True)
            _, result = self.run_hook(root, 'post-install', '1-1', booted=False)
            self.assertNotIn('passwordless', result.stderr)
            self.assertFalse((root / 'passwordless-removing').exists())

    def test_the_restarted_services_are_the_long_running_ones_the_package_ships(self):
        units = PROJECT / 'system/overlay/usr/lib/systemd/system'
        restarted = re.search(r'^SERVICES=\((.*)\)$', INSTALL.read_text(), re.M).group(1).split()
        # Cutting the link an update may run over: never restarted.
        kept = {'orchard-ssh.service', 'orchard-usb-network.service'}
        # Started before each sleep, ends by itself after the wake: the next one runs the new code.
        kept.add('omarchy-wifi-wake.service')
        for unit in sorted(units.glob('*.service')):
            with self.subTest(unit=unit.name):
                oneshot = 'Type=oneshot' in unit.read_text()
                self.assertEqual(unit.name in restarted, not oneshot and unit.name not in kept)


class Audit(unittest.TestCase):
    ENTRIES = {
        'usr/share/omarchy/bin/omarchy-update': {'type': 'file', 'mode': 0o755, 'uid': 0, 'gid': 0,
                                                 'sha256': hashlib.sha256(b'update').hexdigest()},
        'usr/bin/omarchy-update': {'type': 'link', 'mode': 0o777, 'uid': 0, 'gid': 0,
                                   'link': '/usr/share/omarchy/bin/omarchy-update'},
        'usr/share/omarchy': {'type': 'dir', 'mode': 0o755, 'uid': 0, 'gid': 0},
        'usr/share/omarchy/etc-overrides/etc/os-release': {'type': 'file', 'mode': 0o644, 'uid': 0, 'gid': 0,
                                                           'sha256': hashlib.sha256(b'omarchy').hexdigest()},
        'usr/share/omarchy/migrations/1.sh': {'type': 'file', 'mode': 0o644, 'uid': 0, 'gid': 0,
                                              'sha256': hashlib.sha256(b'').hexdigest()},
        'etc/skel/.local/state/omarchy/migrations/1.sh': {'type': 'file', 'mode': 0o644, 'uid': 0, 'gid': 0,
                                                          'sha256': hashlib.sha256(b'').hexdigest()},
    }

    def root(self):
        hashes = {name: entry['sha256'] for name, entry in self.ENTRIES.items() if entry['type'] == 'file'}
        hashes['etc/os-release'] = hashlib.sha256(b'omarchy').hexdigest()
        hashes['home/tablet/.local/state/omarchy/migrations/1.sh'] = hashlib.sha256(b'').hexdigest()
        modes = {name: entry['mode'] for name, entry in self.ENTRIES.items()}
        owners = dict.fromkeys(self.ENTRIES, 0)
        links = {'usr/bin/omarchy-update': (True, '/usr/share/omarchy/bin/omarchy-update')}
        return hashes, links, modes, owners, {'usr/share/omarchy'}

    def test_a_root_as_pacman_installed_the_package_passes(self):
        hashes, links, modes, owners, directories = self.root()
        audit.verify_package(self.ENTRIES, hashes, links, modes, owners, directories)
        audit.verify_package_setup(self.ENTRIES, hashes, set())

    def test_a_first_login_migration_is_the_one_left_unmarked(self):
        hashes = self.root()[0]
        entries = dict(self.ENTRIES)
        entries['usr/share/omarchy/migrations/2.sh'] = entries['usr/share/omarchy/migrations/1.sh']
        # Unmarked without saying it is first-login setup: the build of #550 failed so.
        with self.assertRaises(ValueError):
            audit.verify_package_setup(entries, hashes, set())
        audit.verify_package_setup(entries, hashes, {'2.sh'})
        # One that says so but is marked done, or that the package does not ship, is no first-login setup.
        with self.assertRaises(ValueError):
            audit.verify_package_setup(self.ENTRIES, hashes, {'1.sh'})
        with self.assertRaises(ValueError):
            audit.verify_package_setup(self.ENTRIES, hashes, {'3.sh'})

    def test_a_migration_says_it_is_first_login_setup_with_a_line_of_its_own(self):
        self.assertTrue(audit.runs_at_first_login(b'echo "x"\n\n# omarchy:first-login=true\nmise reshim\n'))
        for script in (b'echo "x"\n', b'# omarchy:first-login=false\n', b'echo "# omarchy:first-login=true"\n'):
            with self.subTest(script=script):
                self.assertFalse(audit.runs_at_first_login(script))

    def test_changed_files_links_modes_and_a_missing_install_step_fail(self):
        for change in ('content', 'link', 'mode', 'owner', 'override', 'marker'):
            with self.subTest(change=change):
                hashes, links, modes, owners, directories = self.root()
                name = 'usr/share/omarchy/bin/omarchy-update'
                if change == 'content':
                    hashes[name] = 'changed'
                elif change == 'link':
                    links['usr/bin/omarchy-update'] = (True, '/home/tablet/.local/share/omarchy-ipad/bin/x')
                elif change == 'mode':
                    modes[name] = 0o644
                elif change == 'owner':
                    owners[name] = 1000
                elif change == 'override':
                    hashes['etc/os-release'] = 'arch'
                else:
                    del hashes['home/tablet/.local/state/omarchy/migrations/1.sh']
                with self.assertRaises(ValueError):
                    audit.verify_package(self.ENTRIES, hashes, links, modes, owners, directories)
                    audit.verify_package_setup(self.ENTRIES, hashes, set())

    def test_the_compiled_helpers_are_of_the_roots_architecture(self):
        self.assertEqual(set(audit.HELPERS), {'usr/libexec/xr-hapticsd', 'usr/libexec/omarchy-shell-ipc', 'usr/libexec/omarchy-wtype',
                                              'usr/libexec/omarchy-powerd',
                                              'usr/libexec/omarchy-powerprofilesd',
                                              'usr/bin/powerprofilesctl',
                                              'usr/libexec/omarchy-bluetooth-pair',
                                              'usr/libexec/omarchy-mute-switch',
                                              'usr/libexec/omarchy-powerctl',
                                              'usr/share/omarchy/bin/omarchy-keyboard',
                                              'usr/libexec/arch-ipad-rotate-output',
                                              'usr/libexec/arch-ipad-auto-brightness',
                                              'usr/libexec/omarchy-nightlight',
                                              'usr/libexec/omarchy-desktop-ready',
                                              'usr/share/omarchy/bin/omarchy-rotation-lock',
                                              'usr/share/omarchy/bin/omarchy-launcher-recent-files',
                                              'usr/libexec/omarchy-render-labwc-theme',
                                              'usr/libexec/omarchy-render-labwc-buttons',
                                              'usr/share/omarchy/trials/wvkbd-mobintl-v0.20-font18-special15-state'})
        from release.architecture import check_elf
        check_elf(elf('aarch64'), 'aarch64')
        with self.assertRaises(ValueError):
            check_elf(elf('aarch64'), 'armv7h')

    def test_the_package_mtree_is_read_whole(self):
        mtree = ('#mtree\n/set type=file uid=0 gid=0 mode=644\n'
                 './.PKGINFO time=1 size=10 sha256digest=' + 'a' * 64 + '\n'
                 './usr type=dir mode=755\n'
                 './usr/bin/omarchy-update type=link mode=777 link=/usr/share/omarchy/bin/omarchy-update\n'
                 './usr/share/omarchy/bin/omarchy-update mode=755 size=6 sha256digest=' + 'b' * 64 + '\n')
        from release.package_permissions import parse_mtree
        entries = dict(parse_mtree(mtree, every=True))
        self.assertNotIn('.PKGINFO', entries)
        self.assertEqual(entries['usr']['type'], 'dir')
        self.assertEqual(entries['usr/bin/omarchy-update']['link'], '/usr/share/omarchy/bin/omarchy-update')
        self.assertEqual(entries['usr/share/omarchy/bin/omarchy-update'], {
            'uid': 0, 'gid': 0, 'mode': 0o755, 'type': 'file', 'sha256': 'b' * 64})
        # Without EVERY only privileged entries, as before.
        self.assertEqual(list(parse_mtree(mtree)), [])


if __name__ == '__main__':
    unittest.main()
