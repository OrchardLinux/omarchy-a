pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io

// Menu definitions and package transactions invalidate command availability.
// Keep the result here while windows and their individual pages come and go.
Singleton {
  id: root
  property var hardware: null
  property bool settled: false
  property var unavailableReaders: ({})
  function hasReader(name) { return settled && !unavailableReaders[name] }
  // Only on an answer: for a command whose absence leaves a button that does nothing.
  property bool probed: false
  function hasCommand(name) { return probed && !unavailableReaders[name] }
  property var missing: ({})
  property var hyprland: ({})
  readonly property bool hypr: !!Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE")
  property var names: []
  property bool dirty: true
  signal updated()

  function configure(commands) {
    var next = Object.keys(commands).sort()
    if (next.join(" ") === names.join(" ")) return
    names = next
    invalidate()
  }
  function invalidate() {
    dirty = true
    Qt.callLater(start)
  }
  function start() {
    if (!Startup.ready || reader.running || !dirty) return
    dirty = false
    reader.command = ["python3", Quickshell.env("OMARCHY_PATH") + "/shell/services/shell-facts.py",
                      hardware ? "commands" : "session"].concat(names)
    reader.running = true
  }
  AfterStartup { onTriggered: root.start() }
  Process {
    id: reader
    stdout: StdioCollector { id: result; waitForEnd: true }
    onExited: function(code) {
      if (code === 0) {
        var facts = JSON.parse(result.text)
        root.unavailableReaders = facts.unavailableReaders || {}
        root.probed = true
        root.missing = facts.missing
        root.hyprland = facts.hyprland
        if (facts.hardware) root.hardware = facts.hardware
      }
      root.settled = true
      root.updated()
      if (root.dirty) Qt.callLater(root.start)
    }
  }
}
