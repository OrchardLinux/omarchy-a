pragma Singleton

import QtQuick
import Quickshell

// Desktop, lock and lock preload share one decode only when they ask for the same size.
QtObject {
  property int revision: 0

  // Tablets decode a square on the long edge, so turning the screen decodes nothing again.
  readonly property bool tablet: Quickshell.env("OMARCHY_TOUCH_MODE") === "1"
  // Share of each edge to decode at, drawn scaled up (omarchy-launch-shell sets 0.5 on 1 GB devices).
  readonly property real scale: {
    var value = Number(Quickshell.env("OMARCHY_WALLPAPER_SCALE"))
    return value > 0 && value < 1 ? value : 1
  }

  function decodeSize(native, width, height) {
    if (tablet) width = height = Math.max(width, height)
    width = Math.ceil(width * scale)
    height = Math.ceil(height * scale)
    if (native && native.width > 0 && native.height > 0
        && (native.width < width || native.height < height))
      return Qt.size(native.width, native.height)
    return Qt.size(width, height)
  }
}
