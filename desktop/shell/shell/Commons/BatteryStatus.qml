pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.UPower
import "../plugins/panels/power/Model.js" as Model

// One shared omarchy-battery-status reader for the bar, the lock screen, the
// control center and the power panel. Refreshes immediately on UPower source
// or battery changes and on demand when a panel opens; a slow fallback timer
// keeps discovery independent of UPower without polling every second at idle.
Singleton {
  id: root

  property var batteryInfo: ({})
  property bool refreshPending: false

  function refresh() {
    // A read already running may have sampled before the event this refresh is
    // for, so coalesce one follow-up run once it exits.
    if (batteryProc.running) {
      refreshPending = true
      return
    }
    refreshPending = false
    batteryProc.running = true
  }

  function updateKeyValue(raw) {
    var next = Model.parseKeyValue(raw)
    // Keep last known good data if a refresh briefly returns nothing — happens
    // around AC plug/unplug events. Avoids the section collapsing mid-transition.
    if (Object.keys(next).length > 0) batteryInfo = next
    else batteryInfo = Object.assign({}, batteryInfo, { external_power: "unknown" })
  }

  Process {
    id: batteryProc
    command: ["omarchy-battery-status", "--shell"]
    stdout: StdioCollector { waitForEnd: true; onStreamFinished: root.updateKeyValue(text) }
    onExited: {
      // Deferred: the process still reports running while signalling exit.
      if (root.refreshPending) Qt.callLater(root.refresh)
    }
  }

  Connections {
    target: UPower
    function onOnBatteryChanged() { root.refresh() }
  }

  Connections {
    target: UPower.displayDevice
    ignoreUnknownSignals: true
    function onPercentageChanged() { root.refresh() }
    function onStateChanged() { root.refresh() }
    function onIsPresentChanged() { root.refresh() }
  }

  Timer {
    interval: 30000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }
}
