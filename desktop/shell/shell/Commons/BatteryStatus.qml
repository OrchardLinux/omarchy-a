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
// Its percentage is the smoothed one (Model.smoothBattery), which every view
// and the low-battery warning show; rawPercentage is the gauge's own value.
Singleton {
  id: root

  property var batteryInfo: ({})
  property bool refreshPending: false
  property var smoothing: null
  // The shown percentage (0..100), or -1 without a battery reading.
  readonly property int percentage: smoothing ? smoothing.shown : -1
  property int rawPercentage: -1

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

  function flow(device) {
    if (!device || !device.isPresent) return ""
    if (device.state === UPowerDeviceState.FullyCharged) return "full"
    if (device.state === UPowerDeviceState.Charging) return "charging"
    if (device.state === UPowerDeviceState.Discharging) return "discharging"
    return ""
  }

  function updateKeyValue(raw) {
    var next = Model.parseKeyValue(raw)
    // Keep last known good data if a refresh briefly returns nothing — happens
    // around AC plug/unplug events. Avoids the section collapsing mid-transition.
    if (Object.keys(next).length === 0) next = Object.assign({}, batteryInfo, { external_power: "unknown" })

    // The raw value comes from sysfs, else from UPower; what the views read as
    // batteryInfo.percentage is the smoothed one. Smoothing runs on the reads
    // this reader already makes, so it adds no timer.
    var device = UPower.displayDevice
    var measured = Model.batteryPercentage(device, { percentage: next.raw_percentage || next.percentage })
    var plugged = next.external_power === "connected" ? true
        : next.external_power === "disconnected" ? false : !UPower.onBattery
    smoothing = Model.smoothBattery(smoothing, measured, flow(device), plugged, Date.now())
    rawPercentage = measured === null ? -1 : measured
    if (smoothing) {
      next.raw_percentage = measured + "%"
      next.percentage = smoothing.shown + "%"
    }
    batteryInfo = next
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
