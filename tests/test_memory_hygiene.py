"""Low-RAM memory hygiene: THP off, glibc arenas, gpg-agent reap, wallpaper decode."""
from pathlib import Path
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

    def test_wallpaper_decoded_once_and_smaller_on_1gb(self):
        # Desktop, lock and preload share one decode only if all take the size from Wallpaper.
        shell = ROOT / 'desktop/shell/shell'
        wallpaper = (shell / 'Commons/Wallpaper.qml').read_text(encoding='utf-8')
        self.assertIn('if (tablet) width = height = Math.max(width, height)', wallpaper)
        self.assertIn('Quickshell.env("OMARCHY_WALLPAPER_SCALE")', wallpaper)
        for name in ('plugins/background/Background.qml', 'plugins/lock/LockView.qml', 'plugins/lock/Service.qml'):
            self.assertIn('Wallpaper.decodeSize(', (shell / name).read_text(encoding='utf-8'), name)
        launcher = (ROOT / 'desktop/shell/bin/omarchy-launch-shell').read_text(encoding='utf-8')
        self.assertIn('mem_kb < 1536 * 1024', launcher)
        self.assertIn('export OMARCHY_WALLPAPER_SCALE=0.5', launcher)


if __name__ == '__main__':
    unittest.main()
