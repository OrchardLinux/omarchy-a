"""Low-RAM memory hygiene: THP off, /tmp cap, glibc arenas, AT-SPI off, gpg-agent reap."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MemoryHygiene(unittest.TestCase):
    def test_thp_disabled_in_tmpfiles(self):
        text = (ROOT / 'system/overlay/usr/lib/tmpfiles.d/omarchy-a-memory.conf').read_text(encoding='utf-8')
        self.assertIn('w- /sys/kernel/mm/transparent_hugepage/enabled - - - - never', text)
        self.assertIn('w- /sys/kernel/mm/transparent_hugepage/defrag - - - - never', text)

    def test_tmp_mount_size_capped(self):
        text = (ROOT / 'system/overlay/usr/lib/systemd/system/tmp.mount.d/90-omarchy-a-memory.conf').read_text(
            encoding='utf-8'
        )
        self.assertIn('[Mount]', text)
        self.assertIn('Options=size=15%%', text)

    def test_pacman_init_reaps_gpg_agent(self):
        text = (ROOT / 'system/overlay/usr/lib/systemd/system/omarchy-pacman-init.service').read_text(encoding='utf-8')
        self.assertIn('ExecStartPost=-/usr/bin/gpgconf --homedir /etc/pacman.d/gnupg --kill gpg-agent', text)

    def test_login_session_exports_and_imports_memory_env(self):
        text = (ROOT / 'desktop/configuration/login-session').read_text(encoding='utf-8')
        self.assertIn('export NO_AT_BRIDGE=1', text)
        self.assertIn('export MALLOC_ARENA_MAX=2 MALLOC_TRIM_THRESHOLD_=65536', text)
        self.assertIn('NO_AT_BRIDGE MALLOC_ARENA_MAX MALLOC_TRIM_THRESHOLD_', text)


if __name__ == '__main__':
    unittest.main()
