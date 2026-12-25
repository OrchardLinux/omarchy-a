"""The four-speaker routing follows the screen: which slot gets left and which right at each transform,
on a panel driven portrait (the iPad Pro 2) and on one driven landscape (the 2018 iPad Pros)."""
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'desktop/configuration/j120-speaker-map'


def load():
    loader = SourceFileLoader('speaker_map', str(SCRIPT))
    module = module_from_spec(spec_from_loader('speaker_map', loader))
    loader.exec_module(module)
    return module


MAP = load()


class SlotChannels(unittest.TestCase):
    def test_a_portrait_panel_keeps_its_table(self):
        for transform, channels in MAP.SLOT_CHANNELS.items():
            with self.subTest(transform=transform):
                self.assertEqual(MAP.slot_channels(transform, False), channels)

    def test_a_landscape_panel_is_upright_at_90(self):
        # Slots: connector left, connector right, camera left, camera right, as seen upright.
        self.assertEqual(MAP.slot_channels('90', True), ('L', 'R', 'L', 'R'))

    def test_a_landscape_panel_with_the_connector_on_the_left_plays_left_there(self):
        # Heard on a J317 at transform 180.
        self.assertEqual(MAP.slot_channels('180', True), ('L', 'L', 'R', 'R'))

    def test_a_landscape_panel_unturned_has_the_connector_on_the_right(self):
        self.assertEqual(MAP.slot_channels('normal', True), ('R', 'R', 'L', 'L'))
        self.assertEqual(MAP.slot_channels('270', True), ('R', 'L', 'R', 'L'))

    def test_an_unknown_transform_is_refused_on_either_panel(self):
        for landscape in (False, True):
            with self.assertRaises(ValueError):
                MAP.slot_channels('flipped', landscape)


class PanelMode(unittest.TestCase):
    def drm(self, connectors):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for name, modes in connectors.items():
            (Path(directory.name) / name).mkdir()
            if modes is not None:
                (Path(directory.name) / name / 'modes').write_text(modes)
        return Path(directory.name)

    def test_the_internal_panels_first_mode_decides(self):
        self.assertTrue(MAP.panel_is_landscape(self.drm({'card1-eDP-1': '2388x1668\n'})))
        self.assertFalse(MAP.panel_is_landscape(self.drm({'card0-DSI-1': '2048x2732\n'})))

    def test_an_external_display_does_not_count(self):
        self.assertFalse(MAP.panel_is_landscape(self.drm({'card0-HDMI-A-1': '1920x1080\n',
                                                          'card0-DSI-1': '1668x2224\n'})))

    def test_no_panel_or_no_mode_is_portrait(self):
        self.assertFalse(MAP.panel_is_landscape(self.drm({})))
        self.assertFalse(MAP.panel_is_landscape(self.drm({'card1-eDP-1': ''})))
        self.assertFalse(MAP.panel_is_landscape(self.drm({'card1-eDP-1': None})))


if __name__ == '__main__':
    unittest.main()
