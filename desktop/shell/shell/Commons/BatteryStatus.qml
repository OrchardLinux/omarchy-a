pragma Singleton
import QtQuick
import QtQml.Models
import Qt.labs.folderlistmodel
import Quickshell
import Quickshell.Io
import Quickshell.Services.UPower
import "../plugins/panels/power/Model.js" as Model

// Orchard: the battery state the bar's icon shows, apart from the panel, so
// the status cluster, the lock and the control center show the same thing.
// The panel binds its own properties of these names to it.
Singleton {
  id: root

  // One uevent file contains the measured properties of each power supply.
  // Read them together when UPower signals or the one-minute fallback fires.
  readonly property string supplyDir: Quickshell.env("OMARCHY_POWER_SUPPLY_PATH") || "/sys/class/power_supply"
  FolderListModel {
    id: supplies
    folder: "file://" + root.supplyDir
    showFiles: false
    showDotAndDotDot: false
  }
  Instantiator {
    id: readings
    model: supplies
    delegate: FileView {
      required property string fileName
      path: root.supplyDir + "/" + fileName + "/uevent"
      printErrors: false
      onLoaded: Qt.callLater(root.collect)
      onLoadFailed: Qt.callLater(root.collect)
    }
    onObjectRemoved: Qt.callLater(root.collect)
  }
  property var batteryInfo: ({})
  function collect() {
    var battery = null, packs = 0, power = "unknown"
    for (var i = 0; i < readings.count; i++) {
      var file = readings.objectAt(i)
      if (!file || !file.loaded) continue
      var props = {}
      for (var line of file.text().split("\n")) {
        var match = /^POWER_SUPPLY_(\w+)=(.*)$/.exec(line)
        if (match) props[match[1]] = match[2]
      }
      if (props.TYPE === "Battery" && props.PRESENT !== "0") { packs++; battery = props }
      else if (props.ONLINE === "1") power = "connected"
      else if (props.ONLINE === "0" && power !== "connected") power = "disconnected"
    }
    var info = { external_power: power }
    if (packs === 1 && /^\d+$/.test(battery.CAPACITY) && Number(battery.CAPACITY) <= 100) {
      info.percentage = battery.CAPACITY + "%"
      if (Number(battery.ENERGY_FULL) > 0) info.size = (Number(battery.ENERGY_FULL) / 1e6).toFixed(1) + "Wh"
      if (battery.CYCLE_COUNT !== undefined) info.cycles = battery.CYCLE_COUNT
      var watts = battery.POWER_NOW !== undefined ? Number(battery.POWER_NOW) / 1e6
        : Number(battery.CURRENT_NOW) * Number(battery.VOLTAGE_NOW) / 1e12
      if (isFinite(watts)) info.rate = Math.abs(watts).toFixed(1) + "W"
    }
    root.batteryInfo = info
  }
  readonly property bool externalPower: batteryInfo.external_power === "connected"
  readonly property var batteryDevice: {
    var device = UPower.displayDevice
    if (device && device.isPresent) return device
    var measured = Model.batteryPercentage(null, root.batteryInfo)
    // Do not invent a charging/discharging state when only capacity is known.
    return measured === null ? null : { isPresent: true, percentage: measured / 100, state: 0 }
  }
  readonly property bool batteryPresent: batteryDevice !== null
  readonly property var displayedPercentage: Model.batteryPercentage(batteryDevice, batteryInfo)
  readonly property bool discharging: {
    var device = UPower.displayDevice
    return !!(device && device.isPresent && device.state === UPowerDeviceState.Discharging)
  }
  readonly property string icon: Model.batteryIcon(batteryDevice, discharging, upowerStates(), externalPower)

  function upowerStates() {
    return {
      Charging: UPowerDeviceState.Charging,
      Discharging: UPowerDeviceState.Discharging,
      FullyCharged: UPowerDeviceState.FullyCharged,
      PendingCharge: UPowerDeviceState.PendingCharge
    }
  }

  function refresh() {
    scheduleRead.restart()
  }

  Timer {
    id: scheduleRead
    interval: 100
    onTriggered: {
      for (var i = 0; i < readings.count; i++) {
        var file = readings.objectAt(i)
        if (file) file.reload()
      }
    }
  }

  Connections {
    target: UPower
    function onOnBatteryChanged() { root.refresh() }
  }

  Connections {
    target: UPower.displayDevice
    function onIsPresentChanged() { root.refresh() }
    function onPercentageChanged() { root.refresh() }
    function onStateChanged() { root.refresh() }
  }

  Timer {
    interval: 60000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }
}
