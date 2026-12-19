import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import "../plugins/home/GridModel.js" as LauncherModel
import "AppSearch.js" as AppSearch

// Shared desktop-application library: the sorted entry list with hidden-entry
// filtering, the icon fallback index, launch feedback, and entry removal.
// Injected as shell.appLibrary; the menu's Apps submenu is the consumer.
Item {
  id: root

  property string omarchyPath: Quickshell.env("OMARCHY_PATH")

  readonly property bool indexActive: Startup.ready
  property var configuredHiddenEntryIds: ({})
  property var desktopHiddenEntryIds: ({})
  // Desktop id -> X-Omarchy-Dock-Click, which Quickshell doesn't parse.
  property var dockClickModes: ({})

  // Maps an icon name to a file on disk (e.g. "omacut" -> ".../apps/omacut.svg").
  // Used as a fallback for icons that Qt's themed lookup misses because they were
  // installed after this process started (its icon cache never re-scans). Refreshed
  // whenever the app list changes, so newly installed apps get their icon live.
  property var iconIndex: ({})
  property var pendingIconIndex: ({})
  property bool iconRescanQueued: false

  // Omarchy's own app icons are linked into the user's icon dir and redrawn in
  // place after each theme switch, which then writes icons.revision. The
  // revision goes on their URLs to make images reload instead of showing the
  // cached previous theme, and the rescan picks up links created for the first
  // time.
  readonly property string home: Quickshell.env("HOME")
  readonly property string userIconsPath: (Quickshell.env("XDG_DATA_HOME") || home + "/.local/share") + "/icons/"
  property int themeRevision: 0

  // The Orchard grid currently hides package versions. If enabled, populate
  // them after startup and on package transactions, even with the grid closed.
  readonly property bool showVersions: false
  property var versions: ({})
  property var pendingVersions: ({})
  property bool versionRescanQueued: false

  property int launchSerial: 0
  property int launchToplevelCount: 0
  property var launchActiveToplevel: null
  // True while the launch OSD is on screen. It outlives the launch that opened
  // it: the OSD shows with duration 0, so only closeLaunchFeedback() takes it
  // down.
  property bool launchOsdOpen: false
  property string launchOsdMessage: ""

  // Launch guard. A slow first start (Firefox on a 1 GB iPad) shows nothing
  // for seconds, and every further tap started another copy of the app until
  // the OOM killer ended them. While a desktop id is starting, launching it
  // again only shows that it is: until a new window of it appears, its
  // launcher fails, or launchGuardMs passes, as long as the dock pulses the
  // app's dot. Desktop id -> { at, serial, classes, windows }.
  readonly property int launchGuardMs: 10000
  property var startingApps: ({})
  property int startingSerial: 0

  // Emitted whenever the visible application set may have changed: desktop
  // entries appeared or vanished, or the hidden-entry filters reloaded.
  signal appsChanged()
  signal packagesChanged()

  // Emitted when removing an entry has to open a terminal (a package
  // uninstall asking for a password), so an open launcher can step aside.
  // Other removals happen in place and the entry just drops out of the list.
  signal removalNeedsTerminal()

  function entryName(entry) {
    return AppSearch.entryName(entry)
  }

  function entrySubtext(entry) {
    return AppSearch.entrySubtext(entry)
  }

  function isHiddenEntry(entry) {
    var id = String((entry && entry.id) || "")
    return root.configuredHiddenEntryIds[id] === true || root.desktopHiddenEntryIds[id] === true
  }

  readonly property var allRows: indexActive ? searchEntries("") : []
  readonly property var entries: allRows.map(function(row) { return row.entry })

  function sortedEntries(query) {
    return query ? searchEntries(query) : allRows
  }

  function searchEntries(query) {
    var values = DesktopEntries.applications.values || []
    return AppSearch.sortedEntries(values, query, function(entry) { return root.isHiddenEntry(entry) })
  }

  function iconSource(icon) {
    var value = String(icon || "")
    if (value.length === 0) return Quickshell.iconPath("application-x-executable", true)
    if (value.indexOf("file://") === 0 || value.indexOf("image://") === 0) return value
    if (value.charAt(0) === "/") return Util.fileUrl(value)
    // Prefer the context-limited app/device index. An unconstrained themed
    // lookup can resolve an app name such as "zoom" to an action icon instead.
    var found = root.iconIndex[value]
    var revision = root.themeRevision
    if (found) return Util.fileUrl(found) + (found.indexOf(root.userIconsPath) === 0 ? "?theme=" + revision : "")
    var themed = Quickshell.iconPath(value, true)
    if (themed.length > 0) return themed
    return Quickshell.iconPath("application-x-executable", true)
  }

  // Prepare only sizes actually used on the attached screens. The launcher
  // and dock may be unmapped here, so there is no Qt Quick item to grab.
  readonly property var rasterSizes: {
    var sizes = new Set()
    for (var screen of Quickshell.screens) {
      var launcherSize = LauncherModel.iconSize(screen.width, screen.height, Style)
      for (var size of [launcherSize, Style.space(36), Math.round(36 * Style.fontScale), Math.round(56 * Style.fontScale)]) {
        var pixels = Math.round(size * screen.devicePixelRatio)
        if (pixels > 0) sizes.add(pixels)
      }
    }
    return Array.from(sizes)
  }
  property string dockIconNames: "[]"
  property var rasterIndex: ({})
  property bool rasterPending: false
  property bool iconsScanned: false

  function rasterSource(icon, pixels) {
    var source = iconSource(icon)
    var sizes = rasterIndex[source]
    return (sizes && sizes[pixels]) || source
  }

  function prepareRasters() {
    if (!iconsScanned) return
    if (rasterScan.running) { rasterPending = true; return }
    rasterPending = false
    // Local path -> the icon source it was found under (what rasterSource looks up).
    var sources = ({})
    var names = JSON.parse(dockIconNames).concat(entries.map(entry => entry.icon))
    for (var name of names) {
      var source = iconSource(name)
      if (!/^file:.*\.svg(?:\?|$)/i.test(source)) continue
      var path = decodeURIComponent(source.replace(/^file:\/\//, "").replace(/\?.*$/, ""))
      sources[path] = source
    }
    var paths = Object.keys(sources)
    if (paths.length === 0 || rasterSizes.length === 0) return
    rasterScan.sources = sources
    rasterScan.command = ["bash", root.omarchyPath + "/shell/services/raster-icons", rasterSizes.join(",")]
      .concat(paths)
    rasterScan.running = true
  }
  onRasterSizesChanged: Qt.callLater(prepareRasters)
  onDockIconNamesChanged: Qt.callLater(prepareRasters)
  onEntriesChanged: if (iconsScanned) Qt.callLater(prepareRasters)

  // raster-icons prints "path<TAB>pixels<TAB>png" for each icon it has ready.
  Process {
    id: rasterScan
    property var sources: ({})
    stdout: StdioCollector { id: rasterResult }
    onExited: function(code, status) {
      if (!code && !status) {
        var index = ({})
        for (var line of rasterResult.text.split("\n")) {
          var fields = line.split("\t")
          if (fields.length !== 3) continue
          var source = rasterScan.sources[fields[0]]
          if (!source) continue
          if (!index[source]) index[source] = ({})
          index[source][fields[1]] = Util.fileUrl(fields[2])
        }
        root.rasterIndex = index
      }
      if (root.rasterPending) Qt.callLater(root.prepareRasters)
    }
  }

  // Consumers call this when they open. Once the index is populated it skips
  // re-walking /usr/share/icons unless forced (a theme change, an app install
  // or a package transaction, through iconIndexDebounce). A request during a
  // scan queues one more, since the running scan may have listed icons before
  // they changed.
  function refreshIcons(force) {
    if (!indexActive) return
    if (!force && Object.keys(root.iconIndex).length > 0) return
    if (iconIndexScan.running) root.iconRescanQueued = true
    else iconIndexScan.running = true
  }

  function refreshVersions() {
    if (!showVersions || !indexActive) return
    if (versionScan.running) versionRescanQueued = true
    else versionScan.running = true
  }

  function version(entry) {
    return String(root.versions[String((entry && entry.id) || "")] || "")
  }

  function launch(desktopId, name) {
    var id = String(desktopId || "")
    var entry = DesktopEntries.byId(id)
    if (!entry) return
    if (root.isStarting(id)) {
      root.showStillStarting(name)
      return
    }
    // Quickshell parses the entry's Exec line; uwsm-app (the Labwc port's, in
    // bin/) runs it in the app's own systemd user scope, named after the
    // desktop id, so a task manager can tell which processes are one app.
    // It runs the command as it is when there is no user manager.
    var command = (entry.command || []).map(String).filter(function(word) { return !/^%[a-zA-Z]$/.test(word) })
    // A terminal entry, or one without a command, stays with Quickshell's runner.
    if (entry.runInTerminal || command.length === 0) {
      entry.execute()
      return
    }
    var argv = ["uwsm-app", "-a", id, "--"].concat(command)
    var serial = root.markStarting(id, entry)
    root.beginLaunchFeedback(name)
    // uwsm-app returns once the app runs in its scope, so only a failure
    // ends the guard here; a clean exit leaves it to the window or the clock.
    var process = { appId: id, serial: serial, feedback: root.launchSerial, command: argv }
    var directory = String(entry.workingDirectory || "")
    if (directory) process.workingDirectory = directory
    launcher.createObject(root, process).running = true
  }

  Component {
    id: launcher

    Process {
      property string appId
      property int serial
      property int feedback
      onExited: function(code, status) {
        if (code !== 0 || status !== 0) {
          root.endStarting(appId, serial)
          root.closeLaunchFeedback(feedback)
        }
        destroy()
      }
    }
  }

  function isStarting(id) {
    var start = root.startingApps[id]
    return !!start && Date.now() - start.at < root.launchGuardMs
  }

  // The window classes an entry's windows carry: its id, or its StartupWMClass.
  function windowClasses(entry) {
    return [root.normalizeDesktopId(entry.id), String(entry.startupClass || "")]
      .filter(function(id) { return id }).map(function(id) { return id.toLowerCase() })
  }

  function windowCount(classes) {
    var windows = ToplevelManager.toplevels.values
    var count = 0
    for (var i = 0; i < windows.length; i++)
      if (classes.indexOf(String(windows[i].appId || "").toLowerCase()) >= 0) count++
    return count
  }

  function markStarting(id, entry) {
    var classes = root.windowClasses(entry)
    var next = ({})
    var now = Date.now()
    for (var key in root.startingApps)
      if (now - root.startingApps[key].at < root.launchGuardMs) next[key] = root.startingApps[key]
    next[id] = { at: now, serial: ++root.startingSerial, classes: classes, windows: root.windowCount(classes) }
    root.startingApps = next
    return root.startingSerial
  }

  // SERIAL, when given, ends only that launch: a late failure of an earlier
  // one leaves a newer guard alone.
  function endStarting(id, serial) {
    var start = root.startingApps[id]
    if (!start || (serial !== undefined && start.serial !== serial)) return
    var next = Object.assign({}, root.startingApps)
    delete next[id]
    root.startingApps = next
  }

  // An app is no longer starting once it has a window more than it had.
  function settleStarting() {
    for (var id in root.startingApps) {
      var start = root.startingApps[id]
      if (root.windowCount(start.classes) > start.windows) root.endStarting(id)
    }
  }

  // A tap on an app that is still starting: the launch OSD, at once, saying so.
  function showStillStarting(name) {
    root.launchToplevelCount = root.toplevelCount()
    root.launchActiveToplevel = ToplevelManager.activeToplevel
    root.launchOsdMessage = name ? I18n.t("appLibrary.stillStarting").arg(String(name)) : I18n.t("appLibrary.stillStartingApp")
    launchDelay.stop()
    launchTimeout.restart()
    root.launchOsdOpen = true
    Quickshell.execDetached(["omarchy-shell", "osd", "show", JSON.stringify({ icon: "󱓞", message: root.launchOsdMessage, duration: 0 })])
  }

  // omarchy-launch-or-focus: brings the first window whose app id holds the
  // pattern as a word, in any case, to the front, or else the first whose
  // title does, as upstream matches Hyprland's class and title. False when
  // no window matches.
  function focusToplevel(pattern) {
    var text = String(pattern || "")
    if (!text) return false
    var matcher
    try { matcher = new RegExp("\\b" + text + "\\b", "i") } catch (e) { return false }
    var windows = ToplevelManager.toplevels.values
    var fields = ["appId", "title"]
    for (var f = 0; f < fields.length; f++) {
      for (var i = 0; i < windows.length; i++) {
        if (!matcher.test(String(windows[i][fields[f]] || ""))) continue
        windows[i].activate()
        return true
      }
    }
    return false
  }

  // The command a terminal entry runs, without the field codes it leaves for a
  // launcher to fill in; empty for an entry that is not run in a terminal.
  function terminalCommand(entry) {
    if (!entry || !entry.runInTerminal) return []
    return (entry.command || []).filter(function(word) { return !/^%[a-zA-Z]$/.test(String(word)) })
  }

  function remove(desktopId, name) {
    var id = String(desktopId || "")
    if (!id) return
    // The login shell gives the removal commands the session PATH.
    removal.createObject(root, {
      command: ["bash", "-lc", 'exec "$@"', "bash", root.omarchyPath + "/bin/omarchy-remove-launcher-entry", id, String(name || id)],
      running: true
    })
  }

  Component {
    id: removal

    Process {
      stdout: SplitParser {
        onRead: function(line) { if (line === "terminal") root.removalNeedsTerminal() }
      }
      onExited: destroy()
    }
  }

  function normalizeDesktopId(id) {
    var value = String(id || "").trim()
    if (value.slice(-8) === ".desktop") value = value.slice(0, -8)
    return value
  }

  function loadConfiguredHides(rawText) {
    var next = ({})
    var lines = String(rawText || "").split(/\n/)
    for (var i = 0; i < lines.length; i++) {
      var id = root.normalizeDesktopId(lines[i])
      if (id.length > 0) next[id] = true
    }
    root.configuredHiddenEntryIds = next
    root.appsChanged()
  }

  function loadDesktopEntryScan(rawText) {
    var hidden = ({})
    var dockClicks = ({})
    var lines = String(rawText || "").split(/\n/)
    for (var i = 0; i < lines.length; i++) {
      var fields = lines[i].split("\t")
      var id = root.normalizeDesktopId(fields[fields.length - 1])
      if (id.length === 0) continue
      if (fields[0] === "hidden") hidden[id] = true
      else if (fields[0] === "dock-click") dockClicks[id] = fields[1]
    }
    root.desktopHiddenEntryIds = hidden
    root.dockClickModes = dockClicks
    root.appsChanged()
  }

  function dockClickMode(desktopId) {
    return root.dockClickModes[root.normalizeDesktopId(desktopId)] || ""
  }

  function iconIndexScanCommand() {
    // List app/device icons across the XDG icon dirs and /usr/share/pixmaps as
    // "<path>" lines. Some desktop entries, such as Print Settings, use device
    // icons like "printer" instead of app icons. SVGs are emitted before PNGs
    // so the parser, which keeps the first hit per name, prefers scalable icons.
    // Within each icon dir, PNGs go largest size first, so a 256x256 beats a 32x32.
    return [
      'dirs="$HOME/.icons ${XDG_DATA_HOME:-$HOME/.local/share}/icons";',
      'IFS=":"; for d in ${XDG_DATA_DIRS:-/usr/local/share:/usr/share}; do dirs="$dirs $d/icons"; done; unset IFS;',
      '{',
      '  for base in $dirs; do',
      '    [[ -d $base ]] && find "$base" \\( -path "*/apps/*" -o -path "*/devices/*" \\) \\( -name "*.svg" -o -name "*.png" \\) 2>/dev/null;',
      '    echo;',
      '  done;',
      '  find /usr/share/pixmaps -maxdepth 1 \\( -name "*.svg" -o -name "*.png" \\) 2>/dev/null;',
      '} | awk -v OFS="\\t" \'!length { dir++; next } /\\.svg$/ { print 0, 0, 0, $0; next } { print 1, dir, (match($0, /\\/[0-9]+x[0-9]+[@\\/]/) ? substr($0, RSTART + 1) + 0 : 0), $0 }\'',
      '  | sort -s -t $\'\\t\' -k1,1n -k2,2n -k3,3nr | cut -f 4-'
    ].join(' ')
  }

  function indexIconLine(path) {
    var value = String(path || "").trim()
    if (value.length === 0) return
    var slash = value.lastIndexOf("/")
    var file = slash >= 0 ? value.slice(slash + 1) : value
    var dot = file.lastIndexOf(".")
    var name = dot > 0 ? file.slice(0, dot) : file
    if (name.length > 0 && root.pendingIconIndex[name] === undefined)
      root.pendingIconIndex[name] = value
  }

  function desktopEntryScanCommand() {
    var desktop = [Quickshell.env("XDG_CURRENT_DESKTOP"), Quickshell.env("XDG_SESSION_DESKTOP"), Quickshell.env("DESKTOP_SESSION")].filter(function(v) { return String(v || "").length > 0 }).join(":")
    var script = root.omarchyPath + "/shell/services/desktop-entries.sh"
    return Util.shellQuote(script) + " " + Util.shellQuote(desktop)
  }

  function toplevelCount() {
    try { return ToplevelManager.toplevels.values.length } catch (e) { return 0 }
  }

  // omarchy-hyprland-window-close-all: ask each window to close, as its own close button would.
  function closeAllToplevels() {
    var windows = ToplevelManager.toplevels.values
    for (var i = 0; i < windows.length; i++) windows[i].close()
  }

  function beginLaunchFeedback(name) {
    root.launchSerial++
    root.launchToplevelCount = root.toplevelCount()
    root.launchActiveToplevel = ToplevelManager.activeToplevel
    root.launchOsdMessage = name ? I18n.t("appLibrary.launching").arg(String(name)) : I18n.t("appLibrary.launchingApp")
    launchDelay.restart()
    launchTimeout.restart()
  }

  function closeLaunchFeedback(serial) {
    if (serial !== root.launchSerial) return
    launchDelay.stop()
    launchTimeout.stop()
    if (root.launchOsdOpen) {
      Quickshell.execDetached(["omarchy-shell", "osd", "close"])
      root.launchOsdOpen = false
    }
  }

  function maybeFinishLaunchFeedback() {
    if (!launchDelay.running && !launchTimeout.running && !root.launchOsdOpen) return
    if (root.toplevelCount() <= root.launchToplevelCount && ToplevelManager.activeToplevel === root.launchActiveToplevel) return
    root.closeLaunchFeedback(root.launchSerial)
  }

  QtObject {
    id: desktopEntryOutput
    property string text: ""
  }

  // Both scans must run in non-login shells. A login shell sources the user's
  // profile, and tools like mise touch ~/.local/share on activation — a
  // directory the desktop-entry watcher monitors — so every scan would
  // trigger the next one, pinning a core at idle.
  Process {
    id: desktopEntryScan
    command: ["bash", "-c", root.desktopEntryScanCommand()]
    stdout: SplitParser { onRead: function(line) { desktopEntryOutput.text += line + "\n" } }
    onStarted: desktopEntryOutput.text = ""
    onExited: {
      root.loadDesktopEntryScan(desktopEntryOutput.text)
      desktopEntryOutput.text = ""
    }
  }

  Process {
    id: iconIndexScan
    command: ["bash", "-c", root.iconIndexScanCommand()]
    stdout: SplitParser { onRead: function(line) { root.indexIconLine(line) } }
    onStarted: root.pendingIconIndex = ({})
    // Swapping the property re-evaluates every iconSource() binding, so
    // newly found icons appear without rebuilding the list.
    onExited: {
      root.iconIndex = root.pendingIconIndex
      root.iconsScanned = true
      Qt.callLater(root.prepareRasters)
      if (root.iconRescanQueued) {
        root.iconRescanQueued = false
        running = true
      }
    }
  }

  Process {
    id: versionScan
    command: [root.omarchyPath + "/bin/omarchy-launch-versions"]
    stdout: SplitParser {
      onRead: function(line) {
        var tab = line.indexOf("\t")
        if (tab > 0) root.pendingVersions[line.slice(0, tab)] = line.slice(tab + 1)
      }
    }
    onStarted: root.pendingVersions = ({})
    onExited: {
      root.versions = root.pendingVersions
      if (root.versionRescanQueued) {
        root.versionRescanQueued = false
        Qt.callLater(root.refreshVersions)
      }
    }
  }

  // Coalesces bursts of app-list changes (a package install touches many
  // entries) into a single rescan.
  Timer {
    id: iconIndexDebounce
    interval: 750
    onTriggered: root.refreshIcons(true)
  }

  FileView {
    property bool transactionChanged: false
    path: root.indexActive ? (Quickshell.env("OMARCHY_PACMAN_DB_PATH") || "/var/lib/pacman") + "/db.lck" : ""
    watchChanges: true
    printErrors: false
    onFileChanged: { transactionChanged = true; reload() }
    onLoadFailed: {
      if (!transactionChanged) return
      transactionChanged = false
      root.packagesChanged()
      iconIndexDebounce.restart()
      root.refreshVersions()
    }
  }

  FileView {
    path: root.indexActive ? root.home + "/.local/state/omarchy/current/icons.revision" : ""
    watchChanges: true
    printErrors: false
    onFileChanged: {
      root.themeRevision++
      root.refreshIcons(true)
    }
  }

  FileView {
    path: root.omarchyPath + "/default/omarchy/launcher.hides"
    watchChanges: true
    printErrors: false
    onLoaded: root.loadConfiguredHides(text())
    onFileChanged: root.loadConfiguredHides(text())
    onLoadFailed: root.loadConfiguredHides("")
  }

  Connections {
    target: ToplevelManager.toplevels
    function onValuesChanged() {
      root.settleStarting()
      root.maybeFinishLaunchFeedback()
    }
  }

  Connections {
    target: ToplevelManager
    function onActiveToplevelChanged() { root.maybeFinishLaunchFeedback() }
  }

  Timer {
    id: launchDelay
    interval: 2000
    onTriggered: {
      if (root.toplevelCount() > root.launchToplevelCount || ToplevelManager.activeToplevel !== root.launchActiveToplevel) return
      root.launchOsdOpen = true
      Quickshell.execDetached(["omarchy-shell", "osd", "show", JSON.stringify({ icon: "󱓞", message: root.launchOsdMessage, duration: 0 })])
    }
  }

  Timer {
    id: launchTimeout
    interval: 15000
    onTriggered: root.closeLaunchFeedback(root.launchSerial)
  }

  Connections {
    target: root.indexActive ? DesktopEntries.applications : null
    function onValuesChanged() {
      desktopEntryScan.running = true
      iconIndexDebounce.restart()
      root.appsChanged()
    }
  }

  Timer {
    interval: 0
    running: root.indexActive
    onTriggered: {
      desktopEntryScan.running = true
      iconIndexScan.running = true
      root.refreshVersions()
    }
  }
}
