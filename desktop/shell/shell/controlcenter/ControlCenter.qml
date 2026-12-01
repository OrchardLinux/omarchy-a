import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Networking
import Quickshell.Wayland
import Quickshell.Services.Pipewire
import Quickshell.Services.UPower
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "../plugins/panels/network" as Network
import "../plugins/panels/bluetooth" as BluetoothStatus
import "../plugins/panels/bluetooth/Model.js" as BluetoothModel
import "../plugins/status" as StatusParts
import "../plugins/panels/monitor" as Monitor
import "../plugins/panels/network" as NetworkPanel
import "../plugins/panels/audio" as AudioPanel
import "../plugins/panels/power" as PowerPanel
import "../plugins/panels/power/Model.js" as PowerModel

// The control center (SHELL-SPEC, step 2): the main view. States you flip
// and the two sliders, over the same status objects the bar and the lock
// read. On an iPad a panel below the bar at the right with the screen dimmed;
// on a phone the whole screen. A tile's chevron opens its module's page.
Item {
  id: root

  property var shell: null
  property bool opened: false
  property bool mapped: false
  // Over an app it takes the keyboard: the app's text field going off must
  // not put the on-screen keyboard away, which stays, under the control
  // center (omarchy-keyboard hold … release).
  onMappedChanged: run([omarchy("omarchy-keyboard"), mapped ? "hold" : "release"])
  property real reveal: 0

  readonly property bool gpu: Quickshell.env("QT_QUICK_BACKEND") !== "software"
  readonly property real screenWidth: panel.width > 0 ? panel.width : 1024
  readonly property real screenHeight: panel.height > 0 ? panel.height : 768
  readonly property bool phone: Math.min(screenWidth, screenHeight) < 600
  readonly property int barInset: Style.bar.sizeHorizontal
  readonly property int touchMin: Style.space(44)
  readonly property int gap: Style.space(8)
  readonly property int pad: Style.space(12)
  readonly property int cardWidth: phone ? screenWidth : Style.space(356)
  readonly property color text: Commons.Color.popups.text
  readonly property color onFill: Commons.Color.accent
  readonly property color onText: Commons.Color.background

  // ------------------------------------------------------------ state

  Network.Status { id: network }
  BluetoothStatus.Status { id: bluetooth }
  StatusParts.RotationLock { id: rotation }

  readonly property var idleService: shell ? shell.firstPartyServiceFor("omarchy.idle") : null
  readonly property bool stayAwake: idleService ? idleService.stayAwake === true : false

  readonly property var sink: Pipewire.defaultAudioSink
  readonly property var source: Pipewire.defaultAudioSource
  PwObjectTracker { objects: [root.sink, root.source].filter(function(n) { return !!n }) }
  readonly property real volume: sink && sink.audio ? sink.audio.volume : 0
  // The output's name when it is not the built-in one: Bluetooth, USB or a
  // display's (HDMI, DisplayPort). PipeWire names the node after its bus.
  readonly property string externalOutput: {
    if (!sink) return ""
    var node = String(sink.name || "")
    if (!/^bluez_output\.|\.usb-|hdmi|displayport/i.test(node)) return ""
    return String(sink.nickname || sink.description || "")
  }
  readonly property bool micMuted: UntypedInput.active
    ? (!UntypedInput.known || UntypedInput.muted)
    : !(source && source.audio) || source.audio.muted
  readonly property bool micKnown: UntypedInput.active ? UntypedInput.known : !!(source && source.audio)

  // The on-screen keyboard's visibility, as omarchy-keyboard records it.
  FileView {
    id: keyboardState
    path: (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/omarchy-keyboard-visible"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
  }
  readonly property bool keyboardShown: keyboardState.loaded && keyboardState.text().trim() === "1"

  property int brightness: -1
  property bool autoBrightness: false

  readonly property string wifiSubtitle: {
    if (!network.wifiEnabled) return Commons.I18n.t("controlCenter.off")
    if (network.hasCaptivePortal) return Commons.I18n.t("controlCenter.signIn")
    if (network.kind === "wifi" && network.ssid !== "") return network.ssid
    if (network.kind === "ethernet") return Commons.I18n.t("controlCenter.wired")
    return Commons.I18n.t("controlCenter.notConnected")
  }
  readonly property string bluetoothSubtitle: {
    if (!bluetooth.enabled) return Commons.I18n.t("controlCenter.off")
    var n = bluetooth.connectedDevices.length
    if (n === 1) return BluetoothModel.deviceLabel(bluetooth.connectedDevices[0])
    if (n > 1) return Commons.I18n.t("controlCenter.connectedCount").arg(Commons.I18n.formatNumber(n))
    return Commons.I18n.t("controlCenter.notConnected")
  }

  // ---------------------------------------------------------- actions

  function run(argv) { Quickshell.execDetached(argv) }
  function omarchy(name) { return (Quickshell.env("OMARCHY_PATH") || "/usr/share/omarchy") + "/bin/" + name }

  // A module's page: its panel's content, pushed in from the right. A
  // module without a page yet opens the bar's panel for it.
  function openPage(module) {
    var panelForPage = root.modules[module]
    if (panelForPage) { panelForPage.open(); return }
    root.close()
    run(["omarchy-shell", "shell", "toggle", module])
  }

  // ------------------------------------------------------------ pages
  // Each page is a panel of its own (not the bar's), hosted: pageHost stands
  // in for the bar it would read its colours and font from, and opening or
  // closing it shows or leaves the page.

  QtObject {
    id: pageHost
    readonly property color foreground: root.text
    readonly property color barForeground: root.text
    readonly property color urgent: Commons.Color.urgent
    readonly property string fontFamily: Style.font.family
    readonly property var shell: root.shell
    readonly property string position: "top"
    readonly property bool vertical: false
    readonly property int barSize: Style.bar.sizeHorizontal
    // The rest of what a panel's own bar button and popup ask of a bar,
    // inert here: hosted, neither is ever shown.
    readonly property var activePopout: null
    readonly property bool foregroundAnimationEnabled: false
    readonly property int sizeHorizontal: Style.bar.sizeHorizontal
    readonly property int iconFont: Style.font.icon
    readonly property int iconSize: Style.font.icon
    readonly property int iconSlot: Style.space(28)
    readonly property bool iconCanvas: false
    readonly property var clickTargets: []
    function barSizeFor() { return Style.bar.sizeHorizontal }
    function showTooltip() {}
    function hideTooltip() {}
    function requestPopout() { return false }
    function releasePopout() {}
    function notePopoutCard() {}
    function popoutCardFor() { return null }
    function targetBelongsToWindow() { return false }
    function run(command) { Quickshell.execDetached(["sh", "-c", command]) }
    function switchPanelFrom(panel, direction) { return false }
    function showPage(panel) { root.showPage(panel) }
    function leavePage(panel) { root.leavePage(panel) }
    // Closes the whole control center, for a page whose action opens a
    // window of its own (the Wi-Fi sign-in) that it would otherwise cover.
    function dismiss() { root.close() }
    // How tall a page can be (pageLoader's cap), for content that fills it.
    readonly property real pageRoom: pageLoader.maxHeight
  }

  Item {
    visible: false
    Monitor.Panel { id: displayModule; host: pageHost; bar: pageHost; moduleName: "omarchy.monitor" }
    NetworkPanel.Panel { id: networkModule; host: pageHost; bar: pageHost; moduleName: "omarchy.network" }
    AudioPanel.Panel { id: audioModule; host: pageHost; bar: pageHost; moduleName: "omarchy.audio" }
    BluetoothStatus.Panel { id: bluetoothModule; host: pageHost; bar: pageHost; moduleName: "omarchy.bluetooth" }
    PowerPanel.Panel { id: powerModule; host: pageHost; bar: pageHost; moduleName: "omarchy.power" }
  }
  readonly property var modules: ({
    "omarchy.monitor": displayModule,
    "omarchy.network": networkModule,
    "omarchy.audio": audioModule,
    "omarchy.bluetooth": bluetoothModule,
    "omarchy.power": powerModule
  })

  // The battery: how full, whether it charges, and at how many watts. Its
  // page (the battery panel) has the rest; with no battery found the row
  // is dimmed and the page says so.
  PowerPanel.Status { id: battery }
  readonly property string batteryNote: {
    if (!battery.batteryPresent) return Commons.I18n.t("controlCenter.noBattery", "No battery")
    var parts = []
    if (battery.displayedPercentage !== null) parts.push(Commons.I18n.formatNumber(battery.displayedPercentage) + "%")
    var mode = PowerModel.modeLabel(battery.batteryDevice, battery.discharging, battery.upowerStates(), Commons.I18n.t)
    if (mode) parts.push(mode)
    var rate = PowerModel.localizeReading(battery.batteryInfo.rate || "", Commons.I18n.formatNumber)
    if (rate && (battery.batteryDevice && battery.batteryDevice.state !== UPowerDeviceState.FullyCharged)) parts.push(rate)
    return parts.join(" · ")
  }

  property var page: null
  // 0 on the main view, 1 on the page; the push in between.
  property real pageShift: 0
  // The push owes nothing to the page: the page is built and drawn once
  // before it starts, and is told it is shown (Wi-Fi's scan, the status
  // reads) only once it is in place, so neither building it nor what it
  // refreshes can hold up a frame of the slide.
  NumberAnimation {
    id: pageSlide
    target: root
    property: "pageShift"
    duration: Style.duration(300)
    easing.type: Easing.OutCubic
    onFinished: {
      if (root.pageShift === 0) root.dropPage()
      else if (root.page) root.page.hostShown = true
    }
  }
  // Waits two frames (the one that builds the page, the one that draws it)
  // before the push.
  FrameAnimation {
    id: pageBuilt
    running: false
    onTriggered: {
      if (currentFrame < 2) return
      stop()
      pageSlide.to = 1
      pageSlide.restart()
    }
  }

  function showPage(panelForPage) {
    if (!root.opened) root.open()
    if (root.page && root.page !== panelForPage) root.page.hostShown = false
    var fresh = root.page !== panelForPage || root.pageShift === 0
    root.page = panelForPage
    if (fresh && !pageSlide.running) {
      pageBuilt.restart()
    } else {
      pageSlide.to = 1
      pageSlide.restart()
    }
    Qt.callLater(function() { if (pageLoader.item) pageLoader.item.forceActiveFocus() })
  }
  function leavePage(panelForPage) {
    if (root.page !== panelForPage) return
    pageBuilt.stop()
    pageSlide.to = 0
    pageSlide.restart()
    keyCatcher.forceActiveFocus()
  }
  function dropPage() {
    if (root.page) root.page.hostShown = false
    root.page = null
    root.pageShift = 0
  }

  function toggleWifi() { Networking.wifiEnabled = !Networking.wifiEnabled }
  function toggleBluetooth() { if (bluetooth.adapter) bluetooth.adapter.enabled = !bluetooth.adapter.enabled }
  function toggleMic() {
    if (UntypedInput.active) { if (UntypedInput.known) UntypedInput.setMuted(!UntypedInput.muted) }
    else if (source && source.audio) source.audio.muted = !source.audio.muted
  }
  function toggleRotation() { run([omarchy("omarchy-rotation-lock"), rotation.locked ? "off" : "on"]); rotation.locked = !rotation.locked }
  function toggleAwake() { if (idleService) idleService.setIdleEnabled(root.stayAwake) }
  function showKeyboard() { root.close(); run([omarchy("omarchy-keyboard"), "toggle"]) }
  function setVolume(value) {
    if (sink && sink.audio) sink.audio.volume = Math.max(0, Math.min(1, value))
  }
  // The screen follows the finger while it drags: one write at a time, and
  // a level moved to during a write is written as soon as that one ends.
  property bool brightnessQueued: false
  function setBrightness(percent) {
    root.brightness = Math.max(1, Math.min(100, Math.round(percent)))
    if (brightnessSet.running) { root.brightnessQueued = true; return }
    root.brightnessQueued = false
    brightnessSet.command = ["omarchy-brightness-display", "--no-osd", root.brightness + "%"]
    brightnessSet.running = true
  }

  Process {
    id: brightnessSet
    onRunningChanged: if (!running && root.brightnessQueued) root.setBrightness(root.brightness)
  }
  Process {
    id: brightnessRead
    command: ["omarchy-brightness-display"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var value = parseInt(text, 10)
        root.brightness = isNaN(value) ? -1 : value
      }
    }
  }
  Process {
    id: autoRead
    command: ["omarchy-auto-brightness", "status"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: root.autoBrightness = /auto-brightness: on/.test(text)
    }
  }

  // ------------------------------------------------------------ cells
  // Each focusable cell: kind (tile, slider, toggle, later), what it shows
  // and does. The keyboard walks them in this order, arrows by position.

  readonly property var toggles: [
    { key: "mic", glyph: root.micMuted ? "󰍭" : "󰍬", label: Commons.I18n.t("controlCenter.mic"),
      on: !root.micMuted, enabled: root.micKnown, act: root.toggleMic },
    { key: "rotation", glyph: "󰌾", label: Commons.I18n.t("controlCenter.rotation"),
      on: rotation.locked, enabled: rotation.sensor, act: root.toggleRotation },
    { key: "awake", glyph: "", label: Commons.I18n.t("controlCenter.awake"),
      on: root.stayAwake, enabled: !!root.idleService, act: root.toggleAwake },
    { key: "keyboard", glyph: "󰌌", label: Commons.I18n.t("controlCenter.keyboard"),
      on: root.keyboardShown, enabled: true, act: root.showKeyboard }
  ]
  // Live once their backend exists (power profiles, Night Light, media); Focus is.
  // Focus is live: the notifications' Do Not Disturb, as the notification
  // center's header switches it.
  readonly property var notifications: shell ? shell.firstPartyServiceFor("omarchy.notifications") : null
  readonly property bool focusOn: !!notifications && notifications.doNotDisturb === true
  function toggleFocus() { if (notifications) notifications.setDoNotDisturb(!root.focusOn) }
  readonly property var later: [
    { glyph: "󰓅", label: Commons.I18n.t("controlCenter.balanced") },
    { glyph: "󰖔", label: Commons.I18n.t("controlCenter.focus"),
      on: root.focusOn, enabled: !!root.notifications, act: root.toggleFocus },
    { glyph: "󰽟", label: Commons.I18n.t("controlCenter.night") },
    { glyph: "󰝚", label: Commons.I18n.t("controlCenter.media") }
  ]

  // Keyboard: the focused cell, by its name, or none until the keyboard is
  // used. By name, since a switch remakes the toggles (their list is
  // rebuilt with every state) and the focus stays on the new cell.
  property var focusables: []
  property string focusKey: ""
  function registerCell(item) {
    var list = root.focusables.filter(function(c) { return !!c })
    if (list.indexOf(item) < 0) list.push(item)
    root.focusables = list
  }
  function unregisterCell(item) {
    root.focusables = root.focusables.filter(function(c) { return !!c && c !== item })
  }
  function focusedCell() {
    if (root.focusKey === "") return null
    var cells = visibleCells()
    for (var i = 0; i < cells.length; i++) if (cells[i].focusKey === root.focusKey) return cells[i]
    return null
  }
  // In reading order: rows top to bottom, each left to right.
  function visibleCells() {
    var cells = focusables.filter(function(c) { return c && c.visible && c.focusable })
    var at = function(c) { return c.mapToItem(card, 0, 0) }
    return cells.sort(function(a, b) {
      var p = at(a), q = at(b)
      return Math.abs(p.y - q.y) > 4 ? p.y - q.y : p.x - q.x
    })
  }
  function moveFocus(dx, dy) {
    var cells = visibleCells()
    if (cells.length === 0) return
    var current = focusedCell()
    if (!current) { root.focusKey = cells[0].focusKey; return }
    var a = current.mapToItem(card, current.width / 2, current.height / 2)
    var best = null, bestScore = 1e9
    for (var i = 0; i < cells.length; i++) {
      var c = cells[i]
      if (c === current) continue
      var b = c.mapToItem(card, c.width / 2, c.height / 2)
      var along = dx !== 0 ? (b.x - a.x) * dx : (b.y - a.y) * dy
      if (along <= 1) continue
      var across = dx !== 0 ? Math.abs(b.y - a.y) : Math.abs(b.x - a.x)
      var score = along + across * 2
      if (score < bestScore) { bestScore = score; best = c }
    }
    if (best) root.focusKey = best.focusKey
  }
  function stepFocus(delta) {
    var cells = visibleCells()
    if (cells.length === 0) return
    var at = cells.indexOf(focusedCell())
    var next = at < 0 ? (delta > 0 ? 0 : cells.length - 1) : (at + delta + cells.length) % cells.length
    root.focusKey = cells[next].focusKey
  }

  // ----------------------------------------------------------- lifecycle

  function prepare() {
    if (!brightnessRead.running) brightnessRead.running = true
    if (!autoRead.running) autoRead.running = true
    root.focusKey = ""
  }

  // A bar panel's popup goes first: the control center is never over one.
  function closePopout() {
    var bar = root.shell ? root.shell.bar : null
    var popout = bar ? bar.activePopout : null
    if (popout && typeof popout.close === "function") popout.close()
  }

  function open() {
    root.popupStyle = false
    root.show()
  }
  // A bar item's popup opening puts the control center away (its own
  // button's registration aside).
  Connections {
    target: root.shell ? root.shell.bar : null
    function onActivePopoutChanged() {
      var popout = root.shell.bar.activePopout
      if (root.opened && popout && popout.moduleName !== "ipadlinux.controlcenter") root.close()
    }
  }

  function show() {
    root.closePopout()
    if (root.shell && root.shell.launcher && root.shell.launcher.opened) root.shell.launcher.close()
    if (root.shell && root.shell.notificationCenter && root.shell.notificationCenter.opened) root.shell.notificationCenter.close()
    root.prepare()
    root.opened = true
    root.mapped = true
    if (panel.contentRevealed) root.animateIn()
    Qt.callLater(function() { keyCatcher.forceActiveFocus() })
  }
  function close() {
    root.touchSpent = false
    if (!root.opened) return
    root.closingFromOpen = true
    root.opened = false
    if (root.popupStyle) { spring.running = false; popupOut.restart() }
    else root.settle(0, 0)
  }
  function toggle() { root.opened ? root.close() : root.open() }

  // Clicked open from its bar button, it is a popup like the bar's others
  // (upstream's KeyboardPanel): it fades in growing from just under full
  // size toward the button, goes in two thirds of the time, and the screen
  // does not dim. A phone keeps the whole screen.
  property bool popupStyle: false
  function togglePopup() {
    if (root.opened) { root.close(); return }
    root.popupStyle = !root.phone
    root.show()
  }
  function animateIn() {
    if (root.popupStyle) { spring.running = false; popupOut.stop(); popupIn.restart() }
    else root.settle(1, 0)
  }
  NumberAnimation {
    id: popupIn
    target: root; property: "reveal"; to: 1
    // Software rendering: at once, as the launcher does there.
    duration: root.gpu ? Style.duration(180) : 0
    easing.type: Easing.Bezier
    easing.bezierCurve: Style.easeOut
  }
  NumberAnimation {
    id: popupOut
    target: root; property: "reveal"; to: 0
    duration: root.gpu ? Style.duration(120) : 0
    easing.type: Easing.Bezier
    easing.bezierCurve: Style.easeOut
    onFinished: if (!root.opened) { root.mapped = false; root.dropPage() }
  }

  // A finger pulls it down from the top edge (the bar), or up to put it
  // away: it follows the finger, past its place only against resistance.
  // Let go, it keeps the finger's speed and a spring carries it to open or
  // back, by how far it came and how fast it was moving.
  property bool pulling: false
  // A long press opened a page while the finger is still down (see above).
  property bool touchSpent: false
  readonly property real pullSpan: Math.max(1, card.y + card.follow)
  property real pullFrom: 0

  function beginPull() {
    spring.running = false
    popupIn.stop()
    popupOut.stop()
    root.popupStyle = false
    if (!root.opened) {
      root.closePopout()
      if (root.shell && root.shell.notificationCenter && root.shell.notificationCenter.opened) root.shell.notificationCenter.close()
      root.prepare()
      root.reveal = 0
      root.mapped = true
    }
    root.pullFrom = root.reveal
    root.pulling = true
  }
  function pullTo(distance) {
    if (!root.pulling) return
    var r = root.pullFrom + distance / root.pullSpan
    // Past fully open it gives a little, ever less.
    if (r > 1) r = 1 + (1 - 1 / (1 + (r - 1) * 2)) * 0.08
    root.reveal = Math.max(0, r)
  }
  function endPull(velocity) {
    if (!root.pulling) return
    root.pulling = false
    var flick = Style.space(400)
    var keep = velocity > flick || (velocity > -flick && root.reveal > 0.4)
    root.closingFromOpen = !keep && root.pullFrom > 0.5
    root.opened = keep
    root.settle(keep ? 1 : 0, velocity / root.pullSpan)
    if (keep) Qt.callLater(function() { keyCatcher.forceActiveFocus() })
  }

  // The spring: reveal moves to its target from the speed it has, slightly
  // underdamped on the way in (it lands, overshoots a touch, settles) and
  // critically damped on the way out (it simply goes).
  property real springTarget: 0
  property real springVelocity: 0
  function settle(target, velocity) {
    root.springTarget = target
    root.springVelocity = velocity
    spring.running = true
  }

  // Going out: closing from open, or a finger pushing it up from open. A
  // pull let go before it opened falls back with the coming-in fade.
  property bool closingFromOpen: false
  readonly property bool leaving: root.pulling ? root.pullFrom > 0.5 : (!root.opened && root.closingFromOpen)
  FrameAnimation {
    id: spring
    onTriggered: {
      // The real time since the last frame, in small fixed steps: a slow
      // frame (software rendering) moves it further rather than slower.
      var elapsed = Math.min(frameTime, 0.25)
      // Softer going out: it is seen to travel up rather than vanish.
      var stiffness = root.springTarget > 0 ? 260 : 195
      // A touch under critical going in: it lands with a small swing, not a bounce.
      var damping = 2 * Math.sqrt(stiffness) * (root.springTarget > 0 ? 0.86 : 1.0)
      var steps = Math.max(1, Math.ceil(elapsed / (1 / 240)))
      var dt = elapsed / steps
      var reveal = root.reveal, velocity = root.springVelocity
      for (var i = 0; i < steps; i++) {
        var force = -stiffness * (reveal - root.springTarget) - damping * velocity
        velocity += force * dt
        reveal += velocity * dt
      }
      root.springVelocity = velocity
      root.reveal = reveal
      if (Math.abs(root.reveal - root.springTarget) < 0.002 && Math.abs(root.springVelocity) < 0.02) {
        root.reveal = root.springTarget
        root.springVelocity = 0
        running = false
        if (!root.opened) { root.mapped = false; root.dropPage() }
      }
    }
  }

  // Open as a popup, the bar knows its card as it knows its other popups'
  // (KeyboardPanel notes them): a popup taking over in the same section
  // morphs from this card, not from an older one.
  function notePopupCard() {
    var bar = root.shell ? root.shell.bar : null
    if (!root.popupStyle || !root.opened || !bar || typeof bar.notePopoutCard !== "function") return
    bar.notePopoutCard({ screen: panel.screen ? panel.screen.name : "", x: card.x, y: card.y,
                         width: card.width, height: card.height })
  }
  onPopupStyleChanged: Qt.callLater(notePopupCard)
  Connections {
    target: card
    function onHeightChanged() { root.notePopupCard() }
  }

  // Moving: the spring, a finger, or a popup's fade.
  readonly property bool moving: spring.running || root.pulling || popupIn.running || popupOut.running

  // While open, a note for the Home button (omarchy-home-button closes it).
  readonly property string openNote: (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/omarchy-control-center-open"
  // One writer, run again until the note matches: two detached commands could
  // finish out of order and leave the note behind a closed control center,
  // and Home would then only ever "close" it. A note left from an earlier
  // shell goes at start.
  property bool noteWritten: true
  function writeOpenNote() {
    if (noteWriter.running || root.noteWritten === root.opened) return
    noteWriter.writing = root.opened
    noteWriter.command = root.opened ? ["touch", root.openNote] : ["rm", "-f", root.openNote]
    noteWriter.running = true
  }
  Process {
    id: noteWriter
    property bool writing: false
    onExited: {
      root.noteWritten = writing
      root.writeOpenNote()
    }
  }
  Component.onCompleted: writeOpenNote()
  onOpenedChanged: {
    writeOpenNote()
    Qt.callLater(notePopupCard)
  }

  ShellIpc {
    target: "omarchy.controlcenter"
    function toggle(): void { root.toggle() }
    function open(): void { if (!root.opened) root.open() }
    function close(): void { root.close() }
    // Open at a module's page: omarchy.monitor, …
    function page(module: string): void { root.openPage(module) }
  }

  // ------------------------------------------------------------- window

  OverlayWindow {
    id: panel
    shown: root.mapped
    // Above everything, the on-screen keyboard included (opened later, it lies
    // over it), except while one of its own text fields is typed in (a Wi-Fi
    // password): then a layer under the keyboard, OverlayWindow's tablet
    // default, so the keyboard is there to type with.
    readonly property var focusItem: keyCatcher.Window.activeFocusItem
    readonly property bool typing: !!focusItem && focusItem.cursorPosition !== undefined
    shownLayer: typing ? WlrLayer.Top : WlrLayer.Overlay
    WlrLayershell.namespace: "omarchy-control-center"
    // Where the bar shows above it (as a popup, and always on a phone) the
    // bar stays the bar: a click on an item there reaches it, and its popup
    // closes this one. Pulled down on an iPad, it dims and takes the screen.
    mask: root.popupStyle || root.phone ? popupInput : null
    Region { id: popupInput; item: popupInputArea }
    Item {
      id: popupInputArea
      y: root.barInset
      width: parent.width
      height: Math.max(0, parent.height - root.barInset)
    }

    onContentRevealedChanged: if (contentRevealed && root.opened && !root.pulling) {
      root.reveal = 0
      root.animateIn()
      keyCatcher.forceActiveFocus()
    }

    // iPad: the rest of the screen dims, and a tap there closes. Phone: the
    // control center is the screen.
    Rectangle {
      // A phone keeps its status bar above it.
      y: root.phone ? root.barInset : 0
      width: parent.width
      height: parent.height - y
      color: root.phone ? Commons.Color.menu.background : Commons.Color.menu.scrim
      // It fades with the pull, also without a GPU: a dim that came on in
      // one step was jarring, and the pull redraws most of the screen anyway.
      // A phone's sheet comes in quickly at first, easing out, and is opaque
      // only as the pull arrives; with a GPU it goes with its content.
      opacity: root.popupStyle ? 0 : root.phone
        ? (root.gpu && root.leaving ? card.opacity : 1 - Math.pow(1 - Math.max(0, Math.min(1, root.reveal)), 2.5))
        : Math.max(0, Math.min(1, root.reveal))
      MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        onClicked: root.close()
      }
    }

    Item {
      id: keyCatcher
      anchors.fill: parent
      focus: true
      Keys.onPressed: function(event) {
        var cell = root.focusedCell()
        switch (event.key) {
        case Qt.Key_Escape: if (root.page) root.leavePage(root.page); else root.close(); break
        case Qt.Key_Tab: root.stepFocus(1); break
        case Qt.Key_Backtab: root.stepFocus(-1); break
        case Qt.Key_Up: root.moveFocus(0, -1); break
        case Qt.Key_Down: root.moveFocus(0, 1); break
        case Qt.Key_Left:
          if (cell && cell.adjust) cell.adjust(-0.05); else root.moveFocus(-1, 0); break
        case Qt.Key_Right:
          if (cell && cell.adjust) cell.adjust(0.05); else root.moveFocus(1, 0); break
        // Enter opens a cell's page, where it has one; Space switches it.
        case Qt.Key_Return: case Qt.Key_Enter:
          if (cell && cell.page) root.openPage(cell.page)
          else if (cell && cell.activate) cell.activate()
          break
        case Qt.Key_Space:
          if (cell && cell.activate) cell.activate(); break
        default: return
        }
        event.accepted = true
      }
    }

    // A pointer clears the keyboard's highlight.
    PointHandler {
      onActiveChanged: if (active) root.focusKey = ""
    }

    // Pushed up by a finger, it follows and goes away. Above the card, so it
    // sees every touch; it takes one only once it moves up or down, and a
    // slider keeps its own drags.
    Item {
      anchors.fill: parent
      z: 10
      DragHandler {
        target: null
        xAxis.enabled: false
        acceptedDevices: PointerDevice.TouchScreen
        grabPermissions: PointerHandler.CanTakeOverFromItems | PointerHandler.CanTakeOverFromHandlersOfDifferentType
        enabled: (root.opened || root.pulling) && !root.touchSpent
        onActiveChanged: active ? root.beginPull() : root.endPull(centroid.velocity.y)
        onTranslationChanged: if (active) root.pullTo(translation.y)
      }
      // The touch that held a control until its page opened is spent: once
      // the control lets go of it (its view hides), nothing else takes it.
      // The next touch counts again.
      PointHandler {
        id: anyTouch
        acceptedDevices: PointerDevice.TouchScreen
        onActiveChanged: if (!active) root.touchSpent = false
      }
      // Never stuck: no finger down any more, the touch is over.
      Timer {
        interval: 250
        repeat: true
        running: root.touchSpent
        onTriggered: if (!anyTouch.active) root.touchSpent = false
      }
    }

    // While a touch is spent, it reaches nothing: no hover, press or drag
    // on the page that opened under it, until the finger lifts.
    MouseArea {
      anchors.fill: parent
      z: 20
      visible: root.touchSpent
      hoverEnabled: true
      preventStealing: true
      acceptedButtons: Qt.AllButtons
    }

    BorderSurface {
      id: card
      // While it moves, drawn once into a texture that is only scaled, moved
      // and faded (cheap on any GPU); at rest drawn directly, sharp.
      layer.enabled: root.moving && root.gpu
      layer.smooth: true
      x: root.phone ? 0 : parent.width - width - Style.gapsOut
      y: root.phone ? root.barInset : root.barInset + Style.gapsOut
      width: root.phone ? parent.width : root.cardWidth
      // The main view's height, the page's, and the push between them.
      readonly property real mainHeight: content.implicitHeight + root.pad * 2
      readonly property real pageHeight: pageView.implicitHeight + root.pad * 2
      readonly property real contentHeight: mainHeight + (pageHeight - mainHeight) * root.pageShift
      height: root.phone ? parent.height - root.barInset : contentHeight
      // What the finger holds: the card's bottom, or on a phone (where the
      // card is the screen) the bottom of its content; the empty sheet below
      // comes in under the thumb.
      readonly property real follow: root.phone ? Style.space(12) + contentHeight : height
      clip: true
      color: root.phone ? "transparent" : Commons.Color.popups.background
      // The bar's popups' own border (KeyboardPanel): the theme's spec.
      borderSpec: root.phone ? Border.none()
        : Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.space(2)))
      radius: Style.cornerRadius
      // Its bottom edge is where the finger is: reveal is the finger's way
      // down as a share of the card's bottom. On the way it grows out of its
      // own top centre and fades in; the slide is what keeps the scaled bottom under the finger.
      // As a popup: it grows from 97 % toward its button and fades.
      // Software rendering only moves it (its bottom still under the finger):
      // no scaling or fading for the CPU to redraw each frame.
      readonly property real grow: !root.gpu ? 1 : (root.popupStyle ? 0.97 + 0.03 * root.reveal : 0.86 + 0.14 * root.reveal)
      transform: [
        Scale {
          origin.x: root.popupStyle ? card.width : card.width / 2
          origin.y: 0
          xScale: card.grow
          yScale: card.grow
        },
        Translate { y: root.popupStyle ? 0 : root.reveal * root.pullSpan - card.y - card.follow * card.grow }
      ]
      // Coming in: solid within the first quarter of the way, most of it at
      // once. Going out (let go to close, or pushed up from open): it fades
      // with its way up, gone as its bottom edge reaches the status bar.
      readonly property real barShare: Math.min(0.9, root.barInset / root.pullSpan)
      opacity: !root.gpu ? (root.reveal > 0 ? 1 : 0) : root.popupStyle ? root.reveal : root.leaving
        ? Math.max(0, Math.min(1, (root.reveal - barShare) / (1 - barShare)))
        : 1 - Math.pow(1 - Math.max(0, Math.min(1, root.reveal / 0.25)), 2)

      // Taps on it never close it; on a phone, where the card is the whole
      // screen, only its content counts, and a tap on the empty sheet below
      // closes as a tap beside an iPad's card does.
      MouseArea { width: parent.width; height: root.phone ? Math.min(parent.height, card.follow) : parent.height }

      Column {
        id: content
        x: root.pad - root.pageShift * card.width
        visible: root.pageShift < 1
        y: root.pad + (root.phone ? Style.space(12) : 0)
        width: parent.width - root.pad * 2
        spacing: root.gap

        // Wi-Fi and Bluetooth.
        Row {
          spacing: root.gap
          Tile {
            width: (content.width - root.gap) / 2
            glyph: network.icon !== "" ? network.icon : "󰖪"
            title: Commons.I18n.t("controlCenter.wifi")
            subtitle: root.wifiSubtitle
            on: network.wifiEnabled
            focusKey: "wifi"
            page: "omarchy.network"
            onActivated: root.toggleWifi()
          }
          Tile {
            width: (content.width - root.gap) / 2
            glyph: bluetooth.icon !== "" ? bluetooth.icon : "󰂲"
            title: Commons.I18n.t("controlCenter.bluetooth")
            subtitle: root.bluetoothSubtitle
            on: bluetooth.enabled
            available: !!bluetooth.adapter
            focusKey: "bluetooth"
            page: "omarchy.bluetooth"
            onActivated: root.toggleBluetooth()
          }
        }

        // Brightness and volume: one full-width row each, a phone's taller.
        Grid {
          columns: 1
          spacing: root.gap
          Slider {
            width: content.width
            height: Style.space(root.phone ? 48 : 44)
            vertical: false
            glyph: "󰃞"
            value: root.brightness < 0 ? 0 : root.brightness / 100
            available: root.brightness >= 0
            note: root.autoBrightness ? Commons.I18n.t("controlCenter.auto") : ""
            pageArrow: true
            focusKey: "brightness"
            page: "omarchy.monitor"
            onMoved: function(v) { root.setBrightness(v * 100) }
            onLongPressed: root.openPage("omarchy.monitor")
          }
          Slider {
            width: content.width
            height: Style.space(root.phone ? 48 : 44)
            vertical: false
            glyph: root.volume <= 0 || (root.sink && root.sink.audio && root.sink.audio.muted) ? "󰝟" : "󰕾"
            value: root.volume
            available: !!(root.sink && root.sink.audio)
            // Where the sound goes, as plain text, unless it is the device's own.
            note: root.externalOutput
            pageArrow: true
            focusKey: "volume"
            page: "omarchy.audio"
            onMoved: function(v) { root.setVolume(v) }
            onLongPressed: root.openPage("omarchy.audio")
          }
          Slider {
            width: content.width
            height: Style.space(root.phone ? 48 : 44)
            vertical: false
            // An outline battery when none is found.
            glyph: battery.icon || "󰂑"
            value: battery.displayedPercentage === null ? 0 : battery.displayedPercentage / 100
            available: battery.batteryPresent
            note: root.batteryNote
            pageArrow: true
            focusKey: "battery"
            page: "omarchy.power"
            // A level to read, not to set: a touch on it changes nothing.
            onMoved: function(v) {}
            onLongPressed: root.openPage("omarchy.power")
          }
        }

        // The toggles, then the ones still to come.
        Grid {
          columns: 4
          spacing: root.gap
          Repeater {
            model: root.toggles
            Toggle {
              required property var modelData
              width: (content.width - root.gap * 3) / 4
              height: root.phone ? width : Style.space(64)
              glyph: modelData.glyph
              label: modelData.label
              on: modelData.on
              available: modelData.enabled
              focusKey: modelData.key
              onActivated: modelData.act()
            }
          }
          Repeater {
            model: root.later
            Toggle {
              required property var modelData
              width: (content.width - root.gap * 3) / 4
              height: root.phone ? width : Style.space(64)
              glyph: modelData.glyph
              label: modelData.label
              // Dimmed until its backend exists; then live like the others.
              on: modelData.on === true
              available: !!modelData.act && modelData.enabled === true
              focusKey: "later:" + modelData.label
              onActivated: if (modelData.act) modelData.act()
            }
          }
        }
      }

      // The page: the panel's content, whose own title row is the header (its
      // icon turns into the way back when hosted).
      Column {
        id: pageView
        visible: root.page !== null
        x: root.pad + (1 - root.pageShift) * card.width
        y: root.pad + (root.phone ? Style.space(12) : 0)
        width: parent.width - root.pad * 2
        spacing: root.gap

        Loader {
          id: pageLoader
          width: parent.width
          active: root.page !== null
          sourceComponent: root.page ? root.page.pageContent : null
          // As tall as its content, within the screen; the content scrolls
          // beyond that.
          readonly property real header: 0
          readonly property real room: root.screenHeight - card.y - root.pad * 2 - header - Style.gapsOut
          readonly property real maxHeight: root.phone ? card.height - root.pad * 2 - header - Style.space(12) : room
          height: item ? Math.min(item.implicitHeight, maxHeight) : 0
        }
      }
    }
  }

  // ----------------------------------------------------------- components

  component Cell: Rectangle {
    id: cell
    property bool on: false
    property bool available: true
    property string page: ""
    // A cell that can't be used is skipped, unless it has a page: the page
    // says why (no adapter, no device), and Enter is the way there.
    property bool focusable: available || page !== ""
    // Its name for the keyboard (see focusKey).
    property string focusKey: ""
    readonly property bool focused: focusKey !== "" && root.focusKey === focusKey && visible
    property bool pressed: false
    signal activated()
    function activate() { if (cell.available) cell.activated() }
    Component.onCompleted: root.registerCell(cell)
    Component.onDestruction: root.unregisterCell(cell)
    radius: Style.cornerRadius
    color: !available ? "transparent"
      : (on ? root.onFill : Style.controlFill(false, false, root.text, Commons.Color.accent))
    // Pressed, it only shrinks a little: no tint.
    scale: pressed ? 0.96 : 1
    Behavior on scale { NumberAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic } }
    border.width: Math.max(1, Style.space(1))
    border.color: on && available ? root.onFill : Style.normalBorderColor
    opacity: available ? 1 : 0.45
    // The keyboard's place: a ring just outside the cell, clear of its fill
    // (a lit tile is the accent itself) and of its border.
    Rectangle {
      z: 100
      visible: cell.focused
      anchors.fill: parent
      anchors.margins: -Style.space(4)
      radius: cell.radius > 0 ? cell.radius + Style.space(4) : 0
      color: "transparent"
      border.width: Math.max(2, Style.space(2))
      border.color: Commons.Color.accent
    }
  }

  component Tile: Cell {
    id: tile
    pressed: tileMouse.pressed && tileMouse.containsMouse
    property string glyph: ""
    property string title: ""
    property string subtitle: ""
    height: root.phone ? Style.space(64) : Style.space(56)
    // The page arrow's touch target: the shell's touch minimum.
    readonly property real arrowWidth: root.touchMin
    readonly property color ink: on && available ? root.onText : root.text
    Row {
      x: Style.space(12)
      anchors.verticalCenter: parent.verticalCenter
      spacing: Style.space(10)
      Text {
        id: tileGlyph
        anchors.verticalCenter: parent.verticalCenter
        text: tile.glyph
        color: tile.ink
        font.family: Style.font.family
        font.pixelSize: Style.font.iconLarge
      }
      Column {
        anchors.verticalCenter: parent.verticalCenter
        width: tile.width - Style.space(12) - tileGlyph.width - Style.space(10) - (tile.page !== "" && !root.phone ? tile.arrowWidth + Style.space(4) : Style.space(12))
        Text {
          width: parent.width
          textFormat: Text.PlainText
          text: tile.title
          color: tile.ink
          font.family: Style.font.family
          font.pixelSize: Style.font.subtitle
          font.bold: true
          elide: Text.ElideRight
        }
        Text {
          width: parent.width
          textFormat: Text.PlainText
          text: tile.subtitle
          color: tile.ink
          opacity: 0.75
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }
    }
    // Tap toggles; a right click opens the page. Held still (0.4 s), the
    // touch arms the page as on a slider: the tile shows it is held, lifting
    // opens the page, sliding off cancels. The arrow at the tile's right end
    // (not on a phone, which has none) is the one place a tap opens it.
    MouseArea {
      id: tileMouse
      anchors.fill: parent
      acceptedButtons: Qt.LeftButton | Qt.RightButton
      pressAndHoldInterval: 400
      // A button keeps its touch: sliding off cancels, and the control center
      // is not dragged away.
      preventStealing: true
      property bool held: false
      property bool used: false
      readonly property bool holding: held && containsMouse
      // Held on armed a while longer, it opens without waiting for the lift.
      Timer {
        id: tileHoldOpen
        interval: 600
        onTriggered: if (tileMouse.holding) {
          tileMouse.held = false
          tileMouse.used = true
          root.touchSpent = true
          root.openPage(tile.page)
        }
      }
      onPressed: { held = false; used = false }
      onReleased: {
        tileHoldOpen.stop()
        if (!used && held && containsMouse && tile.page) root.openPage(tile.page)
        held = false
      }
      onCanceled: { held = false; used = false; tileHoldOpen.stop() }
      onPressAndHold: if (tile.page) { held = true; tileHoldOpen.restart() }
      onClicked: function(mouse) {
        if (held || used) return
        if (mouse.button === Qt.RightButton) { if (tile.page) root.openPage(tile.page) }
        else tile.activate()
      }
    }
    // The arrow is its own touch target, the whole right end of the tile: a
    // tap on it opens the page; a tap anywhere else toggles. Its glyph alone
    // (the old 32-unit hint) was too small to hit by finger.
    Item {
      id: pageArrow
      visible: tile.page !== "" && !root.phone
      anchors.right: parent.right
      width: tile.arrowWidth
      height: parent.height
      Rectangle {
        // The edge between the toggle and the page.
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        width: Math.max(1, Style.space(1))
        height: parent.height * 0.5
        color: tile.ink
        opacity: 0.25
      }
      Text {
        anchors.centerIn: parent
        text: "󰅂"
        color: tileMouse.holding || arrowMouse.pressed ? Commons.Color.accent : tile.ink
        font.family: Style.font.family
        font.pixelSize: Style.font.heading
      }
      MouseArea {
        id: arrowMouse
        anchors.fill: parent
        preventStealing: true
        onClicked: root.openPage(tile.page)
      }
    }
  }

  component Toggle: Cell {
    id: toggle
    property string glyph: ""
    property string label: ""
    readonly property color ink: on && available ? root.onText : root.text
    Column {
      anchors.centerIn: parent
      spacing: Style.space(4)
      Text {
        anchors.horizontalCenter: parent.horizontalCenter
        text: toggle.glyph
        color: toggle.ink
        font.family: Style.font.family
        font.pixelSize: Style.font.iconLarge
      }
      Text {
        anchors.horizontalCenter: parent.horizontalCenter
        textFormat: Text.PlainText
        text: toggle.label
        color: toggle.ink
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
      }
    }
    // A button keeps its touch: sliding off cancels (the press look goes),
    // sliding back on arms it again; the control center is not dragged.
    pressed: toggleMouse.pressed && toggleMouse.containsMouse
    MouseArea {
      id: toggleMouse
      anchors.fill: parent
      enabled: toggle.available
      preventStealing: true
      onClicked: toggle.activate()
    }
  }

  // A level you drag: the filled part is the value. Horizontal on an iPad,
  // vertical (bottom up) on a phone. A long press opens the module's page.
  component Slider: Cell {
    id: slider
    property bool vertical: false
    property string glyph: ""
    property real value: 0
    property string note: ""
    // The arrow at the right end: the slider has a page. A tap on it opens
    // the page; it is its own touch target, outside the track, so a drag never
    // starts on it.
    property bool pageArrow: false
    // The arrow's touch target (the shell's touch minimum), and the track's
    // size and place without it: a horizontal slider gives it the right end,
    // a vertical one the top.
    readonly property real arrowZone: pageArrow ? root.touchMin : 0
    readonly property real trackWidth: vertical ? width : width - arrowZone
    readonly property real trackHeight: vertical ? height - arrowZone : height
    readonly property real trackY: vertical ? arrowZone : 0
    signal moved(real value)
    signal longPressed()
    // Left and right move it; Enter opens its page.
    onActivated: slider.longPressed()
    function adjust(delta) { if (slider.available) slider.moved(Math.max(0, Math.min(1, slider.value + delta))) }
    color: Style.controlFill(false, false, root.text, Commons.Color.accent)
    scale: drag.holding ? 0.96 : 1
    Behavior on scale { NumberAnimation { duration: Style.duration(140); easing.type: Easing.OutCubic } }

    // The level, clipped to the track (the focus ring lies outside the cell).
    Item {
      id: track
      x: 0
      y: slider.trackY
      width: slider.trackWidth
      height: slider.trackHeight
      clip: true
      Rectangle {
        x: 0
        y: slider.vertical ? parent.height * (1 - slider.value) : 0
        width: slider.vertical ? parent.width : parent.width * slider.value
        height: slider.vertical ? parent.height * slider.value : parent.height
        color: root.text
        opacity: 0.85
      }
    }

    // Placed by what they draw, not by their line boxes: a symbol and a
    // word of another size centred by their boxes sit at different heights.
    function inkCentre(item, ink) { return (slider.height - ink.height) / 2 - ink.y - item.baselineOffset }
    TextMetrics { id: glyphInk; font: glyphText.font; text: slider.glyph }
    TextMetrics { id: capInk; font: noteText.font; text: "H" }
    TextMetrics { id: arrowInk; font: arrow.font; text: arrow.text }
    Text {
      id: glyphText
      x: slider.vertical ? (parent.width - width) / 2 : Style.space(12)
      y: slider.vertical ? parent.height - height - Style.space(12) : slider.inkCentre(glyphText, glyphInk.tightBoundingRect)
      text: slider.glyph
      color: slider.value > 0.08 ? Commons.Color.background : root.text
      font.family: Style.font.family
      font.pixelSize: Style.font.heading
    }
    Text {
      id: noteText
      visible: slider.note !== ""
      // Left of the arrow, which takes the right end; a long name gives way.
      x: slider.vertical ? Style.space(12)
        : slider.trackWidth - width - Style.space(12)
      y: slider.vertical ? slider.trackY + Style.space(12) : slider.inkCentre(noteText, capInk.tightBoundingRect)
      width: Math.min(implicitWidth, slider.trackWidth * 0.5)
      elide: Text.ElideRight
      textFormat: Text.PlainText
      text: slider.note
      // Dark on the fill, light beside it, as the arrow.
      color: !slider.vertical && (x + width / 2) / slider.trackWidth < slider.value ? Commons.Color.background : root.text
      opacity: 0.7
      font.family: Style.font.family
      font.pixelSize: Style.font.caption
    }
    MouseArea {
      id: drag
      // The track only: the arrow's zone is not part of it.
      x: 0
      y: slider.trackY
      width: slider.trackWidth
      height: slider.trackHeight
      // One that can't be used still opens its page, as a cell does: the
      // page says why (no backlight driver, no sound device).
      enabled: slider.available || slider.page !== ""
      preventStealing: true
      // The level goes where the finger is: on a tap when it lifts, on a
      // drag as soon as it moves and from then on. Held still (0.4 s), the
      // touch arms the page instead and changes nothing: the slider shows it
      // is held, lifting opens the page, sliding off cancels (and back on
      // arms it again). Nothing happens on the touch itself before it is
      // known which it is.
      pressAndHoldInterval: 400
      property point pressedAt
      property bool moving: false
      property bool held: false
      // The page opened by holding on: the rest of the touch does nothing.
      property bool used: false
      readonly property bool holding: held && containsMouse
      // Held on armed a while longer, it opens without waiting for the lift.
      Timer {
        id: sliderHoldOpen
        interval: 600
        onTriggered: if (drag.holding) { drag.held = false; drag.used = true; root.touchSpent = true; slider.longPressed() }
      }
      function valueAt(mouse) {
        return Math.max(0, Math.min(1, slider.vertical ? 1 - mouse.y / drag.height : mouse.x / drag.width))
      }
      onPressed: function(mouse) {
        pressedAt = Qt.point(mouse.x, mouse.y)
        moving = false
        held = false
        used = false
      }
      onPositionChanged: function(mouse) {
        if (!pressed || used) return
        var along = slider.vertical ? Math.abs(mouse.y - pressedAt.y) : Math.abs(mouse.x - pressedAt.x)
        var across = slider.vertical ? Math.abs(mouse.x - pressedAt.x) : Math.abs(mouse.y - pressedAt.y)
        if (held) {
          // Armed, a move along the slider disarms it and drags after all;
          // off it the other way only cancels (containsMouse).
          if (along <= Style.space(10) || along < across) return
          held = false
          sliderHoldOpen.stop()
        } else if (!moving && along + across <= Style.space(10)) return
        moving = true
        if (slider.available) slider.moved(valueAt(mouse))
      }
      onReleased: function(mouse) {
        sliderHoldOpen.stop()
        if (used) { used = false; return }
        if (held) { if (containsMouse) slider.longPressed() }
        else if (!moving && slider.available) slider.moved(valueAt(mouse))
        held = false
      }
      onCanceled: { held = false; used = false; sliderHoldOpen.stop() }
      onPressAndHold: if (!moving) { held = true; sliderHoldOpen.restart() }
    }
    // The way to the slider's page, always in sight, in a touch target of its
    // own beside the track, behind a thin divider: a tap opens the page. While a
    // long press holds the slider it lights up: lifting goes there. A tap on the
    // track sets the level like anywhere else on it.
    Rectangle {
      visible: slider.pageArrow
      x: slider.vertical ? parent.width * 0.25 : slider.trackWidth
      y: slider.vertical ? slider.arrowZone : (parent.height - height) / 2
      width: slider.vertical ? parent.width * 0.5 : Math.max(1, Style.space(1))
      height: slider.vertical ? Math.max(1, Style.space(1)) : parent.height * 0.5
      color: root.text
      opacity: 0.25
    }
    Text {
      id: arrow
      visible: slider.pageArrow
      x: slider.vertical ? (parent.width - width) / 2 : slider.trackWidth + (slider.arrowZone - width) / 2
      y: slider.vertical ? (slider.arrowZone - height) / 2 : slider.inkCentre(arrow, arrowInk.tightBoundingRect)
      text: "󰅂"
      color: drag.holding || arrowMouse.pressed ? Commons.Color.accent : root.text
      opacity: drag.holding || arrowMouse.pressed ? 1 : 0.7
      font.family: Style.font.family
      font.pixelSize: Style.font.heading
    }
    MouseArea {
      id: arrowMouse
      visible: slider.pageArrow
      enabled: slider.pageArrow
      x: slider.vertical ? 0 : slider.trackWidth
      y: 0
      width: slider.vertical ? parent.width : slider.arrowZone
      height: slider.vertical ? slider.arrowZone : parent.height
      preventStealing: true
      onClicked: slider.longPressed()
    }
  }
}
