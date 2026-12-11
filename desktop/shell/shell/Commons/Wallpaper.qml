pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// Desktop, lock and lock preload share one decode only when they ask for the same size.
Singleton {
  id: wallpaper

  property int revision: 0

  // Tablets decode a square on the long edge, so turning the screen decodes nothing again.
  readonly property bool tablet: Quickshell.env("OMARCHY_TOUCH_MODE") === "1"

  function decodeSize(native, width, height) {
    if (tablet) width = height = Math.max(width, height)
    if (native && native.width > 0 && native.height > 0
        && (native.width < width || native.height < height))
      return Qt.size(native.width, native.height)
    return Qt.size(width, height)
  }

  // The shell decodes a screen-sized copy of the wallpaper, not the file
  // itself (Commons/wallpaper-copy.sh): Qt's WebP reader decodes a stock
  // wallpaper at full size, about 100 MB, before scaling it. The copy is made
  // once, when a wallpaper or theme is set, and kept in ~/.cache/omarchy; it
  // has the size decodeSize asks for, of the largest screen.
  readonly property size copyBox: {
    var width = 0
    var height = 0
    var screens = Quickshell.screens
    for (var i = 0; i < screens.length; i++) {
      var w = Math.ceil(screens[i].width * screens[i].devicePixelRatio)
      var h = Math.ceil(screens[i].height * screens[i].devicePixelRatio)
      if (w * h > width * height) { width = w; height = h }
    }
    return decodeSize(null, width, height)
  }
  // Wallpaper path -> the path to decode: its copy, or itself when there is none.
  property var copies: ({})
  property var copyQueue: []

  // The file to decode for a wallpaper path; "" while its copy is looked up,
  // so the original is never decoded at full size in the meantime. Videos and
  // anything the lookup cannot copy decode as they are.
  function display(path) {
    if (!path || Util.isVideoPath(path)) return path
    var copy = copies[path]
    if (copy !== undefined) return copy
    if (copyBox.width <= 0) return ""
    queueCopy(path)
    return ""
  }

  // A copy that will not load (its cache was cleared) gives way to the original.
  function dropCopy(copyPath) {
    var known = Object.assign({}, copies)
    var changed = false
    for (var path in known) {
      if (known[path] === copyPath && path !== copyPath) { known[path] = path; changed = true }
    }
    if (changed) copies = known
  }

  function queueCopy(path) {
    if (copyQueue.indexOf(path) === -1) copyQueue.push(path)
    Qt.callLater(nextCopy)
  }

  // A file changed in place or a new screen: look each known one up again,
  // keeping what is on screen until the answer comes.
  function recheckCopies() {
    for (var path in copies) queueCopy(path)
  }
  onRevisionChanged: recheckCopies()
  onCopyBoxChanged: recheckCopies()

  function nextCopy() {
    if (copyProc.running || copyQueue.length === 0 || copyBox.width <= 0) return
    copyProc.path = copyQueue.shift()
    copyProc.code = -1
    copyProc.command = ["bash", Quickshell.shellDir + "/Commons/wallpaper-copy.sh", copyProc.path,
                        String(copyBox.width), String(copyBox.height)].concat(tablet ? ["crop"] : [])
    copyProc.running = true
  }

  Process {
    id: copyProc
    property string path: ""
    property int code: -1
    stdout: StdioCollector { id: copyOutput; waitForEnd: true }
    onExited: function(exitCode) { code = exitCode }
    // Also after a start that failed, which reports no exit.
    onRunningChanged: {
      if (running) return
      var copy = code === 0 ? String(copyOutput.text || "").trim() : ""
      var known = Object.assign({}, wallpaper.copies)
      delete known[path]
      known[path] = copy || path
      // Each theme switch names new paths: keep the last few, newest last.
      var paths = Object.keys(known)
      for (var i = 0; i < paths.length - 8; i++) delete known[paths[i]]
      wallpaper.copies = known
      Qt.callLater(wallpaper.nextCopy)
    }
  }
}
