import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "OsdModel.js" as OsdModel

Item {
  id: root

  property bool opened: false
  property string icon: ""
  property string message: ""
  property string iconKey: ""
  property int value: 0
  property int maxValue: 100
  property bool hasProgress: true
  property int duration: 1200

  function iconFor(name, percent) {
    return OsdModel.iconFor(name, percent)
  }

  function show(iconName, rawMessage, rawValue, rawMax, rawProgressText, rawDuration) {
    var next = OsdModel.stateForShow(iconName, rawMessage, rawValue, rawMax, rawProgressText, rawDuration, Commons.I18n.formatNumber)
    // Update before opening so a fresh OSD starts at its new value; only
    // subsequent updates while it remains open animate the progress bar.
    iconKey = next.iconKey
    maxValue = next.maxValue
    hasProgress = next.hasProgress
    value = next.value
    message = next.message
    icon = next.icon
    duration = next.duration
    opened = true
    if (duration > 0) hideTimer.restart()
    else hideTimer.stop()
  }

  function open(payloadJson) {
    try {
      var p = JSON.parse(payloadJson || "{}")
      show(p.icon || "", p.message || "", p.value === undefined ? "" : String(p.value), p.max === undefined ? "100" : String(p.max), p.progressText || "", p.duration === undefined ? "1200" : String(p.duration))
    } catch (e) {}
  }

  function close() { opened = false }

  Timer {
    id: hideTimer
    interval: root.duration
    onTriggered: root.opened = false
  }

  ShellIpc {
    target: "osd"
    function show(payloadJson: string): string {
      root.open(payloadJson)
      return "ok"
    }
    function close(): string { root.close(); return "ok" }
    function state(): string { return root.opened ? "open" : "closed" }
    // Orchard: "drawn" once the open card is on screen, not only asked for.
    // A reboot, power off or logout waits for it before the desktop goes.
    function drawn(): string { return root.opened && panel.contentRevealed ? "drawn" : "waiting" }
    function ping(): string { return "ok" }
  }

  OnDemandLoader { id: windowLoader; requested: root.opened; sourceComponent: windowComponent }
  property Component windowComponent: OverlayWindow {
    id: panel
    shown: !!windowLoader.item && root.opened
    shownKeyboardFocus: WlrKeyboardFocus.None
    WlrLayershell.namespace: "omarchy-osd"
    // Visual-only surface: keep the layer-shell input region empty so the OSD
    // never blocks clicks to the desktop below it.
    mask: Region {}

    readonly property bool mediaOsd: root.iconKey.indexOf("media") === 0 || root.iconKey.indexOf("player") === 0

    // The card is built out of measured columns instead of fixed widths, so it
    // keeps exactly `pad` between border and content on every side whatever
    // glyph or message it carries. Messages grow with their text up to
    // `maxMessageWidth` and elide beyond it.
    readonly property int pad: Style.space(16)
    readonly property int gap: Style.space(16)
    // A glyph next to a message reads airier than it measures: the icon outline
    // and the letterforms both fall away from their ink extremes, so the space
    // between them opens up well past the nominal gap. Text takes two thirds of
    // it; the progress bar's hard edge keeps the full gap.
    readonly property int messageGap: Math.round(panel.gap * 2 / 3)
    readonly property int barWidth: Style.space(142)
    readonly property int maxMessageWidth: panel.mediaOsd ? Style.space(325) : Style.space(190)

    // Nerd Font glyphs draw well outside their monospace cell, so the icon
    // column is measured by ink rather than by advance width. Progress OSDs pin
    // it to the widest glyph the model can return, so the bar doesn't shift when
    // volume crosses an icon threshold.
    readonly property int iconInkWidth: Math.ceil(iconMetrics.tightBoundingRect.width)
    readonly property int iconWidth: root.hasProgress
      ? Math.max(panel.iconInkWidth, Math.ceil(widestIconMetrics.tightBoundingRect.width))
      : panel.iconInkWidth
    // Same idea for the readout: it is as wide as the longest percentage so the
    // digits don't jitter between 9% and 100%.
    readonly property int valueWidth: Math.ceil(Math.max(valueMetrics.advanceWidth, messageMetrics.advanceWidth))
    readonly property int messageWidth: Math.min(Math.ceil(messageMetrics.advanceWidth), panel.maxMessageWidth)
    readonly property int contentWidth: root.hasProgress
      ? panel.iconWidth + panel.gap + panel.barWidth + panel.gap + panel.valueWidth
      : (root.message === "" ? panel.iconWidth : panel.iconWidth + panel.messageGap + panel.messageWidth)

    TextMetrics {
      id: messageMetrics
      font.family: Style.font.family
      font.bold: true
      font.pixelSize: Style.font.title
      text: root.message
    }

    TextMetrics {
      id: valueMetrics
      font: messageMetrics.font
      text: Commons.I18n.formatNumber(100) + "%"
    }

    TextMetrics {
      id: iconMetrics
      font.family: Style.font.family
      font.pixelSize: Style.font.displayLarge
      text: root.icon
    }

    TextMetrics {
      id: widestIconMetrics
      font: iconMetrics.font
      text: OsdModel.widestIcon
    }

    BorderSurface {
      id: card
      width: card.borderLeft + panel.pad + panel.contentWidth + panel.pad + card.borderRight
      height: card.borderTop + panel.pad + Style.font.displayLarge + panel.pad + card.borderBottom
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.bottom: parent.bottom
      anchors.bottomMargin: Style.space(67)
      color: Util.alpha(Commons.Color.background, 0.97)
      borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.space(2)))
      radius: Style.cornerRadius
      opacity: root.opened ? 1 : 0

      Row {
        anchors.fill: parent
        anchors.topMargin: card.borderTop + panel.pad
        anchors.rightMargin: card.borderRight + panel.pad
        anchors.bottomMargin: card.borderBottom + panel.pad
        anchors.leftMargin: card.borderLeft + panel.pad
        spacing: root.hasProgress ? panel.gap : panel.messageGap
        Item {
          width: panel.iconWidth
          height: parent.height
          Text {
            textFormat: Text.PlainText
            // Sit the glyph's ink flush in the column, centered when the
            // column is wider than this particular glyph.
            x: Math.round((panel.iconWidth - panel.iconInkWidth) / 2 - iconMetrics.tightBoundingRect.x)
            anchors.verticalCenter: parent.verticalCenter
            text: root.icon
            font: iconMetrics.font
            color: Commons.Color.popups.text
          }
        }
        Rectangle {
          visible: root.hasProgress
          width: panel.barWidth
          height: Math.max(Style.space(6), Style.spacing.sm)
          anchors.verticalCenter: parent.verticalCenter
          color: Util.alpha(Commons.Color.popups.text, 0.45)
          Rectangle {
            // Anchored so a right-to-left layout fills from the right.
            anchors.left: parent.left
            height: parent.height
            width: parent.width * (root.hasProgress ? root.value / root.maxValue : 0)
            color: Commons.Color.accent

            Behavior on width {
              enabled: root.opened
              NumberAnimation { duration: Style.duration(140); easing.type: Easing.OutCubic }
            }
          }
        }
        Text {
          textFormat: Text.PlainText
          visible: root.message !== ""
          width: root.hasProgress ? panel.valueWidth : panel.messageWidth
          // The readout hugs the card edge so a short percentage doesn't leave
          // a hole in the padding; the slack lands in the gap after the bar.
          horizontalAlignment: root.hasProgress ? Text.AlignRight : Text.AlignLeft
          anchors.verticalCenter: parent.verticalCenter
          text: root.message
          font: messageMetrics.font
          color: Commons.Color.popups.text
          elide: Text.ElideRight
          maximumLineCount: 1
        }
      }
    }
  }
}
