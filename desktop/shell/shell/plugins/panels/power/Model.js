function clampIndex(index, length) {
  if (length <= 0) return 0
  return Math.max(0, Math.min(length - 1, index))
}

function selectProfileIndex(index, delta, profiles) {
  var values = Array.isArray(profiles) ? profiles : []
  if (values.length === 0) return 0
  return clampIndex(index + delta, values.length)
}

function parseKeyValue(raw) {
  var next = {}
  var lines = String(raw || "").split("\n")
  for (var i = 0; i < lines.length; i++) {
    var idx = lines[i].indexOf("\t")
    if (idx <= 0) continue
    next[lines[i].substring(0, idx)] = lines[i].substring(idx + 1).trim()
  }
  return next
}

function parseProfiles(raw, previousIndex) {
  var lines = String(raw || "").split("\n")
  var list = []
  var active = ""
  for (var i = 0; i < lines.length; i++) {
    var line = lines[i].trim()
    if (!line) continue
    var parts = line.split("\t")
    list.push(parts[0])
    if (parts[1] === "1") active = parts[0]
  }
  return {
    profiles: list,
    activeProfile: active,
    profileIndex: clampIndex(previousIndex || 0, list.length)
  }
}

function profileIcon(name) {
  if (name === "power-saver") return "󰌪"
  if (name === "balanced") return "󰊚"
  if (name === "performance") return "󰓅"
  return "󰂄"
}

function batteryPercentage(device, info) {
  // A measured sysfs snapshot is available before UPower finishes discovery.
  var match = /^(\d{1,3})%$/.exec(String(info && info.percentage || ""))
  if (match && Number(match[1]) <= 100) return Number(match[1])
  if (device && device.isPresent && typeof device.percentage === "number"
      && isFinite(device.percentage) && device.percentage >= 0 && device.percentage <= 1)
    return Math.round(device.percentage * 100)
  return null
}

// The percentage the desktop shows. A phone's gauge works its own capacity
// out of its estimate of the full charge, and that estimate moves under load,
// so the raw value drops in steps of several points. Shown, it follows the raw
// value at most 1 point a minute, never against the battery's flow (no rise
// while discharging, no fall while charging), and 5 points a minute once it
// has been more than 5 points off for 2 minutes. A plug or unplug, a full
// battery and the first reading take the raw value as it is. So do the first
// 90 seconds after a sleep (a gap no reading was made in): the first reading
// after waking can still be the gauge's value from before it, and the real one
// that follows is hours of change, not a jump to smooth. The raw value stays
// what the kernel reports; the empty-battery sleep (UPower, powerd) reads it,
// never this.
// state: the last result or null; raw: 0..100 or null; flow: "charging",
// "discharging", "full" or anything else; plugged: external power present.
var smoothRatePerMinute = 1
var smoothCatchUpPerMinute = 5
var smoothFarPoints = 5
var smoothFarMs = 120000
var smoothSleepMs = 120000
var smoothSettleMs = 90000

function smoothBattery(state, raw, flow, plugged, nowMs) {
  if (typeof raw !== "number" || !isFinite(raw)) return null
  raw = Math.max(0, Math.min(100, raw))
  var settleUntil = state && state.settleUntil || null
  if (state && nowMs - state.at > smoothSleepMs) settleUntil = nowMs + smoothSettleMs
  // The second test drops an end that a clock set back moved far ahead.
  else if (settleUntil !== null && (nowMs >= settleUntil || settleUntil - nowMs > smoothSettleMs)) settleUntil = null
  var fresh = { value: raw, shown: Math.round(raw), plugged: plugged, at: nowMs, farSince: null, settleUntil: settleUntil }
  if (!state || settleUntil !== null || state.plugged !== plugged || flow === "full" || (raw >= 100 && flow !== "discharging"))
    return fresh

  var value = state.value
  var gap = raw - value
  var farSince = Math.abs(gap) > smoothFarPoints
      ? (state.farSince === null ? nowMs : state.farSince) : null
  var minutes = Math.max(0, nowMs - state.at) / 60000
  var sustainedFar = farSince !== null && nowMs - farSince >= smoothFarMs
  var rate = sustainedFar ? smoothCatchUpPerMinute : smoothRatePerMinute
  var step = rate * minutes
  if (gap < 0 && (flow !== "charging" || sustainedFar)) value = Math.max(raw, value - step)
  else if (gap > 0 && (flow !== "discharging" || sustainedFar)) value = Math.min(raw, value + step)

  var shown = Math.round(value)
  // Rounding never takes the shown value against the flow unless catching up
  // from a large, sustained discrepancy.
  if (!sustainedFar) {
    if (flow === "discharging" && shown > state.shown) shown = state.shown
    if (flow === "charging" && shown < state.shown) shown = state.shown
  }
  return { value: value, shown: shown, plugged: plugged, at: nowMs, farSince: farSince, settleUntil: null }
}

function batteryFraction(device, info) {
  var value = batteryPercentage(device, info)
  return value === null ? 0 : value / 100
}

function chargeThresholdActive(device, onBattery, states) {
  // The iPad's conservative charging guard is not a user-configured battery
  // threshold. Neither PendingCharge nor low net current proves one exists.
  return !!(device && device.isPresent && device.chargeThresholdActive === true)
}

function batteryIcon(device, onBattery, states, externalPower, level) {
  var d = device || {}
  if (!d.isPresent) return ""
  // level: the shown percentage (smoothBattery), so the icon matches the text.
  var fraction = typeof level === "number" && isFinite(level) ? level / 100 : d.percentage

  var chargingIcons = ["󰢜", "󰂆", "󰂇", "󰂈", "󰢝", "󰂉", "󰢞", "󰂊", "󰂋", "󰂅"]
  var defaultIcons = ["󰁺", "󰁻", "󰁼", "󰁽", "󰁾", "󰁿", "󰂀", "󰂁", "󰂂", "󰁹"]
  var index = Math.max(0, Math.min(9, Math.floor(fraction * 10)))
  if (d.state === states.FullyCharged) return externalPower === false ? defaultIcons[9] : "󰂅"
  if (externalPower === true || (externalPower !== false && d.state === states.Charging)) return chargingIcons[index]
  return defaultIcons[index]
}

function modeLabel(device, onBattery, states, tr, rateFresh) {
  var t = typeof tr === "function" ? tr : function(key, english) { return english }
  var d = device || {}
  if (!d.isPresent) return ""

  if (chargeThresholdActive(d, onBattery, states)) return t("power.threshold", "Threshold")
  // UPower.onBattery describes power-source policy, not the pack's net flow.
  // A plugged-in iPad may discharge under a guarded 425mA limit.
  if (d.state === states.FullyCharged) return t("power.fullyCharged", "Fully charged")
  if (d.state === states.Charging) return t("power.charging", "Charging")
  if (d.state === states.Discharging) return t("power.discharging", "Discharging")
  if (d.state === states.PendingCharge) return t("power.notCharging", "Not charging")
  return t("power.stateUnavailable", "Battery state unavailable")
}

// omarchy-battery-status --shell answers in plain digits with the unit
// attached ("13.1W", "75-80%"); the panel writes each number in the
// language's digits and decimal separator, keeping its decimals and unit.
function localizeReading(raw, fmt) {
  var f = typeof fmt === "function" ? fmt : function(v, d) { return d === undefined ? String(v) : Number(v).toFixed(d) }
  return String(raw === undefined || raw === null ? "" : raw).replace(/\d+(?:\.\d+)?/g, function(number) {
    var dot = number.indexOf(".")
    return f(Number(number), dot < 0 ? undefined : number.length - dot - 1)
  })
}

// The time until the battery is empty (discharging) or full (charging), as
// "2h 31m": the gauge's own estimate from the battery script where it has
// one, else UPower's. "" without either, or while the battery does neither.
function batteryTime(info, device, discharging, charging, tr, fmt) {
  var key = discharging ? "time_to_empty" : charging ? "time_to_full" : ""
  if (!key) return ""
  var seconds = Number(info && /^\d+$/.test(String(info[key])) ? info[key] : 0)
  if (!(seconds > 0)) seconds = Number(device && device.isPresent ? (discharging ? device.timeToEmpty : device.timeToFull) : 0)
  if (!isFinite(seconds) || !(seconds > 0)) return ""
  var t = typeof tr === "function" ? tr : function(k, english) { return english }
  var f = typeof fmt === "function" ? fmt : function(v) { return String(v) }
  var minutes = Math.max(1, Math.round(seconds / 60))
  var hours = Math.floor(minutes / 60)
  if (hours > 0) return t("power.durationHoursMinutes", "%1h %2m").replace("%1", f(hours)).replace("%2", f(minutes % 60))
  return t("power.durationMinutes", "%1m").replace("%1", f(minutes))
}

function profileLabel(name, tr) {
  var t = typeof tr === "function" ? tr : function(key, english) { return english }
  var value = String(name || "")
  if (value === "power-saver") return t("power.profilePowerSaver", "Power-saver")
  if (value === "balanced") return t("power.profileBalanced", "Balanced")
  if (value === "performance") return t("power.profilePerformance", "Performance")
  return value.charAt(0).toUpperCase() + value.slice(1)
}

if (typeof module !== "undefined") {
  module.exports = {
    clampIndex: clampIndex,
    selectProfileIndex: selectProfileIndex,
    parseKeyValue: parseKeyValue,
    parseProfiles: parseProfiles,
    profileIcon: profileIcon,
    batteryPercentage: batteryPercentage,
    batteryFraction: batteryFraction,
    smoothBattery: smoothBattery,
    chargeThresholdActive: chargeThresholdActive,
    batteryIcon: batteryIcon,
    modeLabel: modeLabel,
    profileLabel: profileLabel,
    batteryTime: batteryTime,
    localizeReading: localizeReading
  }
}
