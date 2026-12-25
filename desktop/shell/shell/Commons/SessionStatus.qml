pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io
import "../plugins/panels/network" as Network
import "../plugins/status" as Status

Singleton {
  id: root
  property bool screenLocked: false
  readonly property Network.Status network: Network.Status {}
  readonly property Status.RotationLock rotation: Status.RotationLock {}

  readonly property string backlight: ShellFacts.hardware ? ShellFacts.hardware.backlight : ""
  readonly property bool autoAvailable: !!backlight && !!ShellFacts.hardware.lightSensor
  readonly property int brightness: {
    var max = Number(maxFile.text().trim())
    var raw = actualFile.text().trim() || brightnessFile.text().trim()
    return raw && max > 0 ? Math.round(Number(raw) * 100 / max) : -1
  }
  function refreshBrightness() {
    display.reread()
    config.reread()
    if (backlight) { brightnessFile.reload(); actualFile.reload() }
  }
  FileView { id: maxFile; path: root.backlight ? root.backlight + "/max_brightness" : ""; printErrors: false }
  FileView { id: actualFile; path: root.backlight ? root.backlight + "/actual_brightness" : ""; printErrors: false }
  FileView { id: brightnessFile; path: root.backlight ? root.backlight + "/brightness" : ""; printErrors: false }

  WatchedFile {
    id: display
    path: (Quickshell.env("XDG_STATE_HOME") || Quickshell.env("HOME") + "/.local/state") + "/omarchy/display"
  }
  WatchedFile {
    id: config
    path: (Quickshell.env("XDG_CONFIG_HOME") || Quickshell.env("HOME") + "/.config") + "/omarchy/als-brightness.conf"
  }
  readonly property bool autoOn: {
    var state = /^\s*auto_brightness\s*=\s*(on|off)\b/m.exec(display.text)
    if (state) return state[1] === "on"
    return /^\s*enabled\s*=\s*(on|yes|true|1)\s*(?:#.*)?$/mi.test(config.text)
  }
}
