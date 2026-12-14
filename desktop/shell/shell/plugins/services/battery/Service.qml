import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.UPower
import qs.Commons
import "BatteryModel.js" as BatteryModel

Item {
  id: root

  property var shell: null
  property string omarchyPath: Quickshell.env("OMARCHY_PATH")

  readonly property int batteryThreshold: 10
  property string pendingPowerSource: ""
  // Follows power-profiles-daemon's change signals, so nothing polls it.
  // Quickshell never attaches that listener if the daemon failed when the
  // shell started, so a one-off read on startup, on a power source change and
  // after omarchy-powerprofiles-set (which asks for it over IPC) recovers.
  property string activePowerProfile: ""
  property var mediaRefreshProfiles: ["power-saver"]
  readonly property bool activeProfileMediaRefresh30Hz: mediaRefreshProfiles.indexOf(activePowerProfile) >= 0
  property bool powerProfileReadPending: false
  property int powerProfileSignals: 0
  property int powerProfileReadSignals: 0

  // A top-up to 100 % once (Settings > Power > Battery): ended here once the
  // battery is full or the charger is unplugged (BatteryModel.shouldEndTopUp).
  // The saved choice is read at start and when omarchy-battery-limit changes
  // it (refreshChargeLimit); only while a top-up runs does anything follow it.
  FileView {
    id: chargeChoice
    path: "/var/lib/omarchy-a/battery-charge"
    printErrors: false
    onLoaded: root.chargeChoiceText = text()
    onLoadFailed: root.chargeChoiceText = ""
  }
  property string chargeChoiceText: ""
  readonly property bool topUp: BatteryModel.topUpOn(chargeChoiceText)
  onTopUpChanged: checkTopUp()

  function refreshChargeLimit() {
    chargeChoice.reload()
  }

  function checkTopUp() {
    if (!BatteryModel.shouldEndTopUp(topUp, UPower.displayDevice, UPower.onBattery, UPowerDeviceState.FullyCharged)) return
    // An unplug may be a moment's glitch while the charger renegotiates.
    if (UPower.onBattery) topUpEndDebounce.restart()
    else endTopUp()
  }

  function endTopUp() {
    if (topUpEndProcess.running || !topUp) return
    topUpEndProcess.running = true
  }

  // No exit handler: a successful omarchy-battery-limit refreshes the shell
  // itself, and checking again after a failed one would retry it in a loop.
  Process { id: topUpEndProcess; command: ["omarchy-battery-limit", "on"] }

  Timer {
    id: topUpEndDebounce
    interval: 2000
    onTriggered: if (root.topUp && UPower.onBattery) root.endTopUp()
  }

  Connections {
    target: root.topUp ? UPower.displayDevice : null
    function onPercentageChanged() { root.checkTopUp() }
    function onStateChanged() { root.checkTopUp() }
  }

  PersistentProperties {
    id: persisted
    reloadableId: "omarchy-battery"
    property bool notifiedLowBattery: false
  }

  // The shown (smoothed) percentage; the empty-battery sleep reads the raw one.
  function batteryPercentage() {
    return BatteryStatus.percentage >= 0 ? BatteryStatus.percentage : BatteryModel.batteryPercentage(UPower.displayDevice)
  }

  function isDischarging() {
    return BatteryModel.isDischarging(UPower.displayDevice, UPower.onBattery, UPowerDeviceState.Discharging)
  }

  function checkBattery() {
    var state = BatteryModel.shouldWarnLowBattery(UPower.displayDevice, UPower.onBattery, UPowerDeviceState.Discharging, batteryThreshold, persisted.notifiedLowBattery, BatteryStatus.percentage)
    persisted.notifiedLowBattery = state.notifiedLowBattery
    if (state.notify) sendLowBatteryWarning(state.level)
  }

  function sendLowBatteryWarning(level) {
    if (warningProcess.running) return
    warningProcess.command = [
      "omarchy-battery-low",
      String(level)
    ]
    warningProcess.running = true
  }

  function applyPowerProfile() {
    pendingPowerSource = UPower.onBattery ? "battery" : "ac"
    if (!powerProfileProcess.running) runPendingPowerProfile()
  }

  function runPendingPowerProfile() {
    powerProfileProcess.command = ["omarchy-powerprofiles-set", pendingPowerSource]
    pendingPowerSource = ""
    powerProfileProcess.running = true
  }

  function refreshPowerProfile() {
    // A read already running may have sampled the profile before the change
    // this refresh is for, so run another once it finishes.
    if (powerProfileReadProcess.running) {
      powerProfileReadPending = true
      return
    }
    powerProfileReadPending = false
    powerProfileReadSignals = powerProfileSignals
    powerProfileReadProcess.running = true
  }

  function profileName(profile) {
    switch (profile) {
      case PowerProfile.PowerSaver: return "power-saver"
      case PowerProfile.Performance: return "performance"
      default: return "balanced"
    }
  }

  Process { id: warningProcess }

  Process {
    id: powerProfileProcess
    onExited: {
      if (root.pendingPowerSource !== "") root.runPendingPowerProfile()
      root.refreshPowerProfile()
    }
  }

  Process {
    id: powerProfileReadProcess
    // One snapshot for the session. Only Settings needs the full hardware probe.
    command: ["busctl", "--json=short", "call", "org.freedesktop.UPower.PowerProfiles", "/org/omarchy/PowerProfiles", "org.omarchy.PowerProfiles", "GetProfileState"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var state = BatteryModel.profileAfterRead(root.activePowerProfile, text, root.powerProfileReadSignals, root.powerProfileSignals)
        root.mediaRefreshProfiles = state.media
        root.activePowerProfile = state.active
      }
    }
    onExited: {
      // Deferred: the process still reports running while it signals exit.
      if (root.powerProfileReadPending) Qt.callLater(root.refreshPowerProfile)
    }
  }

  Connections {
    target: PowerProfiles
    function onProfileChanged() {
      root.powerProfileSignals++
      root.activePowerProfile = root.profileName(PowerProfiles.profile)
    }
  }

  ShellIpc {
    target: "battery"

    function refreshPowerProfile(): void { root.refreshPowerProfile() }
    function refreshChargeLimit(): void { root.refreshChargeLimit() }
  }

  Timer {
    interval: 30000
    running: Startup.ready
    repeat: true
    triggeredOnStart: true
    onTriggered: root.checkBattery()
  }

  Connections {
    target: UPower
    function onOnBatteryChanged() {
      root.checkBattery()
      root.checkTopUp()
      root.applyPowerProfile()
      root.refreshPowerProfile()
    }
  }

  AfterStartup { onTriggered: root.applyPowerProfile() }
}
