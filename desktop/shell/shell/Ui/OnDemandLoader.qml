import QtQuick

// Keep the first instance so closing a window preserves its state and animations.
Loader {
  active: false
  property bool requested: false
  onRequestedChanged: if (requested) active = true

  function load() {
    active = true
    return item
  }
}
