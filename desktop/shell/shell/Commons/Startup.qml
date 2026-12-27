pragma Singleton

import QtQuick
import Quickshell

// Give the first frame priority. If the startup lock is being drawn, its
// service releases the timer once the compositor can show the PIN screen.
Timer {
  property bool ready: false
  property bool drawingLock: false
  // Orchard: a session that starts locked (OMARCHY_START_LOCKED) maps none of
  // the desktop's windows (Home, the dock, the bar, notifications, overlays)
  // until the compositor confirms the lock: Labwc's startup cover lifts after
  // a bounded wait, and a shell started again in a running session has no
  // cover at all, so a slow shell showed Home before the PIN was asked. The
  // lock service (plugins/lock/Service.qml) lets them map once the lock
  // holds, or once the session starts without one. The wallpaper, the lock's
  // own, is held only where Home draws it.
  property bool desktopHeld: Quickshell.env("OMARCHY_START_LOCKED") === "1"
  interval: 2000
  running: !drawingLock && !ready
  onTriggered: ready = true
}
