import QtQuick
import Quickshell
import qs.Commons as Commons

FloatingWindow {
  id: window
  required property var host
  readonly property bool contentReady: body.status === Loader.Ready
  title: Commons.I18n.t("settings.title")
  color: Commons.Color.background
  implicitWidth: 980
  implicitHeight: 700
  minimumSize: Qt.size(320, 420)
  // Not before the start lock holds (Commons/Startup.qml).
  visible: !Commons.Startup.desktopHeld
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
    property bool requested: false
    running: window.visible && !requested
    onTriggered: {
      if (currentFrame < 2) return
      // An already-compiled component may only emit sourceChanged after
      // incubation finishes. Disarm before setSource can start that work.
      requested = true
      body.setSource(Qt.resolvedUrl("SettingsContent.qml"), { host: window.host })
    }
  }
}
