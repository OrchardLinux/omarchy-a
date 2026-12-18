import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "GridModel.js" as Model

// The home screen's search: pulled down from the home screen, it finds
// everything, as the launcher's search did: apps, settings pages and the
// Omarchy menu's actions, grouped by the section they come from, best first;
// before anything is typed, recent apps and files. Enter runs the best
// match; Cancel or Escape puts it away, back to the home screen.
//
// Moved from the launcher (Launcher.qml), which the home screen replaces.
Item {
  id: root

  property var shell: null
  property var appLibrary: null

  property bool opened: false
  property string query: ""
  property var recentFiles: []
  property double now: Date.now()

  readonly property var menu: {
    var loaders = root.shell ? root.shell.panelLoaders : null
    var loader = loaders ? loaders["omarchy.menu"] : null
    return loader ? loader.item : null
  }

  RecentApps { id: recentAppStamps }
  // The one store of when each app was used: the home screen's Recent page
  // reads it too, so no second one writes the same file.
  readonly property alias recentApps: recentAppStamps

  // ------------------------------------------------------------- geometry

  readonly property var layoutScreen: panel.targetScreen || panel.focusedScreen()
  readonly property real screenWidth: layoutScreen ? layoutScreen.width : 0
  readonly property real screenHeight: layoutScreen ? layoutScreen.height : 0
  readonly property bool phone: Model.isPhone(screenWidth, screenHeight)
  readonly property int columns: Model.columnsFor(screenWidth, screenHeight, phone)
  readonly property int sideMargin: Model.sideMargin(screenWidth, screenHeight, Style)
  readonly property int contentWidth: Math.max(0, screenWidth - sideMargin * 2)
  readonly property real cellWidth: contentWidth / Math.max(1, columns)
  readonly property int iconSize: Model.iconSize(screenWidth, screenHeight, Style)
  readonly property int labelLines: 2
  readonly property int cellHeight: Style.space(10) + iconSize + Style.spacing.md + Math.ceil(labelMetrics.height) * labelLines + Style.space(10)
  readonly property bool compact: screenHeight > 0 && screenHeight < 500
  // The smallest thing a finger is asked to hit (Apple's 44 × 44 points).
  readonly property int touchMin: Style.space(44)
  readonly property int searchHeight: Style.space(compact ? 36 : (phone ? 44 : 48))
  readonly property int rowHeight: Style.space(phone ? 52 : 58)
  readonly property int listColumns: phone ? 1 : 2
  // A menu surface: its text and selection are the theme's menu roles.
  readonly property color text: Commons.Color.menu.text
  readonly property color faint: Util.alpha(Commons.Color.menu.text, 0.58)
  readonly property var selectedBorderSpec: Border.surfaceSpec("menu", "selected-border", Commons.Color.menu.selectedBorder, 0)
  readonly property bool gpu: Quickshell.env("QT_QUICK_BACKEND") !== "software"

  FontMetrics {
    id: labelMetrics
    font.family: Style.font.menuFamily
    font.pixelSize: Style.font.body
  }

  // --------------------------------------------------------- menu sources

  function entry(id) {
    return root.menu && root.menu.items ? (root.menu.items[id] || null) : null
  }

  // A row under a section whose `when` hides it (Agent, without the agent
  // commands) has nothing to run, so search leaves it out.
  function ancestorsShown(e) {
    var m = root.menu
    var guards = m.whenResults
    var current = e && m.items[e.parent]
    for (var guard = 0; current && current.id !== "root" && guard < 32; guard++) {
      if (current.when && guards && guards[current.id] === false) return false
      current = m.items[current.parent]
    }
    return true
  }

  function isOff(e) {
    return !!e && !!root.menu && root.menu.disabledResults !== undefined && root.menu.isDisabled(e)
  }

  function glyphFont(e) {
    return e && e.iconFont ? e.iconFont : Style.font.menuFamily
  }

  // ----------------------------------------------------------- search data

  // What a typed search finds: matching apps for the top row, and the menu's
  // matches grouped by the section they come from, best section first.
  readonly property var search: {
    var q = root.query.trim()
    var out = { apps: [], groups: [], appBest: 0 }
    if (!q) return out
    var m = root.menu
    var appRows = root.appLibrary ? root.appLibrary.sortedEntries(q).slice(0, root.columns) : []
    out.apps = appRows.map(function(row) { return { kind: "app", app: row.entry } })
    if (appRows.length > 0) {
      var top = appRows[0].score
      // An app named exactly what was typed ("foot") is the best match there
      // is, ahead of a menu entry with that exact label (Default Terminal >
      // Foot), as the menu's own search ranks an app on an equal match.
      var name = root.appLibrary.entryName(appRows[0].entry)
      if (String(name || "").toLowerCase() === q.toLowerCase()) out.appBest = -5000
      else out.appBest = (top >= 9500 ? 5 : (top >= 7600 ? 25 : 45)) * 1000
    }
    if (m && m.items) {
      var byTop = ({})
      for (var i = 0; i < m.itemOrder.length; i++) {
        var e = m.items[m.itemOrder[i]]
        if (!e || e.id === "root" || e.kind === "app" || e.id === "apps") continue
        if (!m.matchesQuery(e, q) || !root.ancestorsShown(e)) continue
        var topId = Model.topLevelId(m.items, e.id)
        if (!topId || topId === "apps") continue
        var score = m.searchScore(e, q)
        if (!byTop[topId]) {
          byTop[topId] = { key: topId, label: m.items[topId] ? m.items[topId].label : topId, best: score, rows: [] }
          out.groups.push(byTop[topId])
        }
        byTop[topId].best = Math.min(byTop[topId].best, score)
        byTop[topId].rows.push({ kind: "menu", entry: e, score: score })
      }
      for (var k in byTop) {
        byTop[k].rows.sort(function(a, b) { return a.score - b.score })
        byTop[k].rows = byTop[k].rows.slice(0, 6)
      }
    }
    out.groups.sort(function(a, b) { return a.best - b.best })
    var start = out.apps.length
    for (var g = 0; g < out.groups.length; g++) {
      out.groups[g].start = start
      start += out.groups[g].rows.length
    }
    return out
  }

  // The search's rows in order: the apps, then each section.
  readonly property var resultRows: {
    var out = search.apps.slice()
    for (var g = 0; g < search.groups.length; g++) out = out.concat(search.groups[g].rows)
    return out
  }

  // The best match, which Enter runs: an app when it matches as well as the
  // best menu entry, else that entry.
  readonly property int topIndex: {
    if (search.apps.length === 0 || search.groups.length === 0) return 0
    return search.appBest <= search.groups[0].best ? 0 : search.apps.length
  }

  readonly property var recentAppRows: {
    var stamps = recentAppStamps.rows
    // The desktop entries arrive after startup: look again when they do.
    var entries = DesktopEntries.applications.values.length
    var out = []
    for (var i = 0; i < stamps.length && out.length < 6; i++) {
      var app = DesktopEntries.byId(stamps[i].id)
      if (!app || app.noDisplay || (root.appLibrary && root.appLibrary.isHiddenEntry(app))) continue
      out.push({ kind: "app", app: app, time: stamps[i].time })
    }
    return out
  }

  // The recents in reading order: the apps, then the files.
  readonly property var recentRows: recentAppRows.concat(recentFiles.map(function(file) { return { kind: "file", file: file } }))

  // ---------------------------------------------------------- the keyboard
  //
  // As the launcher's search had it: one focus at a time, shown only after
  // a key. zone "" (nothing focused, as on opening and after a tap),
  // "search" (the field), "body" (a result or a recent) or "cancel". Tab
  // walks every stop in reading order; arrows move in two dimensions (the
  // apps a grid, every other row one under the other); Enter or Space runs
  // what is focused, Enter in a typed search otherwise its marked best
  // match; the Menu key (Shift+F10, Ctrl+Enter) opens a focused app's menu.
  property string zone: ""
  property int cursor: 0
  property bool cursorShown: false
  readonly property var focusRing: Border.flat(Commons.Color.accent, Math.max(1, Style.focusBorderWidth))
  property var keyedItem: null
  property var keyedApp: null

  // Body rows as lists of cursor indices, so Up and Down keep the column.
  readonly property var bodyRows: {
    var rows = []
    if (root.query.trim()) {
      for (var i = 0; i < search.apps.length; i += root.columns) {
        var row = []
        for (var j = i; j < Math.min(search.apps.length, i + root.columns); j++) row.push(j)
        rows.push(row)
      }
      for (var s = search.apps.length; s < resultRows.length; s++) rows.push([s])
    } else {
      for (var r = 0; r < recentRows.length; r++) rows.push([r])
    }
    return rows
  }
  readonly property int bodyCount: root.query.trim() ? resultRows.length : recentRows.length

  // Every stop, in the order Tab visits them.
  function focusStops() {
    var out = [{ zone: "search", index: 0 }]
    for (var b = 0; b < root.bodyCount; b++) out.push({ zone: "body", index: b })
    out.push({ zone: "cancel", index: 0 })
    return out
  }

  function keyFocus(zone, index) {
    return root.cursorShown && root.zone === zone && root.cursor === index
  }

  // The best match of a typed search, marked (no ring) while the keyboard
  // is not on a result: Enter runs it.
  function topMark(index) {
    return !!root.query.trim() && root.zone !== "body" && index === root.topIndex
  }

  function focusStop(stop) {
    root.cursorShown = true
    root.zone = stop.zone
    root.cursor = stop.index
    if (stop.zone === "search") {
      if (!searchField.activeFocus) root.focusField()
    } else if (searchField.activeFocus) {
      // Off the field, the keys stay with the search, not the text.
      keyCatcher.forceActiveFocus()
    }
  }

  function tabStep(step) {
    var stops = root.focusStops()
    var at = -1
    if (root.zone !== "") {
      for (var i = 0; i < stops.length; i++)
        if (stops[i].zone === root.zone && stops[i].index === root.cursor) { at = i; break }
    }
    var next = at < 0 ? (step > 0 ? 0 : stops.length - 1) : (at + step + stops.length) % stops.length
    root.focusStop(stops[next])
  }

  // The first item of what is showing: the best match, or the first recent.
  function firstBodyStop() {
    return { zone: "body", index: root.query.trim() ? root.topIndex : 0 }
  }

  function moveCursor(dx, dy) {
    // The first arrow only shows where the keyboard is: the first item.
    if (root.zone === "" || (!root.cursorShown && root.zone !== "search")) {
      if (root.bodyCount > 0) root.focusStop(root.firstBodyStop())
      else root.focusStop({ zone: "search", index: 0 })
      return
    }
    root.cursorShown = true
    var rows = root.bodyRows
    if (root.zone === "search") {
      // Typing, the marked best match is where the keyboard is: Up and Down
      // go on from it, to the result above or below, as from a focused one.
      if (dy !== 0 && root.query.trim() && root.bodyCount > 0) {
        var mark = root.topIndex
        var markRow = -1
        for (var mr = 0; mr < rows.length; mr++) if (rows[mr].indexOf(mark) >= 0) { markRow = mr; break }
        var beyond = dy < 0 ? markRow <= 0 : markRow === rows.length - 1
        if (markRow >= 0 && beyond) {
          // Nothing above it (the field is) or below it: Down takes the
          // mark itself, Up stays in the field.
          if (dy > 0) root.focusStop({ zone: "body", index: mark })
          return
        }
        root.focusStop({ zone: "body", index: mark })
        root.moveCursor(0, dy)
        return
      }
      if (dy > 0 && root.bodyCount > 0) root.focusStop(root.firstBodyStop())
      return
    }
    if (root.zone === "cancel") {
      if (dx < 0 || dy < 0) root.focusStop({ zone: "search", index: 0 })
      else if (dy > 0 && root.bodyCount > 0) root.focusStop(root.firstBodyStop())
      return
    }
    if (rows.length === 0) {
      root.focusStop({ zone: "search", index: 0 })
      return
    }
    var rowAt = 0, colAt = 0
    for (var r = 0; r < rows.length; r++) {
      var c = rows[r].indexOf(root.cursor)
      if (c >= 0) { rowAt = r; colAt = c; break }
    }
    if (dx !== 0) {
      var last = rows[rows.length - 1]
      root.cursor = Math.max(0, Math.min(last[last.length - 1], root.cursor + dx))
    } else if (dy < 0) {
      if (rowAt === 0) {
        root.focusStop({ zone: "search", index: 0 })
        return
      }
      var up = rows[rowAt - 1]
      root.cursor = up[Math.min(colAt, up.length - 1)]
    } else if (dy > 0 && rowAt < rows.length - 1) {
      var down = rows[rowAt + 1]
      root.cursor = down[Math.min(colAt, down.length - 1)]
    }
  }

  function activateCursor() {
    if (root.zone === "" || root.zone === "search" || !root.cursorShown) {
      // Nothing chosen: only a typed search has something to run, its
      // marked best match.
      if (root.query.trim()) root.runRow(root.resultRows[root.topIndex])
      return
    }
    if (root.zone === "cancel") { root.close(); return }
    root.runRow((root.query.trim() ? root.resultRows : root.recentRows)[root.cursor])
  }

  function openKeyedMenu() {
    if (!root.cursorShown || root.zone !== "body" || !root.keyedItem || !root.keyedApp || !root.keyedItem.keyed) return
    var item = root.keyedItem
    appMenu.show(root.keyedApp, item.mapToItem(appMenu, 0, 0, item.width, item.height))
    appMenu.keys = true
    appMenu.cursor = 0
  }

  // The focused item scrolls into view in its list.
  function reveal(item) {
    var flick = root.query.trim() ? resultsFlick : recentFlick
    if (!item || !flick.visible) return
    var y = item.mapToItem(flick.contentItem, 0, 0).y
    if (y < flick.contentY) flick.contentY = Math.max(0, y)
    else if (y + item.height > flick.contentY + flick.height)
      flick.contentY = Math.min(flick.contentHeight - flick.height, y + item.height - flick.height)
  }

  // A tap: the pointer is in charge again, and the keyboard's highlight goes.
  function pointerUsed() {
    appMenu.keys = false
    root.cursorShown = false
    root.zone = searchField.activeFocus ? "search" : ""
  }

  Process {
    id: recentFilesProc
    property double lastRead: 0
    command: [Quickshell.env("OMARCHY_PATH") + "/bin/omarchy-launcher-recent-files", "6"]
    onExited: function(code) { if (code === 0) lastRead = Date.now() }
    stdout: StdioCollector {
      onStreamFinished: {
        try {
          var parsed = JSON.parse(text)
          root.recentFiles = Array.isArray(parsed) ? parsed : []
        } catch (e) {
          root.recentFiles = []
        }
      }
    }
  }

  // ------------------------------------------------------------- lifecycle

  // How far the search is in: 0 away, 1 open. A pull down on the home
  // screen drives it with the finger (follow); letting go settles it, open
  // past the pull's threshold, away below it (followEnd).
  property real progress: 0
  property bool following: false
  readonly property bool visibleNow: root.opened || root.following || root.leaving || root.progress > 0
  // The pull moves one column: the search field waits where another row of
  // icons would sit above the home screen's first row (restFieldY, which the
  // home screen sets), and comes down with them to its place below the bar.
  // The icons stay for the first half of the way and fade out by 90%; the
  // recents (hanging below the field, moving with it) come in over the last
  // stretch; the background fades in on progress².
  // Measured from below the bar, where the search's page starts.
  readonly property real fieldTop: Style.space(root.compact ? 6 : 14)
  property real restFieldY: -root.searchHeight
  // restFieldY is in the screen's coordinates; the field's place is below the bar.
  readonly property real travel: Math.max(0, Style.bar.sizeHorizontal + root.fieldTop - root.restFieldY)
  readonly property real iconsFade: Math.max(0, Math.min(1, (root.pagesProgress - 0.5) / 0.4))
  // The recents take their own time, not the finger's: they wait for the
  // transition to finish, then fade in evenly over half a second; they go
  // at once.
  readonly property bool contentDue: !root.leaving && root.opened && !root.following && root.progress >= 1
  property real contentIn: 0
  onContentDueChanged: {
    if (contentDue) {
      contentFade.stop()
      root.contentIn = 0
      contentFade.start()
    } else if (!root.leaving) {
      // Leaving, they stay and go with the rest (leaveOut resets them).
      contentFade.stop()
      root.contentIn = 0
    }
  }
  NumberAnimation {
    id: contentFade
    target: root
    property: "contentIn"
    from: 0
    to: 1
    duration: Style.duration(520)
    easing.type: Easing.InOutQuad
  }
  readonly property real fade: root.progress * root.progress
  // Closing leaves as the launcher left: fading out over 120 ms, settling
  // just over its size and 10 points down; the home screen is back in place
  // beneath it at once (pagesProgress), not travelling up.
  property real leave: 0
  property bool leaving: false
  readonly property real pagesProgress: root.leaving ? 0 : root.progress
  NumberAnimation {
    id: leaveOut
    target: root
    property: "leave"
    from: 0
    to: 1
    duration: root.gpu ? Style.duration(120) : 0
    easing.type: Easing.InCubic
    onFinished: {
      contentFade.stop()
      root.contentIn = 0
      root.progress = 0
      root.leaving = false
      root.leave = 0
      // The field lets go of the keyboard, so the next pull has no caret.
      keyCatcher.forceActiveFocus()
    }
  }

  function reset() {
    root.query = ""
    searchField.text = ""
    root.now = Date.now()
    root.zone = ""
    root.cursorShown = false
    if (Date.now() - recentFilesProc.lastRead >= 30000) recentFilesProc.running = true
  }

  function follow(amount) {
    // A drag that starts upwards pulls nothing in: the search's fullscreen
    // window must not be mapped (and its buffers allocated) for it.
    if (amount <= 0 && !root.following) return
    if (!root.following && !root.opened) root.reset()
    settle.stop()
    root.following = true
    root.progress = Math.max(0, Math.min(1, amount))
  }

  function followEnd(keep) {
    root.following = false
    if (keep) root.open()
    else root.settleTo(0)
  }

  function settleTo(target) {
    settle.stop()
    settle.to = target
    settle.start()
  }
  NumberAnimation {
    id: settle
    target: root
    property: "progress"
    duration: Style.duration(180)
    easing.type: Easing.OutCubic
  }

  // On a touch screen a pull opening the search is no one asking to type,
  // and a focused field brings up the on-screen keyboard (FilterInput's
  // rule): the field takes focus when it is tapped. Super+Space (byKey) is
  // someone at a keyboard, who types at once.
  readonly property bool touch: Quickshell.env("OMARCHY_TOUCH_MODE") === "1"
  property bool focusOnOpen: true
  function open(byKey) {
    if (!root.visibleNow) root.reset()
    root.focusOnOpen = byKey === true || !root.touch
    root.opened = true
    root.settleTo(1)
    if (panel.contentRevealed && root.focusOnOpen) root.focusField()
  }

  function close() {
    if (!root.opened) return
    // Leaving first: the recents then stay and go with the rest, rather than
    // vanishing the moment the search is no longer open.
    root.leaving = true
    root.opened = false
    appMenu.close()
    Qt.inputMethod.hide()
    settle.stop()
    leaveOut.restart()
  }

  // The field takes focus once the surface has the keyboard. Whether the
  // on-screen keyboard comes up is the keyboard service's call, not ours.
  function focusField() {
    searchField.forceActiveFocus()
  }

  function setQuery(text) {
    root.query = text
    // Typing: the keyboard goes back to the field, the best match marked.
    if (root.zone === "body") { root.zone = "search"; root.cursor = 0 }
    // Providers (fonts, languages, kernels) fill their submenus on demand;
    // a search wants them all, as the menu's own search does.
    if (text.trim() && root.menu) root.menu.loadProvidersForSearch()
  }

  // ---------------------------------------------------------------- actions

  function launch(app) {
    if (!app || !root.appLibrary) return
    root.close()
    recentAppStamps.stamp(String(app.id || ""))
    root.appLibrary.launch(app.id, root.appLibrary.entryName(app))
  }

  // An entry runs as the menu runs it; a submenu opens in Settings when
  // Settings has a page for it, in the menu otherwise.
  function runEntry(e) {
    if (!e || root.isOff(e)) return
    if (e.kind === "menu" || e.kind === "link") {
      var id = e.kind === "link" ? e.target : e.id
      root.close()
      if (root.shell && root.shell.settings && root.shell.settings.places(id)) root.shell.settings.open(id)
      else if (root.shell) root.shell.summon("omarchy.menu", JSON.stringify({ menu: id }))
      return
    }
    root.close()
    if (root.menu) {
      root.menu.runAction(e.action)
      guardRefresh.restart()
    }
  }

  function runRow(row) {
    if (!row) return
    if (row.kind === "app") root.launch(row.app)
    else if (row.kind === "menu") root.runEntry(row.entry)
    else if (row.kind === "file") {
      root.close()
      Quickshell.execDetached(["xdg-open", row.file.path])
    }
  }

  function ageText(time) {
    var a = Model.age(time, root.now)
    if (a[0] === "now") return Commons.I18n.t("launcher.justNow")
    var n = Commons.I18n.formatNumber(a[1])
    if (a[0] === "min") return Commons.I18n.tn("launcher.minutesAgo", a[1]).arg(n)
    if (a[0] === "h") return Commons.I18n.tn("launcher.hoursAgo", a[1]).arg(n)
    return Commons.I18n.tn("launcher.daysAgo", a[1]).arg(n)
  }

  // A default just picked shows its ✓ once the menu has asked again.
  Timer {
    id: guardRefresh
    interval: 600
    onTriggered: if (root.menu) root.menu.evaluateGuards()
  }

  // ----------------------------------------------------------------- window

  OverlayWindow {
    id: panel
    shown: root.visibleNow
    WlrLayershell.namespace: "omarchy-home-search"

    onContentRevealedChanged: if (contentRevealed && root.opened && root.focusOnOpen) root.focusField()

    Rectangle {
      anchors.fill: parent
      // Below the bar, which stays visible over the search as over the
      // launcher.
      anchors.topMargin: Style.bar.sizeHorizontal
      // Opaque, the theme's background: the search is a page of its own. It
      // fades in with the pull, its field coming down from above.
      color: Commons.Color.background
      opacity: root.fade * (1 - root.leave)
      // Leaving, as the launcher left: the background only fades; the
      // contents fade with it as one layer, settling just over their size
      // and 10 points down.

      Item {
        id: keyCatcher
        anchors.fill: parent
        focus: true
        Keys.onPressed: function(event) {
          if (appMenu.uninstallEntry) {
            if (appMenu.confirmKey(event)) event.accepted = true
            return
          }
          if (event.key === Qt.Key_Escape) {
            if (appMenu.open) appMenu.close()
            else root.close()
            event.accepted = true
            return
          }
          if (!root.opened) return
          var key = Util.readingKey(event)
          if (appMenu.open) {
            var count = appMenu.entries.length
            var back = event.key === Qt.Key_Up || event.key === Qt.Key_Backtab
              || (event.key === Qt.Key_Tab && (event.modifiers & Qt.ShiftModifier))
            if (event.key === Qt.Key_Down || event.key === Qt.Key_Up || event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
              // The first key only shows where the keyboard is.
              if (!appMenu.keys) appMenu.cursor = back ? count - 1 : 0
              else appMenu.cursor = (appMenu.cursor + (back ? -1 : 1) + count) % count
              appMenu.keys = true
            } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
              if (appMenu.keys) appMenu.trigger(appMenu.entries[appMenu.cursor])
            } else {
              return
            }
          } else if (event.key === Qt.Key_Menu || (event.key === Qt.Key_F10 && (event.modifiers & Qt.ShiftModifier))
                     || ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter) && (event.modifiers & Qt.ControlModifier))) {
            root.openKeyedMenu()
          } else if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
            root.tabStep(event.key === Qt.Key_Backtab || (event.modifiers & Qt.ShiftModifier) ? -1 : 1)
          } else if (key === Qt.Key_Left) {
            // In the field the caret stays at the end; Left and Right are
            // not the keyboard's to move there.
            if (root.zone === "search") return
            root.moveCursor(-1, 0)
          } else if (key === Qt.Key_Right) {
            if (root.zone === "search") return
            root.moveCursor(1, 0)
          } else if (event.key === Qt.Key_Up) {
            root.moveCursor(0, -1)
          } else if (event.key === Qt.Key_Down) {
            root.moveCursor(0, 1)
          } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
            root.activateCursor()
          } else if (event.key === Qt.Key_Space && !searchField.activeFocus && root.cursorShown && root.zone !== "") {
            // Space presses what the keyboard is on, as Enter does; in the
            // field it is text.
            root.activateCursor()
          } else if (!searchField.activeFocus && event.text && event.text.charCodeAt(0) >= 32
                     && !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))) {
            // Typing on a physical keyboard goes straight into the field.
            root.focusStop({ zone: "search", index: 0 })
            searchField.text += event.text
          } else {
            return
          }
          event.accepted = true
        }
      }

      // A tap outside the field and the results (the side margins, the gap
      // above them) closes the search; what is on top takes its own taps.
      MouseArea {
        anchors.fill: parent
        enabled: root.opened
        onClicked: root.close()
      }

      Item {
        id: body
        layer.enabled: root.leaving
        transform: [
          Scale {
            origin.x: body.width / 2
            origin.y: 0
            xScale: 1 + 0.03 * root.leave
            yScale: 1 + 0.03 * root.leave
          },
          Translate { y: -root.travel * (1 - root.progress) + Style.space(10) * root.leave }
        ]
        anchors.fill: parent
        anchors.topMargin: root.fieldTop
        anchors.leftMargin: root.sideMargin
        anchors.rightMargin: root.sideMargin

        // ----------------------------------------------------- search row
        BorderSurface {
          id: searchBox
          width: parent.width - cancelButton.width - Style.spacing.lg
          height: root.searchHeight
          radius: Style.cornerRadius
          readonly property bool themedFocus: Style.focusFillAlpha !== Style.hoverFillAlpha
            || Style.focusBorderAlpha !== Style.hoverBorderAlpha
            || Style.focusColorToken !== Style.hoverColorToken
          readonly property bool active: searchField.activeFocus
          color: active && !themedFocus ? Style.selectedFillFor(root.text, Commons.Color.accent)
            : Style.controlFill(active, false, root.text, Commons.Color.accent)
          borderSpec: Border.controlSpec(active ? (themedFocus ? "focus" : "normal") : "normal", root.text, Commons.Color.accent)

          // The whole box is the field's target, not only its text line.
          MouseArea {
            anchors.fill: parent
            anchors.topMargin: -Math.max(0, (root.touchMin - parent.height) / 2)
            anchors.bottomMargin: -Math.max(0, (root.touchMin - parent.height) / 2)
            cursorShape: Qt.IBeamCursor
            onClicked: root.focusField()
          }

          Text {
            id: searchGlyph
            anchors.left: parent.left
            anchors.leftMargin: Style.space(16)
            anchors.verticalCenter: parent.verticalCenter
            text: ""
            color: root.faint
            font.family: Style.font.menuFamily
            font.pixelSize: Style.font.title
          }

          FilterInput {
            id: searchField
            focus: false
            anchors.left: searchGlyph.right
            anchors.leftMargin: Style.space(12)
            anchors.right: parent.right
            anchors.rightMargin: Style.space(16)
            anchors.verticalCenter: parent.verticalCenter
            keyHandler: keyCatcher
            color: root.text
            font.family: Style.font.menuFamily
            font.pixelSize: Style.font.heading
            onTextChanged: if (text !== root.query) root.setQuery(text)
            // A tap into the field: the keys type there, the keyboard's
            // highlight goes (a key into it has set zone first).
            onActiveFocusChanged: if (searchField.activeFocus && root.zone !== "search") root.pointerUsed()
          }

          // The caret, in the theme's accent, follows the text.
          Rectangle {
            id: caret
            // Only once the search is open: not while it is pulled in.
            visible: searchField.activeFocus && (root.opened || root.leaving) && !root.following
            x: searchField.text === "" ? searchField.x - width - Style.space(3)
              : searchField.x + Math.min(searchField.contentWidth, searchField.width) + Style.space(1)
            anchors.verticalCenter: searchField.verticalCenter
            width: Math.max(2, Style.space(2))
            height: Math.round(searchField.font.pixelSize * 1.25)
            color: Commons.Color.accent
            SequentialAnimation on opacity {
              running: caret.visible
              loops: Animation.Infinite
              alwaysRunToEnd: false
              NumberAnimation { to: 1; duration: 0 }
              PauseAnimation { duration: 530 }
              NumberAnimation { to: 0; duration: 0 }
              PauseAnimation { duration: 530 }
            }
          }

          Text {
            anchors.fill: searchField
            visible: searchField.text === ""
            textFormat: Text.PlainText
            text: root.phone ? Commons.I18n.t("launcher.searchShort") : Commons.I18n.t("launcher.search")
            color: root.faint
            font: searchField.font
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
          }
        }

        // Cancel puts the search away, back to the home screen.
        Button {
          id: cancelButton
          anchors.right: parent.right
          y: (root.searchHeight - height) / 2
          height: Math.max(root.touchMin, root.searchHeight)
          text: Commons.I18n.t("common.cancel")
          selected: root.keyFocus("cancel", 0)
          foreground: Commons.Color.accent
          fontFamily: Style.font.menuFamily
          fontSize: Style.font.subtitle
          onClicked: root.close()
        }

        Item {
          id: content
          // The recents and results come in once the icons have gone.
          opacity: root.contentIn
          anchors.top: searchBox.bottom
          anchors.topMargin: Style.space(root.phone ? 14 : 20)
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.bottom: parent.bottom

          // Nothing typed yet: recent apps and recent files, side by side on
          // an iPad, one under the other on a phone.
          Flickable {
            id: recentFlick
            anchors.fill: parent
            visible: !root.query.trim()
            contentHeight: Math.max(recentGrid.height, height)
            boundsBehavior: Flickable.StopAtBounds
            clip: true

            // A tap beside the recents or below them closes the search.
            MouseArea {
              z: -1
              width: recentFlick.width
              height: recentFlick.contentHeight
              onClicked: root.close()
            }

            Grid {
              id: recentGrid
              width: parent.width
              columns: root.listColumns
              columnSpacing: Style.space(32)
              rowSpacing: Style.space(16)

              Repeater {
                model: 2
                Column {
                  id: recentColumn
                  required property int index
                  width: root.phone ? content.width : (content.width - Style.space(32)) / 2
                  readonly property var rows: index === 0 ? root.recentAppRows
                    : root.recentFiles.map(function(file) { return { kind: "file", file: file } })

                  Heading {
                    // A title only tells sections apart: none for one alone.
                    visible: recentColumn.rows.length > 0 && root.recentAppRows.length > 0 && root.recentFiles.length > 0
                    text: recentColumn.index === 0 ? Commons.I18n.t("launcher.recentApps") : Commons.I18n.t("launcher.recentFiles")
                  }
                  Repeater {
                    model: recentFlick.visible ? recentColumn.rows : []
                    ResultRow {
                      required property var modelData
                      required property int index
                      width: recentColumn.width
                      row: modelData
                      cursorIndex: (recentColumn.index === 0 ? 0 : root.recentAppRows.length) + index
                    }
                  }
                }
              }
            }
          }

          // Search results: matching apps across the top, then the menu's
          // matches in sections below.
          Flickable {
            id: resultsFlick
            anchors.fill: parent
            visible: !!root.query.trim()
            contentHeight: Math.max(resultsColumn.height, height)
            boundsBehavior: Flickable.StopAtBounds
            clip: true

            // A tap beside the results or below them closes the search.
            MouseArea {
              z: -1
              width: resultsFlick.width
              height: resultsFlick.contentHeight
              onClicked: root.close()
            }

            Column {
              id: resultsColumn
              width: resultsFlick.width
              spacing: Style.space(16)

              Column {
                visible: root.search.apps.length > 0
                width: parent.width

                Heading {
                  visible: root.search.groups.length > 0
                  text: root.entry("apps") ? root.entry("apps").label : ""
                }

                Grid {
                  columns: root.columns
                  Repeater {
                    model: root.search.apps
                    AppTile {
                      required property var modelData
                      required property int index
                      width: root.cellWidth
                      height: root.cellHeight
                      app: modelData.app
                      cursorIndex: index
                    }
                  }
                }
              }

              Grid {
                width: parent.width
                columns: root.listColumns
                columnSpacing: Style.space(32)
                rowSpacing: Style.space(16)

                Repeater {
                  model: root.search.groups
                  Column {
                    id: resultGroup
                    required property var modelData
                    width: root.phone ? resultsColumn.width : (resultsColumn.width - Style.space(32)) / 2

                    Heading {
                      visible: root.search.groups.length + (root.search.apps.length > 0 ? 1 : 0) > 1
                      text: resultGroup.modelData.label
                    }
                    Repeater {
                      model: resultGroup.modelData.rows
                      ResultRow {
                        required property var modelData
                        required property int index
                        width: resultGroup.width
                        row: modelData
                        cursorIndex: resultGroup.modelData.start + index
                      }
                    }
                  }
                }
              }
            }

            Text {
              visible: root.resultRows.length === 0
              anchors.horizontalCenter: parent.horizontalCenter
              y: Style.space(40)
              textFormat: Text.PlainText
              text: Commons.I18n.t("launcher.noResults").arg(root.query.trim())
              color: root.faint
              font.family: Style.font.menuFamily
              font.pixelSize: Style.font.title
            }
          }
        }
      }

      // An app's long-press menu, over the search.
      AppMenu {
        id: appMenu
        anchors.fill: parent
        z: 100
        shell: root.shell
        appLibrary: root.appLibrary
        scrim: true
        below: true
        onConfirmClosed: keyCatcher.forceActiveFocus()
        onAboutToUninstall: function(app) { recentAppStamps.forget(String(app.id || "")) }
      }
    }
  }

  // --------------------------------------------------------------- pieces

  component Heading: PanelSectionHeader {
    width: parent ? parent.width : 0
    foreground: root.text
    fontFamily: Style.font.menuFamily
    bottomPadding: Style.spacing.lg
    // The groups read as small capitals.
    font.capitalization: Font.AllUppercase
    font.letterSpacing: Style.space(1.5)
  }

  // An app among the results: tap to open, long-press for its menu. The best
  // match is marked, as Enter runs it.
  component AppTile: Item {
    id: cell
    property var app: null
    property int cursorIndex: -1
    readonly property bool keyed: root.keyFocus("body", cursorIndex)
    readonly property bool best: keyed || root.topMark(cursorIndex)
    onKeyedChanged: if (keyed) { root.keyedItem = cell; root.keyedApp = cell.app; root.reveal(cell) }

    BorderSurface {
      anchors.fill: parent
      anchors.margins: Style.space(4)
      radius: Style.cornerRadius
      color: cellMouse.pressed ? Style.pressedFillFor(root.text, Commons.Color.accent)
        : (cell.best ? Commons.Color.menu.selectedBackground : "transparent")
      borderSpec: cell.keyed ? root.focusRing : Border.none()
    }

    AppIconImage {
      id: appIcon
      scale: cellMouse.pressed ? 0.92 : 1
      anchors.horizontalCenter: parent.horizontalCenter
      y: Style.space(10)
      width: root.iconSize
      height: root.iconSize
      outputScale: root.layoutScreen ? root.layoutScreen.devicePixelRatio : 1
      source: cell.app && root.appLibrary ? root.appLibrary.rasterSource(cell.app.icon, pixelSize) : ""
      asynchronous: false
    }

    Text {
      anchors.top: appIcon.bottom
      anchors.topMargin: Style.spacing.md
      anchors.horizontalCenter: parent.horizontalCenter
      width: parent.width - Style.space(8)
      textFormat: Text.PlainText
      text: cell.app && root.appLibrary ? root.appLibrary.entryName(cell.app) : ""
      color: cell.best ? Commons.Color.menu.selectedText : root.text
      font.family: Style.font.menuFamily
      font.pixelSize: Style.font.body
      horizontalAlignment: Text.AlignHCenter
      wrapMode: Text.Wrap
      maximumLineCount: root.labelLines
      elide: Text.ElideRight
    }

    MouseArea {
      id: cellMouse
      anchors.fill: parent
      cursorShape: Qt.PointingHandCursor
      acceptedButtons: Qt.LeftButton | Qt.RightButton
      onPressAndHold: if (cell.app) appMenu.show(cell.app, cell.mapToItem(appMenu, 0, 0, cell.width, cell.height))
      onClicked: function(event) {
        if (event.button === Qt.RightButton) {
          if (cell.app) appMenu.show(cell.app, cell.mapToItem(appMenu, 0, 0, cell.width, cell.height))
          return
        }
        root.launch(cell.app)
      }
    }
  }

  // One search or recents row: an app, a menu entry with its path, a file.
  // The best match is marked as the Omarchy menu marks its selected row.
  component ResultRow: BorderSurface {
    id: resultRow
    property var row: null
    property int cursorIndex: -1
    // The keyboard's row is ringed; the best match of a typed search is
    // marked while the keyboard is not on a result, as Enter runs it.
    readonly property bool keyed: root.keyFocus("body", cursorIndex)
    readonly property bool best: keyed || root.topMark(cursorIndex)
    onKeyedChanged: if (keyed) {
      root.keyedItem = resultRow
      root.keyedApp = row && row.kind === "app" ? row.app : null
      root.reveal(resultRow)
    }
    readonly property var menuEntry: row && row.kind === "menu" ? row.entry : null
    readonly property var app: row && row.kind === "app" ? row.app
      : (row && row.kind === "file" && row.file.app ? DesktopEntries.byId(String(row.file.app).replace(/\.desktop$/, "")) : null)
    readonly property bool off: !!menuEntry && root.isOff(menuEntry)

    height: root.rowHeight
    radius: Style.cornerRadius
    color: rowMouse.pressed ? Style.pressedFillFor(root.text, Commons.Color.accent)
      : best ? Commons.Color.menu.selectedBackground : "transparent"
    borderSpec: keyed ? root.focusRing : (best ? root.selectedBorderSpec : Border.none())
    opacity: off ? 0.45 : 1

    Rectangle {
      id: rowIcon
      x: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
      width: Style.space(36)
      height: Style.space(36)
      radius: Style.cornerRadius
      color: resultRow.menuEntry ? Style.selectedAccentFill : "transparent"
      Text {
        visible: !!resultRow.menuEntry
        anchors.centerIn: parent
        text: resultRow.menuEntry ? resultRow.menuEntry.icon : ""
        color: Commons.Color.accent
        font.family: root.glyphFont(resultRow.menuEntry)
        font.pixelSize: Style.font.heading
      }
      AppIconImage {
        visible: !resultRow.menuEntry
        anchors.fill: parent
        outputScale: root.layoutScreen ? root.layoutScreen.devicePixelRatio : 1
        source: resultRow.menuEntry || !root.appLibrary ? ""
          : (resultRow.app ? root.appLibrary.rasterSource(resultRow.app.icon, pixelSize) : Quickshell.iconPath("text-x-generic", true))
      }
    }

    Column {
      anchors.left: rowIcon.right
      anchors.leftMargin: Style.space(14)
      anchors.right: parent.right
      anchors.rightMargin: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
      spacing: Style.space(3)

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: {
          var r = resultRow.row
          if (!r) return ""
          if (r.kind === "menu") return root.menu ? root.menu.labelFor(r.entry) : r.entry.label
          if (r.kind === "app") return root.appLibrary ? root.appLibrary.entryName(r.app) : ""
          return r.file.name
        }
        color: resultRow.best ? Commons.Color.menu.selectedText : root.text
        font.family: Style.font.menuFamily
        font.pixelSize: Style.font.subtitle
        font.bold: resultRow.best
        elide: Text.ElideRight
      }
      Text {
        width: parent.width
        textFormat: Text.PlainText
        visible: text !== ""
        text: {
          var r = resultRow.row
          if (!r) return ""
          if (r.kind === "menu") return root.menu ? root.menu.pathFor(r.entry.id) : ""
          if (r.kind === "file") return r.file.folder
          return r.time ? root.ageText(r.time) : ""
        }
        color: root.faint
        font.family: Style.font.menuFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideMiddle
      }
    }

    MouseArea {
      id: rowMouse
      anchors.fill: parent
      cursorShape: resultRow.off ? Qt.ArrowCursor : Qt.PointingHandCursor
      acceptedButtons: Qt.LeftButton | Qt.RightButton
      onPressAndHold: if (resultRow.row && resultRow.row.kind === "app")
        appMenu.show(resultRow.row.app, resultRow.mapToItem(appMenu, 0, 0, resultRow.width, resultRow.height))
      onClicked: function(event) {
        if (event.button === Qt.RightButton) {
          if (resultRow.row && resultRow.row.kind === "app")
            appMenu.show(resultRow.row.app, resultRow.mapToItem(appMenu, 0, 0, resultRow.width, resultRow.height))
          return
        }
        root.runRow(resultRow.row)
      }
    }
  }
}
