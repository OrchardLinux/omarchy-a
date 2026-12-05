"""systemd-oomd is enabled on kernels that have PSI, with vendor drop-ins."""
from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parents[1]
OVERLAY = PROJECT / 'system/overlay/usr/lib/systemd/system'
ASSEMBLE = PROJECT / 'system/assemble-rootfs'
INSTALL = PROJECT / 'system/overlay/usr/lib/omarchy-a/package-install'
SLICE = OVERLAY / '-.slice.d/10-omarchy-a-oomd.conf'
USER = OVERLAY / 'user@.service.d/10-omarchy-a-oomd.conf'
PSI = OVERLAY / 'systemd-oomd.service.d/10-omarchy-a-psi.conf'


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

    def test_oomd_stays_idle_without_psi(self):
        text = PSI.read_text()
        self.assertIn('[Unit]', text)
        self.assertIn('ConditionPathExists=/proc/pressure/memory', text)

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


if __name__ == '__main__':
    unittest.main()
