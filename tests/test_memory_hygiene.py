"""Low-RAM memory hygiene: THP off, glibc arenas, gpg-agent reap, wallpaper decode."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MemoryHygiene(unittest.TestCase):
    def test_thp_disabled_in_tmpfiles(self):
        text = (ROOT / 'system/overlay/usr/lib/tmpfiles.d/omarchy-a-memory.conf').read_text(encoding='utf-8')
        self.assertIn('w- /sys/kernel/mm/transparent_hugepage/enabled - - - - never', text)
        self.assertIn('w- /sys/kernel/mm/transparent_hugepage/defrag - - - - never', text)

    def test_pacman_init_reaps_gpg_agent(self):
        text = (ROOT / 'system/overlay/usr/lib/systemd/system/omarchy-pacman-init.service').read_text(encoding='utf-8')
        self.assertIn('ExecStartPost=-/usr/bin/gpgconf --homedir /etc/pacman.d/gnupg --kill gpg-agent', text)

    def test_login_session_exports_and_imports_memory_env(self):
        text = (ROOT / 'desktop/configuration/login-session').read_text(encoding='utf-8')
        self.assertIn('export MALLOC_ARENA_MAX=2 MALLOC_TRIM_THRESHOLD_=65536', text)
        self.assertIn('MALLOC_ARENA_MAX MALLOC_TRIM_THRESHOLD_', text)

    def test_wallpaper_decoded_once_from_screen_sized_copy(self):
        # Desktop and lock share one decode only if both take the size and the
        # file (the screen-sized copy) from Wallpaper.
        shell = ROOT / 'desktop/shell/shell'
        wallpaper = (shell / 'Commons/Wallpaper.qml').read_text(encoding='utf-8')
        self.assertIn('if (tablet) width = height = Math.max(width, height)', wallpaper)
        self.assertIn('"/Commons/wallpaper-copy.sh"', wallpaper)
        self.assertIn('known[path] = copy || path', wallpaper)
        for name in ('plugins/background/Background.qml', 'plugins/lock/LockView.qml'):
            text = (shell / name).read_text(encoding='utf-8')
            self.assertIn('Wallpaper.decodeSize(', text, name)
            self.assertIn('Wallpaper.display(', text, name)
            self.assertIn('grabbed: ', text, name)
        # The lock's copy is looked up before it locks: a lookup begun with the
        # lock leaves its first frame without a wallpaper.
        service = (shell / 'plugins/lock/Service.qml').read_text(encoding='utf-8')
        self.assertIn('Wallpaper.display(lockWallpaperPath)', service)
        launcher = (ROOT / 'desktop/shell/bin/omarchy-launch-shell').read_text(encoding='utf-8')
        self.assertNotIn('OMARCHY_WALLPAPER_SCALE', launcher)


class WallpaperCopy(unittest.TestCase):
    """Commons/wallpaper-copy.sh, with libvips mocked: one cached copy per image and box."""
    SCRIPT = ROOT / 'desktop/shell/shell/Commons/wallpaper-copy.sh'

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        bin_dir = self.tmp / 'bin'
        bin_dir.mkdir()
        # GNU stat, sha256sum and realpath, as on the tablet; a Mac has them g-prefixed.
        for tool in ('stat', 'sha256sum', 'realpath'):
            gnu = shutil.which('g' + tool)
            if gnu:
                (bin_dir / tool).symlink_to(gnu)
        self.log = self.tmp / 'vips.log'
        (bin_dir / 'vipsheader').write_text(
            '#!/bin/bash\ncase $2 in width) echo 6688;; height) echo 3764;; bands) echo 3;; esac\n')
        (bin_dir / 'vips').write_text(
            '#!/bin/bash\necho "$@" >> "$VIPS_LOG"\nout=${3%%[*}\necho jpeg > "$out"\n')
        for tool in ('vips', 'vipsheader'):
            (bin_dir / tool).chmod(0o755)
        self.env = dict(os.environ, PATH=f'{bin_dir}:{os.environ["PATH"]}',
                        XDG_CACHE_HOME=str(self.tmp / 'cache'), VIPS_LOG=str(self.log))
        self.image = self.tmp / 'wallpaper.webp'
        self.image.write_bytes(b'webp')
        probe = subprocess.run(['stat', '-Lc', '%s', str(self.image)], env=self.env, capture_output=True, text=True)
        if probe.returncode != 0:
            self.skipTest('needs GNU stat')

    def copy(self, *args):
        run = subprocess.run(['bash', str(self.SCRIPT), str(self.image), *args],
                             env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        return run.stdout.strip()

    def test_square_copy_made_once_in_cache(self):
        first = self.copy('2048', '2048', 'crop')
        self.assertTrue(first.startswith(str(self.tmp / 'cache/omarchy/wallpaper/')), first)
        self.assertTrue(first.endswith('.jpg'))
        self.assertEqual(Path(first).read_text(), 'jpeg\n')
        self.assertIn('thumbnail', self.log.read_text())
        self.assertIn('2048 --height 2048 --crop centre', self.log.read_text())
        self.assertEqual(self.copy('2048', '2048', 'crop'), first)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def add_encoder(self, driver):
        """The texture encoder, and a render node of DRIVER."""
        encoder = self.tmp / 'bin/omarchy-wallpaper-etc2'
        encoder.write_text('#!/bin/bash\nread -r picture\necho "ktx of $picture"\n')
        encoder.chmod(0o755)
        (self.tmp / 'bin/vips').write_text('#!/bin/bash\necho "$@" >> "$VIPS_LOG"\n'
                                           'if [[ $3 == .ppm ]]; then echo ppm; else echo jpeg > "${3%%[*}"; fi\n')
        device = self.tmp / 'drm/renderD128/device'
        device.mkdir(parents=True)
        (self.tmp / 'drivers' / driver).mkdir(parents=True)
        (device / 'driver').symlink_to(self.tmp / 'drivers' / driver)
        self.env['OMARCHY_PATH'] = str(self.tmp)
        self.env['OMARCHY_DRM_ROOT'] = str(self.tmp / 'drm')
        self.env.pop('QT_QUICK_BACKEND', None)

    def test_tablet_copy_is_a_compressed_texture(self):
        self.add_encoder('powervr')
        texture = self.copy('2048', '2048', 'crop')
        self.assertTrue(texture.endswith('.ktx'), texture)
        self.assertEqual(Path(texture).read_text(), 'ktx of ppm\n')
        self.assertIn('2048 --height 2048 --crop centre', self.log.read_text())
        # Not where the whole picture is kept, and not for Qt's software renderer.
        self.assertTrue(self.copy('2048', '2048').endswith('.jpg'))
        self.env['QT_QUICK_BACKEND'] = 'software'
        self.assertTrue(self.copy('2048', '2048', 'crop').endswith('.jpg'))

    def test_gpu_without_etc2_keeps_the_jpeg(self):
        for driver in ('apple-sgx', 'lima'):
            with self.subTest(driver):
                shutil.rmtree(self.tmp / 'drm', ignore_errors=True)
                self.add_encoder(driver)
                self.assertTrue(self.copy('2048', '2048', 'crop').endswith('.jpg'))

    def test_encoder_failing_falls_back_to_original(self):
        self.add_encoder('powervr')
        (self.tmp / 'bin/omarchy-wallpaper-etc2').write_text('#!/bin/bash\nexit 1\n')
        self.assertEqual(self.copy('2048', '2048', 'crop'), str(self.image))

    def test_new_file_or_box_makes_new_copy_and_portrait_box_covers_height(self):
        first = self.copy('2048', '2048', 'crop')
        tall = self.copy('1080', '1920')
        self.assertNotEqual(tall, first)
        self.assertIn('1000000 --height 1920', self.log.read_text().splitlines()[-1])
        self.image.write_bytes(b'webp, changed')
        self.assertNotEqual(self.copy('2048', '2048', 'crop'), first)

    def test_falls_back_to_original(self):
        # Smaller than the box, a bad box, or libvips failing: the original.
        self.assertEqual(self.copy('8000', '8000'), str(self.image))
        self.assertEqual(self.copy('x', '10'), str(self.image))
        (self.tmp / 'bin/vips').write_text('#!/bin/bash\nexit 1\n')
        self.assertEqual(self.copy('1024', '1024', 'crop'), str(self.image))


if __name__ == '__main__':
    unittest.main()
