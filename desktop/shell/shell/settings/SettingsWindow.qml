import QtQuick
import Quickshell
import qs.Commons as Commons

FloatingWindow {
  id: window
  required property var host
  title: Commons.I18n.t("settings.title")
  color: Commons.Color.background
  implicitWidth: 980
  implicitHeight: 700
  minimumSize: Qt.size(320, 420)
  visible: true
  onClosed: host.close()

  Text {
    x: Commons.Style.space(20)
    y: x
    visible: !body.item
    text: window.title
    color: Commons.Color.foreground
    font.family: Commons.Style.font.family
    font.pixelSize: Commons.Style.font.display
    font.bold: true
  }
  Loader {
    id: body
    anchors.fill: parent
    asynchronous: true
    focus: true
  }
  FrameAnimation {
    running: window.visible && body.source.toString() === ""
    onTriggered: if (currentFrame >= 2) body.setSource(Qt.resolvedUrl("SettingsContent.qml"), { host: window.host })
  }
}
