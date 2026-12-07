import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import "../plugins/bar/BarModel.js" as BarModel

// Orchard: keep windows out of a camera notch's strip once a notched panel is
// turned. Upright, the top bar covers the notch (BarModel.notchFloor); turned
// to landscape the bar sits on a long edge and a maximized window's content
// at one short edge would lie under the notch. Like iOS's safe area, an
// invisible layer surface on that edge reserves the notch's depth, at the
// current scale. It exists only while the output is turned and has a notch;
// otherwise no surface is mapped (BarModel.notchSafeArea).
Variants {
  model: Quickshell.screens

  PanelWindow {
    id: strip
    required property var modelData

    screen: modelData
    readonly property var area: BarModel.notchSafeArea(PanelGeometry.displayCutouts, screen.name,
      screen.width, screen.height, screen.devicePixelRatio, PanelGeometry.modeFor(screen))

    visible: area !== null
    // The bar is a Top surface and is arranged first; this one sits in Bottom
    // so it starts beyond the bar and never pushes it.
    WlrLayershell.namespace: "omarchy-notch-safe-area"
    WlrLayershell.layer: WlrLayer.Bottom
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    exclusionMode: ExclusionMode.Normal
    exclusiveZone: area ? area.depth : 0
    anchors {
      left: !!area && area.edge !== "right"
      right: !!area && area.edge !== "left"
      top: !!area && area.edge !== "bottom"
      bottom: !!area && area.edge !== "top"
    }
    // Anchored along the whole edge it reserves, one thickness deep.
    implicitWidth: area && area.edge !== "bottom" ? area.depth : 0
    implicitHeight: area && area.edge === "bottom" ? area.depth : 0
    color: "transparent"
    // Nothing to see or touch: an empty input region.
    mask: Region {}
  }
}
