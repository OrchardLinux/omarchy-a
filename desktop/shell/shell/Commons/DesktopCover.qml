pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Wayland

// Which screens lie behind a maximized or fullscreen window. The home screen
// and the wallpaper are layers of their own, each with two screen-sized
// buffers, which stay in memory while an app is in front. Behind one, they
// shrink their surface to a single pixel (DesktopCover.covers) and grow it
// again when the desktop is about to show: the window, its scene and its
// textures stay, so that takes a frame or two and not a new window's second.
Singleton {
  id: cover

  // Screen names under such a window; "*" for a window that names no screen.
  readonly property var under: {
    var names = {}
    var windows = ToplevelManager.toplevels.values
    for (var i = 0; i < windows.length; i++) {
      var window = windows[i]
      if (window.minimized || !(window.maximized || window.fullscreen)) continue
      var screens = window.screens
      if (screens.length === 0) names["*"] = true
      for (var s = 0; s < screens.length; s++) names[screens[s].name] = true
    }
    return names
  }
  readonly property string underKey: Object.keys(under).sort().join(" ")
  // labwc's overview shows the dimmed desktop behind its cards.
  property bool overview: false
  // A window that has just opened is still on its way over the desktop, and
  // one that is about to go (Home) leaves it in sight before it says so.
  property bool settled: false

  onUnderKeyChanged: reveal()
  onOverviewChanged: reveal()

  // The desktop is about to be seen: grow now, and shrink again only after
  // the windows have stayed in front for a while.
  function reveal() {
    settled = false
    if (underKey !== "") settle.restart()
    else settle.stop()
  }

  function covers(screen) {
    return settled && !overview && !!screen && (under[screen.name] === true || under["*"] === true)
  }

  Timer {
    id: settle
    interval: 2000
    onTriggered: cover.settled = true
  }
}
