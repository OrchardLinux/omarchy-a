import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtCore
import "Rules.js" as Rules

// Snake, made for a phone: swipe anywhere to steer, tap to start. Runs under
// qml6 with no build step, so it costs a few tens of MB rather than a browser.
ApplicationWindow {
  id: window

  width: 375
  height: 641
  visible: true
  title: qsTr("Snake")
  color: theme.background
  // Omarchy's font, where it's installed; the system's otherwise. Plain Text
  // doesn't inherit the window's font, so each one names it.
  readonly property string mono: "JetBrainsMono Nerd Font"
  font.family: mono

  Material.theme: Material.Dark
  Material.accent: theme.accent
  Material.roundedScale: Material.NotRounded

  // ------------------------------------------------------------------ theme
  // Omarchy's current colors, read again whenever the window comes back to
  // the front, so a theme switch shows up without a restart. Reading a file
  // from QML needs QML_XHR_ALLOW_FILE_READ=1, which the launcher sets.
  QtObject {
    id: theme

    property color accent: "#FFD60A"
    property color background: "#121212"
    property color foreground: "#e6e6e6"
    property color food: "#f7768e"

    function load() {
      var request = new XMLHttpRequest()
      request.onreadystatechange = function() {
        if (request.readyState !== XMLHttpRequest.DONE || !request.responseText) return
        var colors = {}
        var lines = request.responseText.split("\n")
        for (var i = 0; i < lines.length; i++) {
          var match = lines[i].match(/^\s*([a-z0-9_]+)\s*=\s*"(#[0-9a-fA-F]{6})"/)
          if (match) colors[match[1]] = match[2]
        }
        if (colors.accent) theme.accent = colors.accent
        if (colors.background) theme.background = colors.background
        if (colors.foreground) theme.foreground = colors.foreground
        // The theme's red reads as food in every palette; the accent if none.
        theme.food = colors.red || colors.color1 || colors.accent || theme.food
      }
      var home = StandardPaths.writableLocation(StandardPaths.HomeLocation)
      request.open("GET", home + "/.local/state/omarchy/current/theme/colors.toml")
      request.send()
    }
  }

  Settings {
    id: store
    location: StandardPaths.writableLocation(StandardPaths.GenericConfigLocation) + "/snake/snake.ini"
    property int best: 0
  }

  // ------------------------------------------------------------------- game
  readonly property int cols: 15
  property int rows: 20
  property real cell: 20
  property var body: []
  property var food: null
  property var direction: Rules.RIGHT
  property var queued: []
  property int score: 0
  property bool newBest: false
  // A new game holds still until the first swipe, which also picks the way
  // it sets off: on a narrow board, starting on its own would reach a wall
  // before a hand is ready.
  property bool waiting: false
  // ready, playing, paused, over
  property string phase: "ready"

  ListModel { id: segments }

  // The board is measured when a game starts and kept for the whole game,
  // so nothing moves under the snake mid-game.
  function measure() {
    window.cell = Math.floor(Math.min(arena.width / window.cols, arena.height / 12))
    window.rows = Math.max(12, Math.floor(arena.height / window.cell))
  }

  function newGame() {
    measure()
    body = Rules.start(cols, rows)
    segments.clear()
    for (var i = 0; i < body.length; i++) segments.append({ cx: body[i].x, cy: body[i].y })
    direction = Rules.RIGHT
    queued = []
    score = 0
    newBest = false
    waiting = true
    food = Rules.freeCell(body, cols, rows)
    phase = "playing"
  }

  function tick() {
    if (queued.length > 0) direction = queued.shift()
    var result = Rules.step(body, direction, food, cols, rows)
    if (result.dead) {
      gameOver()
      return
    }
    body.push(result.next)
    segments.append({ cx: result.next.x, cy: result.next.y })
    if (result.ate) {
      score++
      food = Rules.freeCell(body, cols, rows)
      if (food === null) gameOver()
    } else {
      body.shift()
      segments.remove(0)
    }
  }

  function gameOver() {
    phase = "over"
    if (score > store.best) {
      store.best = score
      newBest = true
    }
  }

  // Up to two turns wait their turn, so a quick swipe-swipe round a corner
  // isn't lost between two steps.
  function steer(wanted) {
    if (phase !== "playing") return
    if (waiting) {
      // Any way but back into its own body.
      if (Rules.canTurn(direction, wanted) || Rules.same(direction, wanted)) {
        direction = wanted
        waiting = false
      }
      return
    }
    var last = queued.length > 0 ? queued[queued.length - 1] : direction
    if (queued.length < 2 && Rules.canTurn(last, wanted)) queued.push(wanted)
  }

  function primary() {
    if (phase === "playing") phase = "paused"
    else if (phase === "paused") phase = "playing"
    else newGame()
  }

  Timer {
    interval: Rules.interval(window.score)
    repeat: true
    running: window.phase === "playing" && !window.waiting
    onTriggered: window.tick()
  }

  // Leaving the window pauses the game; coming back picks up the theme.
  Connections {
    target: Qt.application
    function onStateChanged() {
      if (Qt.application.state === Qt.ApplicationActive) theme.load()
      else if (window.phase === "playing") window.phase = "paused"
    }
  }

  Component.onCompleted: theme.load()

  // ----------------------------------------------------------------- layout
  Item {
    anchors.fill: parent
    anchors.margins: 12

    // Score, best, and pause.
    Item {
      id: hud
      anchors.top: parent.top
      anchors.left: parent.left
      anchors.right: parent.right
      height: 52

      Column {
        anchors.verticalCenter: parent.verticalCenter
        spacing: 2
        Text {
          font.family: window.mono
          text: qsTr("SCORE")
          color: Qt.darker(theme.foreground, 1.6)
          font.pixelSize: 11
          font.letterSpacing: 1.5
        }
        Text {
          font.family: window.mono
          text: window.score.toLocaleString(Qt.locale(), "f", 0)
          color: theme.foreground
          font.pixelSize: 24
          font.bold: true
        }
      }

      Column {
        anchors.centerIn: parent
        spacing: 2
        Text {
          font.family: window.mono
          anchors.horizontalCenter: parent.horizontalCenter
          text: qsTr("BEST")
          color: Qt.darker(theme.foreground, 1.6)
          font.pixelSize: 11
          font.letterSpacing: 1.5
        }
        Text {
          font.family: window.mono
          anchors.horizontalCenter: parent.horizontalCenter
          text: store.best.toLocaleString(Qt.locale(), "f", 0)
          color: Qt.darker(theme.foreground, 1.25)
          font.pixelSize: 24
        }
      }

      // Pause and resume, drawn rather than taken from a font.
      Rectangle {
        id: pauseButton
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        width: 48
        height: 48
        color: pauseArea.pressed ? Qt.rgba(1, 1, 1, 0.08) : "transparent"
        border.color: Qt.rgba(theme.foreground.r, theme.foreground.g, theme.foreground.b, 0.2)
        visible: window.phase === "playing" || window.phase === "paused"

        Row {
          anchors.centerIn: parent
          spacing: 6
          visible: window.phase === "playing"
          Rectangle { width: 5; height: 18; color: theme.foreground }
          Rectangle { width: 5; height: 18; color: theme.foreground }
        }
        Canvas {
          anchors.centerIn: parent
          width: 16
          height: 18
          visible: window.phase === "paused"
          property color ink: theme.accent
          onInkChanged: requestPaint()
          onPaint: {
            var ctx = getContext("2d")
            ctx.reset()
            ctx.fillStyle = ink
            ctx.beginPath()
            ctx.moveTo(0, 0)
            ctx.lineTo(width, height / 2)
            ctx.lineTo(0, height)
            ctx.closePath()
            ctx.fill()
          }
        }

        MouseArea {
          id: pauseArea
          anchors.fill: parent
          onClicked: window.primary()
        }
      }
    }

    // The area the board may take: everything under the score bar.
    Item {
      id: arena
      // Sized to the window until a game starts; kept as it is during one.
      onWidthChanged: if (window.phase === "ready" || window.phase === "over") window.measure()
      onHeightChanged: if (window.phase === "ready" || window.phase === "over") window.measure()
      anchors.top: hud.bottom
      anchors.topMargin: 10
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.bottom: parent.bottom

      Rectangle {
        id: board
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.verticalCenter: parent.verticalCenter
        width: window.cols * window.cell
        height: window.rows * window.cell
        color: Qt.rgba(theme.foreground.r, theme.foreground.g, theme.foreground.b, 0.03)
        border.color: Qt.rgba(theme.foreground.r, theme.foreground.g, theme.foreground.b, 0.18)
        clip: true

        Repeater {
          model: segments
          delegate: Rectangle {
            required property int index
            // The model's cell, placed in pixels.
            required property int cx
            required property int cy
            readonly property bool head: index === segments.count - 1
            x: cx * window.cell + 1
            y: cy * window.cell + 1
            width: window.cell - 2
            height: window.cell - 2
            color: head ? Qt.lighter(theme.accent, 1.2) : theme.accent
            opacity: head ? 1 : 0.55 + 0.45 * (index + 1) / Math.max(1, segments.count)
          }
        }

        Rectangle {
          id: foodDot
          visible: window.food !== null && window.phase !== "ready"
          x: window.food ? window.food.x * window.cell + window.cell * 0.15 : 0
          y: window.food ? window.food.y * window.cell + window.cell * 0.15 : 0
          width: window.cell * 0.7
          height: width
          radius: width / 2
          color: theme.food

          SequentialAnimation on scale {
            running: window.phase === "playing"
            loops: Animation.Infinite
            NumberAnimation { to: 0.8; duration: 450; easing.type: Easing.InOutSine }
            NumberAnimation { to: 1.0; duration: 450; easing.type: Easing.InOutSine }
          }
        }
      }
    }
  }

  // Swipe anywhere to steer; a tap starts, resumes, or plays again. Beneath
  // the pause button, which keeps its own taps.
  MouseArea {
    anchors.fill: parent
    z: -1
    property point origin
    property bool swiped: false
    readonly property int threshold: 18

    onPressed: function(mouse) {
      origin = Qt.point(mouse.x, mouse.y)
      swiped = false
    }
    onPositionChanged: function(mouse) {
      var dx = mouse.x - origin.x
      var dy = mouse.y - origin.y
      if (Math.abs(dx) < threshold && Math.abs(dy) < threshold) return
      if (Math.abs(dx) > Math.abs(dy)) window.steer(dx > 0 ? Rules.RIGHT : Rules.LEFT)
      else window.steer(dy > 0 ? Rules.DOWN : Rules.UP)
      // A swipe that keeps going can turn again from here.
      origin = Qt.point(mouse.x, mouse.y)
      swiped = true
    }
    onReleased: if (!swiped && window.phase !== "playing") window.primary()
  }

  // Title, pause, and game over, over the board.
  Rectangle {
    anchors.fill: parent
    visible: window.phase !== "playing"
    color: Qt.rgba(theme.background.r, theme.background.g, theme.background.b, window.phase === "ready" ? 0.0 : 0.72)

    Column {
      anchors.centerIn: parent
      spacing: 14
      width: parent.width - 48

      Text {

        font.family: window.mono
        width: parent.width
        horizontalAlignment: Text.AlignHCenter
        text: window.phase === "over" ? qsTr("GAME OVER") : window.phase === "paused" ? qsTr("PAUSED") : qsTr("SNAKE")
        color: theme.accent
        font.pixelSize: 44
        font.bold: true
        font.letterSpacing: 4
      }
      Text {
        font.family: window.mono
        width: parent.width
        horizontalAlignment: Text.AlignHCenter
        visible: window.phase === "over"
        text: window.newBest ? qsTr("New best: %1").arg(window.score) : qsTr("Score: %1").arg(window.score)
        color: theme.foreground
        font.pixelSize: 20
      }
      Text {
        font.family: window.mono
        width: parent.width
        horizontalAlignment: Text.AlignHCenter
        text: window.phase === "paused" ? qsTr("Tap to carry on") : window.phase === "over" ? qsTr("Tap to play again") : qsTr("Tap to play")
        color: theme.foreground
        font.pixelSize: 17
      }
      Text {
        font.family: window.mono
        width: parent.width
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
        text: qsTr("Swipe anywhere to steer")
        color: Qt.darker(theme.foreground, 1.6)
        font.pixelSize: 13
      }
    }
  }

  // Shown while a new game waits for its first swipe.
  Text {
    font.family: window.mono
    id: startHint
    visible: window.phase === "playing" && window.waiting
    anchors.horizontalCenter: parent.horizontalCenter
    y: parent.height * 0.72
    text: qsTr("Swipe to start")
    color: theme.foreground
    font.pixelSize: 17

    SequentialAnimation on opacity {
      running: startHint.visible
      loops: Animation.Infinite
      NumberAnimation { to: 0.35; duration: 700 }
      NumberAnimation { to: 1.0; duration: 700 }
    }
  }

  // Keys too, for a keyboard: arrows or WASD steer, Space starts and pauses,
  // Q quits, ? lists them.
  Shortcut { sequences: ["Up", "W"]; context: Qt.ApplicationShortcut; onActivated: window.steer(Rules.UP) }
  Shortcut { sequences: ["Down", "S"]; context: Qt.ApplicationShortcut; onActivated: window.steer(Rules.DOWN) }
  Shortcut { sequences: ["Left", "A"]; context: Qt.ApplicationShortcut; onActivated: window.steer(Rules.LEFT) }
  Shortcut { sequences: ["Right", "D"]; context: Qt.ApplicationShortcut; onActivated: window.steer(Rules.RIGHT) }
  Shortcut { sequence: "Space"; context: Qt.ApplicationShortcut; onActivated: window.primary() }
  Shortcut { sequence: "Q"; context: Qt.ApplicationShortcut; onActivated: Qt.quit() }
  Shortcut { sequence: "?"; context: Qt.ApplicationShortcut; onActivated: help.visible = !help.visible }

  Rectangle {
    id: help
    visible: false
    anchors.centerIn: parent
    width: Math.min(parent.width - 40, 300)
    height: helpColumn.implicitHeight + 32
    color: theme.background
    border.color: theme.accent

    Column {
      id: helpColumn
      anchors.centerIn: parent
      spacing: 8
      Repeater {
        model: [
          [qsTr("Swipe, arrows, WASD"), qsTr("Steer")],
          [qsTr("Tap, Space"), qsTr("Play, pause")],
          ["Q", qsTr("Quit")],
          ["?", qsTr("This list")]
        ]
        delegate: Row {
          required property var modelData
          spacing: 16
          Text { font.family: window.mono; width: 150; text: modelData[0]; color: theme.accent; font.pixelSize: 14 }
          Text { font.family: window.mono; text: modelData[1]; color: theme.foreground; font.pixelSize: 14 }
        }
      }
    }
    MouseArea { anchors.fill: parent; onClicked: help.visible = false }
  }
}
