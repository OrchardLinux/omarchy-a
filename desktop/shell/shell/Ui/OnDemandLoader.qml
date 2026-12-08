import QtQuick

// Keep rapid reopens warm. Controllers and IPC live outside their visual trees.
Loader {
  id: loader
  active: false
  property bool keepAlive: false
  property bool requested: false
  onRequestedChanged: if (requested) active = true

  Timer {
    interval: 1500
    running: loader.active && !loader.requested && !loader.keepAlive
    onTriggered: {
      loader.active = false
      Qt.callLater(function() { gc() })
    }
  }

  function load() {
    active = true
    return item
  }
}
