import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons as Commons

// A handle on the on-screen keyboard's top edge. Pulling it down, or tapping
// it, puts the keyboard away as the person's choice (omarchy-keyboard hide):
// it stays away until the next tap on a text field. The keyboard itself also
// goes down with a drag that starts on a key; the handle shows that it can,
// and is a place to take hold of that never types.
//
// wvkbd draws only keys, so the handle is a small surface of its own, shown
// while the keyboard is up (omarchy-keyboard-visible, which the shell reads).
// It keeps clear of the keyboard's exclusive zone, which puts it just above
// the keyboard, on the output the compositor gave the keyboard.
Item {
  id: root

  property var shell: null
  property var manifest: null

  readonly property bool keyboardVisible: !!(shell && shell.keyboardVisible)
  readonly property int pullDistance: 24
  // Put away at once: the keyboard's slide out reports it gone only at its end.
  property bool dismissing: false
  onKeyboardVisibleChanged: dismissing = false

  function hideKeyboard() {
    dismissing = true
    dismissTimeout.restart()
    Quickshell.execDetached([Quickshell.env("OMARCHY_PATH") + "/bin/omarchy-keyboard", "hide"])
  }

  // A hide that never lands (no keyboard process) must not lose the handle.
  Timer {
    id: dismissTimeout
    interval: 1000
    onTriggered: root.dismissing = false
  }

  PanelWindow {
    id: handle

    property real pull: 0

    visible: root.keyboardVisible && !root.dismissing
    color: "transparent"
    anchors { bottom: true }
    implicitWidth: 150
    implicitHeight: 24
    exclusionMode: ExclusionMode.Normal
    exclusiveZone: 0
    WlrLayershell.namespace: "omarchy-keyboard-handle"
    // wvkbd's layer: above the shell's touch surfaces as the keyboard is.
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

    // A tab on the keyboard's top edge, in its background, with a grip on it.
    Rectangle {
      anchors.fill: parent
      topLeftRadius: 12
      topRightRadius: 12
      color: Commons.Color.background

      Rectangle {
        anchors.centerIn: parent
        anchors.verticalCenterOffset: Math.min(8, handle.pull * 0.2) + 1
        width: 44
        height: 5
        radius: 2.5
        color: Commons.Color.foreground
        opacity: handle.pull > root.pullDistance ? 1 : 0.6
      }
    }

    DragHandler {
      target: null
      xAxis.enabled: false
      dragThreshold: 4
      onTranslationChanged: if (active && translation.y !== 0) handle.pull = Math.max(0, translation.y)
      onActiveChanged: {
        if (active) { handle.pull = 0; return }
        if (handle.pull > root.pullDistance) root.hideKeyboard()
        handle.pull = 0
      }
    }

    TapHandler {
      onTapped: root.hideKeyboard()
    }
  }
}
