from pathlib import Path
import re
import unittest

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell'


class NotificationSheetTests(unittest.TestCase):
    def test_the_sheet_slides_without_an_animation_texture(self):
        center = (SHELL / 'notificationcenter/NotificationCenter.qml').read_text()
        sheet = center.split('id: sheet', 1)[1].split('Flickable {', 1)[0]
        self.assertNotIn('layer.enabled', sheet)

    def test_the_weather_is_built_between_frames(self):
        shell = (SHELL / 'shell.qml').read_text()
        loader = shell.split('id: weatherLoader', 1)[1].split('sourceComponent:', 1)[0]
        self.assertRegex(loader, r'requested: notificationCenterLoader\.mapped\n')
        self.assertIn('asynchronous: true', loader)
        self.assertIn('keepAlive: true', loader)


if __name__ == '__main__':
    unittest.main()
