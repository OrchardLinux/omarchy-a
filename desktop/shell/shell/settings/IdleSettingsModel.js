// Idle and lock choices for Settings (Display › Always on display and Screen
// off after, Security › Lock & PIN). Plain data and functions, so they run
// under QML and under node in tests/test_settings_layout.py.
//
// The times are shell.json's idle.lock (no input this long locks the tablet,
// then it sleeps; 0: never) and idle.blank (no input this long turns the
// screen off, unlocked; 0: with the lock). omarchy-powerd keeps both timers
// (docs/power-and-lock.md); these only choose them.

var DEFAULT_LOCK_SECONDS = 300

var SCREEN_OFF_OPTIONS = [
  { seconds: 30,   key: "settings.seconds30", fallback: "30 seconds" },
  { seconds: 60,   key: "settings.minute1",   fallback: "1 minute" },
  { seconds: 120,  key: "settings.minutes2",  fallback: "2 minutes" },
  { seconds: 300,  key: "settings.minutes5",  fallback: "5 minutes" },
  { seconds: 600,  key: "settings.minutes10", fallback: "10 minutes" },
  { seconds: 1800, key: "settings.minutes30", fallback: "30 minutes" }
]

var LOCK_OPTIONS = [
  { seconds: 0,    key: "settings.never",     fallback: "Never" },
  { seconds: 60,   key: "settings.minute1",   fallback: "1 minute" },
  { seconds: 120,  key: "settings.minutes2",  fallback: "2 minutes" },
  { seconds: 300,  key: "settings.minutes5",  fallback: "5 minutes" },
  { seconds: 600,  key: "settings.minutes10", fallback: "10 minutes" },
  { seconds: 1800, key: "settings.minutes30", fallback: "30 minutes" }
]

// As the idle service reads them (plugins/services/idle/IdleModel.js).
function secondsFromConfig(value, fallback) {
  var n = Number(value)
  if (!isFinite(n) || n < 0) return fallback
  return Math.floor(n)
}

function lockSeconds(config) {
  return secondsFromConfig(config && config.idle ? config.idle.lock : undefined, DEFAULT_LOCK_SECONDS)
}

function blankSeconds(config) {
  return secondsFromConfig(config && config.idle ? config.idle.blank : undefined, 0)
}

// The screen-off time that applies: idle.blank when it comes before the lock,
// else 0 (the screen goes off with the lock), as omarchy-powerd reads them.
function screenOffSeconds(config) {
  var blank = blankSeconds(config)
  var lock = lockSeconds(config)
  return blank > 0 && (lock === 0 || blank < lock) ? blank : 0
}

function optionFor(options, seconds) {
  var v = Number(seconds)
  for (var i = 0; i < options.length; i++) if (options[i].seconds === v) return options[i]
  return null
}

function translate(t, key, fallback) {
  return typeof t === "function" ? t(key, fallback) : fallback
}

// A time that is not one of the choices (hand-edited shell.json) is shown as
// it is.
function durationLabel(seconds, t) {
  var option = optionFor(SCREEN_OFF_OPTIONS, seconds) || optionFor(LOCK_OPTIONS, seconds)
  if (option) return translate(t, option.key, option.fallback)
  return Math.max(0, Math.floor(Number(seconds) || 0)) + " s"
}

function lockLabel(config, t) {
  return durationLabel(lockSeconds(config), t)
}

// Screen off with the lock: "When it locks", or "Never" when nothing locks.
function screenOffLabel(config, t) {
  var off = screenOffSeconds(config)
  if (off > 0) return durationLabel(off, t)
  return lockSeconds(config) > 0
    ? translate(t, "settings.screenOffWithLock", "When it locks")
    : translate(t, "settings.never", "Never")
}

// The choices that come before the lock, then "with the lock" (0).
function screenOffChoices(config) {
  var lock = lockSeconds(config)
  var choices = []
  for (var i = 0; i < SCREEN_OFF_OPTIONS.length; i++) {
    var s = SCREEN_OFF_OPTIONS[i].seconds
    if (lock === 0 || s < lock) choices.push(s)
  }
  choices.push(0)
  return choices
}

// The next choice after the current one; a value not in the list goes to the
// first choice above it, or back to the first.
function nextIn(choices, current) {
  var v = Number(current)
  for (var i = 0; i < choices.length; i++) {
    if (choices[i] === v) return choices[(i + 1) % choices.length]
  }
  for (var j = 0; j < choices.length; j++) if (choices[j] > v) return choices[j]
  return choices[0]
}

function nextScreenOff(config) {
  return nextIn(screenOffChoices(config), screenOffSeconds(config))
}

function nextLock(config) {
  var choices = []
  for (var i = 0; i < LOCK_OPTIONS.length; i++) choices.push(LOCK_OPTIONS[i].seconds)
  return nextIn(choices, lockSeconds(config))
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
    DEFAULT_LOCK_SECONDS: DEFAULT_LOCK_SECONDS,
    SCREEN_OFF_OPTIONS: SCREEN_OFF_OPTIONS,
    LOCK_OPTIONS: LOCK_OPTIONS,
    secondsFromConfig: secondsFromConfig,
    lockSeconds: lockSeconds,
    blankSeconds: blankSeconds,
    screenOffSeconds: screenOffSeconds,
    durationLabel: durationLabel,
    lockLabel: lockLabel,
    screenOffLabel: screenOffLabel,
    screenOffChoices: screenOffChoices,
    nextScreenOff: nextScreenOff,
    nextLock: nextLock,
    requirePin: requirePin,
    setIdleSeconds: setIdleSeconds,
    setRequirePin: setRequirePin
  }
}
