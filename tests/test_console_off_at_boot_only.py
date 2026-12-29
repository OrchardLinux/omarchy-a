"""The console picture is turned off at boot, not by the installer's package hook.

pacman's 21-systemd-tmpfiles.hook runs `systemd-tmpfiles --create` in the kernel
the first session uses. A display driver loaded after that registered no
framebuffer, so the kernel changed the console at every sleep and Labwc lost its
output, and with it the scale. "!" limits the line to `--boot`.
"""
from pathlib import Path
import unittest

CONF = Path(__file__).resolve().parents[1] / 'system/overlay/usr/lib/tmpfiles.d/omarchy-handover.conf'


class ConsoleOffAtBootOnly(unittest.TestCase):
    def test_the_running_kernel_is_changed_only_at_boot(self):
        lines = [line.split() for line in CONF.read_text().splitlines() if '/fbdev_emulation' in line]
        self.assertEqual([line[0] for line in lines], ['w!'])


if __name__ == '__main__':
    unittest.main()
