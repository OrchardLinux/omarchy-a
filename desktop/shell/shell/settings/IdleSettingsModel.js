// Idle and lock choices for Settings (Display › screen off / always on,
// Security › lock & PIN). Plain data and functions, so they run under QML and
// under node in tests/test_settings_layout.py.

var SCREEN_OFF_OPTIONS = [
  { seconds: 0,    key: "settings.never",    fallback: "Never" },
  { seconds: 30,   key: "settings.seconds30", fallback: "30 seconds" },
  { seconds: 60,   key: "settings.minute1",   fallback: "1 minute" },
  { seconds: 120,  key: "settings.minutes2",  fallback: "2 minutes" },
  { seconds: 300,  key: "settings.minutes5",  fallback: "5 minutes" },
  { seconds: 600,  key: "settings.minutes10", fallback: "10 minutes" },
  { seconds: 1800, key: "settings.minutes30", fallback: "30 minutes" }
]

var LOCK_OPTIONS = [
  { seconds: 0,    key: "settings.never",    fallback: "Never" },
  { seconds: 60,   key: "settings.minute1",   fallback: "1 minute" },
  { seconds: 120,  key: "settings.minutes2",  fallback: "2 minutes" },
  { seconds: 300,  key: "settings.minutes5",  fallback: "5 minutes" },
  { seconds: 600,  key: "settings.minutes10", fallback: "10 minutes" },
  { seconds: 1800, key: "settings.minutes30", fallback: "30 minutes" }
]

function secondsFromConfig(value, fallback) {
  var n = Number(value)
  if (!isFinite(n) || n < 0) return fallback
  return Math.floor(n)
}

function optionFor(options, seconds) {
  var v = Number(seconds)
  for (var i = 0; i < options.length; i++) if (options[i].seconds === v) return options[i]
  return null
}

function labelFor(options, seconds, t) {
  var option = optionFor(options, seconds)
  if (!option) return Math.max(0, Math.floor(Number(seconds) || 0)) + " s"
  return typeof t === "function" ? t(option.key, option.fallback) : option.fallback
}

// The next choice after the current one; a value not in the list (hand-edited
// shell.json) goes to the first choice above it, or back to the first.
function nextSeconds(options, seconds) {
  var v = Number(seconds)
  for (var i = 0; i < options.length; i++) {
    if (options[i].seconds === v) return options[(i + 1) % options.length].seconds
  }
  for (var j = 0; j < options.length; j++) if (options[j].seconds > v) return options[j].seconds
  return options[0].seconds
}

function requirePin(config) {
  return !(config && config.security && config.security.requirePin === false)
}

function setIdleSeconds(config, key, seconds) {
  if (!config) return
  if (!config.idle || typeof config.idle !== "object") config.idle = {}
  config.idle[key] = Math.max(0, Math.floor(Number(seconds) || 0))
}

function setRequirePin(config, on) {
  if (!config) return
  if (!config.security || typeof config.security !== "object") config.security = {}
  config.security.requirePin = !!on
}

if (typeof module !== "undefined") {
  module.exports = {
    SCREEN_OFF_OPTIONS: SCREEN_OFF_OPTIONS,
    LOCK_OPTIONS: LOCK_OPTIONS,
    secondsFromConfig: secondsFromConfig,
    optionFor: optionFor,
    labelFor: labelFor,
    nextSeconds: nextSeconds,
    requirePin: requirePin,
    setIdleSeconds: setIdleSeconds,
    setRequirePin: setRequirePin
  }
}
