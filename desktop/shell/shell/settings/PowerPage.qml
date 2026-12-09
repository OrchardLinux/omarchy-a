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
  property bool alive: true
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
  readonly property var aspmList: Array.isArray(avail.pcie_aspm) ? avail.pcie_aspm : []
  readonly property var cur: config && config.profiles && page.selectedProfile && config.profiles[page.selectedProfile]
    ? config.profiles[page.selectedProfile] : null
  readonly property var def: config && config.defaults && page.selectedProfile && config.defaults[page.selectedProfile]
    ? config.defaults[page.selectedProfile] : null
  readonly property bool selectedModified: Model.isProfileModified(cur, def)
  readonly property bool hasCpuSection: !!avail.cpu_rate_limit_us || !!avail.rt_uclamp_min
  readonly property bool hasGpuSection: !!avail.gpu_poll_ms || !!avail.gpu_autosuspend_ms
  readonly property bool hasHardwareSection: aspmList.length > 0 || !!avail.accel_hz

  Component.onCompleted: {
    refreshConfig()
    idleProbe.running = true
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
    page.alive = false
    configWatcherRestart.stop()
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

  Timer {
    id: configWatcherRestart
    interval: 2000
    onTriggered: configWatcher.running = true
  }

  Process {
    id: configWatcher
    command: ["powerprofilesctl", "watch"]
    running: true
    stdout: SplitParser {
      onRead: {
        if (page.pendingCommands.length === 0 && !commandRunner.running) {
          page.refreshConfig()
        }
      }
    }
    onExited: {
      if (page.alive) configWatcherRestart.restart()
    }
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
        detail: Commons.I18n.t("settings.powerExactValuesDetail", "Show numeric sliders for individual power knobs")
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
        value: page.cur ? Model.cpuPresetLabel(page.cur.cpu_rate_limit_us, Commons.I18n.t) : ""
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
        value: page.cur ? Model.gpuPresetLabel(page.cur, !!page.avail.gpu_thresholds, Commons.I18n.t) : ""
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
        visible: !!page.avail.gpu_autosuspend_ms
        settings: page.settings
        first: !page.avail.gpu_poll_ms
        glyph: "󰒲"
        label: Commons.I18n.t("settings.powerGpuAutosuspend", "GPU idle suspend")
        detail: Commons.I18n.t("settings.powerGpuAutosuspendDetail", "Delay before powering off an idle GPU")
        value: page.cur ? Model.formatAutosuspendMs(page.cur.gpu_autosuspend_ms) : ""
        onActivated: page.setKnob("gpu_autosuspend_ms", Model.nextGpuAutosuspendMs(page.cur.gpu_autosuspend_ms, page.avail.gpu_autosuspend_max_ms))
      }

      SettingsSlider {
        visible: page.exactValues && !!page.avail.gpu_autosuspend_ms
        settings: page.settings
        glyph: "󰒲"
        readonly property int maxMs: Math.min(30000, Math.max(10000, Number(page.avail.gpu_autosuspend_max_ms) || 10000))
        level: page.cur ? Model.intToSlider(page.cur.gpu_autosuspend_ms, 0, maxMs) : 0
        onMoved: function(v) {
          var ms = Model.sliderToInt(v, 0, maxMs, 200)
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
        visible: page.aspmList.length > 0
        settings: page.settings
        first: true
        glyph: "󰘚"
        label: Commons.I18n.t("settings.powerPcieAspm", "PCIe power saving")
        detail: page.exactValues && page.cur ? page.cur.pcie_aspm : ""
        value: page.cur ? Model.aspmLabel(page.cur.pcie_aspm, Commons.I18n.t) : ""
        onActivated: page.setKnob("pcie_aspm", Model.nextAspmPolicy(page.cur.pcie_aspm, page.aspmList))
      }

      SettingsItem {
        visible: !!page.avail.accel_hz
        settings: page.settings
        first: page.aspmList.length === 0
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
