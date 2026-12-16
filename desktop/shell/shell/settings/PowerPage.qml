import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.UPower
import qs.Commons
import qs.Commons as Commons
import "../plugins/panels/power/Model.js" as PowerModel
import "PowerPageModel.js" as Model

// Power: customize each of the three power profiles (Power-saver, Balanced,
// Performance) with clean presets by default and an Exact values toggle for
// fine-grained sliders. Unsupported knobs on the current board/kernel stay hidden.
Item {
  id: page

  property var settings: null
  property bool ready: false
  property var serverConfig: null
  property var config: null
  property string selectedProfile: ""
  property bool exactValues: false
  property bool multiRateDisplay: false
  property bool configRefreshPending: false
  property var activeCommand: null
  property var pendingCommands: []

  width: parent ? parent.width : 0
  height: column.height

  readonly property string activeProfile: config && config.active ? String(config.active) : ""
  readonly property var avail: config && config.available ? config.available : ({})
  readonly property var cur: config && config.profiles && page.selectedProfile && config.profiles[page.selectedProfile]
    ? config.profiles[page.selectedProfile] : null
  readonly property var def: config && config.defaults && page.selectedProfile && config.defaults[page.selectedProfile]
    ? config.defaults[page.selectedProfile] : null
  readonly property bool selectedModified: Model.isProfileModified(cur, def)
  readonly property bool hasCpuSection: !!avail.cpu_rate_limit_us || !!avail.rt_uclamp_min
  readonly property bool hasGpuSection: !!avail.gpu_poll_ms || avail.gpu_autosuspend_max_ms > 0
  readonly property bool hasHardwareSection: !!avail.accel_hz

  // The battery's charge controls and what they do now, from
  // omarchy-battery-limit (upstream Omarchy's command, here on the kernel's
  // charge_control_end_threshold and charge_behaviour). Read on entry, after a
  // switch and when the charger or the battery's state changes while the page
  // shows; nothing runs otherwise.
  readonly property var batteryNone: Model.parseBatteryStatus("")
  property var battery: batteryNone
  property bool batteryReadPending: false
  function readBattery() {
    if (batteryReader.running) { page.batteryReadPending = true; return }
    page.batteryReadPending = false
    batteryReader.running = true
  }
  Process {
    id: batteryReader
    command: ["omarchy-battery-limit", "status", "--shell"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var read = Model.parseBatteryStatus(text)
        // A percentage the slider has not saved yet stays shown.
        if (page.chargeEndPending >= 0) read.end = page.chargeEndPending
        page.battery = read
      }
    }
    onExited: if (page.batteryReadPending) Qt.callLater(page.readBattery)
  }
  function setBattery(key, on) {
    var argv = Model.batteryCommand(key, on)
    if (!argv || batteryWriter.running) return
    // Shown at once; the read after the command shows what took.
    var next = Object.assign({}, page.battery)
    next[key] = on
    if (key === "limit") next.topUp = false
    page.battery = next
    batteryWriter.command = argv
    batteryWriter.running = true
  }
  Process {
    id: batteryWriter
    onExited: page.readBattery()
  }
  // The charge limit's slider: shown at once while it moves, saved (one
  // omarchy-battery-limit set) once it rests for a moment.
  property int chargeEndPending: -1
  function setChargeEnd(end) {
    if (end === page.battery.end) return
    var next = Object.assign({}, page.battery)
    next.end = end
    next.topUp = false
    page.battery = next
    page.chargeEndPending = end
    chargeEndSave.restart()
  }
  function saveChargeEnd() {
    if (page.chargeEndPending < 0) return
    if (batteryWriter.running) { chargeEndSave.restart(); return }
    batteryWriter.command = Model.batteryCommand("end", page.chargeEndPending)
    page.chargeEndPending = -1
    batteryWriter.running = true
  }
  Timer {
    id: chargeEndSave
    interval: 400
    onTriggered: page.saveChargeEnd()
  }
  Connections {
    target: UPower
    function onOnBatteryChanged() { page.readBattery() }
  }
  Connections {
    target: page.battery.limitSupported || page.battery.adapterSupported ? UPower.displayDevice : null
    function onStateChanged() { page.readBattery() }
  }

  // Read on entry, after edits and on native profile changes. No polling or helper left running.
  Component.onCompleted: {
    refreshConfig()
    idleProbe.running = true
    readBattery()
  }

  function refreshConfig() {
    if (configReader.running) {
      page.configRefreshPending = true
      return
    }
    page.configRefreshPending = false
    configReader.running = true
  }

  function rebuildLocalConfig() {
    if (!page.serverConfig) return
    page.config = Model.deriveConfig(page.serverConfig, page.activeCommand, page.pendingCommands)
  }

  function enqueue(argv) {
    page.pendingCommands = Model.enqueueCommand(page.pendingCommands, argv)
    rebuildLocalConfig()
    if (!commandRunner.running) runNextCommand()
  }

  function runNextCommand() {
    if (commandRunner.running) return
    if (page.pendingCommands.length === 0) {
      refreshConfig()
      Quickshell.execDetached(["omarchy-shell", "-q", "battery", "refreshPowerProfile"])
      return
    }
    var next = page.pendingCommands[0]
    page.pendingCommands = page.pendingCommands.slice(1)
    page.activeCommand = next
    commandRunner.command = next
    commandRunner.running = true
  }

  Component.onDestruction: {
    if (page.chargeEndPending >= 0)
      Quickshell.execDetached(Model.batteryCommand("end", page.chargeEndPending))
    var toFlush = []
    if (page.activeCommand && commandRunner.running) {
      toFlush.push(page.activeCommand)
    }
    for (var k = 0; k < page.pendingCommands.length; k++) {
      toFlush.push(page.pendingCommands[k])
    }
    if (toFlush.length > 0) {
      // Flush any in-flight and queued commands sequentially if the user leaves mid-edit.
      var lines = []
      for (var i = 0; i < toFlush.length; i++) {
        var parts = []
        for (var j = 0; j < toFlush[i].length; j++) {
          parts.push("'" + String(toFlush[i][j]).replace(/'/g, "'\\''") + "'")
        }
        lines.push(parts.join(" "))
      }
      lines.push("omarchy-shell -q battery refreshPowerProfile >/dev/null 2>&1 || true")
      Quickshell.execDetached(["bash", "-c", lines.join("; ")])
    }
  }

  function setKnob(key, value) {
    if (!page.selectedProfile) return
    enqueue(["powerprofilesctl", "set-knob", page.selectedProfile, String(key), String(value)])
  }

  function setKnobs(pairs) {
    if (!page.selectedProfile) return
    for (var i = 0; i < pairs.length; i++) {
      enqueue(["powerprofilesctl", "set-knob", page.selectedProfile, String(pairs[i][0]), String(pairs[i][1])])
    }
  }

  function resetSelected() {
    if (!page.selectedProfile || !page.selectedModified) return
    enqueue(["powerprofilesctl", "reset", page.selectedProfile])
  }

  function activateSelected() {
    if (!page.selectedProfile) return
    enqueue(["omarchy-powerprofiles-set", UPower.onBattery ? "battery" : "ac", page.selectedProfile])
  }

  function profileTag(id) {
    var isActive = page.activeProfile === id
    var isMod = config && config.profiles && config.defaults
      && Model.isProfileModified(config.profiles[id], config.defaults[id])
    if (isActive && isMod) return Commons.I18n.t("settings.powerActiveModified", "Active · Modified")
    if (isActive) return Commons.I18n.t("settings.powerActive", "Active")
    if (isMod) return Commons.I18n.t("settings.powerModified", "Modified")
    return ""
  }

  Process {
    id: configReader
    command: ["powerprofilesctl", "config"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        if (page.pendingCommands.length > 0 || commandRunner.running) {
          page.configRefreshPending = true
        } else {
          try {
            var parsed = JSON.parse(String(text || ""))
            if (parsed && parsed.profiles) {
              page.serverConfig = parsed
              page.rebuildLocalConfig()
              if (!page.selectedProfile || !parsed.profiles[page.selectedProfile]) {
                page.selectedProfile = parsed.active || "balanced"
              }
            }
          } catch (e) {}
        }
        page.ready = true
      }
    }
    onExited: {
      page.ready = true
      if (page.configRefreshPending && page.pendingCommands.length === 0 && !commandRunner.running) {
        Qt.callLater(page.refreshConfig)
      }
    }
  }

  Connections {
    target: PowerProfiles
    function onProfileChanged() { page.refreshConfig() }
  }

  Process {
    id: idleProbe
    command: ["omarchy-shell", "idle", "status"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        try {
          var st = JSON.parse(String(text || ""))
          page.multiRateDisplay = !!(st && st.refreshRate && st.refreshRate.mediaSupported)
        } catch (e) {}
      }
    }
  }

  Process {
    id: commandRunner
    onExited: {
      page.activeCommand = null
      Qt.callLater(page.runNextCommand)
    }
  }

  Column {
    id: column
    width: page.width
    spacing: Style.space(14)

    // ---------- Battery ----------
    // The kernel's charge controls, where the board has them: a charge limit
    // (charge_control_end_threshold, through upstream Omarchy's
    // omarchy-battery-limit, with its "Top up to 100% once"; its percentage,
    // 10 to 100 %, on the slider under it) and power-adapter-only
    // (charge_behaviour inhibit-charge). Each row shows only where the battery
    // has its control; the box only where it has one of them.
    SettingsBox {
      settings: page.settings
      width: parent.width
      title: Commons.I18n.t("power.battery", "Battery")
      visible: page.battery.limitSupported || page.battery.adapterSupported

      SettingsItem {
        visible: page.battery.limitSupported
        settings: page.settings
        first: true
        glyph: "󰂊"
        label: Commons.I18n.t("power.chargeLimit", "Charge limit")
        detail: page.battery.holding && page.battery.limit && !page.battery.adapterOnly
          ? Commons.I18n.t("power.holdingAt", "Holding at %1").arg(page.battery.end + "%")
          : Commons.I18n.t("settings.powerChargeLimitDetail", "Stop charging at %1").arg(page.battery.end + "%")
        isSwitch: true
        switchOn: page.battery.limit
        usable: !page.battery.adapterOnly
        onActivated: page.setBattery("limit", !page.battery.limit)
      }
      SettingsSlider {
        visible: page.battery.limitSupported && page.battery.limit
        settings: page.settings
        glyph: "󰁹"
        level: Model.chargeEndLevel(page.battery.end)
        usable: !page.battery.adapterOnly
        onMoved: function(v) { page.setChargeEnd(Model.chargeEndAt(v)) }
      }
      Text {
        visible: page.battery.limitSupported && page.battery.limit && Model.chargeEndLow(page.battery.end)
        width: parent.width
        leftPadding: Style.space(48)
        rightPadding: Style.space(16)
        bottomPadding: Style.space(10)
        text: Commons.I18n.t("settings.powerChargeLimitLow", "A low limit leaves little charge if the power goes out.")
        color: page.settings ? page.settings.faint : "gray"
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }
      SettingsItem {
        visible: page.battery.limitSupported && (page.battery.limit || page.battery.topUp)
        settings: page.settings
        glyph: "󰁝"
        label: Commons.I18n.t("power.topUpOnce", "Top up to 100% once")
        detail: page.battery.topUp
          ? (page.battery.plugged ? Commons.I18n.t("power.toppingUpOnce", "Charging to 100% once")
                                  : Commons.I18n.t("power.toppingUpNext", "Next charge goes to 100%"))
          : ""
        isSwitch: true
        switchOn: page.battery.topUp
        usable: !page.battery.adapterOnly
        onActivated: page.setBattery("topUp", !page.battery.topUp)
      }
      SettingsItem {
        visible: page.battery.adapterSupported
        settings: page.settings
        first: !page.battery.limitSupported
        glyph: "󰚥"
        label: Commons.I18n.t("settings.powerAdapterOnly", "Power adapter only")
        detail: page.battery.adapterOnly && page.battery.plugged
          ? Commons.I18n.t("settings.powerAdapterOnlyActive", "Running on the power adapter")
          : Commons.I18n.t("settings.powerAdapterOnlyDetail", "Don't charge the battery")
        isSwitch: true
        switchOn: page.battery.adapterOnly
        onActivated: page.setBattery("adapterOnly", !page.battery.adapterOnly)
      }
    }

    Text {
      visible: page.ready && !page.cur
      text: Commons.I18n.t("settings.powerUnavailable", "Power profiles service is not running")
      color: page.settings ? page.settings.faint : "gray"
      font.family: Style.font.family
      font.pixelSize: Style.font.subtitle
    }

    // ---------- Profile selector ----------
    SettingsBox {
      settings: page.settings
      width: parent.width
      title: Commons.I18n.t("power.powerProfile", "Power profile")
      visible: !!page.cur

      Repeater {
        model: Model.PROFILE_ORDER
        SettingsItem {
          required property string modelData
          required property int index
          settings: page.settings
          first: index === 0
          glyph: PowerModel.profileIcon(modelData)
          label: PowerModel.profileLabel(modelData, Commons.I18n.t)
          value: page.profileTag(modelData)
          checked: page.selectedProfile === modelData
          onActivated: page.selectedProfile = modelData
        }
      }

      SettingsItem {
        visible: !!page.cur && page.selectedProfile !== page.activeProfile
        settings: page.settings
        accent: true
        glyph: "󰄬"
        label: Commons.I18n.t("settings.powerUseProfile", "Use this profile now")
        onActivated: page.activateSelected()
      }
    }

    // ---------- Exact values & Reset ----------
    SettingsBox {
      settings: page.settings
      width: parent.width
      visible: !!page.cur

      SettingsItem {
        settings: page.settings
        first: true
        glyph: "󰒓"
        label: Commons.I18n.t("settings.powerExactValues", "Exact values")
        detail: Commons.I18n.t("settings.powerExactValuesDetail", "Show sliders for precise adjustments")
        isSwitch: true
        switchOn: page.exactValues
        onActivated: page.exactValues = !page.exactValues
      }

      SettingsItem {
        settings: page.settings
        glyph: "󰑙"
        label: Commons.I18n.t("settings.powerResetProfile", "Reset profile to defaults")
        usable: page.selectedModified
        accent: page.selectedModified
        onActivated: page.resetSelected()
      }
    }

    // ---------- Display ----------
    SettingsBox {
      settings: page.settings
      width: parent.width
      title: Commons.I18n.t("settings.display", "Display")
      visible: !!page.cur && page.multiRateDisplay

      SettingsItem {
        settings: page.settings
        first: true
        glyph: "󰍹"
        label: Commons.I18n.t("settings.powerMediaRefresh30Hz", "30 Hz hands-off video")
        detail: Commons.I18n.t("settings.powerMediaRefresh30HzDetail", "Step down to 30 Hz during hands-off media playback")
        isSwitch: true
        switchOn: !!page.cur && page.cur.media_refresh_30hz === true
        onActivated: page.setKnob("media_refresh_30hz", page.cur.media_refresh_30hz ? "0" : "1")
      }
    }

    // ---------- CPU & Scheduler ----------
    SettingsBox {
      settings: page.settings
      width: parent.width
      title: Commons.I18n.t("settings.powerCpu", "CPU & Scheduler")
      visible: !!page.cur && page.hasCpuSection

      SettingsItem {
        visible: !!page.avail.cpu_rate_limit_us
        settings: page.settings
        first: true
        glyph: "󰻠"
        label: Commons.I18n.t("settings.powerCpuResponsiveness", "CPU responsiveness")
        detail: page.cur ? Model.formatRateLimitMs(page.cur.cpu_rate_limit_us) : ""
        value: page.cur ? Model.cpuPresetLabel(page.cur.cpu_rate_limit_us, Commons.I18n.t,
          page.selectedProfile === "balanced" ? page.def : null) : ""
        onActivated: {
          var next = Model.nextCpuPreset(page.cur.cpu_rate_limit_us)
          page.setKnob("cpu_rate_limit_us", next.rateLimitUs)
        }
      }

      SettingsSlider {
        visible: page.exactValues && !!page.avail.cpu_rate_limit_us
        settings: page.settings
        glyph: "󰅐"
        level: page.cur ? Model.intToSlider(page.cur.cpu_rate_limit_us, 500, 20000) : 0
        onMoved: function(v) {
          var us = Model.sliderToInt(v, 500, 20000, 500)
          if (page.cur && us !== page.cur.cpu_rate_limit_us) page.setKnob("cpu_rate_limit_us", us)
        }
      }

      SettingsItem {
        visible: !!page.avail.rt_uclamp_min
        settings: page.settings
        first: !page.avail.cpu_rate_limit_us
        glyph: "󱐋"
        label: Commons.I18n.t("settings.powerRtBoost", "Real-time frequency boost")
        detail: page.cur
          ? (page.exactValues
              ? "uclamp min: " + page.cur.rt_uclamp_min
              : (page.cur.rt_uclamp_min > 0
                  ? Commons.I18n.t("settings.powerRtBoostOn", "Boost real-time tasks to higher clocks")
                  : Commons.I18n.t("settings.powerRtBoostOff", "Let real-time tasks scale down to save power")))
          : ""
        isSwitch: true
        switchOn: !!page.cur && page.cur.rt_uclamp_min > 0
        onActivated: page.setKnob("rt_uclamp_min", page.cur.rt_uclamp_min > 0 ? 0 : 1024)
      }

      SettingsSlider {
        visible: page.exactValues && !!page.avail.rt_uclamp_min
        settings: page.settings
        glyph: "󱐋"
        level: page.cur ? Model.intToSlider(page.cur.rt_uclamp_min, 0, 1024) : 0
        onMoved: function(v) {
          var u = Model.sliderToInt(v, 0, 1024, 64)
          if (page.cur && u !== page.cur.rt_uclamp_min) page.setKnob("rt_uclamp_min", u)
        }
      }
    }

    // ---------- GPU Scaling ----------
    SettingsBox {
      settings: page.settings
      width: parent.width
      title: Commons.I18n.t("settings.powerGpu", "GPU Scaling")
      visible: !!page.cur && page.hasGpuSection

      SettingsItem {
        visible: !!page.avail.gpu_poll_ms
        settings: page.settings
        first: true
        glyph: "󰢮"
        label: Commons.I18n.t("settings.powerGpuScaling", "GPU scaling")
        detail: page.cur ? Model.gpuDetail(page.cur, !!page.avail.gpu_thresholds) : ""
        value: page.cur ? Model.gpuPresetLabel(page.cur, !!page.avail.gpu_thresholds, Commons.I18n.t,
          page.selectedProfile === "balanced" ? page.def : null) : ""
        onActivated: {
          var next = Model.nextGpuPreset(page.cur, !!page.avail.gpu_thresholds)
          if (page.avail.gpu_thresholds) {
            page.setKnobs([
              ["gpu_poll_ms", next.gpu_poll_ms],
              ["gpu_upthreshold", next.gpu_upthreshold],
              ["gpu_downdifferential", next.gpu_downdifferential]
            ])
          } else {
            page.setKnob("gpu_poll_ms", next.gpu_poll_ms)
          }
        }
      }

      SettingsItem {
        visible: page.exactValues && !!page.avail.gpu_poll_ms
        settings: page.settings
        label: Commons.I18n.t("settings.powerGpuPoll", "Polling interval")
        value: page.cur ? (page.cur.gpu_poll_ms + " ms") : ""
        usable: false
      }
      SettingsSlider {
        visible: page.exactValues && !!page.avail.gpu_poll_ms
        settings: page.settings
        glyph: "󰅐"
        level: page.cur ? Model.intToSlider(page.cur.gpu_poll_ms, 10, 200) : 0
        onMoved: function(v) {
          var ms = Model.sliderToInt(v, 10, 200, 10)
          if (page.cur && ms !== page.cur.gpu_poll_ms) page.setKnob("gpu_poll_ms", ms)
        }
      }

      SettingsItem {
        visible: page.exactValues && !!page.avail.gpu_poll_ms && !!page.avail.gpu_thresholds
        settings: page.settings
        label: Commons.I18n.t("settings.powerGpuUpThreshold", "Ramp-up threshold")
        value: page.cur ? (page.cur.gpu_upthreshold + "%") : ""
        usable: false
      }
      SettingsSlider {
        visible: page.exactValues && !!page.avail.gpu_poll_ms && !!page.avail.gpu_thresholds
        settings: page.settings
        glyph: "󰁝"
        level: page.cur ? Model.intToSlider(page.cur.gpu_upthreshold, 20, 95) : 0
        onMoved: function(v) {
          var up = Model.sliderToInt(v, 20, 95, 5)
          if (page.cur && up !== page.cur.gpu_upthreshold) page.setKnob("gpu_upthreshold", up)
        }
      }

      SettingsItem {
        visible: page.exactValues && !!page.avail.gpu_poll_ms && !!page.avail.gpu_thresholds
        settings: page.settings
        label: Commons.I18n.t("settings.powerGpuDownDiff", "Step-down hysteresis")
        value: page.cur ? (page.cur.gpu_downdifferential + "%") : ""
        usable: false
      }
      SettingsSlider {
        visible: page.exactValues && !!page.avail.gpu_poll_ms && !!page.avail.gpu_thresholds
        settings: page.settings
        glyph: "󰁅"
        level: page.cur ? Model.intToSlider(page.cur.gpu_downdifferential, 5, 40) : 0
        onMoved: function(v) {
          var down = Model.sliderToInt(v, 5, 40, 5)
          if (page.cur && down !== page.cur.gpu_downdifferential) page.setKnob("gpu_downdifferential", down)
        }
      }

      SettingsItem {
        visible: page.avail.gpu_autosuspend_max_ms > 0
        settings: page.settings
        first: !page.avail.gpu_poll_ms
        glyph: "󰒲"
        label: Commons.I18n.t("settings.powerGpuAutosuspend", "GPU idle suspend")
        detail: Commons.I18n.t("settings.powerGpuAutosuspendDetail", "Delay before powering off an idle GPU")
        value: page.cur ? Model.formatAutosuspendMs(page.cur.gpu_autosuspend_ms) : ""
        onActivated: page.setKnob("gpu_autosuspend_ms", Model.nextGpuAutosuspendMs(page.cur.gpu_autosuspend_ms, page.avail.gpu_autosuspend_max_ms))
      }

      SettingsSlider {
        visible: page.exactValues && page.avail.gpu_autosuspend_max_ms > 0
        settings: page.settings
        glyph: "󰒲"
        readonly property int maxMs: Math.min(30000, Number(page.avail.gpu_autosuspend_max_ms) || 0)
        level: page.cur ? Model.intToSlider(page.cur.gpu_autosuspend_ms, 0, maxMs) : 0
        onMoved: function(v) {
          var ms = Model.sliderToInt(v, 0, maxMs, Math.min(200, maxMs))
          if (page.cur && ms !== page.cur.gpu_autosuspend_ms) page.setKnob("gpu_autosuspend_ms", ms)
        }
      }
    }

    // ---------- Hardware ----------
    SettingsBox {
      settings: page.settings
      width: parent.width
      title: Commons.I18n.t("settings.powerHardware", "Hardware")
      visible: !!page.cur && page.hasHardwareSection

      SettingsItem {
        visible: !!page.avail.accel_hz
        settings: page.settings
        first: true
        glyph: "󰑓"
        label: Commons.I18n.t("settings.powerAccelPolling", "Accelerometer polling")
        value: page.cur ? Model.accelPresetLabel(page.cur.accel_hz, Commons.I18n.t) : ""
        onActivated: page.setKnob("accel_hz", Model.nextAccelHz(page.cur.accel_hz))
      }

      SettingsSlider {
        visible: page.exactValues && !!page.avail.accel_hz
        settings: page.settings
        glyph: "󰑓"
        level: page.cur ? Model.intToSlider(page.cur.accel_hz, 1, 20) : 0
        onMoved: function(v) {
          var hz = Model.sliderToInt(v, 1, 20, 1)
          if (page.cur && hz !== Number(page.cur.accel_hz)) page.setKnob("accel_hz", hz)
        }
      }
    }
  }
}
