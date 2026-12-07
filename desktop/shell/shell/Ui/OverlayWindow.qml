import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Wayland
import qs.Commons as Commons

// Map a fresh fullscreen surface on each open. Keep its first frames
// transparent until Qt receives the output's scale, so it opens sharp without
// retaining a parked surface that can be closed when a monitor disconnects.
PanelWindow {
  id: window

  // Whether the overlay is showing. Drive this instead of visible.
  property bool shown: false
  // Native keyboard remains the topmost Overlay surface on the iPad.
  property int shownLayer: Quickshell.env("OMARCHY_TOUCH_MODE") === "1" ? WlrLayer.Top : WlrLayer.Overlay
  property int shownKeyboardFocus: WlrKeyboardFocus.Exclusive

  property var targetScreen: null
  readonly property bool usingHyprland: !!Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE")
  readonly property var layerShell: window.WlrLayershell
  // Orchard's Quickshell (OrchardLinux/packages, packages/quickshell) adds
  // WlrLayershell.keepAlive. Without it every overlay behaves as before.
  readonly property bool supportsKeepAlive: !!layerShell && ("keepAlive" in layerShell)
  // Whether kept windows are in effect: that Quickshell, not on Hyprland
  // (fresh windows when monitors disconnect), and neither switch at 0.
  readonly property bool keepAliveAvailable: supportsKeepAlive && !usingHyprland
    && Quickshell.env("OMARCHY_OVERLAY_KEEP_ALIVE") !== "0"
    && Quickshell.env("QS_LAYERSHELL_KEEP_ALIVE") !== "0"
  // Once geometry is ready, show a visible first animation frame instead of
  // spending another frame fully transparent. Measured with kept windows only,
  // so only with them. Set to 0 to compare reveal timing.
  readonly property bool fastReveal: keepAliveAvailable && Quickshell.env("OMARCHY_OVERLAY_FAST_REVEAL") !== "0"
  readonly property var targetMonitor: {
    var monitors = Hyprland.monitors.values
    for (var i = 0; i < monitors.length; i++) {
      if (targetScreen && monitors[i].name === targetScreen.name) return monitors[i]
    }
    return null
  }

  // Wait for fullscreen geometry as well as scale so no smaller opening frame
  // is stretched across the output. Fractional scale uses units of 1/120;
  // compare in those units to tolerate floating point rounding.
  readonly property bool contentReady: shown && backingWindowVisible && !!targetScreen
    && width === targetScreen.width && height === targetScreen.height
    && (!usingHyprland || (!!targetMonitor && Math.round(devicePixelRatio * 120) === Math.round(targetMonitor.scale * 120)))
  property bool contentRevealed: false

  onContentReadyChanged: {
    if (fastReveal && !usingHyprland) {
      contentRevealed = contentReady
      return
    }
    contentRevealed = false
    // Resize and scale notifications arrive while Qt is still updating the
    // window. Reveal on the next turn, once its content layout has caught up.
    if (contentReady) Qt.callLater(function() {
      if (window.contentReady) window.contentRevealed = true
    })
  }

  function focusedScreen() {
    var monitor = Hyprland.focusedMonitor
    var name = monitor ? String(monitor.name || "") : ""
    for (var i = 0; i < Quickshell.screens.length; i++) {
      if (Quickshell.screens[i].name === name) return Quickshell.screens[i]
    }
    return Quickshell.screens.length > 0 ? Quickshell.screens[0] : null
  }

  // Live monitor scaling does not emit a Hyprland monitor event, so its cached
  // scale can lag behind Qt. Refresh on opening and on scale changes while open.
  onShownChanged: {
    targetScreen = shown ? focusedScreen() : null
    if (shown && usingHyprland) Hyprland.refreshMonitors()
  }
  onDevicePixelRatioChanged: if (shown && usingHyprland) Hyprland.refreshMonitors()

  Connections {
    target: Quickshell
    function onScreensChanged() {
      if (window.shown && Quickshell.screens.indexOf(window.targetScreen) < 0) {
        window.targetScreen = null
        // Let the removed output finish closing its old window before mapping
        // a replacement, rather than recreating it during Qt's teardown.
        Qt.callLater(function() {
          if (window.shown && !window.targetScreen) window.targetScreen = window.focusedScreen()
        })
      }
    }
  }

  visible: shown && !!targetScreen && (!usingHyprland || !!targetMonitor)
  screen: targetScreen
  anchors { top: true; left: true; bottom: true; right: true }
  color: "transparent"
  exclusionMode: ExclusionMode.Ignore
  WlrLayershell.layer: shownLayer
  WlrLayershell.keyboardFocus: shownKeyboardFocus

  // Opacity preserves keyboard handling while the scale arrives, including
  // search keystrokes and Escape pressed immediately after opening.
  Binding {
    target: window.contentItem
    property: "opacity"
    value: window.contentRevealed ? 1 : 0
  }

  // Right-to-left languages read the overlay mirrored.
  Binding {
    target: window.contentItem
    property: "LayoutMirroring.enabled"
    value: Commons.I18n.rightToLeft
  }
  Binding {
    target: window.contentItem
    property: "LayoutMirroring.childrenInherit"
    value: true
  }
}
