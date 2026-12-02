import Quickshell
import Quickshell.Io

// Closing the input pipe releases the keyboard even when a different surface
// (such as the launcher) takes over before the opening command has run.
Process {
  id: session
  required property string action
  required property bool active
  command: [(Quickshell.env("OMARCHY_PATH") || "/usr/share/omarchy") + "/bin/omarchy-keyboard", action + "-while-open"]
  stdinEnabled: active
  function startIfActive() { if (active && !running) running = true }
  onActiveChanged: if (active) Qt.callLater(startIfActive)
  onExited: function(code) { if (!code && active) Qt.callLater(startIfActive) }
}
