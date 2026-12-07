function secondsFromConfig(value, fallback) {
  var n = Number(value)
  if (!isFinite(n) || n < 0) return fallback
  return Math.floor(n)
}

// 0 means the action is disabled, not "fire immediately". min(0, 300) would
// otherwise make IdleMonitor report idle as soon as an inhibitor is released.
function firstIdleTimeout(screensaverSeconds, lockSeconds) {
  var times = []
  if (screensaverSeconds > 0) times.push(screensaverSeconds)
  if (lockSeconds > 0) times.push(lockSeconds)
  if (times.length === 0) return 0
  var min = times[0]
  for (var i = 1; i < times.length; i++) {
    if (times[i] < min) min = times[i]
  }
  return min
}

function delayAfterFirstIdle(timeoutSeconds, firstIdleSeconds) {
  if (!(timeoutSeconds > 0)) return 0
  var delay = timeoutSeconds - firstIdleSeconds
  return delay > 0 ? delay : 0
}

var INTERNAL_OUTPUT_RE = /^(eDP|LVDS|DSI|Unknown)-/
var MIN_IDLE_REFRESH_HZ = 23.5

function formatRefreshHz(refresh) {
  var fixed = Number(refresh).toFixed(3)
  return fixed.replace(/\.?0+$/, "")
}

function formatMode(width, height, refresh) {
  return width + "x" + height + "@" + formatRefreshHz(refresh) + "Hz"
}

// Inspect `wlr-randr --json` output and pick the lowest safe refresh rate
// (>= 24 Hz) at the current resolution of the first multi-rate built-in display.
// Returns { valid, hasEnabledInternal, supported, output, activeMode, idleMode, activeRefresh, idleRefresh }.
// On single-mode displays `supported` is false so the shell skips creating an
// idle refresh monitor altogether.
function selectIdleRefreshPlan(outputsOrJson) {
  var invalid = {
    valid: false,
    hasEnabledInternal: false,
    supported: false,
    output: "",
    activeMode: "",
    idleMode: "",
    activeRefresh: 0,
    idleRefresh: 0
  }
  var outputs = outputsOrJson
  if (typeof outputs === "string") {
    try { outputs = JSON.parse(outputs) } catch (e) { return invalid }
  }
  if (!Array.isArray(outputs)) return invalid

  var hasEnabledInternal = false
  for (var i = 0; i < outputs.length; i++) {
    var out = outputs[i]
    if (!out || out.enabled !== true || !INTERNAL_OUTPUT_RE.test(String(out.name || ""))) continue
    var modes = Array.isArray(out.modes) ? out.modes : []
    var current = null
    for (var j = 0; j < modes.length; j++) {
      if (modes[j] && modes[j].current) { current = modes[j]; break }
    }
    if (!current || !(current.width > 0) || !(current.height > 0) || !(current.refresh > 0)) continue
    hasEnabledInternal = true

    var lowest = null
    var highest = null
    for (var k = 0; k < modes.length; k++) {
      var m = modes[k]
      if (!m || m.width !== current.width || m.height !== current.height) continue
      var hz = Number(m.refresh)
      if (!isFinite(hz) || hz < MIN_IDLE_REFRESH_HZ) continue
      if (lowest === null || hz < lowest.refresh) lowest = m
      if (highest === null || hz > highest.refresh) highest = m
    }

    var supported = lowest !== null && highest !== null && (highest.refresh - lowest.refresh) > 1.0
    if (!supported) continue
    var canLower = (current.refresh - lowest.refresh) > 1.0
    return {
      valid: true,
      hasEnabledInternal: true,
      supported: true,
      output: String(out.name),
      activeMode: formatMode(current.width, current.height, current.refresh),
      idleMode: canLower ? formatMode(lowest.width, lowest.height, lowest.refresh) : "",
      activeRefresh: Number(current.refresh),
      idleRefresh: canLower ? Number(lowest.refresh) : 0
    }
  }
  return {
    valid: true,
    hasEnabledInternal: hasEnabledInternal,
    supported: false,
    output: "",
    activeMode: "",
    idleMode: "",
    activeRefresh: 0,
    idleRefresh: 0
  }
}

// Before restoring the saved mode, confirm the same enabled output still holds
// the exact idle mode this service applied so manual mode changes are preserved.
// `outputPresent` is false when the output is temporarily absent or disabled so
// the caller can retain the saved mode until the panel returns.
function shouldRestoreIdleRefresh(outputsOrJson, outputName, appliedIdleMode) {
  var outputs = outputsOrJson
  if (typeof outputs === "string") {
    try { outputs = JSON.parse(outputs) } catch (e) {
      return { valid: false, outputPresent: false, restore: false, currentMode: "" }
    }
  }
  if (!Array.isArray(outputs)) return { valid: false, outputPresent: false, restore: false, currentMode: "" }

  for (var i = 0; i < outputs.length; i++) {
    var out = outputs[i]
    if (!out || String(out.name || "") !== String(outputName || "")) continue
    if (out.enabled !== true) return { valid: true, outputPresent: false, restore: false, currentMode: "" }
    var modes = Array.isArray(out.modes) ? out.modes : []
    for (var j = 0; j < modes.length; j++) {
      var m = modes[j]
      if (m && m.current && m.width > 0 && m.height > 0 && m.refresh > 0) {
        var currentMode = formatMode(m.width, m.height, m.refresh)
        return {
          valid: true,
          outputPresent: true,
          restore: currentMode === String(appliedIdleMode || ""),
          currentMode: currentMode
        }
      }
    }
    return { valid: true, outputPresent: false, restore: false, currentMode: "" }
  }
  return { valid: true, outputPresent: false, restore: false, currentMode: "" }
}

if (typeof module !== "undefined") {
  module.exports = {
    secondsFromConfig: secondsFromConfig,
    firstIdleTimeout: firstIdleTimeout,
    delayAfterFirstIdle: delayAfterFirstIdle,
    formatRefreshHz: formatRefreshHz,
    formatMode: formatMode,
    selectIdleRefreshPlan: selectIdleRefreshPlan,
    shouldRestoreIdleRefresh: shouldRestoreIdleRefresh
  }
}
