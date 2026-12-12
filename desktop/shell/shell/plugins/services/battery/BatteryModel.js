function batteryPercentage(device) {
  if (!device || !device.isPresent) return -1
  return Math.round(Number(device.percentage || 0) * 100)
}

function isDischarging(device, onBattery, dischargingState) {
  return !!(device && device.isPresent && onBattery && device.state === dischargingState)
}

// shown: the percentage the desktop shows (BatteryStatus, smoothed), so the
// warning names the number on the bar; the device's own value without one.
function shouldWarnLowBattery(device, onBattery, dischargingState, threshold, alreadyNotified, shown) {
  var level = typeof shown === "number" && shown >= 0 ? shown : batteryPercentage(device)
  if (level < 0) return { level: level, notify: false, notifiedLowBattery: false }

  var low = isDischarging(device, onBattery, dischargingState) && level <= threshold
  return {
    level: level,
    notify: low && !alreadyNotified,
    notifiedLowBattery: low
  }
}

function profileAfterRead(current, replyText, signalsAtStart, signalsNow) {
  // busctl --json=short returns [active profile, profiles allowing 30 Hz].
  // A profile change signal during the read is newer than the snapshot.
  var data
  try { data = JSON.parse(replyText).data } catch (e) {}
  if (!Array.isArray(data) || !Array.isArray(data[1])) data = ["", ["power-saver"]]
  return {
    active: signalsAtStart === signalsNow ? data[0] : current,
    media: data[1]
  }
}

if (typeof module !== "undefined") {
  module.exports = {
    batteryPercentage: batteryPercentage,
    isDischarging: isDischarging,
    shouldWarnLowBattery: shouldWarnLowBattery,
    profileAfterRead: profileAfterRead
  }
}
