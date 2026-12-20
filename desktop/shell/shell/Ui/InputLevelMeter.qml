import QtQuick
import Quickshell.Services.Pipewire
import qs.Commons

// The live level of an input (a microphone): a bar filled to its peak, from
// Quickshell's peak monitor of the PipeWire node. The control center's audio
// page and Settings › Sound show the same meter. The monitor runs only while
// `active`, and reads the node's level, it records nothing. A node Quickshell
// does not type (a virtual source, see UntypedInput) has no peak monitor:
// `available` is false and the bar stays empty.
Rectangle {
  id: meter

  property var node: null
  property bool active: true
  property color fill: "white"

  readonly property bool available: !!node && !!node.audio
  readonly property bool running: monitor.enabled
  readonly property real peak: running ? Math.max(0, Math.min(1, monitor.peak)) : 0

  PwNodePeakMonitor {
    id: monitor
    node: meter.available ? meter.node : null
    enabled: meter.active && meter.available
  }

  Rectangle {
    height: parent.height
    width: parent.width * meter.peak
    color: meter.fill
    Behavior on width { NumberAnimation { duration: Style.duration(70) } }
  }
}
