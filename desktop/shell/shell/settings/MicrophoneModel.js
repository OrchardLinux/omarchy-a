// Settings › Sound › Microphone Test: the words for the level that
// Quickshell's peak monitor reports (InputLevelMeter's peak, 0..1 of full
// scale). Speech near the microphone peaks around -15 dBFS, a quiet room
// below -45 dBFS.
var FLOOR_DB = -60;
var HEARING_DB = -45;

// The peak in dBFS, never below the floor (a silent input reads -Infinity).
function decibels(peak) {
  var p = Number(peak);
  if (!isFinite(p) || p <= 0) return FLOOR_DB;
  return Math.max(FLOOR_DB, Math.min(0, 20 * Math.log(p) / Math.LN10));
}

function isHearing(db) {
  return db >= HEARING_DB;
}

// tr is I18n.t(key, english); without it the English fallback stands, which
// lets the Node tests check the text without the shell.
function levelText(db, tr) {
  var t = typeof tr === "function" ? tr : function(key, english) { return english };
  var value = Number(db);
  if (!isFinite(value) || value <= FLOOR_DB) return t("settings.microphoneNoSignal", "No signal");
  return Math.round(value) + " dBFS";
}

if (typeof module !== "undefined") {
  module.exports = {
    FLOOR_DB: FLOOR_DB,
    HEARING_DB: HEARING_DB,
    decibels: decibels,
    isHearing: isHearing,
    levelText: levelText
  };
}
