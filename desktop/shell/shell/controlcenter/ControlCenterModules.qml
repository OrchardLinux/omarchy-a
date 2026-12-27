import QtQuick
import Quickshell
import qs.Commons
import qs.Ui
import qs.Commons as Commons

// Page controllers own asynchronous operations such as joining Wi-Fi. Only
// create a controller when its page is requested, and let it finish its work
// when the sheet and its page content have been dismissed.
Item {
  id: root
  required property var shell
  required property var center
  visible: false

  QtObject {
    id: pageHost
    readonly property color foreground: Commons.Color.popups.text
    readonly property color background: Commons.Color.popups.background
    readonly property color barForeground: Commons.Color.popups.text
    readonly property color urgent: Commons.Color.urgent
    readonly property string fontFamily: Style.font.family
    readonly property var shell: root.shell
    readonly property string position: "top"
    readonly property bool vertical: false
    readonly property int barSize: Style.bar.sizeHorizontal
    // The rest of what a panel's own bar button and popup ask of a bar,
    // inert here: hosted, neither is ever shown.
    readonly property var activePopout: null
    readonly property bool foregroundAnimationEnabled: false
    readonly property int sizeHorizontal: Style.bar.sizeHorizontal
    readonly property int iconFont: Style.font.icon
    readonly property int iconSize: Style.font.icon
    readonly property int iconSlot: Style.space(28)
    readonly property bool iconCanvas: false
    readonly property var clickTargets: []
    function barSizeFor() { return Style.bar.sizeHorizontal }
    function showTooltip() {}
    function hideTooltip() {}
    function requestPopout() { return false }
    function releasePopout() {}
    function notePopoutCard() {}
    function popoutCardFor() { return null }
    function targetBelongsToWindow() { return false }
    function run(command) { Quickshell.execDetached(["env", "-u", "QT_NO_XDG_DESKTOP_PORTAL", "sh", "-c", command]) }
    function switchPanelFrom(panel, direction) { return false }
    function showPage(panel) { if (root.center) root.center.showPage(panel) }
    function leavePage(panel) { if (root.center) root.center.leavePage(panel) }
    // Closes the whole control center, for a page whose action opens a
    // window of its own (the Wi-Fi sign-in) that it would otherwise cover.
    function dismiss() { if (root.center) root.center.close() }
    // How tall a page can be (pageLoader's cap), for content that fills it.
    readonly property real pageRoom: root.center ? root.center.pageRoom : 0
  }

  readonly property var loaders: ({
    "omarchy.monitor": monitor, "omarchy.network": network, "omarchy.audio": audio,
    "omarchy.bluetooth": bluetooth, "omarchy.power": power
  })

  function open(module) {
    if (!Object.prototype.hasOwnProperty.call(loaders, module)) return false
    loaders[module].load().open()
    return true
  }

  OnDemandLoader {
    id: monitor
    keepAlive: true
    sourceUrl: Qt.resolvedUrl("../plugins/panels/monitor/Panel.qml")
    initialProperties: ({ host: pageHost, bar: pageHost, moduleName: "omarchy.monitor" })
  }

  OnDemandLoader {
    id: network
    keepAlive: true
    sourceUrl: Qt.resolvedUrl("../plugins/panels/network/Panel.qml")
    initialProperties: ({ host: pageHost, bar: pageHost, moduleName: "omarchy.network" })
  }

  OnDemandLoader {
    id: audio
    keepAlive: true
    sourceUrl: Qt.resolvedUrl("../plugins/panels/audio/Panel.qml")
    initialProperties: ({ host: pageHost, bar: pageHost, moduleName: "omarchy.audio" })
  }

  OnDemandLoader {
    id: bluetooth
    keepAlive: true
    sourceUrl: Qt.resolvedUrl("../plugins/panels/bluetooth/Panel.qml")
    initialProperties: ({ host: pageHost, bar: pageHost, moduleName: "omarchy.bluetooth" })
  }

  OnDemandLoader {
    id: power
    keepAlive: true
    sourceUrl: Qt.resolvedUrl("../plugins/panels/power/Panel.qml")
    initialProperties: ({ host: pageHost, bar: pageHost, moduleName: "omarchy.power" })
  }
}
