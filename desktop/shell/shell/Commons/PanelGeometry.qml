pragma Singleton
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import QtQuick
import "../plugins/bar/BarModel.js" as BarModel

// Orchard: what the panel itself looks like: its rounded corners and camera
// notch, from orchard's screen data for this board (Apple's own, see
// BarModel.parseScreens) or from a platform package's display cutouts, and the
// physical mode of each output. The bar and the lock screen both keep clear of
// the notch and the corners with it (see BarModel.cornerInset, notchEars). One
// shared instance: a single wlr-randr probe, whatever the number of bars and
// lock surfaces.
Singleton {
  id: geometry

  // Display cutouts (a camera notch) a platform's own package describes in
  // the fixed platform root, which no environment variable moves, and the
  // shape orchard describes for this board's screen. Most machines have
  // neither. Both are read as the shell starts (blockLoading), so a surface
  // knows before it maps whether its screen may have one, then kept current by
  // the load handlers below. Binding this to the missing flags the handlers
  // write loops on every shell start.
  property var displayCutouts: geometry.cutoutsFrom(displayCutoutsFile.text(), screensFile.text())
  function cutoutsFrom(cutoutsText, screensText) {
    return BarModel.parseCutouts(cutoutsText).concat(BarModel.parseScreens(screensText, geometry.panelCompatibles))
  }
  function refreshCutouts() {
    geometry.displayCutouts = geometry.cutoutsFrom(displayCutoutsFile.missing ? "" : displayCutoutsFile.text(),
      screensFile.missing ? "" : screensFile.text())
  }
  FileView {
    id: displayCutoutsFile

    // A file that went away describes nothing, whatever text() still holds.
    property bool missing: false

    path: "/usr/share/omarchy-platform/display-cutouts.json"
    blockLoading: true
    watchChanges: true
    printErrors: false
    onLoaded: {
      missing = false
      geometry.refreshCutouts()
    }
    onLoadFailed: {
      missing = true
      geometry.refreshCutouts()
    }
    onFileChanged: reload()
  }
  // Orchard's platform layer writes it with the kernel; an update replaces it.
  FileView {
    id: screensFile

    property bool missing: false

    path: "/usr/lib/orchard/screens.json"
    blockLoading: true
    watchChanges: true
    printErrors: false
    onLoaded: {
      missing = false
      geometry.refreshCutouts()
    }
    onLoadFailed: {
      missing = true
      geometry.refreshCutouts()
    }
    onFileChanged: reload()
  }

  // Orchard: the board's device-tree compatibles, most specific first, which
  // pick its entry in orchard's screen data.
  readonly property var panelCompatibles: String(panelCompatibleFile.text() || "").split("\0").filter(function(value) { return value !== "" })
  FileView {
    id: panelCompatibleFile
    path: "/sys/firmware/devicetree/base/compatible"
    blockLoading: true
    printErrors: false
  }

  // Orchard: Labwc supplies the physical mode through wlr-randr. Qt's
  // whole-number devicePixelRatio can't rebuild it at a fractional scale.
  readonly property bool usingHyprland: !!Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE")
  property var outputModes: ({})
  readonly property var outputGeometry: {
    var list = []
    var screens = Quickshell.screens
    for (var i = 0; i < screens.length; i++) {
      var screen = screens[i]
      list.push([screen.width, screen.height, screen.devicePixelRatio, screen.orientation])
    }
    return list
  }
  onOutputGeometryChanged: Qt.callLater(geometry.refreshOutputModes)
  Component.onCompleted: Qt.callLater(geometry.refreshOutputModes)

  function refreshOutputModes() {
    if (geometry.usingHyprland) return
    if (outputModeProbe.running) {
      outputModeProbe.refreshPending = true
      return
    }
    outputModeProbe.refreshPending = false
    outputModeProbe.running = true
  }

  Process {
    id: outputModeProbe

    property bool refreshPending: false
    command: ["wlr-randr", "--json"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: geometry.outputModes = BarModel.parseRandrModes(text)
    }
    onExited: function(code) {
      if (code !== 0) geometry.outputModes = ({})
      if (refreshPending) Qt.callLater(geometry.refreshOutputModes)
    }
  }

  function modeFor(screen) {
    if (!screen) return null
    var monitor = geometry.usingHyprland ? Hyprland.monitorFor(screen) : null
    if (monitor && monitor.width > 0) {
      return {
        width: monitor.width,
        height: monitor.height,
        transform: monitor.lastIpcObject ? monitor.lastIpcObject.transform : 0,
        scale: monitor.lastIpcObject ? monitor.lastIpcObject.scale : 0
      }
    }
    return geometry.outputModes[screen.name]
  }
}
