import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons as Commons

// Back: a swipe right from the left screen edge presses Escape for whatever
// has keyboard focus, which closes menus, dialogs and pickers and leaves most
// terminal apps. A "‹" bubble follows the finger and fills in once letting go
// would press it.
//
// The edge is a thin input-only strip over the middle of the screen's height:
// the top keeps app toolbars (a browser's own Back button) and the bottom
// keeps the bottom-edge swipe and the on-screen keyboard's keys. It widens
// only while a finger drags, and never takes keyboard focus, so Escape goes to
// the app or shell surface that had it.
Item {
  id: root

  property var shell: null
  property var manifest: null

  // Only in the touch session: a finger has no Escape key, while a mouse
  // would only lose clicks on the strip and a keyboard has Escape already.
  readonly property bool touchMode: Quickshell.env("OMARCHY_TOUCH_MODE") === "1"
  // wtype, which the package ships as omarchy-wtype: a key through the
  // compositor's virtual-keyboard protocol, as a keyboard would press it.
  readonly property var escapeCommand: ["/usr/libexec/omarchy-wtype", "-k", "Escape"]
  readonly property int edgeWidth: 14
  readonly property int dragWidth: 96
  readonly property int commitDistance: 60
  readonly property bool keyboardVisible: !!(shell && shell.keyboardVisible)

  Variants {
    model: root.touchMode ? Quickshell.screens : []

    PanelWindow {
      id: strip
      required property var modelData

      // The last real offset: on release the translation may read zero before
      // the handler lets go, so a zero is not taken as the finger's place.
      property real dx: 0
      property real dy: 0
      readonly property bool armed: dx > root.commitDistance && dx > 1.5 * Math.abs(dy)
      // The keyboard's height, as the menu and the panels reserve it: the
      // strip ends above it, so a key at its left edge stays a key.
      readonly property int keyboardInset: root.keyboardVisible
        ? (modelData.width > modelData.height ? 220 : 270) : 0
      readonly property int top: Math.round(modelData.height * 0.17)
      readonly property int bottom: Math.min(Math.round(modelData.height * 0.59),
                                             modelData.height - keyboardInset - 8)

      screen: modelData
      visible: bottom - top >= 48
      color: "transparent"
      anchors { top: true; left: true }
      margins.top: top
      implicitHeight: Math.max(1, bottom - top)
      implicitWidth: drag.active ? root.dragWidth : root.edgeWidth
      exclusionMode: ExclusionMode.Ignore
      WlrLayershell.namespace: "omarchy-edge-back"
      WlrLayershell.layer: WlrLayer.Overlay
      WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

      DragHandler {
        id: drag
        target: null
        dragThreshold: 8
        onTranslationChanged: {
          if (!active || (translation.x === 0 && translation.y === 0)) return
          strip.dx = Math.max(0, translation.x)
          strip.dy = translation.y
        }
        onActiveChanged: {
          if (active) { strip.dx = 0; strip.dy = 0; return }
          if (strip.armed) Quickshell.execDetached(root.escapeCommand)
          strip.dx = 0
          strip.dy = 0
        }
      }

      Rectangle {
        id: bubble
        visible: drag.active
        width: 40
        height: 40
        radius: 20
        x: Math.min(strip.width - width - 4, -width + strip.dx * 0.7)
        y: Math.max(0, Math.min(strip.height - height, drag.centroid.position.y - height / 2))
        color: strip.armed ? Commons.Color.foreground : Qt.alpha(Commons.Color.background, 0.85)
        border.width: 1
        border.color: Qt.alpha(Commons.Color.foreground, 0.6)

        Text {
          anchors.centerIn: parent
          anchors.horizontalCenterOffset: -1
          text: "‹"
          color: strip.armed ? Commons.Color.background : Commons.Color.foreground
          font.pixelSize: 28
          font.bold: true
        }
      }
    }
  }
}
