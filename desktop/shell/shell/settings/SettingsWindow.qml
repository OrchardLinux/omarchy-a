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
  visible: host.opened && !Commons.Startup.desktopHeld
  onClosed: host.close()

  Loader {
    id: body
    anchors.fill: parent
    asynchronous: false
    focus: true
    Component.onCompleted: body.setSource(Qt.resolvedUrl("SettingsContent.qml"), { host: window.host })
  }
}
