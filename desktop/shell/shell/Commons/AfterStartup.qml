import QtQuick

// A one-shot task. Components opened later run it on their next event turn.
Timer {
  interval: 0
  running: Startup.ready
}
