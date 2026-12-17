// Microphone test levels: the helper omarchy-mic-level prints dBFS for the
// default source. The meter spans -60..0 dBFS; speech near the microphone
// sits around -15 dBFS and a quiet room below -45 dBFS.
var FLOOR_DB = -60;
var HEARING_DB = -45;

function fraction(db) {
  return Math.max(0, Math.min(1, (db - FLOOR_DB) / -FLOOR_DB));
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
    fraction: fraction,
    isHearing: isHearing,
    levelText: levelText
  };
}
