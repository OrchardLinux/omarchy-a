pragma Singleton

import QtQuick
import Quickshell

QtObject {
  readonly property bool enabled: Quickshell.env("OMARCHY_SHELL_LITE") === "1"

  function duration(ms) {
    return enabled ? Math.min(ms, 80) : ms
  }
}
