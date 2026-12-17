import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import "MicrophoneModel.js" as Model

// A live input-level row for Settings' Sound page. omarchy-mic-level reads
// the default microphone through PipeWire and prints dBFS lines; it saves no
// audio. A line a tenth of a second keeps the meter and the reading live.
Item {
  id: row

  property var settings: null
  property bool first: false

  property bool available: true
  property real decibels: Model.FLOOR_DB
  property real level: 0
  readonly property bool hearing: row.available && Model.isHearing(row.decibels)
  readonly property string status: !row.available
    ? Commons.I18n.t("settings.microphoneUnavailable", "Microphone unavailable")
    : row.hearing
      ? Commons.I18n.t("settings.microphoneHearing", "Hearing sound")
      : Commons.I18n.t("settings.microphoneQuiet", "No sound detected")
  readonly property string detail: row.status + " · "
    + Commons.I18n.t("settings.microphoneNotRecorded", "Not recorded")
  readonly property string reading: row.available
    ? Model.levelText(row.decibels, Commons.I18n.t)
    : "—"
  readonly property color ink: row.settings ? row.settings.text : "white"

  width: parent ? parent.width : 0
  height: (row.settings ? row.settings.rowHeight : 42) + Style.space(18)

  onVisibleChanged: {
    row.available = true
    row.decibels = Model.FLOOR_DB
    row.level = 0
  }

  Process {
    command: ["omarchy-mic-level"]
    running: row.visible
    stdout: SplitParser {
      onRead: function(line) { row.applyReading(line) }
    }
    onExited: if (row.visible) row.available = false
  }

  function applyReading(line) {
    var db = Number(String(line).trim())
    if (!isFinite(db)) return
    row.available = true
    row.decibels = Math.max(Model.FLOOR_DB, Math.min(0, db))
    var target = Model.fraction(row.decibels)
    row.level = target > row.level ? target : row.level + (target - row.level) * 0.25
  }

  Rectangle {
    visible: !row.first
    width: parent.width
    height: 1
    color: Util.alpha(row.ink, 0.07)
  }

  Text {
    id: lead
    x: Style.space(14)
    width: Style.space(20)
    anchors.top: parent.top
    anchors.topMargin: Style.space(12)
    horizontalAlignment: Text.AlignHCenter
    text: "󰍬"
    color: row.settings ? row.settings.dim : row.ink
    font.family: Style.font.menuFamily
    font.pixelSize: Style.font.title
    opacity: row.available ? 1 : 0.45
  }

  Column {
    id: labels
    x: lead.x + lead.width + Style.space(12)
    width: tail.x - x - Style.space(10)
    anchors.top: parent.top
    anchors.topMargin: Style.space(10)
    spacing: Style.space(1)
    opacity: row.available ? 1 : 0.45

    Text {
      width: parent.width
      text: Commons.I18n.t("settings.microphoneInput", "Input level")
      color: row.ink
      font.family: Style.font.family
      font.pixelSize: Style.font.subtitle
      elide: Text.ElideRight
    }
    Text {
      width: parent.width
      text: row.detail
      color: row.settings ? row.settings.faint : "gray"
      font.family: Style.font.family
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }
  }

  Text {
    id: tail
    width: Math.min(implicitWidth, row.width * 0.4)
    anchors.right: parent.right
    anchors.rightMargin: Style.space(12)
    anchors.top: parent.top
    anchors.topMargin: Style.space(12)
    horizontalAlignment: Text.AlignRight
    text: row.reading
    color: row.hearing ? (row.settings ? row.settings.accent : row.ink)
      : (row.settings ? row.settings.dim : "gray")
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    elide: Text.ElideRight
  }

  Rectangle {
    x: labels.x
    width: parent.width - x - Style.space(12)
    height: Style.space(6)
    anchors.bottom: parent.bottom
    anchors.bottomMargin: Style.space(8)
    color: row.settings ? row.settings.line : "gray"
    opacity: row.available ? 1 : 0.4

    Rectangle {
      width: parent.width * Math.max(0, Math.min(1, row.level))
      height: parent.height
      color: row.settings ? row.settings.accent : "white"
      Behavior on width { NumberAnimation { duration: Style.duration(70) } }
    }
  }
}
