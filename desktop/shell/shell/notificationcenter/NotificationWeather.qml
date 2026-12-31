import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import "../plugins/panels/weather" as Weather

// The forecast keeps refreshing after the first visit, even with no sheet.
Weather.Panel {
  id: weather
  required property var shell
  host: weatherHost
  bar: weatherHost
  moduleName: "omarchy.weather"

  QtObject {
    id: weatherHost
    readonly property color foreground: Commons.Color.popups.text
    readonly property color barForeground: Commons.Color.popups.text
    readonly property color urgent: Commons.Color.urgent
    readonly property string fontFamily: Style.font.family
    readonly property var shell: weather.shell
    readonly property string position: "top"
    readonly property bool vertical: false
    readonly property int barSize: Style.bar.sizeHorizontal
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
    function showPage(panel) {}
    function leavePage(panel) {}
  }
}
