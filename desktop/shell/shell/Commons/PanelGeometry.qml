pragma Singleton
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import QtQuick
import "../plugins/bar/BarModel.js" as BarModel

// Orchard: what the panel itself looks like: the display cutouts (a camera notch) and
// rounded corners the platform's package describes, the device-tree
// compatibles that tell panels with the same mode apart, and the physical
// mode of each output. The bar and the lock screen both keep clear of the
// notch and the corners with it (see BarModel.cornerInset, notchEars). One shared instance: a single
// wlr-randr probe, whatever the number of bars and lock surfaces.
Singleton {
  id: geometry

  // Display cutouts (a camera notch) the platform's own package describes in
  // the fixed platform root, which no environment variable moves. Most machines
  // have none. It is read as the shell starts (blockLoading), so a surface
  // knows before it maps whether its screen may have one. See
  // BarModel.parseCutouts.
  // Read synchronously at startup (the FileView blocks loading, so the bar
  // knows before it maps whether its screen may have a cutout), then kept
  // current by its load handlers below. Binding this to the missing flag
  // the handlers write — as it was — loops on every shell start.
  property var displayCutouts: BarModel.parseCutouts(displayCutoutsFile.text())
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
      geometry.displayCutouts = BarModel.parseCutouts(text())
    }
    onLoadFailed: {
      missing = true
      geometry.displayCutouts = []
    }
    onFileChanged: reload()
  }

  // Orchard: the 12.9-inch iPad Pros with square and rounded corners share
  // the same physical mode. The device-tree compatible distinguishes them.
  readonly property var panelCompatibles: String(panelCompatibleFile.text() || "").split("\0")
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
