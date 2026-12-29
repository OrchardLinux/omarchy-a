"""Stereo reaches all four speakers: every kind of client upmixes, and the iPad Pro 2's routing does not."""
from pathlib import Path
import re
import unittest

PROJECT = Path(__file__).resolve().parents[1]
PIPEWIRE = PROJECT / 'system/overlay/etc/pipewire'
ROUTING = PROJECT / 'desktop/configuration/j120-speakers.conf'


def settings(path):
    """The key = value lines of the file's stream.properties block, without comments."""
    code = '\n'.join(line.split('#', 1)[0] for line in path.read_text().splitlines())
    body = re.fullmatch(r'\s*stream\.properties = \{(.*)\}\s*', code, re.S).group(1)
    return dict(re.findall(r'^\s*(\S+) = (\S+)\s*$', body, re.M))


class SpeakerUpmix(unittest.TestCase):
    def test_native_and_pulseaudio_clients_copy_stereo_to_the_rear_pair(self):
        for daemon in ('client', 'pipewire-pulse'):
            with self.subTest(daemon=daemon):
                self.assertEqual(settings(PIPEWIRE / f'{daemon}.conf.d/61-omarchy-a-upmix.conf'),
                                 {'channelmix.upmix': 'true', 'channelmix.upmix-method': 'simple'})

    def test_the_ipad_pro_2_routing_still_maps_its_own_channels(self):
        self.assertIn('stream.dont-remix = true', ROUTING.read_text())


if __name__ == '__main__':
    unittest.main()
