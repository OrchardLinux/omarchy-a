// How far along its slider an output's volume is. PipeWire's volume is cubic
// (the signal is its cube): shown as it is, half the slider is -18 dB and a
// quarter -36 dB, which a tablet's small speakers barely play. The slider,
// the keys and the OSD show a square curve instead: half is -12 dB, a quarter
// -24 dB; 0 and 100 % stay what they are. omarchy-volume and omarchy-powerd
// (the volume keys) use the same curve. Plain functions, so the tests load
// this file in Node.

function clamp(value) {
  var number = Number(value)
  return number > 0 ? Math.min(1, number) : 0
}

function toVolume(position) {
  return Math.pow(clamp(position), 2 / 3)
}

function toPosition(volume) {
  return Math.pow(clamp(volume), 1.5)
}

if (typeof module !== "undefined") {
  module.exports = { toVolume: toVolume, toPosition: toPosition }
}
