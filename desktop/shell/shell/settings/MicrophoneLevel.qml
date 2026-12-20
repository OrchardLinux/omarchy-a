import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "MicrophoneModel.js" as Model

// Settings › Sound › Microphone Test: the default input's live level, the
// same meter as the control center's audio page (InputLevelMeter, Quickshell's
// peak monitor), with what it hears in words. It runs only while the row is
// on screen and saves no audio.
Item {
  id: row

  property var settings: null
  property bool first: false
  property var node: null
  property bool muted: false

  readonly property bool available: meter.available
  // The words and the number change at most four times a second, from the
  // loudest peak in that time; "Hearing sound" stays a second after the last.
  property real loudest: 0
  property real decibels: Model.FLOOR_DB
  readonly property bool hearing: hearingHold.running
  readonly property string status: row.hearing
    ? Commons.I18n.t("settings.microphoneHearing", "Hearing sound")
    : Commons.I18n.t("settings.microphoneQuiet", "No sound detected")
  readonly property string detail: row.status + " · "
    + Commons.I18n.t("settings.microphoneNotRecorded", "Not recorded")
  readonly property color ink: row.settings ? row.settings.text : "white"

  width: parent ? parent.width : 0
  height: (row.settings ? row.settings.rowHeight : 42) + Style.space(18)

  Connections {
    target: meter
    function onPeakChanged() { if (meter.peak > row.loudest) row.loudest = meter.peak }
  }

  Timer {
    interval: 250
    repeat: true
    running: meter.running
    onTriggered: {
      row.decibels = Model.decibels(row.loudest)
      row.loudest = 0
      if (Model.isHearing(row.decibels)) hearingHold.restart()
    }
  }

  Timer { id: hearingHold; interval: 1000 }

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
  }

  Column {
    id: labels
    x: lead.x + lead.width + Style.space(12)
    width: tail.x - x - Style.space(10)
    anchors.top: parent.top
    anchors.topMargin: Style.space(10)
    spacing: Style.space(1)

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
    text: Model.levelText(row.decibels, Commons.I18n.t)
    color: row.hearing ? (row.settings ? row.settings.accent : row.ink)
      : (row.settings ? row.settings.dim : "gray")
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    elide: Text.ElideRight
  }

  InputLevelMeter {
    id: meter
    x: labels.x
    width: parent.width - x - Style.space(12)
    height: Style.space(6)
    anchors.bottom: parent.bottom
    anchors.bottomMargin: Style.space(8)
    color: row.settings ? row.settings.line : "gray"
    fill: row.settings ? row.settings.accent : "white"
    // Dimmed while muted, as in the control center.
    opacity: row.muted ? 0.35 : 1.0
    node: row.node
    active: row.visible
  }
}
