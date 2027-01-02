import QtQuick
import Quickshell
import Quickshell.Bluetooth
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import "SettingsLayout.js" as Layout
import "SettingsModel.js" as Model

// The Settings window: an ordinary window (it shows in Exposé and the dock,
// sits beside other windows, and opens maximised on tablets like every
// window), hosted by the shell so it shares the menu, the panels and the
// theme without a second copy of Qt in memory. Closing it hides it and keeps
// it warm for 30 s for instant re-open before destroying it to free memory.
//
// Opened by `omarchy-settings [page]`, the launcher's Settings button, and
// IPC (`omarchy-shell omarchy.settings open <page>`), with deep links:
// a section ("appearance"), a page in it ("appearance/theme") or any menu
// entry ("setup.security").
Item {
  id: root

  property var shell: null
  property bool opened: false
  // Where the next open goes; the window reads it as it comes up, and again
  // when an open arrives while it is already showing.
  property string path: ""
  property int pathRevision: 0

  readonly property var menu: {
    var loaders = root.shell ? root.shell.panelLoaders : null
    var loader = loaders ? loaders["omarchy.menu"] : null
    return loader ? loader.item : null
  }

  readonly property var menuChildren: Model.childIndex(menu ? menu.items : {}, menu ? menu.itemOrder : [])

  function open(target) {
    root.path = String(target || "")
    root.pathRevision++
    if (root.opened) {
      // Already there: bring it forward.
      if (root.shell && root.shell.appLibrary) root.shell.appLibrary.focusToplevel("org\\.omarchy\\.settings")
      return
    }
    root.opened = true
  }

  // Whether Settings has a page for a menu entry: the launcher opens such a
  // submenu here rather than in the menu.
  function places(id) {
    if (!root.menu || !root.menu.items) return false
    return Model.sectionFor(Layout.SECTIONS, { items: root.menu.items, itemOrder: root.menu.itemOrder, children: root.menuChildren }, id) !== ""
  }

  function close() {
    root.opened = false
  }

  Timer {
    id: closeUnloadTimer
    interval: 30000
    onTriggered: {
      if (!root.opened) windowLoader.source = ""
    }
  }

  onOpenedChanged: {
    if (opened) {
      closeUnloadTimer.stop()
      if (!windowLoader.item) windowLoader.setSource(Qt.resolvedUrl("SettingsWindow.qml"), { host: root })
    } else {
      bluetoothScan = false
      closeUnloadTimer.restart()
    }
  }

  // The format used by the General row is the system time-zone ID.
  readonly property var values: ({
    "page:datetime": timezone,
    "appearance.theme": Model.displayName(themeName.text.trim()) || "Unknown",
    "appearance.icons": Model.displayName(iconsName.text.trim() || "papercraft"),
    "appearance.font": appearance.font || "",
    "appearance.background": appearance.background || ""
  })
  property string timezone: ""
  AfterStartup { onTriggered: zoneReader.running = true }
  Connections {
    target: Commons.TimeZone
    function onRevisionChanged() { zoneReader.running = true }
  }
  Process {
    id: zoneReader
    command: ["timedatectl", "show", "-p", "Timezone", "--value"]
    stdout: StdioCollector { waitForEnd: true; onStreamFinished: root.timezone = text.trim() }
  }
  readonly property string current: Quickshell.env("HOME") + "/.local/state/omarchy/current/"
  WatchedFile { id: themeName; path: root.current + "theme.name" }
  WatchedFile { id: iconsName; path: root.current + "icons.name" }
  property var appearance: ({})
  function readAppearance() {
    if (!appearanceReader.running) appearanceReader.running = true
  }
  Process {
    id: appearanceReader
    command: ["python3", Quickshell.env("OMARCHY_PATH") + "/shell/settings/page-data.py", "appearance"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: { if (text.trim()) root.appearance = JSON.parse(text) }
    }
  }

  function toggle() {
    if (root.opened) root.close()
    else root.open("")
  }

  // Bluetooth discovery while the Bluetooth page shows, and its end after,
  // here because the page (and the window) are gone by then. As the control
  // center does it: BlueZ refuses a start while the adapter powers up, and
  // only a stop after it confirmed the start ends the session, which would
  // otherwise keep the radio searching (and A2DP audio stuttering) until the
  // shell restarts.
  property bool bluetoothScan: false
  property bool owesDiscoveryStop: false
  readonly property var adapter: bluetoothScan || owesDiscoveryStop ? Bluetooth.defaultAdapter : null
  Timer {
    interval: 1000
    repeat: true
    triggeredOnStart: true
    running: root.bluetoothScan && root.adapter !== null && root.adapter.enabled && !root.adapter.discovering
    onTriggered: {
      root.owesDiscoveryStop = true
      root.adapter.discovering = true
    }
  }
  Timer {
    id: discoveryStop
    interval: 1000
    repeat: true
    property int attempts: 0
    running: !root.bluetoothScan && root.owesDiscoveryStop && root.adapter !== null && root.adapter.discovering === true
    onRunningChanged: if (running) attempts = 0
    onTriggered: {
      if (++attempts > 10) { root.owesDiscoveryStop = false; return }
      root.adapter.discovering = false
    }
  }
  // Once the search has ended, nothing is owed: a later one is someone else's.
  Connections {
    target: root.adapter
    function onDiscoveringChanged() {
      if (!root.bluetoothScan && root.adapter && !root.adapter.discovering) root.owesDiscoveryStop = false
    }
  }

  ShellIpc {
    target: "omarchy.settings"
    function open(page: string): void { root.open(page) }
    function close(): void { root.close() }
    function toggle(): void { root.toggle() }
    function contentReady(): bool { return !!windowLoader.item && windowLoader.item.contentReady }
  }

  Loader {
    id: windowLoader
    asynchronous: true
  }
}
