import QtQuick
import qs.Commons

// Whether rotation is locked and whether an accelerometer is present.
// Backed by the shared RotationLockState singleton so every view reuses one
// directory watcher and one SensorProxy probe with no polling timer.
Item {
  id: root
  visible: false
  readonly property bool locked: RotationLockState.locked
  readonly property bool sensor: RotationLockState.sensor
  function setLocked(want) { RotationLockState.setLocked(want) }
  function toggle() { RotationLockState.toggle() }
}
