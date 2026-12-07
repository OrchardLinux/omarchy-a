"""systemd waits long enough for slow storage at boot, on every board."""
from pathlib import Path
import configparser
import unittest

PROJECT = Path(__file__).resolve().parents[1]
DROP_IN = PROJECT / 'system/overlay/usr/lib/systemd/system.conf.d/10-omarchy-a-device-timeout.conf'
SYSTEMD = PROJECT / 'system/overlay/usr/lib/systemd/system'


def seconds(value):
    return int(value.removesuffix('s'))


class DeviceTimeout(unittest.TestCase):
    def test_device_jobs_outlast_a_storage_garbage_collection(self):
        # The iPad mini 2's storage firmware paused for 103 s; the default 90 s
        # timeout dropped /boot and the zram swap until the next boot.
        config = configparser.ConfigParser()
        config.read_string(DROP_IN.read_text())
        self.assertGreaterEqual(seconds(config['Manager']['DefaultDeviceTimeoutSec']), 150)

    def test_one_setting_and_no_retry_machinery(self):
        # Waiting long enough is the fix: no timer or helper that starts the
        # units again later, and nothing in the package hook.
        self.assertFalse(list(SYSTEMD.glob('omarchy-late-boot-device-retry.*')))
        self.assertFalse((PROJECT / 'system/overlay/usr/libexec/omarchy-late-boot-device-retry').exists())


if __name__ == '__main__':
    unittest.main()
