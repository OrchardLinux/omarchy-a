import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// What Power held offers, as on a phone: Lock, Log out, Restart, Power off
// (in the theme's urgent colour), and Omarchy Menu for everything else, on a
// card in the app menu's style, centred over the screen under the app menu's
// overlay. The icons are the Omarchy menu's own for the same actions.
// A tap beside it, or Escape, puts it away. The power daemon opens it
// (omarchy-power-hold → omarchy-shell omarchy.home powerMenu).
Item {
  id: root

  property bool opened: false

  function open() { root.opened = true }
  function close() { root.opened = false }
  function toggle() { root.opened = !root.opened }

  readonly property var entries: [
    { text: Commons.I18n.t("power.lock"), icon: "\uf023", command: ["omarchy-system-lock"] },
    { text: Commons.I18n.t("power.logout"), icon: "\u{f0343}", command: ["omarchy-system", "logout"] },
    { text: Commons.I18n.t("power.restart"), icon: "\u{f0709}", command: ["omarchy-system", "reboot"] },
    { text: Commons.I18n.t("power.off"), icon: "\u{f0425}", urgent: true, command: ["omarchy-system", "shutdown"] },
    { text: Commons.I18n.t("power.menu"), icon: "\ue900", iconFont: "omarchy",
      command: ["omarchy-shell", "shell", "toggle", "omarchy.menu", "{\"menu\":\"root\"}"] }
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

      // Over the screen, the app menu's overlay: the card stands out.
      Rectangle {
        anchors.fill: parent
        color: Commons.Color.menu.scrim
      }

      // A tap beside the card only puts it away.
      MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        onPressed: root.close()
      }

      BorderSurface {
        id: card
        anchors.centerIn: parent
        // The Omarchy menu's card: its width, padding and row spacing.
        width: Math.min(Style.space(300), parent.width - Style.gapsOut * 2)
        // Border and padding on every side, so the bottom matches the rest.
        height: column.implicitHeight + contentTopInset + contentBottomInset
        radius: Style.cornerRadius
        color: Commons.Color.popups.background
        borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Style.normalBorderWidth)
        padding: Style.spacing.panelPadding

        MouseArea { anchors.fill: parent }

        Column {
          id: column
          x: card.contentLeftInset
          y: card.contentTopInset
          width: card.width - card.contentLeftInset - card.contentRightInset
          spacing: Style.spacing.xs

          Repeater {
            model: root.entries
            MenuRow {
              required property var modelData
              large: true
              text: modelData.text
              icon: modelData.icon
              iconFont: modelData.iconFont || Style.font.menuFamily
              tint: modelData.urgent ? Commons.Color.urgent : Commons.Color.popups.text
              onTriggered: root.run(modelData)
            }
          }
        }
      }
    }
  }
}
