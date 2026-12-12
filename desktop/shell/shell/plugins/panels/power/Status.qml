import QtQuick
import Quickshell.Services.UPower
import qs.Commons
import "Model.js" as Model

// Orchard: the battery state the bar's icon shows, apart from the panel, so
// the status cluster, the lock and the control center show the same thing.
// Backed by the shared BatteryStatus singleton so every view reuses one reader.
Item {
  id: root
  visible: false

  readonly property var batteryInfo: BatteryStatus.batteryInfo
  readonly property bool externalPower: batteryInfo.external_power === "connected"
  readonly property var batteryDevice: {
    var device = UPower.displayDevice
    if (device && device.isPresent) return device
    var measured = Model.batteryPercentage(null, root.batteryInfo)
    // Do not invent a charging/discharging state when only capacity is known.
    return measured === null ? null : { isPresent: true, percentage: measured / 100, state: 0 }
  }
  readonly property bool batteryPresent: batteryDevice !== null
  // The smoothed percentage BatteryStatus keeps (Model.smoothBattery).
  readonly property var displayedPercentage: Model.batteryPercentage(batteryDevice, batteryInfo)
  readonly property bool discharging: {
    var device = UPower.displayDevice
    return !!(device && device.isPresent && device.state === UPowerDeviceState.Discharging)
  }
  readonly property string icon: Model.batteryIcon(batteryDevice, discharging, upowerStates(), externalPower, displayedPercentage)

  function upowerStates() {
    return {
      Charging: UPowerDeviceState.Charging,
      Discharging: UPowerDeviceState.Discharging,
      FullyCharged: UPowerDeviceState.FullyCharged,
      PendingCharge: UPowerDeviceState.PendingCharge
    }
  }

  function refresh() {
    BatteryStatus.refresh()
  }
}
