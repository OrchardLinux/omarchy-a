import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland

// Tells systemd-oomd which app is in front, so it closes another one first
// when memory runs out, and says which app it closed (omarchy-app-memory).
Item {
  id: root

  property var shell: null
  property string omarchyPath: Quickshell.env("OMARCHY_PATH")
  readonly property string helper: omarchyPath + "/bin/omarchy-app-memory"

  function markFront() {
    // At home nothing is in front: the app used last stays spared.
    var active = ToplevelManager.activeToplevel
    var appId = active ? String(active.appId || "") : ""
    if (!appId) return
    var entry = DesktopEntries.heuristicLookup(appId)
    Quickshell.execDetached([root.helper, "front", appId, entry ? String(entry.id || "") : ""])
  }

  Connections {
    target: ToplevelManager
    function onActiveToplevelChanged() { settle.restart() }
  }

  // Past quick switching, and once a new app has its scope.
  Timer {
    id: settle
    interval: 1000
    running: true
    onTriggered: {
      root.markFront()
      late.restart()
    }
  }

  // Chromium and Electron make their second scope some seconds into the start.
  Timer {
    id: late
    interval: 8000
    onTriggered: root.markFront()
  }

  // One signal per run: systemd-oomd waits 15 s after closing something.
  // pdeathsig: it would otherwise wait on after the shell has ended, one more
  // with every restart of the desktop.
  Process {
    id: closedWait
    running: true
    command: ["setpriv", "--pdeathsig", "TERM", "busctl", "--system", "--json=short", "wait", "/org/freedesktop/oom1", "org.freedesktop.oom1.Manager", "Killed"]
    stdout: SplitParser {
      onRead: function(line) {
        try {
          var cgroup = String(JSON.parse(line).data[0])
          Quickshell.execDetached([root.helper, "closed", cgroup])
        } catch (e) { }
      }
    }
    onExited: again.restart()
  }

  Timer {
    id: again
    interval: 1000
    onTriggered: closedWait.running = true
  }
}
