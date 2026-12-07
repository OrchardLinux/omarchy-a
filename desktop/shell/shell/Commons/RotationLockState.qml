pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io

// One shared rotation-lock and accelerometer probe for the bar, lock screen,
// control center and Display settings. Watches the config directory (and its
// parent so a moved or recreated directory re-arms the watch) so creating or
// removing the lock file updates immediately with no polling timer.
Singleton {
  id: root

  readonly property string configHome: Quickshell.env("XDG_CONFIG_HOME") || (Quickshell.env("HOME") + "/.config")
  readonly property string configDir: configHome + "/omarchy"
  readonly property string lockPath: configDir + "/rotation-lock"

  property bool locked: false
  // Until the proxy has answered, assume a sensor: nothing greys out at start.
  property bool sensor: true
  property bool activeTarget: false
  property bool hasPendingToggle: false
  property bool pendingTarget: false

  function reload() {
    parentDirWatcher.reload()
    dirWatcher.reload()
    file.reload()
  }

  function toggle() {
    var base = toggleProc.running ? (hasPendingToggle ? pendingTarget : activeTarget) : locked
    setLocked(!base)
  }

  function setLocked(want) {
    var next = !!want
    if (toggleProc.running) {
      hasPendingToggle = true
      pendingTarget = next
      return
    }
    activeTarget = next
    toggleProc.command = ["omarchy-rotation-lock", next ? "on" : "off"]
    toggleProc.running = true
  }

  Process {
    id: toggleProc
    onExited: {
      if (root.hasPendingToggle) {
        var next = root.pendingTarget
        root.hasPendingToggle = false
        Qt.callLater(function() { root.setLocked(next) })
        return
      }
      root.reload()
    }
  }

  Process {
    id: probe
    command: ["busctl", "get-property", "net.hadess.SensorProxy", "/net/hadess/SensorProxy",
      "net.hadess.SensorProxy", "HasAccelerometer"]
    stdout: StdioCollector { id: probeOut }
    onExited: function(exitCode) {
      root.sensor = exitCode === 0 && probeOut.text.trim() === "b true"
    }
  }

  AfterStartup { onTriggered: probe.running = true }

  // The proxy may still be starting when the shell does: ask once more.
  Timer {
    interval: 10000
    running: true
    onTriggered: if (!root.sensor) probe.running = true
  }

  FileView {
    id: parentDirWatcher
    path: root.configHome
    watchChanges: true
    printErrors: false
    onFileChanged: root.reload()
  }

  FileView {
    id: dirWatcher
    path: root.configDir
    watchChanges: true
    printErrors: false
    onFileChanged: root.reload()
  }

  FileView {
    id: file
    path: root.lockPath
    printErrors: false
    onLoaded: root.locked = true
    onLoadFailed: root.locked = false
  }
}
