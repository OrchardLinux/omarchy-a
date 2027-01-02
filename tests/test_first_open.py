from pathlib import Path
import re
import unittest

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell'


class NotificationSheetTests(unittest.TestCase):
    def test_the_sheet_slides_without_an_animation_texture(self):
        center = (SHELL / 'notificationcenter/NotificationCenter.qml').read_text()
        sheet = center.split('id: sheet', 1)[1].split('Flickable {', 1)[0]
        self.assertNotIn('layer.enabled', sheet)

    def test_the_control_center_card_slides_without_an_animation_texture(self):
        center = (SHELL / 'controlcenter/ControlCenter.qml').read_text()
        card = center.split('id: card', 1)[1].split('readonly property real mainHeight:', 1)[0]
        self.assertNotIn('layer.enabled', card)

    def test_the_weather_is_built_between_frames(self):
        shell = (SHELL / 'shell.qml').read_text()
        loader = shell.split('id: weatherLoader', 1)[1].split('sourceComponent:', 1)[0]
        self.assertRegex(loader, r'requested: notificationCenterLoader\.mapped\n')
        self.assertIn('asynchronous: true', loader)
        self.assertIn('keepAlive: true', loader)


class ClosingCenterTests(unittest.TestCase):
    def test_a_closing_center_lets_touches_through(self):
        for center, area in (('controlcenter/ControlCenter.qml', 'popupInputArea'),
                             ('notificationcenter/NotificationCenter.qml', 'belowBar')):
            with self.subTest(center):
                window = (SHELL / center).read_text().split('id: panel', 1)[1]
                self.assertIn('takesTouch: root.opened || root.pulling\n', window)
                shape = window.split('id: ' + area, 1)[1].split('}', 1)[0]
                self.assertRegex(shape, r'height: panel\.takesTouch \? .* : 0\n')
        # A tablet's control center takes the whole screen, but only while open.
        control = (SHELL / 'controlcenter/ControlCenter.qml').read_text()
        self.assertIn('mask: root.popupStyle || root.phone || !takesTouch ? popupInput : null', control)


if __name__ == '__main__':
    unittest.main()
