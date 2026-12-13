// Temperatures below the identity point count as night light.
var IDENTITY_TEMPERATURE = 6000

function isNightlight(temperature) {
  return temperature !== null && temperature !== undefined && temperature < IDENTITY_TEMPERATURE
}

if (typeof module !== "undefined") {
  module.exports = {
    IDENTITY_TEMPERATURE: IDENTITY_TEMPERATURE,
    isNightlight: isNightlight
  }
}
