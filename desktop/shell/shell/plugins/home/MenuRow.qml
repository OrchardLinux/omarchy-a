import QtQuick
import qs.Commons
import qs.Commons as Commons

// A row of the home screen's menus (the app menu, the power menu): finger
// sized, the theme's popup text, ✓ for the current choice, the keyboard's
// highlight.
Rectangle {
  id: menuRow
  property string text: ""
  property bool checked: false
  property bool keyed: false
  signal triggered()

  width: parent ? parent.width : 0
  height: visible ? Math.max(Style.spacing.popupRowHeight, Style.space(44)) : 0
  radius: Style.cornerRadius
  color: menuRowMouse.pressed ? Style.pressedFillFor(Commons.Color.popups.text, Commons.Color.accent)
    : (keyed ? Commons.Color.menu.selectedBackground : (menuRowHover.hovered ? Style.hoverFill : "transparent"))
  border.width: keyed ? Math.max(1, Style.focusBorderWidth) : 0
  border.color: Commons.Color.accent

  Text {
    anchors.verticalCenter: parent.verticalCenter
    anchors.left: parent.left
    anchors.leftMargin: Style.spacing.controlPaddingX
    anchors.right: check.left
    textFormat: Text.PlainText
    text: menuRow.text
    color: Commons.Color.popups.text
    font.family: Style.font.menuFamily
    font.pixelSize: Style.font.body
    elide: Text.ElideRight
  }
  Text {
    id: check
    anchors.verticalCenter: parent.verticalCenter
    anchors.right: parent.right
    anchors.rightMargin: Style.spacing.controlPaddingX
    text: menuRow.checked ? "✓" : ""
    color: Commons.Color.accent
    font.family: Style.font.menuFamily
    font.pixelSize: Style.font.body
  }
  HoverHandler { id: menuRowHover; acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad }
  MouseArea {
    id: menuRowMouse
    anchors.fill: parent
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor
    onClicked: menuRow.triggered()
  }
}
