import unittest
from pathlib import Path

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell'


class ControlCenterSignIn(unittest.TestCase):
    def test_sign_in_closes_the_control_center(self):
        # The sign-in window opens under the control center, so a page that
        # opens it closes the whole control center, not only itself.
        # The pages' host (the control center builds them on demand).
        host = (SHELL / 'controlcenter/ControlCenterModules.qml').read_text()
        self.assertIn('function dismiss() { if (root.center) root.center.close() }', host)
        network = (SHELL / 'plugins/panels/network/Panel.qml').read_text()
        start = network.index('  function openCaptivePortal() {\n')
        body = network[start:network.index('\n  }\n', start)]
        self.assertIn('root.host.dismiss()', body)
        self.assertIn('typeof root.host.dismiss === "function"', body)


if __name__ == '__main__':
    unittest.main()
