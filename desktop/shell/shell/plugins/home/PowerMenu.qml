import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// What Power held offers, as on a phone: Lock, Log out, Restart, Power off,
// on a card in the app menu's style, centred over whatever is on screen.
// A tap beside it, or Escape, puts it away. The power daemon opens it
// (omarchy-power-hold → omarchy-shell omarchy.home powerMenu).
Item {
  id: root

  property bool opened: false

  function open() { root.opened = true }
  function close() { root.opened = false }
  function toggle() { root.opened = !root.opened }

  readonly property var entries: [
    { text: Commons.I18n.t("power.lock"), command: ["omarchy-system-lock"] },
    { text: Commons.I18n.t("power.logout"), command: ["omarchy-system", "logout"] },
    { text: Commons.I18n.t("power.restart"), command: ["omarchy-system", "reboot"] },
    { text: Commons.I18n.t("power.off"), command: ["omarchy-system", "shutdown"] }
  ]

  function run(entry) {
    root.close()
    Quickshell.execDetached(entry.command)
  }

  OverlayWindow {
    id: panel
    shown: root.opened
    WlrLayershell.namespace: "omarchy-power-menu"

    Item {
      anchors.fill: parent
      focus: true
      Keys.onEscapePressed: root.close()

      // A tap beside the card only puts it away.
      MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        onPressed: root.close()
      }

      BorderSurface {
        id: card
        anchors.centerIn: parent
        width: Math.max(Style.space(240), column.implicitWidth) + padding * 2
        height: column.implicitHeight + padding * 2
        radius: Style.cornerRadius
        color: Commons.Color.popups.background
        borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Style.normalBorderWidth)
        padding: Style.spacing.sm

        MouseArea { anchors.fill: parent }

        Column {
          id: column
          x: card.contentLeftInset
          y: card.contentTopInset
          width: card.width - card.contentLeftInset - card.contentRightInset

          Repeater {
            model: root.entries
            MenuRow {
              required property var modelData
              text: modelData.text
              onTriggered: root.run(modelData)
            }
          }
        }
      }
    }
  }
}
