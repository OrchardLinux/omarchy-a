import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import "IdleSettingsModel.js" as Model

// Display: brightness (and following the light, where there is a sensor) and
// rotation lock, through the commands the control center uses; always-on
// display and the screen-off timeout; the menu's display rows (Night Light,
// Monitors, ...) follow under it.
Item {
  id: page

  property var settings: null
  width: parent ? parent.width : 0
  height: column.height

  readonly property var rotationLock: SessionStatus.rotation
  readonly property var shell: settings && settings.host ? settings.host.shell : null
  readonly property var config: shell && shell.shellConfig ? shell.shellConfig : ({})
  readonly property var idleService: shell && typeof shell.firstPartyServiceFor === "function"
    ? shell.firstPartyServiceFor("omarchy.idle") : null
  readonly property bool alwaysOn: idleService ? idleService.stayAwake === true : false

  property real brightness: SessionStatus.brightness    // percent, -1 until read (or no backlight)
  readonly property bool autoAvailable: SessionStatus.autoAvailable
  readonly property bool autoOn: SessionStatus.autoOn
  Component.onCompleted: SessionStatus.refreshBrightness()

  function mutate(change) {
    if (!page.shell || typeof page.shell.mutateShellConfig !== "function") return
    page.shell.mutateShellConfig(change)
  }

  function cycleScreenOff() {
    var next = Model.nextScreenOff(page.config)
    page.mutate(function(cfg) { Model.setIdleSeconds(cfg, "blank", next) })
  }

  // Always on display is the menu's Stay Awake: the idle service keeps it
  // (and tells omarchy-powerd), so both show the same state.
  function toggleAlwaysOn() {
    if (page.idleService && typeof page.idleService.setIdleEnabled === "function")
      page.idleService.setIdleEnabled(page.alwaysOn)
    else
      Quickshell.execDetached(["omarchy-toggle-idle", page.alwaysOn ? "allow-idle" : "stay-awake"])
  }

  Connections {
    target: SessionStatus
    function onBrightnessChanged() { if (!brightnessSet.running) page.brightness = SessionStatus.brightness }
  }

  // Stream levels through one `omarchy-brightness-display --stream` writer
  // while the slider moves, matching the control center. Close it after the
  // drag settles or when the page hides so SessionStatus updates resume.
  function setBrightness(value) {
    page.brightness = Math.max(1, Math.min(100, value * 100))
    if (brightnessSet.running) brightnessSet.write(page.brightness.toFixed(2) + "\n")
    else brightnessSet.running = true
    brightnessIdle.restart()
  }
  Process {
    id: brightnessSet
    command: ["omarchy-brightness-display", "--stream"]
    stdinEnabled: true
    onStarted: write(page.brightness.toFixed(2) + "\n")
  }
  Timer {
    id: brightnessIdle
    interval: 2000
    onTriggered: brightnessSet.running = false
  }
  onVisibleChanged: if (!visible) { brightnessIdle.stop(); brightnessSet.running = false }
  Component.onDestruction: { brightnessIdle.stop(); brightnessSet.running = false }

  Column {
    id: column
    width: page.width
    spacing: Style.space(14)

    SettingsBox {
      settings: page.settings
      width: parent.width
      title: Commons.I18n.t("settings.brightness")
      visible: page.brightness >= 0
      SettingsSlider {
        settings: page.settings
        first: true
        glyph: "󰃞"
        level: page.brightness / 100
        onMoved: function(value) { page.setBrightness(value) }
      }
      SettingsItem {
        visible: page.autoAvailable
        settings: page.settings
        label: Commons.I18n.t("settings.autoBrightness")
        isSwitch: true
        switchOn: page.autoOn
        onActivated: {
          Quickshell.execDetached(["omarchy-auto-brightness", page.autoOn ? "off" : "on"])
        }
      }
    }

    SettingsBox {
      settings: page.settings
      width: parent.width
      SettingsItem {
        settings: page.settings
        first: true
        label: Commons.I18n.t("settings.rotationLock")
        usable: rotationLock.sensor
        isSwitch: true
        switchOn: rotationLock.locked
        onActivated: rotationLock.toggle()
      }
    }

    SettingsBox {
      settings: page.settings
      width: parent.width

      SettingsItem {
        settings: page.settings
        first: true
        glyph: "󰍹"
        label: Commons.I18n.t("settings.alwaysOnDisplay", "Always on display")
        detail: Commons.I18n.t("settings.alwaysOnDisplayDetail", "Keep the display on and prevent idle sleep")
        isSwitch: true
        switchOn: page.alwaysOn
        onActivated: page.toggleAlwaysOn()
      }

      SettingsItem {
        settings: page.settings
        glyph: "󰔚"
        label: Commons.I18n.t("settings.screenOffAfter", "Screen off after")
        detail: page.alwaysOn
          ? Commons.I18n.t("settings.screenOffAfterAlwaysOn", "Ignored while Always on display is on")
          : Commons.I18n.t("settings.screenOffAfterDetail", "Turn the display off without locking; any input wakes it")
        value: Model.screenOffLabel(page.config, function(key, fallback) { return Commons.I18n.t(key, fallback) })
        usable: !page.alwaysOn
        onActivated: page.cycleScreenOff()
      }
    }
  }
}
