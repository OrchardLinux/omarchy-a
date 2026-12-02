import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons

// Display: brightness (and following the light, where there is a sensor) and
// rotation lock, through the commands the control center uses; the menu's
// display rows (Night Light, Monitors, ...) follow under it.
Item {
  id: page

  property var settings: null
  width: parent ? parent.width : 0
  height: column.height

  readonly property var rotation: SessionStatus.rotation

  property int brightness: SessionStatus.brightness     // percent, -1 until read (or no backlight)
  readonly property bool autoAvailable: SessionStatus.autoAvailable
  readonly property bool autoOn: SessionStatus.autoOn
  Component.onCompleted: SessionStatus.refreshBrightness()

  Connections {
    target: SessionStatus
    function onBrightnessChanged() { if (!brightnessSet.running) page.brightness = SessionStatus.brightness }
  }

  // As the control center sets it: no OSD, and one command for a burst of moves.
  // The screen follows the finger while it drags: one write at a time, and
  // a level moved to during a write is written as soon as that one ends.
  property bool brightnessQueued: false
  function setBrightness(value) {
    page.brightness = Math.max(1, Math.min(100, Math.round(value * 100)))
    writeBrightness()
  }
  function writeBrightness() {
    if (brightnessSet.running) { page.brightnessQueued = true; return }
    page.brightnessQueued = false
    brightnessSet.command = ["omarchy-brightness-display", "--no-osd", page.brightness + "%"]
    brightnessSet.running = true
  }
  Process {
    id: brightnessSet
    onRunningChanged: if (!running && page.brightnessQueued) page.writeBrightness()
  }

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
        usable: rotation.sensor
        isSwitch: true
        switchOn: rotation.locked
        onActivated: {
          Quickshell.execDetached(["omarchy-rotation-lock", rotation.locked ? "off" : "on"])
          rotation.locked = !rotation.locked
        }
      }
    }
  }
}
