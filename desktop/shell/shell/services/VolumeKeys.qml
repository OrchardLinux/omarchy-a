import QtQuick
import Quickshell.Services.Pipewire
import qs.Commons

Item {
  id: root
  required property var host
  readonly property var sink: Pipewire.defaultAudioSink
  PwObjectTracker { objects: root.sink ? [root.sink] : [] }

  ShellIpc {
    target: "volume"

    function key(action: string): string {
      var sink = root.sink
      if (!sink || !sink.ready || !sink.audio || !sink.audio.volumes.length) return "unhandled"

      // wpctl reads the first channel and an absolute set-volume sets them all.
      var audio = sink.audio
      var percent = Math.round(audio.volumes[0] * 100)
      if (action === "raise" || action === "lower") {
        var step = action === "raise" ? Math.floor(percent / 5) + 1 : Math.ceil(percent / 5) - 1
        percent = Math.max(0, Math.min(100, step * 5))
        audio.volumes = Array(audio.volumes.length).fill(percent / 100)
      } else if (action === "mute-toggle" || action === "mute-on" || action === "mute-off") {
        audio.muted = action === "mute-toggle" ? !audio.muted : action === "mute-on"
      } else {
        return "unhandled"
      }

      root.host.summon("omarchy.osd", JSON.stringify({
        icon: audio.muted || percent === 0 ? "volume-muted" : "volume-high",
        value: String(percent), progressText: percent + "%", max: "100"
      }))
      return "ok"
    }
  }
}
