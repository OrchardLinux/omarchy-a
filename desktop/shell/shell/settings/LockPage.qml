import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import "IdleSettingsModel.js" as Model

// Security › Lock & PIN: whether a wake asks for the PIN, and how long without
// input the tablet waits before it locks (and then sleeps). The lock service
// reads security.requirePin (plugins/lock/Service.qml) and omarchy-powerd keeps
// the timer (idle.lock, through the idle service); this page only chooses them.
Item {
  id: page

  property var settings: null

  width: parent ? parent.width : 0
  height: column.height

  readonly property var shell: settings && settings.host ? settings.host.shell : null
  readonly property var config: shell && shell.shellConfig ? shell.shellConfig : ({})
  readonly property bool requirePin: Model.requirePin(page.config)
  readonly property var idleService: shell && typeof shell.firstPartyServiceFor === "function"
    ? shell.firstPartyServiceFor("omarchy.idle") : null
  readonly property bool alwaysOn: idleService ? idleService.stayAwake === true : false

  function mutate(change) {
    if (!page.shell || typeof page.shell.mutateShellConfig !== "function") return
    page.shell.mutateShellConfig(change)
  }

  readonly property var lockService: shell && typeof shell.firstPartyServiceFor === "function"
    ? shell.firstPartyServiceFor("omarchy.lock") : null

  // On at once; off only after the current PIN, which the lock service asks
  // for on the lock screen (requestPinOff) and then turns the setting off.
  function setRequirePin(on) {
    if (on) page.mutate(function(cfg) { Model.setRequirePin(cfg, true) })
    else if (page.lockService && typeof page.lockService.requestPinOff === "function")
      page.lockService.requestPinOff()
  }

  function cycleLock() {
    var next = Model.nextLock(page.config)
    page.mutate(function(cfg) { Model.setIdleSeconds(cfg, "lock", next) })
  }

  Column {
    id: column
    width: page.width
    spacing: Style.space(14)

    SettingsBox {
      settings: page.settings
      width: parent.width

      SettingsItem {
        settings: page.settings
        first: true
        glyph: ""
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
        detail: page.alwaysOn
          ? Commons.I18n.t("settings.screenOffAfterAlwaysOn", "Ignored while Always on display is on")
          : page.requirePin
            ? Commons.I18n.t("settings.lockAfterDetail", "Time without input before it locks and sleeps")
            : Commons.I18n.t("settings.lockAfterNoPinDetail", "Time without input before it sleeps")
        value: Model.lockLabel(page.config, function(key, fallback) { return Commons.I18n.t(key, fallback) })
        usable: !page.alwaysOn
        onActivated: page.cycleLock()
      }
    }
  }
}
