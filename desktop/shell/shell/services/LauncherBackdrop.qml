import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons

Item {
  id: root
  property var backgroundService
  readonly property string stateDir: Quickshell.env("HOME") + "/.local/state/omarchy"
  readonly property bool opaque: Lite.enabled || !frosted.present
  readonly property string currentBackground: backgroundService ? backgroundService.currentBackground : ""
  readonly property string wallpaper: {
    var path = currentBackground || linkTarget
    return Util.isVideoPath(path) ? "" : path
  }
  property string linkTarget: ""

  FileView {
    id: frosted
    property bool present: false
    path: Startup.ready && !Lite.enabled ? root.stateDir + "/toggles/launcher-frosted" : ""
    watchChanges: true
    printErrors: false
    onLoaded: present = true
    onLoadFailed: present = false
    onFileChanged: reload()
  }

  // With the background plugin disabled (e.g. swaybg), follow the same link.
  FileView {
    id: backgroundLink
    path: !root.opaque && !root.currentBackground ? root.stateDir + "/current/background" : ""
    preload: false
    watchChanges: true
    onPathChanged: if (path) Qt.callLater(resolveLink)
    onFileChanged: resolveLink()
    property bool pending: false
    function resolveLink() {
      if (readLink.running) pending = true
      else if (path) readLink.running = true
    }
  }
  Process {
    id: readLink
    command: ["readlink", "-f", backgroundLink.path]
    stdout: StdioCollector { id: linkOutput }
    onExited: {
      root.linkTarget = linkOutput.text.trim()
      if (backgroundLink.pending) {
        backgroundLink.pending = false
        Qt.callLater(backgroundLink.resolveLink)
      }
    }
  }

  // The frosted background: one file per wallpaper, theme colour and
  // orientation, in the runtime directory. Both orientations are made
  // together, so turning the iPad only switches between two ready images.
  // How much of the theme's menu background lies over the blurred wallpaper.
  readonly property real backdropTint: 0.8
  readonly property color backdropColor: Commons.Color.menu.background
  // Everything but the size: what makes a background outdated.
  readonly property string backdropLook: wallpaper && !opaque
    ? ["frosted4", wallpaper, Math.round(backdropColor.r * 255), Math.round(backdropColor.g * 255), Math.round(backdropColor.b * 255), backdropTint].join("|") : ""
  // key -> path of the backgrounds made so far
  property var backdropSaved: ({})
  property var backdropQueue: []
  function cachedPath(width, height) {
    return backdropSaved[backdropKeyFor(width, height)] || ""
  }

  function backdropKeyFor(width, height) {
    return root.backdropLook && width > 0 && height > 0 ? root.backdropLook + "|" + width + "x" + height : ""
  }

  function backdropPathFor(key) {
    return (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/omarchy-launcher-backdrop-" + Qt.md5(key) + ".png"
  }

  // Prepare both orientations for every output independently of launcher visibility.
  readonly property var wantedKeys: {
    var keys = []
    for (var screen of Quickshell.screens) {
      var w = Math.round(screen.width * screen.devicePixelRatio)
      var h = Math.round(screen.height * screen.devicePixelRatio)
      for (var key of [backdropKeyFor(w, h), backdropKeyFor(h, w)])
        if (key && keys.indexOf(key) < 0) keys.push(key)
    }
    return keys
  }
  onWantedKeysChanged: Qt.callLater(updateQueue)
  function updateQueue() {
    backdropQueue = wantedKeys.filter(key => !backdropSaved[key] && !(backdropProc.running && backdropProc.key === key))
    if (!backdropProc.running) makeNextBackdrop()
  }

  function makeNextBackdrop() {
    if (root.backdropQueue.length === 0) return
    var key = root.backdropQueue[0]
    root.backdropQueue = root.backdropQueue.slice(1)
    var size = key.substring(key.lastIndexOf("|") + 1).split("x")
    var look = key.split("|")
    backdropProc.key = key
    backdropProc.command = [Quickshell.env("OMARCHY_PATH") + "/bin/omarchy-launcher-backdrop", root.wallpaper,
      root.backdropPathFor(key), size[0], size[1], look[2], look[3], look[4], look[5]]
    backdropProc.running = true
  }

  Process {
    id: backdropProc
    property string key: ""
    onExited: function(exitCode) {
      if (exitCode === 0) {
        var saved = ({})
        for (var k in root.backdropSaved) {
          // A background of an earlier wallpaper or theme colour is not
          // needed again; both orientations of the current one are.
          if (k.indexOf(root.backdropLook + "|") === 0) saved[k] = root.backdropSaved[k]
          else Quickshell.execDetached(["rm", "-f", root.backdropSaved[k]])
        }
        if (key.indexOf(root.backdropLook + "|") === 0) saved[key] = root.backdropPathFor(key)
        else Quickshell.execDetached(["rm", "-f", root.backdropPathFor(key)])
        root.backdropSaved = saved
      }
      Qt.callLater(root.makeNextBackdrop)
    }
  }
}
