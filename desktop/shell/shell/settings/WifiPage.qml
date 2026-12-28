import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Networking
import qs.Commons
import qs.Commons as Commons
import "../plugins/panels/network/Model.js" as NetModel
import "ListSync.js" as ListSync

// Wi-Fi: the switch, the network in use, known and other networks (a tap
// joins; a network that needs a password asks for it in place; a known
// network's info button opens its page, WifiNetworkPage), through the
// same NetworkManager calls as the control center's network page. The list
// holds plain rows, never the networks themselves, which a scan can delete
// while a row is being built (the control center's Model.wifiRow says why).
Item {
  id: page

  property var settings: null

  width: parent ? parent.width : 0
  height: column.height

  readonly property var status: SessionStatus.network

  readonly property bool wifiOn: status.wifiEnabled
  readonly property bool hasWifi: !!status.wifiDevice

  // Whether the chip can join a WPA3-only network (SAE), from `iw phy` once
  // the page opens (NetModel.canJoinSae says what counts). Until it answers,
  // every network counts as joinable.
  property bool canSae: true
  Process {
    id: saeProbe
    command: ["iw", "phy"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: page.canSae = NetModel.canJoinSae(text)
    }
  }

  // The networks that take only WPA3, asked of NetworkManager only where the
  // chip cannot join them (Quickshell reports WPA3 transition networks as
  // WPA3 as well): after the probe and when a scan changes the list.
  property var wpa3Only: []
  property bool wpa3ReadPending: false
  function readWpa3Only() {
    if (page.canSae) return
    if (wpa3Reader.running) { page.wpa3ReadPending = true; return }
    page.wpa3ReadPending = false
    wpa3Reader.running = true
  }
  Process {
    id: wpa3Reader
    command: ["nmcli", "-t", "-f", "SSID,WPA-FLAGS,RSN-FLAGS", "device", "wifi", "list", "--rescan", "no"]
    stdout: StdioCollector {
      waitForEnd: true
      // Set only when it changed: the rows it marks are rebuilt from it, and
      // a rebuild asks again.
      onStreamFinished: {
        var names = NetModel.wpa3OnlySsids(text)
        if (names.join("\n") !== page.wpa3Only.join("\n")) page.wpa3Only = names
      }
    }
    onExited: if (page.wpa3ReadPending) Qt.callLater(page.readWpa3Only)
  }
  onCanSaeChanged: readWpa3Only()

  // Scanning while the page shows.
  property var scanner: null
  function scan(on) {
    var device = on ? status.wifiDevice : null
    if (page.scanner && page.scanner !== device) page.scanner.scannerEnabled = false
    page.scanner = device
    if (device) device.scannerEnabled = on
  }
  Component.onCompleted: {
    page.shownRows = page.rows
    ListSync.sync(knownModel, plain(known), "ssid")
    ListSync.sync(otherModel, plain(others), "ssid")
    scan(true)
    saeProbe.running = true
  }
  Component.onDestruction: scan(false)
  Connections {
    target: status
    function onWifiDeviceChanged() { page.scan(!settings || !settings.host || settings.host.opened) }
    function onWifiNetworkObjectsChanged() { page.readWpa3Only() }
  }
  Connections {
    target: settings && settings.host ? settings.host : null
    function onOpenedChanged() { page.scan(!!settings.host.opened) }
  }

  readonly property var rows: {
    var nets = []
    var list = status.wifiNetworkObjects || []
    for (var i = 0; i < list.length; i++) {
      var row = NetModel.wifiRow(list[i])
      if (!row || !row.ssid) continue
      row.changing = !!list[i].stateChanging
      row.wpa3Only = !row.known && page.wpa3Only.indexOf(row.ssid) >= 0
      nets.push(row)
    }
    return NetModel.sortWifiRows(nets, null)
  }
  // What the list shows. A new list rebuilds every row, the password row
  // under the network being joined with them: the text and the focus, and
  // with it the on-screen keyboard, went mid-password whenever a scan
  // changed the networks (#273, the control center's #110). The list holds
  // still while a password is asked for and catches up when it is not.
  property var shownRows: []
  onRowsChanged: if (page.askingSsid === "") page.shownRows = page.rows
  onAskingSsidChanged: if (page.askingSsid === "") page.shownRows = page.rows
  readonly property var known: shownRows.filter(function(r) { return r.known })
  readonly property var others: shownRows.filter(function(r) { return !r.known })

  // The rows on screen, kept rather than rebuilt (ListSync.js says why): a
  // scan's signal readings only change the rows' icons. An unknown security
  // is -1 (a list model's role needs a value), which asks for a password as
  // unknown did.
  function plain(rows) {
    return rows.map(function(r) {
      return { ssid: r.ssid, connected: r.connected, known: r.known, changing: !!r.changing, signal: r.signal,
               security: r.security === undefined || r.security === null ? -1 : Number(r.security),
               // WPA3 only (SAE without PSK in the access point's RSN flags).
               wpa3Only: !!r.wpa3Only }
    })
  }
  ListModel { id: knownModel }
  ListModel { id: otherModel }
  onKnownChanged: ListSync.sync(knownModel, plain(known), "ssid")
  onOthersChanged: ListSync.sync(otherModel, plain(others), "ssid")

  function networkFor(ssid) {
    var list = status.wifiNetworkObjects || []
    for (var i = 0; i < list.length; i++) if (list[i] && list[i].name === ssid) return list[i]
    return null
  }
  function needsPassword(row) {
    return NetModel.requiresCredentials(row.security, WifiSecurityType.Open, WifiSecurityType.Owe)
  }
  function enterprise(row) {
    return row.security === WifiSecurityType.Wpa2Eap || row.security === WifiSecurityType.WpaEap
  }

  // The network whose password is being asked for, in its row.
  property string askingSsid: ""
  property string failedSsid: ""

  // The network this page started joining, to hear whether it failed.
  property string joiningSsid: ""
  readonly property var failReasons: ({
    NoSecrets: ConnectionFailReason.NoSecrets,
    WifiAuthTimeout: ConnectionFailReason.WifiAuthTimeout,
    WifiNetworkLost: ConnectionFailReason.WifiNetworkLost,
    WifiClientDisconnected: ConnectionFailReason.WifiClientDisconnected,
    WifiClientFailed: ConnectionFailReason.WifiClientFailed
  })
  Connections {
    target: page.joiningSsid !== "" ? page.networkFor(page.joiningSsid) : null
    function onConnectionFailed(reason) {
      var ssid = page.joiningSsid
      var network = page.networkFor(ssid)
      page.joiningSsid = ""
      if (!network || !NetModel.shouldRepromptPassphrase(reason, page.needsPassword({ security: network.security }), page.failReasons)) return
      page.failedSsid = ssid
      page.askingSsid = ssid
    }
    function onConnectedChanged() { if (page.networkFor(page.joiningSsid) && page.networkFor(page.joiningSsid).connected) page.joiningSsid = "" }
  }

  // A tap on the network that is connecting stops it (the control center's
  // Model.cancelConnectScript says how).
  function cancel(row) {
    page.joiningSsid = ""
    page.askingSsid = ""
    cancelProc.command = ["bash", "-c", NetModel.cancelConnectScript, "nmcli-cancel", status.wifiDevice ? String(status.wifiDevice.name || "") : ""]
    cancelProc.running = true
  }
  Process { id: cancelProc }

  function join(row) {
    var network = page.networkFor(row.ssid)
    if (!network || row.connected) return
    if (row.changing) { page.cancel(row); return }
    page.failedSsid = ""
    page.joiningSsid = row.ssid
    if (row.known || !page.needsPassword(row)) {
      network.connect()
      return
    }
    page.askingSsid = page.askingSsid === row.ssid ? "" : row.ssid
  }
  function details(row) {
    if (page.settings) page.settings.push({ kind: "native", page: "wifinetwork", title: row.ssid, ssid: row.ssid })
  }
  function submit(ssid, identity, secret) {
    var network = page.networkFor(ssid)
    if (!network || secret === "") return
    page.askingSsid = ""
    page.failedSsid = ""
    page.joiningSsid = ssid
    if (page.enterprise({ security: network.security })) {
      enterpriseConnect.secret = secret
      enterpriseConnect.command = ["bash", "-c", NetModel.enterpriseConnectScript, "nmcli-eap", ssid, identity]
      enterpriseConnect.running = true
    } else {
      network.connectWithPsk(secret)
    }
  }
  // The control center's 802.1X profile script; the password over stdin,
  // never in argv.
  Process {
    id: enterpriseConnect
    property string secret: ""
    stdinEnabled: true
    onStarted: { write(secret + "\n"); secret = "" }
  }

  function stateOf(row) {
    if (row.changing) return row.connected ? Commons.I18n.t("network.disconnecting") : Commons.I18n.t("network.connecting")
    if (row.connected) return Commons.I18n.t("network.connected")
    if (row.ssid === page.failedSsid) return Commons.I18n.t("network.wrongPassword")
    return ""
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
        label: Commons.I18n.t("settings.wifi")
        isSwitch: true
        switchOn: page.wifiOn
        usable: status.networkManagerAvailable
        onActivated: Networking.wifiEnabled = !Networking.wifiEnabled
      }
      // A wired link, where there is one: it is what the device is on.
      SettingsItem {
        visible: status.kind === "ethernet"
        settings: page.settings
        glyph: "󰈀"
        accent: true
        label: Commons.I18n.t("network.ethernet")
        value: Commons.I18n.t("network.connected")
      }
    }

    Text {
      visible: page.wifiOn && !page.hasWifi
      text: Commons.I18n.t("settings.noWifiDevice")
      color: page.settings ? page.settings.faint : "gray"
      font.family: Style.font.family
      font.pixelSize: Style.font.subtitle
    }

    NetworkBox {
      title: Commons.I18n.t("network.knownNetworks")
      entries: knownModel
      visible: page.wifiOn && page.hasWifi && knownModel.count > 0
    }
    NetworkBox {
      title: Commons.I18n.t("network.otherNetworks")
      entries: otherModel
      withOther: true
      visible: page.wifiOn && page.hasWifi
    }
  }

  // A group of networks: its rows stay while the list changes.
  // Property name must not shadow SettingsBox's default property alias `rows`.
  component NetworkBox: SettingsBox {
    id: groupBox
    property var entries: null
    property bool withOther: false
    settings: page.settings
    width: column.width
    SettingsItem {
      visible: !groupBox.entries || groupBox.entries.count === 0
      settings: page.settings
      first: true
      label: Commons.I18n.t("network.scanningWifi")
      usable: false
    }
    Repeater {
      model: groupBox.entries
      Column {
        id: entry
        required property var model
        required property int index
        width: parent ? parent.width : 0
        SettingsItem {
          settings: page.settings
          first: entry.index === 0
          glyph: NetModel.wifiIconFor(entry.model.signal)
          accent: entry.model.connected
          label: entry.model.ssid
          // A WPA3-only network the radio cannot join: dimmed, says why, no tap.
          readonly property bool unjoinable: entry.model.wpa3Only && !page.canSae
          usable: !unjoinable
          value: unjoinable ? Commons.I18n.t("settings.wifiWpa3Only", "WPA3 only") : page.stateOf(entry.model)
          trailingGlyph: !entry.model.known && page.needsPassword(entry.model) ? "󰌾" : ""
          // A known network's page behind its info button; the one in
          // use opens it with a tap anywhere.
          info: entry.model.known
          onInfoActivated: page.details(entry.model)
          onActivated: entry.model.connected ? page.details(entry.model) : page.join(entry.model)
        }
        PasswordRow {
          visible: page.askingSsid === entry.model.ssid
          ssid: entry.model.ssid
          withIdentity: page.enterprise(entry.model)
        }
      }
    }
    // A network that does not show its name: its own page asks for it.
    SettingsItem {
      visible: groupBox.withOther
      settings: page.settings
      label: Commons.I18n.t("settings.wifiOther", "Other…")
      opens: true
      onActivated: if (page.settings) page.settings.push({ kind: "native", page: "wifiother", title: Commons.I18n.t("settings.wifiOtherTitle", "Other Network"), canSae: page.canSae })
    }
  }

  // The password (and, for 802.1X, the identity) under the network it is for.
  component PasswordRow: Item {
    id: ask
    property string ssid: ""
    property bool withIdentity: false
    width: parent ? parent.width : 0
    height: fields.height + Style.space(16)
    onVisibleChanged: {
      identityField.text = ""
      passwordField.text = ""
      if (visible) (withIdentity ? identityField : passwordField).focusInput()
    }
    Column {
      id: fields
      x: Style.space(14)
      y: Style.space(8)
      width: parent.width - 2 * Style.space(14)
      spacing: Style.space(8)
      Field {
        id: identityField
        visible: ask.withIdentity
        placeholder: Commons.I18n.t("network.identity")
        onAccepted: passwordField.focusInput()
      }
      Row {
        width: parent.width
        spacing: Style.space(8)
        Field {
          id: passwordField
          width: parent.width - joinButton.width - parent.spacing
          placeholder: Commons.I18n.t("network.passphrase")
          secret: true
          onAccepted: page.submit(ask.ssid, identityField.text, text)
        }
        Rectangle {
          id: joinButton
          width: joinText.width + Style.space(24)
          height: passwordField.height
          color: page.settings ? page.settings.accent : "white"
          Text {
            id: joinText
            anchors.centerIn: parent
            text: Commons.I18n.t("network.connect")
            color: Commons.Color.background
            font.family: Style.font.family
            font.pixelSize: Style.font.body
          }
          TapHandler { onTapped: page.submit(ask.ssid, identityField.text, passwordField.text) }
        }
      }
    }
  }

  component Field: SettingsField {
    settings: page.settings
    onEscaped: page.askingSsid = ""
  }
}
