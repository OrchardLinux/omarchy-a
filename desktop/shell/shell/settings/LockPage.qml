import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import "IdleSettingsModel.js" as Model

// Security › Lock & PIN: whether waking asks for the PIN, and how long without
// input the desktop waits before locking. The PIN check itself stays in the
// lock service (/etc/pam.d/omarchy-lock-password); this page only chooses
// whether a lock request asks for it and when one is made.
Item {
  id: page

  property var settings: null

  width: parent ? parent.width : 0
  height: column.height

  readonly property var shell: settings && settings.host ? settings.host.shell : null
  readonly property var config: shell && shell.shellConfig ? shell.shellConfig : ({})
  readonly property bool requirePin: Model.requirePin(page.config)
  readonly property int lockSeconds: Model.secondsFromConfig(page.config.idle ? page.config.idle.lock : undefined, 300)

  function mutate(change) {
    if (!page.shell || typeof page.shell.mutateShellConfig !== "function") return
    page.shell.mutateShellConfig(change)
  }

  function setRequirePin(on) {
    page.mutate(function(cfg) { Model.setRequirePin(cfg, on) })
  }

  function cycleLock() {
    var next = Model.nextSeconds(Model.LOCK_OPTIONS, page.lockSeconds)
    page.mutate(function(cfg) { Model.setIdleSeconds(cfg, "lock", next) })
  }

  Column {
    id: column
    width: page.width
    spacing: Style.space(14)

    SettingsBox {
      settings: page.settings
      width: parent.width
      title: Commons.I18n.t("settings.signIn", "Sign-in")

      SettingsItem {
        settings: page.settings
        first: true
        glyph: ""
        label: Commons.I18n.t("settings.requirePin", "Require PIN on wake")
        detail: page.requirePin
          ? Commons.I18n.t("settings.requirePinOnDetail", "Ask for the PIN when the screen wakes")
          : Commons.I18n.t("settings.requirePinOffDetail", "Wake straight to the desktop without a PIN")
        isSwitch: true
        switchOn: page.requirePin
        onActivated: page.setRequirePin(!page.requirePin)
      }

      SettingsItem {
        settings: page.settings
        glyph: "󰔚"
        label: Commons.I18n.t("settings.lockAfter", "Lock after")
        detail: Commons.I18n.t("settings.lockAfterDetail", "Time without activity before locking")
        value: Model.labelFor(Model.LOCK_OPTIONS, page.lockSeconds, function(key, fallback) { return Commons.I18n.t(key, fallback) })
        onActivated: page.cycleLock()
      }
    }
  }
}
