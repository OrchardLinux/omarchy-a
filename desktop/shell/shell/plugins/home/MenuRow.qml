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
  // An icon before the text (a glyph, its font), and the colour of both:
  // the popup text's, or the theme's urgent colour for Power off.
  property string icon: ""
  property string iconFont: Style.font.menuFamily
  property color tint: Commons.Color.popups.text
  // The power menu's size, the Omarchy menu's rows: at least 50 points,
  // heading text, large icons in a 36-point column. Otherwise the app
  // menu's compact row, as the launcher had it.
  property bool large: false
  signal triggered()

  width: parent ? parent.width : 0
  height: !visible ? 0 : large ? Math.max(Style.space(50), Style.font.body + Style.spacing.rowPaddingX * 2)
    : Math.max(Style.spacing.popupRowHeight, Style.space(44))
  radius: Style.cornerRadius
  color: menuRowMouse.pressed ? Style.pressedFillFor(Commons.Color.popups.text, Commons.Color.accent)
    : (keyed ? Commons.Color.menu.selectedBackground : (menuRowHover.hovered ? Style.hoverFill : "transparent"))
  border.width: keyed ? Math.max(1, Style.focusBorderWidth) : 0
  border.color: Commons.Color.accent

  Text {
    id: glyph
    visible: menuRow.icon !== ""
    anchors.verticalCenter: parent.verticalCenter
    anchors.left: parent.left
    anchors.leftMargin: menuRow.large ? Style.space(8) : Style.spacing.controlPaddingX
    width: !visible ? 0 : menuRow.large ? Style.space(36) : Style.space(24)
    horizontalAlignment: Text.AlignHCenter
    text: menuRow.icon
    color: menuRow.tint
    font.family: menuRow.iconFont
    font.pixelSize: menuRow.large ? Style.font.iconLarge : Style.font.title
  }
  Text {
    anchors.verticalCenter: parent.verticalCenter
    // Without an icon, where the launcher's row had its text.
    anchors.left: glyph.visible ? glyph.right : parent.left
    anchors.leftMargin: glyph.visible ? (menuRow.large ? Style.space(6) : Style.space(14)) : Style.spacing.controlPaddingX
    anchors.right: check.left
    textFormat: Text.PlainText
    text: menuRow.text
    color: menuRow.tint
    font.family: Style.font.menuFamily
    font.pixelSize: menuRow.large ? Style.font.heading : Style.font.body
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
    font.pixelSize: menuRow.large ? Style.font.heading : Style.font.body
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
