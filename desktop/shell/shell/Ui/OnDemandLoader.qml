import QtQuick

// Keep rapid reopens warm. Controllers and IPC live outside their visual trees.
Loader {
  id: loader
  active: false
  property bool keepAlive: false
  property bool requested: false
  property url sourceUrl: ""
  property var initialProperties: ({})
  onRequestedChanged: if (requested) active = true
  onActiveChanged: {
    if (sourceUrl.toString() === "") return
    if (active) setSource(sourceUrl, initialProperties)
    else source = ""
  }

  Timer {
    interval: 1500
    running: loader.active && !loader.requested && !loader.keepAlive
    onTriggered: loader.active = false
  }

  function load() {
    active = true
    return item
  }
}
