import QtQuick
import Quickshell
import Quickshell.Services.Pipewire
import qs.Commons
import qs.Commons as Commons
import "../panels/bluetooth" as BluetoothStatus
import "../panels/power" as Power

// The status cluster (SHELL-SPEC, step 2): mic muted, rotation lock, Focus
// and Stay Awake while on, Bluetooth while on, Wi-Fi, battery percentage and
// glyph. The bar's and the lock's: the host passes what only the shell knows
// (Focus, Stay Awake) and decides whether a tap does anything (activated,
// with the module).
Row {
  id: root

  property bool stayAwake: false
  property bool focusMode: false
  property bool rotationLocked: rotation.locked
  property color color: Commons.Color.bar.text
  property int glyphSize: Style.font.body
  property int textSize: Style.font.bodySmall
  property bool interactive: false
  // The width the cluster may take; 0 for no limit. In less, the battery
  // drops its percentage first, then the least important icons go, in this
  // order, until it fits. The battery glyph always stays.
  property real maxWidth: 0
  readonly property var dropOrder: ["focus", "stayAwake", "rotation", "microphone", "bluetooth", "network"]
  signal activated(string module)

  spacing: Style.space(10)

  readonly property var network: SessionStatus.network
  BluetoothStatus.Status { id: bluetooth }
  Power.Status { id: battery }
  readonly property var rotation: SessionStatus.rotation

  readonly property var source: Startup.ready ? Pipewire.defaultAudioSource : null
  PwObjectTracker { objects: root.source ? [root.source] : [] }
  // A virtual source is untyped in Quickshell; its mute goes through wpctl.
  readonly property bool micMuted: Startup.ready && UntypedInput.active
    ? (UntypedInput.known && UntypedInput.muted)
    : !!(source && source.audio && source.audio.muted)

  readonly property var items: [
    { module: "microphone", glyph: "󰍭", shown: root.micMuted },
    { module: "rotation", glyph: "󰝳", shown: root.rotationLocked },
    { module: "focus", glyph: "󰖔", shown: root.focusMode },
    { module: "stayAwake", glyph: "", shown: root.stayAwake },
    { module: "bluetooth", glyph: bluetooth.icon, shown: bluetooth.enabled },
    { module: "network", glyph: network.icon, shown: network.icon !== "" },
    { module: "battery", glyph: battery.icon, shown: battery.batteryPresent,
      label: battery.displayedPercentage === null ? "" : Commons.I18n.formatNumber(battery.displayedPercentage) + "%" }
  ]

  // What fits in maxWidth: whether the percentage shows, and the modules left out.
  readonly property var plan: {
    var rows = []
    for (var i = 0; i < entries.count; i++) {
      var row = entries.itemAt(i)
      if (row && row.available) rows.push(row)
    }
    var labels = true
    var dropped = []
    function total() {
      var sum = 0
      var count = 0
      rows.forEach(function(row) {
        if (dropped.indexOf(row.modelData.module) !== -1) return
        sum += labels ? row.fullWidth : row.iconWidth
        count++
      })
      return sum + Math.max(0, count - 1) * root.spacing
    }
    if (root.maxWidth > 0) {
      if (total() > root.maxWidth) labels = false
      for (var d = 0; d < root.dropOrder.length && total() > root.maxWidth; d++) {
        if (rows.some(function(row) { return row.modelData.module === root.dropOrder[d] })) dropped.push(root.dropOrder[d])
      }
    }
    return { labels: labels, dropped: dropped }
  }

  Repeater {
    id: entries
    model: root.items
    Item {
      id: entry
      required property var modelData
      readonly property bool available: modelData.shown && modelData.glyph !== ""
      readonly property real iconWidth: glyph.implicitWidth
      readonly property real fullWidth: iconWidth + (label.text !== "" ? label.implicitWidth + entryRow.spacing : 0)
      visible: available && root.plan.dropped.indexOf(modelData.module) === -1
      height: Math.max(glyph.implicitHeight, label.implicitHeight)
      width: entryRow.implicitWidth
      Row {
        id: entryRow
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(3)
        Text {
          id: label
          anchors.verticalCenter: parent.verticalCenter
          visible: text !== "" && root.plan.labels
          textFormat: Text.PlainText
          text: entry.modelData.label || ""
          color: root.color
          font.family: Style.font.family
          font.pixelSize: root.textSize
        }
        Text {
          id: glyph
          anchors.verticalCenter: parent.verticalCenter
          text: entry.modelData.glyph
          color: root.color
          font.family: Style.font.family
          font.pixelSize: root.glyphSize
        }
      }
      MouseArea {
        anchors.fill: parent
        anchors.margins: -Style.space(4)
        enabled: root.interactive
        cursorShape: Qt.PointingHandCursor
        onClicked: root.activated(entry.modelData.module)
      }
    }
  }
}
