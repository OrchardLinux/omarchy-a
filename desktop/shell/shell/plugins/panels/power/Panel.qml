import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.UPower
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: root
  moduleName: "omarchy.power"
  ipcTarget: "omarchy.power"
  // manageIpc: false so this panel can own the single IpcHandler the target
  // permits — needed for the togglePercentage method below.
  manageIpc: false
  // Orchard: the battery state lives in Status.qml, which the status cluster
  // and the lock share; these names stay the panel's.
  Status { id: status }
  readonly property var batteryInfo: status.batteryInfo
  readonly property bool externalPower: status.externalPower
  property var profiles: []
  property string activeProfile: ""
  property int profileIndex: 0
  property bool cursorActive: false
  readonly property bool showPercentage: setting("showPercentage", true) === true
  // Orchard: a tight bar (a phone's notch ears) asks for the icon alone, and measures
  // the widget at both widths to decide.
  property bool compact: false
  readonly property bool showText: showPercentage && !compact
  readonly property real naturalWidth: Style.bar.iconSlot * (showPercentage && !button.vertical ? 2 : 1)
  readonly property real compactWidth: Style.bar.iconSlot
  // With the percentage shown the button paints a text block wider than an
  // icon, so the open-panel mark takes the painted width instead of the
  // icon-sized fraction of the slot the fallback assumes.
  readonly property real openPanelIndicatorWidth: showText && !button.vertical ? button.glyphPaintedWidth : 0
  readonly property var batteryDevice: status.batteryDevice
  readonly property bool batteryPresent: status.batteryPresent
  readonly property var displayedPercentage: status.displayedPercentage

  function upowerStates() {
    return {
      Charging: UPowerDeviceState.Charging,
      Discharging: UPowerDeviceState.Discharging,
      FullyCharged: UPowerDeviceState.FullyCharged,
      PendingCharge: UPowerDeviceState.PendingCharge
    }
  }

  function selectProfileByDelta(delta) {
    profileIndex = Model.selectProfileIndex(profileIndex, delta, profiles)
  }

  function activateSelectedProfile() {
    if (profileIndex < 0 || profileIndex >= profiles.length) return
    setProfile(profiles[profileIndex])
  }

  function batteryIcon() {
    var device = root.batteryDevice
    return Model.batteryIcon(device, root.discharging, upowerStates(), root.externalPower, root.displayedPercentage)
  }

  function modeLabel() {
    var device = root.batteryDevice
    var flow = Model.modeLabel(device, root.discharging, upowerStates(), Commons.I18n.t)
    return root.externalPower && !root.charging ? "Connected · " + flow : flow
  }

  function profileIcon(name) {
    return Model.profileIcon(name)
  }

  readonly property bool fullyCharged: {
    var device = UPower.displayDevice
    return !!(device && device.isPresent && device.state === UPowerDeviceState.FullyCharged)
  }
  readonly property bool discharging: {
    var device = UPower.displayDevice
    return !!(device && device.isPresent && device.state === UPowerDeviceState.Discharging)
  }
  // False from the moment external power arrives until the battery has had
  // time to report a charge rate measured with it. Some batteries refresh
  // the rate only every half minute, and until then it reads 0 W.
  property bool chargeRateFresh: true
  onDischargingChanged: {
    chargeRateFresh = discharging
    if (discharging) chargeRateSettle.stop()
    else chargeRateSettle.restart()
  }
  Timer {
    id: chargeRateSettle
    interval: 90000
    onTriggered: root.chargeRateFresh = true
  }
  readonly property bool chargeThresholdActive: {
    var device = UPower.displayDevice
    return Model.chargeThresholdActive(device, UPower.onBattery, upowerStates())
  }
  readonly property bool batteryFull: fullyCharged
  readonly property bool batteryFlowIdle: batteryFull || chargeThresholdActive || (!charging && !discharging)

  // 0..1 charge level, used by the visual progress bar.
  readonly property real batteryFraction: {
    var d = UPower.displayDevice
    return Model.batteryFraction(d, root.batteryInfo)
  }

  readonly property bool charging: {
    var d = UPower.displayDevice
    return !!(d && d.isPresent && d.state === UPowerDeviceState.Charging)
  }

  readonly property color batteryFillColor: {
    return root.bar ? root.bar.foreground : Commons.Color.foreground
  }

  // Cute agent-flavored phrases shown in the hero status line, rotated on a
  // timer so the panel feels alive when current is flowing (either direction).
  readonly property var chargingPhrases: [
    Commons.I18n.t("power.chargingPhrase1"),
    Commons.I18n.t("power.chargingPhrase2"),
    Commons.I18n.t("power.chargingPhrase3"),
    Commons.I18n.t("power.chargingPhrase4"),
    Commons.I18n.t("power.chargingPhrase5"),
    Commons.I18n.t("power.chargingPhrase6"),
    Commons.I18n.t("power.chargingPhrase7"),
    Commons.I18n.t("power.chargingPhrase8"),
    Commons.I18n.t("power.chargingPhrase9")
  ]
  readonly property var onBatteryPhrases: [
    Commons.I18n.t("power.dischargingPhrase1"),
    Commons.I18n.t("power.dischargingPhrase2"),
    Commons.I18n.t("power.dischargingPhrase3"),
    Commons.I18n.t("power.dischargingPhrase4"),
    Commons.I18n.t("power.dischargingPhrase5"),
    Commons.I18n.t("power.dischargingPhrase6"),
    Commons.I18n.t("power.dischargingPhrase7"),
    Commons.I18n.t("power.dischargingPhrase8"),
    Commons.I18n.t("power.dischargingPhrase9")
  ]
  property int phraseIndex: 0

  // Whichever list is "active" given the current power state.
  readonly property var activePhrases: {
    if (fullyCharged) return []
    if (charging) return chargingPhrases
    if (discharging) return onBatteryPhrases
    return []
  }
  readonly property bool rotatingPhrases: activePhrases.length > 0

  // The battery script's readings in the current language's digits.
  function reading(raw) {
    return Model.localizeReading(raw, Commons.I18n.formatNumber)
  }

  // Time left or time to full: the gauge's estimate, else UPower's.
  readonly property string batteryTime: Model.batteryTime(root.batteryInfo, UPower.displayDevice, root.discharging, root.charging, Commons.I18n.t, Commons.I18n.formatNumber)

  // The actual battery state stays visible; whimsical flow phrases cannot
  // replace truthful charging/discharging feedback in this preview.
  // Without a battery (a page in the control center) it says so.
  readonly property string heroStatusText: batteryPresent ? modeLabel()
    : Commons.I18n.t("power.noBattery", "No battery found")

  function refresh() {
    status.refresh()
    if (ShellFacts.hasReader("powerprofilesctl") && !profilesProc.running && !root.profiles.length) profilesProc.running = true
  }

  function updateProfiles(raw) {
    var parsed = Model.parseProfiles(raw, profileIndex)
    // Same guard as battery: preserve the last known profile list across
    // transient empty payloads so the buttons don't blink out.
    if (parsed.profiles.length === 0) return
    profiles = parsed.profiles
    activeProfile = parsed.activeProfile
    profileIndex = parsed.profileIndex
    if (opened && !cursorActive) {
      var idx = profiles.indexOf(activeProfile)
      if (idx >= 0) profileIndex = idx
    }
  }

  function setProfile(profile) {
    if (!profile || actionProc.running) return
    // Source policy and net battery flow are distinct: a plugged-in tablet
    // can still discharge. Keep the source choice based on UPower.onBattery.
    actionProc.command = ["omarchy-powerprofiles-set", UPower.onBattery ? "battery" : "ac", profile]
    actionProc.running = true
  }

  function togglePercentage() {
    root.settings = Object.assign({}, root.settings, { showPercentage: !root.showPercentage })
    if (root.bar && root.bar.shell) root.bar.shell.updateEntryInline(root.moduleName, root.settings)
  }

  ShellIpc {
    target: root.hosted ? "" : "omarchy.power"

    function open() { root.open() }
    function close() { root.close() }
    function show() { root.open() }
    function hide() { root.close() }
    function toggle() { root.toggle() }
    function togglePercentage() { root.togglePercentage() }
  }

  onOpenedChanged: {
    if (opened) {
      // The bar's button hides without a battery; the control center's page
      // still opens, and says there is none.
      if (!batteryPresent && !hosted) {
        // Deferred: closing here writes the very property whose change
        // is being notified, which QML reports as a binding loop for
        // Panel.opened on every open attempt without a battery.
        Qt.callLater(function() { root.close() })
        return
      }

      refresh()
      var idx = profiles.indexOf(activeProfile)
      profileIndex = idx >= 0 ? idx : 0
      cursorActive = false
    }
  }

  onBatteryPresentChanged: {
    if (!batteryPresent && !hosted) close()
    else if (Startup.ready || opened) Qt.callLater(root.refresh)
  }

  AfterStartup { onTriggered: root.refresh() }

  visible: batteryPresent
  implicitWidth: batteryPresent ? button.implicitWidth : 0
  implicitHeight: batteryPresent ? button.implicitHeight : 0

  Process {
    id: profilesProc
    command: ["omarchy-powerprofiles-list", "--active-state"]
    stdout: StdioCollector { waitForEnd: true; onStreamFinished: root.updateProfiles(text) }
  }

  Process {
    id: actionProc
    onExited: refreshProfiles.restart()
  }

  // Get the installed list once. PowerProfiles delivers external changes
  // (including the performance profile becoming available) over D-Bus.
  Connections {
    target: ShellFacts.hasReader("powerprofilesctl") ? PowerProfiles : null
    function onProfileChanged() { refreshProfiles.restart() }
    function onHasPerformanceProfileChanged() { refreshProfiles.restart() }
  }
  Connections {
    target: ShellFacts
    function onUpdated() { root.refresh() }
  }
  Timer {
    id: refreshProfiles
    interval: 100
    onTriggered: if (profilesProc.running) restart(); else profilesProc.running = true
  }

  // Rotate the status phrase while the panel is open and we're in a
  // rotating state (charging or on battery). The text swap is wrapped in a
  // fade so the changeover reads as one organism rather than a hard cut.
  Timer {
    id: phraseTimer
    interval: 2800
    running: root.opened && root.rotatingPhrases
    repeat: true
    triggeredOnStart: false
    onTriggered: phraseSwap.restart()
  }

  SequentialAnimation {
    id: phraseSwap
    PropertyAnimation {
      target: panel.loadedContent ? panel.loadedContent.heroStatus : null; property: "opacity"
      to: 0.0; duration: Style.duration(150); easing.type: Easing.OutCubic
    }
    ScriptAction {
      script: {
        var n = root.activePhrases.length
        if (n > 0) root.phraseIndex = (root.phraseIndex + 1) % n
      }
    }
    PropertyAnimation {
      target: panel.loadedContent ? panel.loadedContent.heroStatus : null; property: "opacity"
      to: 1.0; duration: Style.duration(200); easing.type: Easing.OutCubic
    }
  }

  // If we leave a rotating state mid-swap, halt the animation and snap back
  // to full opacity so "FULLY CHARGED" is legible immediately rather than
  // appearing dimmed.
  Connections {
    target: root
    function onRotatingPhrasesChanged() {
      if (!root.rotatingPhrases) {
        phraseSwap.stop()
        if (panel.loadedContent) panel.loadedContent.heroStatus.opacity = 1.0
      }
    }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.batteryIcon()
    labelText: root.showText && !vertical && root.displayedPercentage !== null
      ? Commons.I18n.formatNumber(root.displayedPercentage) + "%" : ""
    labelFontSize: Math.max(13, Style.font.body)
    slotSize: Style.bar.iconSlot * (root.showText && !vertical ? 2 : 1)
    tooltipText: ""
    onPressed: function(b) {
      if (!root.batteryPresent) return
      if (b === Qt.RightButton) root.togglePercentage()
      else root.toggle()
    }
  }

  // The content, for a host that shows it as a page (the control center).
  readonly property Component pageContent: panel.content

  LazyKeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.popupOpen && root.batteryPresent
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(Style.space(380))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight)

    content: PanelKeyCatcher {
      id: keyCatcher
      property alias heroStatus: heroStatus
      anchors.fill: parent
      implicitHeight: column.implicitHeight
      onMoveRequested: function(dx, dy) {
        if (!root.cursorActive) { root.cursorActive = true; return }
        if (dx !== 0) root.selectProfileByDelta(dx)
        else if (dy !== 0) root.selectProfileByDelta(dy)
      }
      onActivateRequested: if (root.cursorActive) root.activateSelectedProfile()
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }

      // Scrolls when the screen is too short for the whole panel (a large
      // display scale, landscape); otherwise it is not interactive.
      Flickable {
        id: scroll
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: interactive
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height + 1

        Column {
          id: column
          width: scroll.width
          spacing: Style.space(14)

          // ---------- Hero: battery icon · title/status · percentage ----------
          Item {
            width: parent.width
            implicitHeight: Math.max(heroIcon.implicitHeight, heroLabels.implicitHeight, heroPercent.implicitHeight)

            Text {
              id: heroIcon
              textFormat: Text.PlainText
              // Orchard: as a control center page, the way back.
              text: root.hosted ? "󰁍" : root.batteryIcon()
              color: root.bar.foreground
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.display
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter

              Behavior on color { ColorAnimation { duration: Style.duration(200) } }
              // Pressed, it shrinks, as the control center's controls do.
              scale: backPress.pressed ? 0.85 : 1
              Behavior on scale { NumberAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic } }
              MouseArea {
                id: backPress
                anchors.fill: parent
                anchors.margins: -Style.space(10)
                enabled: root.hosted
                onClicked: root.close()
              }
            }

            Column {
              id: heroLabels
              anchors.left: heroIcon.right
              anchors.leftMargin: Style.space(14)
              anchors.right: heroPercent.left
              anchors.rightMargin: Style.space(10)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(2)

              Text {
                text: Commons.I18n.t("power.battery")
                textFormat: Text.PlainText
                color: root.bar.foreground
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.title
                font.bold: true
                elide: Text.ElideRight
                width: parent.width
              }

              Text {
                id: heroStatus
                textFormat: Text.PlainText
                text: root.heroStatusText.toUpperCase()
                color: Qt.darker(root.bar.foreground, 1.4)
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.caption
                font.bold: true
                font.letterSpacing: 1.2
                elide: Text.ElideRight
                width: parent.width
              }
            }

            Text {
              id: heroPercent
              textFormat: Text.PlainText
              text: root.reading(root.batteryInfo.percentage) || "—"
              color: root.bar.foreground
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.displayLarge
              font.bold: true
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter

              Behavior on color { ColorAnimation { duration: Style.duration(200) } }
            }
          }

          // ---------- Battery progress bar ----------
          Item {
            visible: root.batteryPresent
            width: parent.width
            implicitHeight: Style.space(8)

            Rectangle {
              id: barTrack
              anchors.fill: parent
              radius: height / 2
              color: Qt.rgba(root.bar.foreground.r, root.bar.foreground.g, root.bar.foreground.b, 0.12)
            }

            Rectangle {
              id: barFill
              anchors.left: barTrack.left
              anchors.verticalCenter: barTrack.verticalCenter
              height: barTrack.height
              radius: barTrack.radius
              color: root.batteryFillColor
              width: Math.max(barTrack.height, barTrack.width * root.batteryFraction)

              Behavior on width { NumberAnimation { duration: Style.duration(320); easing.type: Easing.OutCubic } }
              Behavior on color { ColorAnimation { duration: Style.duration(220) } }

              // Subtle pulse while charging — visible signal that energy is flowing in.
              SequentialAnimation on opacity {
                running: root.charging && !root.fullyCharged && root.opened && !Style.reduceMotion
                loops: Animation.Infinite
                alwaysRunToEnd: true
                NumberAnimation { from: 1.0; to: 0.55; duration: Style.duration(950); easing.type: Easing.InOutSine }
                NumberAnimation { from: 0.55; to: 1.0; duration: Style.duration(950); easing.type: Easing.InOutSine }
              }
            }
          }

          // ---------- Stats ----------
          // Visibility is intentionally only gated by "we've ever loaded data" so
          // the section never collapses mid-transition. fullyCharged is *not* part
          // of the condition: UPower briefly reports FullyCharged on plug-in when
          // the battery sits above the charge-control start threshold, and we
          // refuse to flicker the whole panel for that ~1s window.
          Row {
            visible: root.batteryInfo.percentage !== undefined
            width: parent.width
            spacing: Style.space(20)

            Column {
              width: (parent.width - parent.spacing) / 2
              spacing: Style.spacing.labelGap
              InfoPair { label: Commons.I18n.t("power.batterySize"); value: root.reading(root.batteryInfo.size) }
              InfoPair { label: Commons.I18n.t("power.chargeCycles"); value: root.reading(root.batteryInfo.cycles) || "—" }
            }

            Column {
              width: (parent.width - parent.spacing) / 2
              spacing: Style.spacing.labelGap
              InfoPair {
                label: root.chargeThresholdActive ? Commons.I18n.t("power.chargeLimit") : (root.discharging ? Commons.I18n.t("power.timeLeft") : root.charging ? Commons.I18n.t("power.timeToFull") : Commons.I18n.t("power.batteryState"))
                value: root.chargeThresholdActive ? (root.reading(root.batteryInfo.threshold) || "—") : (root.batteryFlowIdle ? "—" : (root.batteryTime || "—"))
              }
              InfoPair {
                label: root.chargeThresholdActive ? Commons.I18n.t("power.batteryState") : (root.discharging ? Commons.I18n.t("power.discharging") : root.charging ? Commons.I18n.t("power.charging") : Commons.I18n.t("power.batteryState"))
                value: root.chargeThresholdActive ? Commons.I18n.t("power.holding") : (root.batteryFlowIdle ? "—" : (root.reading(root.batteryInfo.rate) || "—"))
              }
            }
          }

          // ---------- Power profile picker ----------
          PanelSeparator {
            visible: root.profiles.length > 0
            foreground: root.bar.foreground
          }

          Column {
            visible: root.profiles.length > 0
            width: parent.width
            spacing: Style.space(10)

            PanelSectionHeader {
              text: Commons.I18n.t("power.powerProfile")
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
            }

            Row {
              id: profileRow
              width: parent.width
              spacing: Style.space(6)

              readonly property real cellWidth: root.profiles.length > 0
                ? (width - spacing * (root.profiles.length - 1)) / root.profiles.length
                : 0

              Repeater {
                model: root.profiles
                Button {
                  required property var modelData
                  required property int index
                  width: profileRow.cellWidth
                  iconText: root.profileIcon(String(modelData))
                  iconSize: Style.font.title
                  text: Model.profileLabel(modelData, Commons.I18n.t)
                  fontSize: Style.font.bodySmall
                  foreground: root.bar.foreground
                  fontFamily: root.bar.fontFamily
                  horizontalPadding: Style.spacing.controlPaddingX
                  verticalPadding: Style.spacing.controlPaddingY + Style.space(2)
                  bordered: true
                  active: root.activeProfile === modelData
                  hasCursor: root.cursorActive && root.profileIndex === index
                  onClicked: root.setProfile(modelData)
                  onHovered: function(h) {
                    if (h) {
                      root.cursorActive = true
                      root.profileIndex = index
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }

  component InfoPair: Row {
    property string label: ""
    property string value: ""

    width: parent.width
    spacing: Style.space(8)

    InfoLabel { text: label }
    Item { width: Math.max(0, parent.width - parent.children[0].implicitWidth - parent.children[2].implicitWidth - parent.spacing * 2); height: 1 }
    InfoValue { text: value }
  }

  component InfoLabel: Text {
    textFormat: Text.PlainText
    color: root.bar.foreground
    opacity: 0.6
    font.family: root.bar.fontFamily
    font.pixelSize: Style.font.bodySmall
  }

  component InfoValue: Text {
    textFormat: Text.PlainText
    color: root.bar.foreground
    font.family: root.bar.fontFamily
    font.pixelSize: Style.font.bodySmall
  }
}
