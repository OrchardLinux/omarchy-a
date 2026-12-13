import QtQuick
import Quickshell
import Quickshell.Io
import "NightlightModel.js" as NightlightModel
import qs.Commons

Item {
  id: root

  // Injected by omarchy-shell (the first-party service loader).
  property var shell: null

  readonly property string helper: "/usr/libexec/omarchy-nightlight"
  readonly property int nightTemperature: 4000
  readonly property int dayTemperature: 6500

  // What the user chose, kept over shell restarts and reboots.
  property bool wanted: false
  // Whether the display takes a gamma table; a driver such as simpledrm has
  // none, and then there is no night light. Not known until the helper answers.
  property bool available: false
  readonly property int temperature: wanted && available ? nightTemperature : dayTemperature
  readonly property bool enabled: NightlightModel.isNightlight(temperature)

  function setNightlight(value) {
    var next = !!value
    if (root.wanted === next) return
    root.wanted = next
    stateFile.setText(next ? "1\n" : "")
  }

  function toggle() {
    setNightlight(!enabled)
  }

  function refresh() {
    if (!holder.running && !check.running) check.running = true
  }

  FileView {
    id: stateFile
    path: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/omarchy/nightlight"
    blockAllReads: true
    blockWrites: true
    printErrors: false
    Component.onCompleted: root.wanted = text().trim() === "1"
  }

  // The helper holds the gamma table for as long as it runs: the night light
  // is on while this process lives, and no process exists while it is off.
  Process {
    id: holder
    command: [root.helper, String(root.nightTemperature)]
    running: root.enabled && !check.running
    onExited: function(exitCode) {
      if (exitCode === 2) root.available = false
    }
  }

  // The running helper holds every output's gamma control, so the display is
  // only asked while no helper runs: once as the shell starts, before the
  // helper can, and on request after that.
  Process {
    id: check
    command: [root.helper, "--check"]
    onExited: function(exitCode) {
      root.available = exitCode !== 2
    }
  }

  Component.onCompleted: refresh()

  ShellIpc {
    target: "nightlight"

    function status(): string {
      return JSON.stringify({ enabled: root.enabled, available: root.available, temperature: root.temperature })
    }

    function refresh(): void {
      root.refresh()
    }

    function enable(): string {
      root.setNightlight(true)
      return root.enabled ? "enabled" : "unavailable"
    }

    function disable(): string {
      root.setNightlight(false)
      return "disabled"
    }

    function toggle(): string {
      root.toggle()
      return root.enabled ? "enabled" : root.wanted ? "unavailable" : "disabled"
    }
  }
}
