import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Ui

// The camera-shutter flash of a screenshot, as on iOS: white over the whole
// screen, fading out. omarchy-capture-screenshot calls it once the shot is
// taken, so the flash is never in the picture.
Item {
  id: root

  property bool opened: false

  function flash() {
    flashWindow.load().play()
  }

  ShellIpc {
    target: "flash"
    function show(): string { root.flash(); return "ok" }
    function ping(): string { return "ok" }
  }

  OnDemandLoader { id: flashWindow; requested: root.opened; sourceComponent: windowComponent }
  property Component windowComponent: OverlayWindow {
    id: panel
    function play() {
      flashAnimation.stop()
      white.opacity = 0
      root.opened = true
      flashAnimation.start()
    }
    shown: root.opened
    shownKeyboardFocus: WlrKeyboardFocus.None
    WlrLayershell.namespace: "omarchy-flash"
    // Visual only: taps go to whatever is below.
    mask: Region {}

    Rectangle {
      id: white
      anchors.fill: parent
      color: "white"
      opacity: 0
    }

    // Full white at once, then a gentle fade.
    SequentialAnimation {
      id: flashAnimation
      PropertyAction { target: white; property: "opacity"; value: 0.95 }
      NumberAnimation { target: white; property: "opacity"; to: 0; duration: Lite.duration(500); easing.type: Easing.InOutSine }
      onFinished: root.opened = false
    }
  }
}
