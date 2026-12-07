import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons

// The current theme's backgrounds and the person's own for it, as the
// menu's Background picker offers them; the current one marked. Thumbnails
// are decoded small and not cached, so the page costs little and gives it
// back when it closes.
Item {
  id: page

  property var settings: null
  // Its data read: Settings shows it (and slides it in) only then.
  property bool ready: false
  property var images: []
  property string current: ""

  width: parent ? parent.width : 0
  height: grid.height

  readonly property int gap: Style.space(14)
  readonly property int columns: Math.max(2, Math.floor((width + gap) / (Style.space(200) + gap)))
  readonly property real cell: (width - gap * (columns - 1)) / columns

  Process {
    id: lister
    running: true
    command: ["python3", Quickshell.env("OMARCHY_PATH") + "/shell/settings/page-data.py", "backgrounds"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        if (!text.trim()) return
        var data = JSON.parse(text)
        page.current = data.current
        page.images = data.rows.map(function(row) { row.name = row.path.replace(/^.*\//, "").replace(/\.[^.]*$/, "").replace(/^\d+-/, "").replace(/-/g, " "); return row })
        page.ready = true
      }
    }
  }

  function pick(image) {
    page.current = image.real
    if (settings) settings.run("omarchy-theme-bg-set " + Util.shellQuote(image.path))
  }

  Text {
    visible: lister.running === false && page.images.length === 0
    text: Commons.I18n.t("settings.noBackgrounds")
    color: settings ? settings.faint : "gray"
    font.family: Style.font.family
    font.pixelSize: Style.font.subtitle
  }

  Grid {
    id: grid
    width: page.width
    columns: page.columns
    columnSpacing: page.gap
    rowSpacing: page.gap
    Repeater {
      model: page.images
      Column {
        id: tile
        required property var modelData
        readonly property bool isCurrent: modelData.real === page.current
        width: page.cell
        spacing: Style.space(6)
        Rectangle {
          width: parent.width
          height: Math.round(width * 0.62)
          color: settings ? settings.fill : "black"
          border.width: tile.isCurrent ? 2 : 1
          border.color: tile.isCurrent ? (settings ? settings.accent : "white") : (settings ? settings.line : "gray")
          clip: true
          Image {
            anchors.fill: parent
            anchors.margins: parent.border.width
            visible: !tile.modelData.video
            source: width <= 0 || height <= 0 || tile.modelData.video ? "" : Util.fileUrl(tile.modelData.path)
            sourceSize: Qt.size(Math.ceil(width * Screen.devicePixelRatio), Math.ceil(height * Screen.devicePixelRatio))
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            cache: false
          }
          Text {
            visible: tile.modelData.video
            anchors.centerIn: parent
            text: ""
            color: settings ? settings.faint : "gray"
            font.family: Style.font.menuFamily
            font.pixelSize: Style.font.display
          }
        }
        Text {
          width: parent.width
          text: tile.modelData.name
          color: settings ? (tile.isCurrent ? settings.text : settings.dim) : "white"
          font.family: Style.font.family
          font.pixelSize: Style.font.body
          font.bold: tile.isCurrent
          elide: Text.ElideRight
        }
        TapHandler { onTapped: page.pick(tile.modelData) }
      }
    }
  }
}
