// Pure data and preset helpers for Settings -> Power (PowerPage.qml).
// Runs under QML and under node in tests/test_powerprofiles.py.

var PROFILE_ORDER = ["power-saver", "balanced", "performance"]

var CPU_PRESETS = [
  { id: "fast",         rateLimitUs: 500 },
  { id: "balanced",     rateLimitUs: 4000 },
  { id: "power-saving", rateLimitUs: 10000 }
]

var GPU_PRESETS = [
  { id: "responsive",   gpu_poll_ms: 20,  gpu_upthreshold: 40, gpu_downdifferential: 10 },
  { id: "balanced",     gpu_poll_ms: 50,  gpu_upthreshold: 75, gpu_downdifferential: 15 },
  { id: "conservative", gpu_poll_ms: 100, gpu_upthreshold: 85, gpu_downdifferential: 20 }
]

function tr(t, key, fallback) {
  return typeof t === "function" ? t(key, fallback) : fallback
}

function cpuPresetId(rateLimitUs) {
  var v = Number(rateLimitUs)
  for (var i = 0; i < CPU_PRESETS.length; i++) {
    if (CPU_PRESETS[i].rateLimitUs === v) return CPU_PRESETS[i].id
  }
  return "custom"
}

function nextCpuPreset(rateLimitUs) {
  var id = cpuPresetId(rateLimitUs)
  for (var i = 0; i < CPU_PRESETS.length; i++) {
    if (CPU_PRESETS[i].id === id) return CPU_PRESETS[(i + 1) % CPU_PRESETS.length]
  }
  return CPU_PRESETS[1]
}

function cpuPresetLabel(rateLimitUs, t, system) {
  if (system && rateLimitUs === system.cpu_rate_limit_us)
    return tr(t, "settings.powerSystemDefault", "System default")
  var id = cpuPresetId(rateLimitUs)
  if (id === "fast") return tr(t, "settings.powerPresetFast", "Fast")
  if (id === "balanced") return tr(t, "settings.powerPresetBalanced", "Balanced")
  if (id === "power-saving") return tr(t, "settings.powerPresetPowerSaving", "Power-saving")
  return tr(t, "settings.powerPresetCustom", "Custom")
}

function formatRateLimitMs(rateLimitUs) {
  var ms = Number(rateLimitUs) / 1000.0
  if (!isFinite(ms)) return "0 ms"
  var fixed = ms.toFixed(1).replace(/\.0$/, "")
  return fixed + " ms"
}

function gpuPresetId(profile, hasThresholds) {
  if (!profile) return "custom"
  var poll = Number(profile.gpu_poll_ms)
  var up = Number(profile.gpu_upthreshold)
  var down = Number(profile.gpu_downdifferential)
  for (var i = 0; i < GPU_PRESETS.length; i++) {
    var p = GPU_PRESETS[i]
    if (p.gpu_poll_ms !== poll) continue
    if (hasThresholds && (p.gpu_upthreshold !== up || p.gpu_downdifferential !== down)) continue
    return p.id
  }
  return "custom"
}

function nextGpuPreset(profile, hasThresholds) {
  var id = gpuPresetId(profile, hasThresholds)
  for (var i = 0; i < GPU_PRESETS.length; i++) {
    if (GPU_PRESETS[i].id === id) return GPU_PRESETS[(i + 1) % GPU_PRESETS.length]
  }
  return GPU_PRESETS[1]
}

function gpuPresetLabel(profile, hasThresholds, t, system) {
  if (system && profile.gpu_poll_ms === system.gpu_poll_ms &&
      (!hasThresholds || (profile.gpu_upthreshold === system.gpu_upthreshold &&
                          profile.gpu_downdifferential === system.gpu_downdifferential)))
    return tr(t, "settings.powerSystemDefault", "System default")
  var id = gpuPresetId(profile, hasThresholds)
  if (id === "responsive") return tr(t, "settings.powerPresetResponsive", "Responsive")
  if (id === "balanced") return tr(t, "settings.powerPresetBalanced", "Balanced")
  if (id === "conservative") return tr(t, "settings.powerPresetConservative", "Conservative")
  return tr(t, "settings.powerPresetCustom", "Custom")
}

function gpuDetail(profile, hasThresholds) {
  if (!profile) return ""
  if (hasThresholds) {
    return profile.gpu_poll_ms + " ms · " + profile.gpu_upthreshold + "% / " + profile.gpu_downdifferential + "%"
  }
  return profile.gpu_poll_ms + " ms"
}

var GPU_AUTOSUSPEND_PRESETS = [500, 1000, 2000, 3000, 10000]
var GPU_AUTOSUSPEND_MAX_MS = 30000

function formatAutosuspendMs(ms) {
  var v = Number(ms)
  if (!isFinite(v) || v < 0) return ""
  if (v >= 1000) {
    return (v / 1000.0).toFixed(1).replace(/\.0$/, "") + " s"
  }
  return Math.round(v) + " ms"
}

function nextGpuAutosuspendMs(currentMs, maxMs) {
  var ceiling = Math.min(GPU_AUTOSUSPEND_MAX_MS, Number(maxMs))
  var opts = GPU_AUTOSUSPEND_PRESETS.filter(function(ms) { return ms < ceiling })
  opts.push(ceiling)
  var v = Number(currentMs)
  for (var i = 0; i < opts.length; i++) {
    if (opts[i] === v) return opts[(i + 1) % opts.length]
  }
  for (var j = 0; j < opts.length; j++) {
    if (opts[j] > v) return opts[j]
  }
  return opts[0]
}

function accelPresetLabel(hz, t) {
  var v = Number(hz)
  if (v === 10) return tr(t, "settings.powerAccelNormal", "Normal (10 Hz)")
  if (v === 2) return tr(t, "settings.powerAccelLow", "Low (2 Hz)")
  return v + " Hz"
}

function nextAccelHz(hz) {
  return Number(hz) === 2 ? 10 : 2
}

function isProfileModified(profile, defaults) {
  if (!profile || !defaults) return false
  // An explicit override can match this boot’s value and still need a reset.
  if (profile.modified) return true
  var keys = [
    "cpu_rate_limit_us", "rt_uclamp_min",
    "gpu_poll_ms", "gpu_upthreshold", "gpu_downdifferential",
    "gpu_autosuspend_ms", "accel_hz", "media_refresh_30hz"
  ]
  for (var i = 0; i < keys.length; i++) {
    var k = keys[i]
    if (profile[k] !== defaults[k]) return true
  }
  return false
}

function sliderToInt(level, minVal, maxVal, step) {
  var clamped = Math.max(0, Math.min(1, Number(level) || 0))
  var raw = minVal + clamped * (maxVal - minVal)
  var snapped = Math.round((raw - minVal) / step) * step + minVal
  return Math.max(minVal, Math.min(maxVal, snapped))
}

function intToSlider(val, minVal, maxVal) {
  if (maxVal <= minVal) return 0
  return Math.max(0, Math.min(1, (Number(val) - minVal) / (maxVal - minVal)))
}

function applyCommandToConfig(cfg, argv) {
  if (!cfg || !cfg.profiles || !Array.isArray(argv) || argv.length === 0) return
  if (argv.length === 5 && argv[0] === "powerprofilesctl" && argv[1] === "set-knob") {
    var p = cfg.profiles[argv[2]]
    if (!p) return
    var key = argv[3]
    var value = argv[4]
    if (key === "media_refresh_30hz") {
      p[key] = (value === "1" || value === "true" || value === true)
    } else {
      var n = Number(value)
      if (isFinite(n)) p[key] = n
      if (key === "gpu_upthreshold" && p.gpu_downdifferential > p.gpu_upthreshold)
        p.gpu_downdifferential = p.gpu_upthreshold
      if (key === "gpu_downdifferential" && p.gpu_upthreshold < p.gpu_downdifferential)
        p.gpu_upthreshold = p.gpu_downdifferential
    }
  } else if (argv.length === 3 && argv[0] === "powerprofilesctl" && argv[1] === "reset") {
    if (cfg.defaults && cfg.defaults[argv[2]]) {
      cfg.profiles[argv[2]] = JSON.parse(JSON.stringify(cfg.defaults[argv[2]]))
    }
  } else if (argv.length === 3 && argv[0] === "omarchy-powerprofiles-set") {
    if (cfg.profiles[argv[2]]) cfg.active = argv[2]
  }
}

function deriveConfig(serverCfg, activeCmd, pendingCmds) {
  if (!serverCfg) return null
  var next = JSON.parse(JSON.stringify(serverCfg))
  if (activeCmd) applyCommandToConfig(next, activeCmd)
  if (Array.isArray(pendingCmds)) {
    for (var i = 0; i < pendingCmds.length; i++) {
      applyCommandToConfig(next, pendingCmds[i])
    }
  }
  return next
}

function enqueueCommand(pendingCmds, argv) {
  var next = Array.isArray(pendingCmds) ? pendingCmds.slice() : []
  if (argv.length === 5 && argv[0] === "powerprofilesctl" && argv[1] === "set-knob") {
    for (var i = 0; i < next.length; i++) {
      if (next[i].length === 5 && next[i][0] === "powerprofilesctl" &&
          next[i][1] === "set-knob" && next[i][2] === argv[2] && next[i][3] === argv[3]) {
        next.splice(i, 1)
        break
      }
    }
  }
  next.push(argv)
  return next
}

// `omarchy-battery-limit status --shell`: one "key<TAB>value" a line. What
// Settings > Power > Battery shows: each row only where the battery has its
// control, the box only where it has one of them.
function parseBatteryStatus(text) {
  var v = {}
  String(text || "").split("\n").forEach(function(line) {
    var tab = line.indexOf("\t")
    if (tab > 0) v[line.slice(0, tab)] = line.slice(tab + 1).trim()
  })
  var end = parseInt(v.end, 10)
  return {
    limitSupported: v.supported === "1",
    adapterSupported: v.adapter_supported === "1",
    limit: v.state === "on" || v.state === "once",
    topUp: v.state === "once",
    end: isNaN(end) ? 80 : end,
    adapterOnly: v.adapter_only === "on",
    plugged: v.plugged === "1",
    holding: v.holding === "1"
  }
}

// The charge limit's slider: 10 to 100 % in steps of 5. Below 30 % the page
// warns that little charge is left if the power goes out.
var CHARGE_END_MIN = 10
var CHARGE_END_MAX = 100
var CHARGE_END_STEP = 5
var CHARGE_END_LOW = 30

function chargeEndLevel(end) {
  return intToSlider(end, CHARGE_END_MIN, CHARGE_END_MAX)
}

function chargeEndAt(level) {
  return sliderToInt(level, CHARGE_END_MIN, CHARGE_END_MAX, CHARGE_END_STEP)
}

function chargeEndLow(end) {
  return Number(end) < CHARGE_END_LOW
}

// The omarchy-battery-limit command a switch (or, for "end", the slider) runs.
function batteryCommand(key, on) {
  if (key === "end") return ["omarchy-battery-limit", "set", String(on)]
  if (key === "limit") return ["omarchy-battery-limit", on ? "on" : "off"]
  if (key === "topUp") return ["omarchy-battery-limit", on ? "once" : "on"]
  if (key === "adapterOnly") return ["omarchy-battery-limit", "adapter-only", on ? "on" : "off"]
  return null
}

if (typeof module !== "undefined") {
  module.exports = {
    PROFILE_ORDER: PROFILE_ORDER,
    CPU_PRESETS: CPU_PRESETS,
    GPU_PRESETS: GPU_PRESETS,
    cpuPresetId: cpuPresetId,
    nextCpuPreset: nextCpuPreset,
    cpuPresetLabel: cpuPresetLabel,
    formatRateLimitMs: formatRateLimitMs,
    gpuPresetId: gpuPresetId,
    nextGpuPreset: nextGpuPreset,
    gpuPresetLabel: gpuPresetLabel,
    gpuDetail: gpuDetail,
    GPU_AUTOSUSPEND_PRESETS: GPU_AUTOSUSPEND_PRESETS,
    formatAutosuspendMs: formatAutosuspendMs,
    nextGpuAutosuspendMs: nextGpuAutosuspendMs,
    accelPresetLabel: accelPresetLabel,
    nextAccelHz: nextAccelHz,
    isProfileModified: isProfileModified,
    sliderToInt: sliderToInt,
    intToSlider: intToSlider,
    applyCommandToConfig: applyCommandToConfig,
    deriveConfig: deriveConfig,
    enqueueCommand: enqueueCommand,
    parseBatteryStatus: parseBatteryStatus,
    chargeEndLevel: chargeEndLevel,
    chargeEndAt: chargeEndAt,
    chargeEndLow: chargeEndLow,
    batteryCommand: batteryCommand
  }
}
