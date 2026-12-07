import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import "../launcher/LauncherModel.js" as LauncherModel
import "AppSearch.js" as AppSearch

// Shared desktop-application library: the sorted entry list with hidden-entry
// filtering, the icon fallback index, launch feedback, and entry removal.
// Injected as shell.appLibrary; the menu's Apps submenu is the consumer.
Item {
  id: root

  readonly property LauncherBackdrop backdrop: LauncherBackdrop {}
  property string omarchyPath: Quickshell.env("OMARCHY_PATH")
  // The shell that owns this library; launch feedback drives the OSD plugin
  // through it in-process rather than through a spawned omarchy-shell call.
  property var shell: null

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
  property bool desktopEntryRescanQueued: false

  // Omarchy's own app icons are linked into the user's icon dir and redrawn in
  // place after each theme switch, which then writes icons.revision. The
  // revision goes on their URLs to make images reload instead of showing the
  // cached previous theme, and the rescan picks up links created for the first
  // time.
  readonly property string home: Quickshell.env("HOME")
  readonly property string userIconsPath: (Quickshell.env("XDG_DATA_HOME") || home + "/.local/share") + "/icons/"
  property int themeRevision: 0
  property string lastLinksRevision: ""
  property bool iconsRevisionInitialized: false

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
  // it: closeLaunchFeedback() normally takes it down, and its own duration
  // (the rest of launchTimeout) dismisses it if a show lands after that close.
  property bool launchOsdOpen: false
  property string launchOsdMessage: ""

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
    var revision = root.themeRevision
    function indexedUrl(name) {
      var path = root.iconIndex && Object.prototype.hasOwnProperty.call(root.iconIndex, name) ? root.iconIndex[name] : ""
      return path ? Util.fileUrl(path) + (path.indexOf(root.userIconsPath) === 0 ? "?theme=" + revision : "") : ""
    }
    function lookup(name) {
      var value = String(name || "")
      if (value.length === 0) return ""
      if (value.indexOf("file://") === 0 || value.indexOf("image://") === 0) return value
      if (value.charAt(0) === "/") return Util.fileUrl(value)
      // Prefer the context-limited app/device index. An unconstrained themed
      // lookup can resolve an app name such as "zoom" to an action icon instead.
      var found = indexedUrl(value)
      if (found) return found
      return Quickshell.iconPath(value, true)
    }
    var candidates = Array.isArray(icon) ? icon : [icon]
    for (var i = 0; i < candidates.length; i++) {
      var resolved = lookup(candidates[i])
      if (resolved.length > 0) return resolved
    }
    return indexedUrl("application-x-executable") || Quickshell.iconPath("application-x-executable", true)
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

  function refreshDesktopEntries() {
    if (desktopEntryScan.running) root.desktopEntryRescanQueued = true
    else desktopEntryScan.running = true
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
    var directory = String(entry.workingDirectory || "")
    if (directory) Quickshell.execDetached({ command: argv, workingDirectory: directory })
    else Quickshell.execDetached(argv)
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
    // List one winning app/device icon per basename across the XDG icon dirs
    // and /usr/share/pixmaps as "<path>" lines. Some desktop entries, such as
    // Print Settings, use device icons like "printer" instead of app icons,
    // and the generic application-x-executable fallback PNG lives under
    // mimetypes (where Qt's Adwaita lookup otherwise picks the 16x16 PNG, and
    // Adwaita's scalable SVG uses nested clipPaths that QtSvg misrenders).
    // Deduplicating in awk keeps SVG ahead of PNG, preserves XDG directory
    // precedence, prefers Adwaita/AdwaitaLegacy/hicolor over unrelated themes
    // within a directory, picks the largest PNG size, and avoids streaming
    // thousands of shadowed duplicates into QML.
    return [
      'dirs=("$HOME/.icons" "${XDG_DATA_HOME:-$HOME/.local/share}/icons");',
      'IFS=":" read -ra xdg_dirs <<< "${XDG_DATA_DIRS:-/usr/local/share:/usr/share}";',
      'for d in "${xdg_dirs[@]}"; do [[ -n $d ]] && dirs+=("$d/icons"); done;',
      '{',
      '  for base in "${dirs[@]}"; do',
      '    [[ -d $base ]] && find "$base" \\( \\( -path "*/apps/*" -o -path "*/devices/*" \\) \\( -name "*.svg" -o -name "*.png" \\) -o \\( -path "*/mimetypes/*" -name "application-x-executable.png" \\) \\) 2>/dev/null;',
      '    echo;',
      '  done;',
      '  find /usr/share/pixmaps -maxdepth 1 \\( -name "*.svg" -o -name "*.png" \\) 2>/dev/null;',
      '} | awk \'',
      '!length { dir++; next }',
      '{',
      '  name = $0; sub(/^.*\\//, "", name); sub(/\\.[^.]+$/, "", name);',
      '  if (!length(name)) next;',
      '  is_png = !/\\.svg$/;',
      '  tier = ($0 ~ /\\/(Adwaita|AdwaitaLegacy|hicolor)\\//) ? 0 : ($0 ~ /\\/HighContrast\\//) ? 2 : 1;',
      '  sz = is_png && match($0, /\\/[0-9]+x[0-9]+[@\\/]/) ? substr($0, RSTART + 1) + 0 : 0;',
      '  if (!(name in best)) {',
      '    order[++count] = name;',
      '    best[name] = $0; best_png[name] = is_png; best_dir[name] = dir; best_tier[name] = tier; best_sz[name] = sz;',
      '  } else if (!is_png) {',
      '    if (best_png[name] || (dir == best_dir[name] && tier < best_tier[name])) { best[name] = $0; best_png[name] = 0; best_dir[name] = dir; best_tier[name] = tier; best_sz[name] = 0 }',
      '  } else if (best_png[name] && (dir < best_dir[name] || (dir == best_dir[name] && (tier < best_tier[name] || (tier == best_tier[name] && sz > best_sz[name]))))) {',
      '    best[name] = $0; best_dir[name] = dir; best_tier[name] = tier; best_sz[name] = sz;',
      '  }',
      '}',
      'END {',
      '  for (i = 1; i <= count; i++) if (!best_png[order[i]]) print best[order[i]];',
      '  for (i = 1; i <= count; i++) if (best_png[order[i]]) print best[order[i]];',
      '}\''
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
      if (root.shell) root.shell.hide("omarchy.osd")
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
      if (root.desktopEntryRescanQueued) {
        root.desktopEntryRescanQueued = false
        running = true
      }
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
    preload: true
    printErrors: false
    onFileChanged: reload()
    onLoadFailed: root.iconsRevisionInitialized = true
    onLoaded: {
      var parts = String(text() || "").trim().split(/\s+/)
      var linksRev = parts.length >= 2 ? parts[1] : ""
      if (!root.iconsRevisionInitialized) {
        root.iconsRevisionInitialized = true
        root.lastLinksRevision = linksRev
        return
      }
      root.themeRevision++
      root.lastLinksRevision = linksRev
      // Orchard: every theme switch rescans, unlike upstream's: the launcher's
      // and dock's raster copies (prepareRasters) are made again after a scan,
      // and the switch redrew the icons they were made from.
      root.refreshIcons(true)
    }
  }

  FileView {
    path: root.omarchyPath + "/default/omarchy/launcher.hides"
    watchChanges: true
    printErrors: false
    onLoaded: root.loadConfiguredHides(text())
    onFileChanged: reload()
    onLoadFailed: root.loadConfiguredHides("")
  }

  Connections {
    target: ToplevelManager.toplevels
    function onValuesChanged() { root.maybeFinishLaunchFeedback() }
  }

  Connections {
    target: ToplevelManager
    function onActiveToplevelChanged() { root.maybeFinishLaunchFeedback() }
  }

  // A launch can answer with a bar panel, as Agent does before an agent is set
  // up, and the OSD has no business over an open panel either way.
  Connections {
    target: root.shell ? root.shell.bar : null
    ignoreUnknownSignals: true
    function onActivePopoutChanged() {
      if (root.shell.bar.activePopout) root.closeLaunchFeedback(root.launchSerial)
    }
  }

  Timer {
    id: launchDelay
    interval: 2000
    onTriggered: {
      if (root.toplevelCount() > root.launchToplevelCount || ToplevelManager.activeToplevel !== root.launchActiveToplevel) return
      if (!root.shell) return
      root.launchOsdOpen = true
      root.shell.summon("omarchy.osd", JSON.stringify({ icon: "󱓞", message: root.launchOsdMessage, duration: launchTimeout.interval - launchDelay.interval }))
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
      root.refreshDesktopEntries()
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
