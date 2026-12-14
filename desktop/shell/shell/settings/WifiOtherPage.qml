import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import "../plugins/panels/network/Model.js" as NetModel

// Wi-Fi > Other…: join a network that does not show its name. The name, its
// security and, where it has one, the password; Connect saves it as a hidden
// network (it then shows under Known Networks and joins again by itself).
// WPA3 shows only where the chip can join it (WifiPage's canSae).
Item {
  id: page

  property var settings: null

  width: parent ? parent.width : 0
  height: column.height

  property string security: "wpa-psk"
  property string joinState: ""
  // From WifiPage's `iw phy` probe (NetModel.canJoinSae).
  readonly property bool canSae: !(settings && settings.currentPage && settings.currentPage.canSae === false)
  readonly property bool needsPassword: page.security !== "none"
  readonly property bool ready: nameField.text !== "" && (!page.needsPassword || passwordField.text.length >= 8)

  // A hidden profile, joined at once (NetModel.hiddenConnectScript); the
  // passphrase over stdin, never in argv.
  function join() {
    if (!page.ready || joiner.running) return
    page.joinState = "connecting"
    joiner.secret = page.needsPassword ? passwordField.text : ""
    joiner.command = ["bash", "-c", NetModel.hiddenConnectScript, "nmcli-hidden", nameField.text, page.security]
    joiner.running = true
  }
  Process {
    id: joiner
    property string secret: ""
    stdinEnabled: true
    onStarted: { write(secret + "\n"); secret = "" }
    onExited: function(code) {
      if (code === 0) { page.joinState = ""; if (page.settings) page.settings.back() }
      else page.joinState = "failed"
    }
  }

  Column {
    id: column
    width: page.width
    spacing: Style.space(14)

    SettingsBox {
      settings: page.settings
      width: parent.width
      FieldRow {
        SettingsField {
          id: nameField
          settings: page.settings
          placeholder: Commons.I18n.t("settings.wifiNetworkName", "Network name")
          onAccepted: page.needsPassword ? passwordField.focusInput() : page.join()
        }
      }
    }

    SettingsBox {
      settings: page.settings
      width: parent.width
      title: Commons.I18n.t("settings.wifiSecurity", "Security")
      Repeater {
        model: [
          { key: "none", label: Commons.I18n.t("settings.wifiOpen", "None") },
          { key: "wpa-psk", label: "WPA2" },
          { key: "sae", label: "WPA3" }
        ].filter(function(s) { return s.key !== "sae" || page.canSae })
        SettingsItem {
          required property var modelData
          required property int index
          settings: page.settings
          first: index === 0
          label: modelData.label
          checked: page.security === modelData.key
          onActivated: page.security = modelData.key
        }
      }
    }

    SettingsBox {
      settings: page.settings
      width: parent.width
      FieldRow {
        visible: page.needsPassword
        SettingsField {
          id: passwordField
          settings: page.settings
          placeholder: Commons.I18n.t("network.passphrase", "Passphrase")
          secret: true
          onAccepted: page.join()
        }
      }
      SettingsItem {
        settings: page.settings
        first: !page.needsPassword
        accent: true
        label: Commons.I18n.t("network.connect", "Connect")
        value: page.joinState === "connecting" ? Commons.I18n.t("network.connecting", "Connecting…")
          : page.joinState === "failed" ? Commons.I18n.t("network.failed", "Failed") : ""
        usable: page.ready
        onActivated: if (page.joinState !== "connecting") page.join()
      }
    }
  }

  // A field inside a box, inset as the password row under a network is.
  component FieldRow: Item {
    default property alias field: holder.data
    width: parent ? parent.width : 0
    height: visible ? holder.height + Style.space(16) : 0
    Column {
      id: holder
      x: Style.space(14)
      y: Style.space(8)
      width: parent.width - 2 * Style.space(14)
    }
  }
}
