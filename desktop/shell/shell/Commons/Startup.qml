pragma Singleton

import QtQuick

// Give the first frame priority. If the startup lock is being drawn, its
// service releases the timer once the compositor can show the PIN screen.
Timer {
  property bool ready: false
  property bool drawingLock: false
  interval: 2000
  running: !drawingLock && !ready
  onTriggered: ready = true
}
