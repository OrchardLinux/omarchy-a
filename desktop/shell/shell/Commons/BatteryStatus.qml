pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.UPower

// Orchard: one shared poller for omarchy-battery-status across the bar's power
// widget, the lock screen, the status cluster and the control center. Running
// a separate 1 s Process per Status instance hammered slow 1-wire/I2C fuel
// gauges (hundreds of IRQs/s and ~4 forks/s at idle).
//
// Follow power_supply udev events (and UPower signals) so charger plug/unplug
// updates immediately, and relax the fallback timer to 15 s only while the
// udev monitor is attached; without it, fall back to a 2 s poll.
Singleton {
  id: root

  property var batteryInfo: ({})
  property bool refreshPending: false
  property real udevStartedAt: 0
  property int udevQuickExits: 0

  function parseKeyValue(raw) {
    var next = {}
    var lines = String(raw || "").split("\n")
    for (var i = 0; i < lines.length; i++) {
      var idx = lines[i].indexOf("\t")
      if (idx <= 0) continue
      next[lines[i].substring(0, idx)] = lines[i].substring(idx + 1).trim()
    }
    return next
  }

  function refresh() {
    if (batteryProc.running) {
      refreshPending = true
      return
    }
    refreshPending = false
    batteryProc.running = true
  }

  function scheduleRefresh() {
    udevDebounce.restart()
  }

  function updateKeyValue(raw) {
    var next = parseKeyValue(raw)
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
      if (root.refreshPending) Qt.callLater(root.refresh)
    }
  }

  // Coalesce bursts of power_supply uevents on plug/unplug into one read.
  Timer {
    id: udevDebounce
    interval: 150
    onTriggered: root.refresh()
  }

  // Event-driven wake on kernel/udev power_supply changes (charger plug/unplug,
  // capacity/status updates). Same quick-exit guard as Commons.UntypedInput.
  Process {
    id: udevEvents
    running: true
    command: ["udevadm", "monitor", "--udev", "--subsystem-match=power_supply"]
    environment: ({ LC_ALL: "C" })
    onRunningChanged: if (running) root.udevStartedAt = Date.now()
    onExited: {
      root.udevQuickExits = Date.now() - root.udevStartedAt < 1000 ? root.udevQuickExits + 1 : 0
      if (root.udevQuickExits < 5) udevResubscribe.start()
    }
    stdout: SplitParser {
      onRead: function(line) {
        if (String(line).indexOf("(power_supply)") !== -1) root.scheduleRefresh()
      }
    }
  }

  Timer {
    id: udevResubscribe
    interval: 5000
    onTriggered: if (!udevEvents.running) {
      udevEvents.running = true
      root.refresh()
    }
  }

  Connections {
    target: UPower
    function onOnBatteryChanged() { root.scheduleRefresh() }
  }

  Connections {
    target: UPower.displayDevice
    ignoreUnknownSignals: true
    function onStateChanged() { root.scheduleRefresh() }
    function onPercentageChanged() { root.scheduleRefresh() }
  }

  // Relax polling to 15 s only while udev power_supply events are live.
  Timer {
    interval: udevEvents.running ? 15000 : 2000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }
}
