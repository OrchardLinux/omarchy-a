import QtQuick
import qs.Commons
import qs.Commons as Commons

// A text field on a Settings page (a password under its network, the name of
// a network to join): a plain box in the page's line colour, the accent while
// it has the focus.
Rectangle {
  id: field

  property var settings: null
  property alias text: input.text
  property string placeholder: ""
  property bool secret: false
  signal accepted()
  signal escaped()
  function focusInput() { input.forceActiveFocus() }

  width: parent ? parent.width : 0
  height: Style.space(38)
  color: "transparent"
  border.width: 1
  border.color: input.activeFocus && field.settings ? Util.alpha(field.settings.accent, 0.7) : (field.settings ? field.settings.line : "gray")
  TextInput {
    id: input
    x: Style.space(10)
    width: parent.width - 2 * x
    anchors.verticalCenter: parent.verticalCenter
    color: field.settings ? field.settings.text : "white"
    echoMode: field.secret ? TextInput.Password : TextInput.Normal
    font.family: Style.font.family
    font.pixelSize: Style.font.subtitle
    clip: true
    selectByMouse: true
    onAccepted: field.accepted()
    Keys.onEscapePressed: function(event) { field.escaped(); event.accepted = true }
    Text {
      visible: input.text === ""
      text: field.placeholder
      color: field.settings ? field.settings.faint : "gray"
      font: input.font
    }
  }
}
