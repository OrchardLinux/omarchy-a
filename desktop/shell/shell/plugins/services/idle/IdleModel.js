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

// 0 means both idle timeouts are disabled (Always On / Stay Awake); keep the
// 30 s powerd keepalive instead of clamping floor(0 / 2) down to 5 s.
function powerdHoldSeconds(firstIdleSeconds) {
  if (!(firstIdleSeconds > 0)) return 30
  return Math.max(5, Math.min(30, Math.floor(firstIdleSeconds / 2)))
}

var INTERNAL_OUTPUT_RE = /^(eDP|LVDS|DSI|Unknown)-/
var MIN_IDLE_REFRESH_HZ = 23.5
var MIN_MEDIA_REFRESH_HZ = 29.5

function formatRefreshHz(refresh) {
  var fixed = Number(refresh).toFixed(3)
  return fixed.replace(/\.?0+$/, "")
}

function formatMode(width, height, refresh) {
  return width + "x" + height + "@" + formatRefreshHz(refresh) + "Hz"
}

// Inspect `wlr-randr --json` output and pick the lowest safe refresh rates
// (>= 24 Hz for true idle, >= 30 Hz for hands-off media / Stay Awake in power-saver)
// at the current resolution of the first multi-rate built-in display.
// Returns { valid, hasEnabledInternal, supported, output, activeMode, idleMode,
//           mediaMode, activeRefresh, idleRefresh, mediaRefresh }.
// On single-mode displays `supported` is false so the shell skips creating
// refresh monitors altogether.
function selectIdleRefreshPlan(outputsOrJson) {
  var invalid = {
    valid: false,
    hasEnabledInternal: false,
    supported: false,
    output: "",
    activeMode: "",
    idleMode: "",
    mediaMode: "",
    activeRefresh: 0,
    idleRefresh: 0,
    mediaRefresh: 0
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
    var mediaLowest = null
    var highest = null
    for (var k = 0; k < modes.length; k++) {
      var m = modes[k]
      if (!m || m.width !== current.width || m.height !== current.height) continue
      var hz = Number(m.refresh)
      if (!isFinite(hz) || hz < MIN_IDLE_REFRESH_HZ) continue
      if (lowest === null || hz < lowest.refresh) lowest = m
      if (hz >= MIN_MEDIA_REFRESH_HZ && (mediaLowest === null || hz < mediaLowest.refresh)) mediaLowest = m
      if (highest === null || hz > highest.refresh) highest = m
    }

    var supported = lowest !== null && highest !== null && (highest.refresh - lowest.refresh) > 1.0
    if (!supported) continue
    var mediaSupported = mediaLowest !== null && highest !== null && (highest.refresh - mediaLowest.refresh) > 1.0
    var canLowerIdle = (current.refresh - lowest.refresh) > 1.0
    var canLowerMedia = mediaLowest !== null && (current.refresh - mediaLowest.refresh) > 1.0
    return {
      valid: true,
      hasEnabledInternal: true,
      supported: true,
      mediaSupported: mediaSupported,
      output: String(out.name),
      activeMode: formatMode(current.width, current.height, current.refresh),
      idleMode: canLowerIdle ? formatMode(lowest.width, lowest.height, lowest.refresh) : "",
      mediaMode: canLowerMedia ? formatMode(mediaLowest.width, mediaLowest.height, mediaLowest.refresh) : "",
      activeRefresh: Number(current.refresh),
      idleRefresh: canLowerIdle ? Number(lowest.refresh) : 0,
      mediaRefresh: canLowerMedia ? Number(mediaLowest.refresh) : 0
    }
  }
  return {
    valid: true,
    hasEnabledInternal: hasEnabledInternal,
    supported: false,
    mediaSupported: false,
    output: "",
    activeMode: "",
    idleMode: "",
    mediaMode: "",
    activeRefresh: 0,
    idleRefresh: 0,
    mediaRefresh: 0
  }
}

// Resolve the target mode for a tier transition ("idle" or "media") on an
// output already lowered by this service, comparing candidate modes against
// the original saved active refresh so switching 24 Hz <-> 30 Hz preserves
// the original active mode (e.g. 60 Hz or 120 Hz).
function selectRefreshTierMode(outputsOrJson, outputName, savedRefresh, tier) {
  var outputs = outputsOrJson
  if (typeof outputs === "string") {
    try { outputs = JSON.parse(outputs) } catch (e) { return "" }
  }
  if (!Array.isArray(outputs)) return ""
  var minHz = tier === "media" ? MIN_MEDIA_REFRESH_HZ : MIN_IDLE_REFRESH_HZ

  for (var i = 0; i < outputs.length; i++) {
    var out = outputs[i]
    if (!out || out.enabled !== true || String(out.name || "") !== String(outputName || "")) continue
    var modes = Array.isArray(out.modes) ? out.modes : []
    var current = null
    for (var j = 0; j < modes.length; j++) {
      if (modes[j] && modes[j].current) { current = modes[j]; break }
    }
    if (!current || !(current.width > 0) || !(current.height > 0)) return ""
    var best = null
    for (var k = 0; k < modes.length; k++) {
      var m = modes[k]
      if (!m || m.width !== current.width || m.height !== current.height) continue
      var hz = Number(m.refresh)
      if (!isFinite(hz) || hz < minHz) continue
      if (best === null || hz < best.refresh) best = m
    }
    if (best !== null && (Number(savedRefresh) - Number(best.refresh)) > 1.0) {
      return formatMode(best.width, best.height, best.refresh)
    }
    return ""
  }
  return ""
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
    powerdHoldSeconds: powerdHoldSeconds,
    formatRefreshHz: formatRefreshHz,
    formatMode: formatMode,
    selectIdleRefreshPlan: selectIdleRefreshPlan,
    selectRefreshTierMode: selectRefreshTierMode,
    shouldRestoreIdleRefresh: shouldRestoreIdleRefresh
  }
}
