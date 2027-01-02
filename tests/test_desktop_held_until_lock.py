"""Nothing of the desktop is seen before the start lock holds (Commons/Startup.qml).

The session starts locked (OMARCHY_START_LOCKED), but the shell mapped Home,
the dock and the bar as soon as they loaded, before its lock was taken. Labwc's
startup cover hid them only for a bounded time (6 s, 60 s over the boot splash)
and a shell started again in a running session has no cover: on a slow device
Home showed before the PIN. The desktop's windows now stay unmapped until the
compositor confirms the lock, or the session starts without one.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / 'desktop/shell/shell'
STARTUP = SHELL / 'Commons/Startup.qml'
SERVICE = SHELL / 'plugins/lock/Service.qml'

# The windows the desktop maps on its own or on request, and the binding that
# holds each one (file, the window's visible: line).
HELD = {
    'plugins/home/Home.qml': 'visible: !Startup.desktopHeld',
    'plugins/dock/DockWindow.qml': 'visible: !Startup.desktopHeld',
    'plugins/bar/Bar.qml': 'visible: !root.barHidden && (cutoutWaitOver || !cutoutPending) && !Startup.desktopHeld',
    'plugins/notifications/Service.qml': 'visible: hasSomethingToShow && !centerOpen && !Startup.desktopHeld',
    'plugins/polkit/PolkitAgent.qml': 'visible: root.dialogVisible && !Startup.desktopHeld',
    'Ui/OverlayWindow.qml': '&& !Commons.Startup.desktopHeld',
    'Ui/KeyboardPanel.qml': '&& !Startup.desktopHeld',
    'Ui/SpeedTestOverlay.qml': 'visible: open && !Startup.desktopHeld',
    'settings/SettingsWindow.qml': 'visible: host.opened && !Commons.Startup.desktopHeld',
}


def body(text, start):
    """The braced block that follows START."""
    i = text.index('{', text.index(start))
    depth = 0
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise AssertionError(start)


class DesktopHeldUntilTheLockHolds(unittest.TestCase):
    def setUp(self):
        self.service = SERVICE.read_text()

    def test_held_only_in_a_session_that_starts_locked(self):
        self.assertIn('property bool desktopHeld: Quickshell.env("OMARCHY_START_LOCKED") === "1"',
                      STARTUP.read_text())

    def test_every_desktop_window_waits_for_it(self):
        for path, binding in HELD.items():
            with self.subTest(path=path):
                self.assertIn(binding, (SHELL / path).read_text())

    def test_the_wallpaper_is_not_held(self):
        # The lock draws the same wallpaper, and Labwc's cover waits for the
        # background layer: holding it would only keep the splash up longer.
        # Where Home draws the wallpaper, Home is that layer and is held.
        self.assertNotIn('desktopHeld', (SHELL / 'plugins/background/Background.qml').read_text())

    def test_released_when_the_compositor_confirms_the_lock(self):
        handler = body(self.service, 'onSecureStateChanged:')
        secure = body(handler, 'if (secure)')
        self.assertIn('Startup.desktopHeld = false', secure)

    def test_released_when_the_session_starts_without_a_lock(self):
        take = body(self.service, 'function takeStartLock(')
        pinless = body(take, 'if (!root.requirePin)')
        self.assertIn('Startup.desktopHeld = false', pinless)
        # A reload of a shell that took the start lock earlier (and was
        # unlocked since: reloads wait for the unlock).
        reload = body(take, 'if (taken === String(Quickshell.processId))')
        self.assertIn('Startup.desktopHeld = false', reload)

    def test_never_released_by_asking_for_the_lock_alone(self):
        # A requested lock is not one the compositor holds: until "secure" the
        # desktop could still be seen.
        for name in ('function beginLock(', 'function requestSessionLock(', 'function queueSessionLock('):
            with self.subTest(name=name):
                self.assertNotIn('desktopHeld', body(self.service, name))
        releases = re.findall(r'Startup\.desktopHeld = false', self.service)
        self.assertEqual(len(releases), 3)


if __name__ == '__main__':
    unittest.main()
