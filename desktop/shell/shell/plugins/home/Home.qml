import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import "HomeModel.js" as HomeModel
import "GridModel.js" as LauncherModel

// A phone's home screen: the page behind the apps where they are found and
// started. The home page is Recent, the apps used last, over the wallpaper
// with a dock of a few apps; swiping left reaches pages of app icons, swiping
// right reaches Today. Until an app has been used there is no Recent, and
// the first app page is the home page. The dock
// stays put across pages and dots above it show the page. Drawn on the
// Bottom layer just above the wallpaper, so app windows cover it.
//
// It shows on every touch screen, phone or tablet (HomeModel.shownOn, where
// the reason is written); elsewhere this service draws nothing.
//
// One full-screen surface, so a swipe can start anywhere and pages follow the
// finger. It costs ~20-40 MB on a 1 GB phone; creating it on demand instead
// would take ~0.7 s per swipe there.
//
// The `home:` subtree of shell.json (optional):
//   "home": { "dock": ["firefox", "foot", "folio", "org.omarchy.settings"],
//             "pages": [["omacalc", "omactivity"], [...]],
//             "start": "recent" }
// Without "pages", every app the launcher shows and the dock does not is laid
// out by name across as many pages as it takes. "start" is where Home lands:
// "recent" (the default) or "apps", the first app page, Recent still shown.
Item {
  id: root

  property var shell: null
  property var manifest: null

  readonly property bool touchMode: Quickshell.env("OMARCHY_TOUCH_MODE") === "1"
  readonly property var screens: {
    var out = []
    var all = Quickshell.screens
    for (var i = 0; i < all.length; i++)
      if (HomeModel.shownOn(root.touchMode, all[i].width, all[i].height)) out.push(all[i])
    return out
  }
  // Whether a home screen shows anywhere: the Home button goes home only then.
  readonly property bool active: root.screens.length > 0

  readonly property var appLibrary: shell ? shell.appLibrary : null
  // A light theme (a light background): the labels take its text colour.
  readonly property bool lightTheme: {
    var c = Commons.Color.background
    return 0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b > 0.5
  }
  readonly property var config: HomeModel.homeConfig(shell ? shell.shellConfig : null, shell ? shell.defaultsConfig : null)

  // The grid is the launcher's: its columns, side margin and icon size for
  // each screen (LauncherModel), so both lay apps out alike. The dock takes
  // one row of the phone's or tablet's columns.
  readonly property int rowSpacing: Style.space(18)
  readonly property int pageTopMargin: Style.space(20)
  function columnsOn(screen) {
    return screen ? LauncherModel.columnsFor(screen.width, screen.height, LauncherModel.isPhone(screen.width, screen.height)) : 4
  }
  function iconSizeOn(screen) {
    return screen ? LauncherModel.iconSize(screen.width, screen.height, Style) : Style.space(56)
  }
  // The dock holds five apps on a phone, spread across it; on a tablet its
  // places are as close as an iPad's (an icon and half an icon apart), and
  // it holds as many as fit across the screen.
  function dockSlotOn(screen) { return Math.round(root.iconSizeOn(screen) * 1.5) }
  function dockPlacesOn(screen) {
    if (!screen || LauncherModel.isPhone(screen.width, screen.height)) return 5
    return Math.max(5, Math.floor((Math.min(screen.width, screen.height) - 28) / root.dockSlotOn(screen)))
  }
  readonly property int dockColumns: {
    var most = 5
    for (var i = 0; i < root.screens.length; i++) most = Math.max(most, root.dockPlacesOn(root.screens[i]))
    return most
  }

  readonly property var dockIds: HomeModel.dockIds(root.config, root.dockColumns)
  readonly property var dockEntries: entriesFor(root.dockIds)

  // The dock as the app menu edits it: Keep in Dock adds an app at the end,
  // Remove from Dock takes it out (omarchy-home-dock writes home.dock).
  QtObject {
    id: homeDock
    function isPinned(id) { return root.dockIds.indexOf(HomeModel.normalizeId(id)) >= 0 }
    // A full dock takes no more.
    function canAdd() { return root.dockIds.length < root.dockColumns }
    function setPinned(id, pinned) {
      var key = HomeModel.normalizeId(id)
      var ids = root.dockIds.filter(function(other) { return other !== key })
      if (pinned) ids.push(key)
      Quickshell.execDetached(["omarchy-home-dock"].concat(ids))
    }
  }
  readonly property var pageIds: HomeModel.pageIds(root.config)

  // Today's cards: Agents, Weather and the calendar unless home.today says
  // otherwise, each while its plugin is on (not in disabledPlugins).
  readonly property var todayIds: {
    var registry = root.shell ? root.shell.pluginRegistry : null
    if (!registry) return []
    return HomeModel.todayIds(root.config).filter(function(id) { return registry.isEnabled(id) })
  }
  readonly property bool hasToday: todayIds.length > 0

  // Recent: the apps used last, newest first, from the store the search's
  // Recent apps read (RecentApps.qml); an app no longer installed, or one the
  // launcher hides, is left out. Dock apps are not: it shows what was used.
  readonly property var recentIds: {
    var revision = DesktopEntries.applications.values.length
    return HomeModel.recentIds(search.recentApps.rows, function(id) {
      var app = DesktopEntries.byId(id)
      return !!app && !app.noDisplay && !(root.appLibrary && root.appLibrary.isHiddenEntry(app))
    })
  }
  readonly property bool hasRecent: recentIds.length > 0
  readonly property int recentIndex: HomeModel.recentIndex(root.hasToday, root.hasRecent)
  readonly property int firstAppIndex: HomeModel.firstAppIndex(root.hasToday, root.hasRecent)
  readonly property int homeIndex: HomeModel.homeIndex(root.hasToday, root.hasRecent, HomeModel.startPage(root.config))
  // No app window in front of the home screen: Home put them away, or there
  // are none. Recent holds its order only while it can be seen.
  readonly property bool uncovered: !ToplevelManager.toplevels.values.some(function(window) { return !window.minimized })

  // Remove from Recent, in the app menu of Recent's icons.
  QtObject {
    id: homeRecent
    function forget(id) {
      var key = HomeModel.normalizeId(id)
      search.recentApps.forget(String(id))
      search.recentApps.forget(key)
      search.recentApps.forget(key + ".desktop")
    }
  }

  function entriesFor(ids) {
    var revision = DesktopEntries.applications.values.length
    var out = []
    for (var i = 0; i < ids.length; i++) {
      var entry = DesktopEntries.byId(ids[i])
      if (entry) out.push(entry)
    }
    return out
  }

  // Every app the launcher would show, by name, without the dock's.
  readonly property var looseEntries: {
    var revision = DesktopEntries.applications.values.length
    if (!root.appLibrary) return []
    var inDock = ({})
    for (var d = 0; d < root.dockEntries.length; d++) inDock[root.dockEntries[d].id] = true
    var rows = root.appLibrary.sortedEntries("")
    var out = []
    for (var i = 0; i < rows.length; i++)
      if (!inDock[rows[i].entry.id]) out.push(rows[i].entry)
    return out
  }

  // ---------------------------------------------------------------- Today
  // The page left of the home page, as a phone's Today view: built-in panels
  // (Agents, Weather, the calendar), live. Each is hosted the way the control
  // center hosts its modules' pages: an instance of the panel's Panel.qml
  // whose bar is this stand-in, its popup never shown, its pageContent (the
  // popup's content, or a card the panel draws for a narrow page) shown on
  // the page as a card. Nothing is copied, so each follows the panel's own
  // changes.
  // Loaded with the home screen and kept, its data live: the first swipe to
  // Today shows finished cards at once, instead of building them under the
  // finger and growing them when their data arrives.
  property bool todayShown: false
  readonly property bool todayLoaded: root.hasToday && root.active

  // The panel beside the plugin's manifest, as the bar's widget loads it.
  function todayPanelUrl(id) {
    var registry = root.shell ? root.shell.pluginRegistry : null
    var manifest = registry && registry.installedPlugins ? registry.installedPlugins[id] : null
    var url = manifest ? String(registry.entryPointUrl(manifest, "barWidget") || "") : ""
    return url ? url.replace(/[^/]*$/, "Panel.qml") : ""
  }

  // Each loaded panel's content, by plugin id.
  property var todayContents: ({})
  function setTodayContent(id, content) {
    var next = ({})
    for (var key in root.todayContents) if (key !== id) next[key] = root.todayContents[key]
    if (content) next[id] = content
    root.todayContents = next
  }

  // What a hosted panel asks of a bar, as the control center's page host
  // has it: colours and font, and inert stand-ins for its bar button and popup.
  QtObject {
    id: todayHost
    readonly property color foreground: Commons.Color.foreground
    readonly property color background: Commons.Color.popups.background
    readonly property color barForeground: Commons.Color.foreground
    readonly property color urgent: Commons.Color.urgent
    readonly property string fontFamily: Style.font.family
    readonly property var shell: root.shell
    readonly property string position: "top"
    readonly property bool vertical: false
    readonly property int barSize: Style.bar.sizeHorizontal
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
    // The page is the panel's place: opening or closing it keeps it there.
    function showPage(panel) {}
    function leavePage(panel) {}
    readonly property real pageRoom: 560
    // Shown by a swipe, not asked for: a panel keeps what it refreshes light.
    readonly property bool passedBy: true
  }

  Item {
    visible: false
    Repeater {
      model: root.todayLoaded ? root.todayIds : []
      delegate: Loader {
        id: todayPanel
        required property string modelData
        Component.onCompleted: {
          var url = root.todayPanelUrl(modelData)
          if (url) setSource(url, { host: todayHost, bar: todayHost, moduleName: modelData })
        }
        onLoaded: {
          item.hostShown = Qt.binding(function() { return root.todayShown && !SessionStatus.screenLocked })
          root.setTodayContent(modelData, item.pageContent || null)
        }
        onStatusChanged: if (status === Loader.Error) console.warn("home: the " + modelData + " panel did not load")
        Component.onDestruction: root.setTodayContent(modelData, null)
      }
    }
  }

  // ------------------------------------------------------------- actions

  // Search: pulled down from the home screen (Search.qml), on its own
  // surface above it, which takes the keyboard.
  Search {
    id: search
    shell: root.shell
    appLibrary: root.appLibrary
  }

  function openWallpapers() {
    var background = root.shell ? root.shell.firstPartyServiceFor("omarchy.background") : null
    if (background && typeof background.openSelector === "function") background.openSelector()
  }

  // Home, as on a phone: whatever is over the home screen goes away. The
  // launcher, settings, the centers, a bar popup and summoned overlays close,
  // and every app window is minimised: the apps keep running, and their icon
  // (or the overview) brings them back. Each home screen returns to its home
  // page. "inactive" where no home screen shows, and nothing is touched.
  signal homeRequested()
  function goHome() {
    if (!root.active) return "inactive"
    var s = root.shell
    if (s) {
      if (s.settings && typeof s.settings.close === "function") s.settings.close()
      if (s.controlCenter && s.controlCenter.opened) s.controlCenter.close()
      if (s.notificationCenter && s.notificationCenter.opened) s.notificationCenter.close()
      var bar = s.bar
      if (bar && bar.activePopout && typeof bar.activePopout.close === "function") bar.activePopout.close()
      var open = Object.keys(s.openPanelIds || {})
      for (var p = 0; p < open.length; p++) s.hide(open[p])
    }
    // The windows go as with Home: through the overview, out of the way.
    Quickshell.execDetached(["labwc", "--home"])
    root.homeRequested()
    return "ok"
  }

  // What Power held offers (PowerMenu.qml).
  PowerMenu { id: powerSheet }

  ShellIpc {
    target: "omarchy.home"
    function goHome(): string { return root.goHome() }
    // Home pressed: from Today or a later page to the home page. With a
    // window in front Home only sends that away, and the page stays the one
    // the app was opened from.
    function homePage(): string {
      if (!root.active) return "inactive"
      if (ToplevelManager.toplevels.values.some(function(window) { return !window.minimized })) return "window"
      root.homeRequested()
      return "ok"
    }
    function active(): string { return root.active ? "true" : "false" }
    function powerMenu(): string { powerSheet.toggle(); return "ok" }
    function closeSearch(): string { search.close(); return "ok" }
    // Super+Space: the search, over the home screen (the windows go first).
    function toggleSearch(): string {
      if (!root.active) return "inactive"
      if (search.opened) { search.close(); return "ok" }
      Quickshell.execDetached(["labwc", "--home"])
      search.open(true)
      return "ok"
    }
  }

  // An app that already has a window is brought back to it, not started
  // again: the window whose app id is the entry's id or its StartupWMClass.
  function windowFor(entry) {
    var ids = [HomeModel.normalizeId(entry.id), String(entry.startupClass || "")]
      .filter(function(id) { return id }).map(function(id) { return id.toLowerCase() })
    var windows = ToplevelManager.toplevels.values
    for (var i = windows.length - 1; i >= 0; i--)
      if (ids.indexOf(String(windows[i].appId || "").toLowerCase()) >= 0) return windows[i]
    return null
  }

  function launch(entry) {
    if (!entry) return
    var open = root.windowFor(entry)
    if (open) {
      // labwc's activate alone leaves a minimised window minimised.
      open.minimized = false
      open.activate()
      return
    }
    if (root.appLibrary) root.appLibrary.launch(entry.id, entry.name)
  }

  function iconFor(entry) {
    var icon = entry ? entry.icon : ""
    return root.appLibrary ? root.appLibrary.iconSource(icon) : Quickshell.iconPath(String(icon || "application-x-executable"), true)
  }

  // ----------------------------------------------------------------- window

  readonly property var windows: homes.instances

  Variants {
    id: homes
    model: root.screens

    PanelWindow {
      id: home
      required property var modelData
      // Home is not seen before the start lock holds (Commons/Startup.qml).
      visible: !Startup.desktopHeld && !remaking

      readonly property int columns: root.columnsOn(modelData)
      readonly property bool phone: LauncherModel.isPhone(modelData.width, modelData.height)
      readonly property int iconSize: root.iconSizeOn(modelData)
      readonly property int sideMargin: LauncherModel.sideMargin(modelData.width, modelData.height, Style)
      readonly property real cellWidth: Math.floor((width - 2 * sideMargin) / columns)
      readonly property int cellHeight: iconSize + Style.space(34)
      // Where the search field waits: centred in the row above the first row
      // of icons (Search.qml pulls it down from there with them).
      readonly property real searchRestY: topInset + root.pageTopMargin - (cellHeight + root.rowSpacing) + (cellHeight - search.searchHeight) / 2
      onSearchRestYChanged: search.restFieldY = searchRestY
      Component.onCompleted: search.restFieldY = searchRestY
      // The pages run to the bottom edge, so Today's cards can scroll the
      // whole height; app icons keep to the room above the dots and dock.
      readonly property real appAreaHeight: Math.max(0, dots.y - pages.y)
      // 1 on Today, 0 a page away: the dock and dots fade out as Today
      // comes in, as they are no use there.
      readonly property real todayAmount: root.hasToday && pages.width > 0
        ? Math.max(0, Math.min(1, 1 - (pages.contentX - pages.originX) / pages.width)) : 0
      // The dock and dots fade with the swipe itself; Today's cards fade in
      // the middle of it, fully in by two thirds of the way.
      readonly property real todayFade: Math.max(0, Math.min(1, (todayAmount - 0.33) / 0.34))
      readonly property int perPage: HomeModel.rowsFor(home.appAreaHeight, home.cellHeight, root.rowSpacing, root.pageTopMargin) * home.columns
      // Recent: the app pages' grid under its title, as many rows as fit.
      readonly property int recentTitleHeight: Math.max(12, Style.font.body) + Style.space(12)
      readonly property int recentPerPage: HomeModel.rowsFor(home.appAreaHeight, home.cellHeight, root.rowSpacing, root.pageTopMargin + home.recentTitleHeight) * home.columns
      // Recent's order as it was taken: while the page can be seen it stays
      // put, even as an app started from it moves to the front of the store
      // (one removed or uninstalled still leaves). Taken again as the page
      // comes into view and when Home is pressed; out of view it follows.
      property var recentHeld: []
      readonly property var recentShown: HomeModel.heldOrder(home.recentHeld, root.recentIds)
      readonly property var recentEntries: root.entriesFor(home.recentShown.slice(0, home.recentPerPage))
      readonly property bool recentInView: pages.currentIndex === root.recentIndex && root.uncovered
      function takeRecent() { home.recentHeld = root.recentIds.slice() }
      onRecentInViewChanged: home.takeRecent()
      Connections {
        target: root
        function onRecentIdsChanged() { if (!home.recentInView || home.recentShown.length === 0) home.takeRecent() }
        function onHomeRequested() { home.takeRecent() }
        // Recent came or went (the first app used, the last one removed):
        // the pages were counted again, which puts the view on the first.
        function onHasRecentChanged() { Qt.callLater(pages.goHome) }
      }
      // The app pages: the user's, or every loose app cut to size.
      readonly property var appPages: {
        if (root.pageIds) {
          var out = []
          for (var p = 0; p < root.pageIds.length; p++) out.push(root.entriesFor(root.pageIds[p]).slice(0, home.perPage))
          return out
        }
        return HomeModel.paginate(root.looseEntries, home.perPage)
      }

      screen: modelData
      // Opaque with the wallpaper in it, so the compositor copies it instead
      // of blending it. A window keeps the kind it was made with, so it is
      // made again when a video wallpaper comes or goes.
      readonly property bool opaque: wallpaperSlot.filled
      property bool remaking: false
      color: opaque ? "black" : "transparent"
      onOpaqueChanged: if (!Startup.desktopHeld) Qt.callLater(remake)
      function remake() {
        remaking = true
        // The new window starts without a size, which drops the page.
        pages.startedHome = false
        pages.userOnToday = false
        Qt.callLater(function() { home.remaking = false })
      }
      anchors { top: true; bottom: true; left: true; right: true }
      // Ignores every exclusive zone and leaves room for the (top) bar itself:
      // respecting zones also obeyed the on-screen keyboard's, so the dock
      // jumped up with it and the full-screen surface was resized each time.
      exclusionMode: ExclusionMode.Ignore
      readonly property real topInset: {
        var bar = root.shell ? root.shell.bar : null
        if (!bar) return Style.bar.sizeHorizontal
        if (bar.barHidden) return 0
        var size = typeof bar.barSizeFor === "function" ? bar.barSizeFor(modelData.name) : 0
        return size > 0 ? size : bar.barSize
      }
      WlrLayershell.namespace: "omarchy-home"
      // With the wallpaper in it, this is the background layer: Labwc's covers
      // (the start, a turned screen) wait for that one to be drawn. Without it
      // (a video wallpaper) it stays above the layer that has the wallpaper.
      WlrLayershell.layer: opaque ? WlrLayer.Background : WlrLayer.Bottom
      // Today's cards have text fields (an agent's name, a sign-in code), and
      // a field gets no typing unless the surface has the keyboard. Only
      // Exclusive gives it: labwc moves focus to a layer surface on a pointer
      // press, not on a touch. Nothing else can take the keyboard from an
      // Exclusive surface, so it is held only while a field on Today has
      // focus and no window is in front of the home screen.
      readonly property Item focusItem: pages.Window.activeFocusItem
      readonly property bool typing: root.hasToday && pages.currentIndex === 0
        && !!focusItem && focusItem.cursorPosition !== undefined && !focusItem.readOnly
        && !ToplevelManager.toplevels.values.some(function(window) { return !window.minimized })
      WlrLayershell.keyboardFocus: typing ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

      // The background service draws the wallpaper in here (Background.qml).
      readonly property alias wallpaperSlot: wallpaperSlot
      Item {
        id: wallpaperSlot
        // Set by the background service. Not read from the children: they
        // count as hidden while the window is made again.
        property bool filled: false
        anchors.fill: parent
        z: -1
      }

      // A pull down on the home screen opens search: the pages follow the
      // finger down, and letting go far enough opens it; less, and they
      // spring back. Not on Today, where a pull scrolls its cards.
      property real pull: 0
      // One gesture per drag: a diagonal drag opened search and also turned
      // the page under it. The one that starts first has the finger: while
      // the pages move, no pull; a pull holds the pages on their page.
      DragHandler {
        id: pullDown
        enabled: !(root.hasToday && pages.currentIndex === 0) && !appMenu.open && dock.dragId === ""
                 && (active || (!pages.dragging && !pages.flicking))
        target: null
        xAxis.enabled: false
        // Higher threshold than Flickable horizontal swipe so diagonal thumb
        // arcs switch pages instead of locking interactive via pullDown.
        dragThreshold: Style.space(18)
        // The column follows the finger one to one: fully in when the field
        // has come all the way down.
        readonly property real full: Math.max(Style.space(80), search.travel)
        onTranslationChanged: if (active) {
          var nextPull = Math.max(0, translation.y - dragThreshold)
          if (nextPull > 0 && home.pull === 0) {
            pages.positionViewAtIndex(pages.currentIndex, ListView.Beginning)
          }
          home.pull = nextPull
          search.follow(home.pull / full)
        }
        onActiveChanged: {
          if (active) return
          if (home.pull > 0) search.followEnd(home.pull > full * 0.4)
          home.pull = 0
        }
      }

      ListView {
        id: pages
        // The pages go with the search, not the finger: down and fading as
        // it comes in, staying behind it while it is open, back as it goes.
        transform: Translate { y: search.pagesProgress * search.travel }
        opacity: 1 - search.iconsFade
        anchors.top: parent.top
        anchors.topMargin: home.topInset
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        orientation: ListView.Horizontal
        // Today's cards come in above the fading dock and dots; on the app
        // pages the dock stays on top, where it is tapped.
        z: home.todayAmount > 0 ? 1 : 0
        // A finger that opened an app's menu moves within the menu, not the pages.
        interactive: !appMenu.open && dock.dragId === "" && !(pullDown.active && home.pull > 0)
        snapMode: ListView.SnapOneItem
        highlightRangeMode: ListView.StrictlyEnforceRange
        boundsBehavior: Flickable.StopAtBounds
        highlightMoveDuration: 250
        // Every page kept built, so a swipe follows the finger from its
        // first frame: built as they came into view, the next page's icons
        // (images, shadowed labels) were made at the start of each swipe.
        cacheBuffer: Math.max(0, width * (pageCount - 1))
        clip: true
        // An int property, so a recount that comes to the same number is no
        // change: a new model value resets the view to the first page.
        property int pageCount: HomeModel.pageCount(root.hasToday, home.appPages.length, root.hasRecent)
        model: pageCount
        property bool userOnToday: false
        onCurrentIndexChanged: {
          root.todayShown = root.hasToday && currentIndex === 0
          if (dragging || flicking)
            userOnToday = root.todayShown
        }
        function goHome() {
          userOnToday = false
          pages.currentIndex = root.homeIndex
          pages.positionViewAtIndex(root.homeIndex, ListView.Beginning)
        }
        Connections {
          target: root
          function onHomeRequested() { pages.goHome() }
          // Today came or went: the home page moved with it.
          function onHomeIndexChanged() { pages.goHome() }
        }
        // Keep the home screen on the default dock + app icon page (homeIndex)
        // on initial layout AND whenever rotation/recounts change pageCount
        // (Qt ListView resets currentIndex to 0 = Today on model count change).
        // Only stay on Today if the user explicitly swiped there.
        property bool startedHome: false
        function startHome() {
          if (width <= 0 || count <= root.homeIndex) return
          if (!startedHome || (!userOnToday && currentIndex < root.homeIndex)) {
            startedHome = true
            goHome()
          } else {
            positionViewAtIndex(currentIndex, ListView.Beginning)
          }
        }
        onWidthChanged: startHome()
        onCountChanged: startHome()
        Component.onCompleted: startHome()

        delegate: Item {
          id: page
          required property int index
          readonly property bool today: root.hasToday && index === 0
          readonly property bool recent: index === root.recentIndex
          readonly property int appPage: index - root.firstAppIndex
          width: pages.width
          height: pages.height

          // The home page is the desktop: a double tap there picks a
          // wallpaper, as it does on the bare background.
          TapHandler {
            enabled: page.index === root.homeIndex
            onDoubleTapped: root.openWallpapers()
          }

          // Today: a scrolling stack of cards, each its panel's pageContent
          // and as tall as its content, in home.today's order.
          Flickable {
            visible: page.today
            // Fades in as Today comes in, as the dock and dots fade out.
            opacity: home.todayFade
            anchors.fill: parent
            anchors.margins: 10
            // Clear of the bottom edge, where labwc's swipe starts.
            anchors.bottomMargin: 18
            contentHeight: todayColumn.height
            boundsBehavior: Flickable.StopAtBounds
            clip: true
            // A phone's cards are full width, one under another; a tablet's
            // half, two side by side.
            Flow {
              id: todayColumn
              width: parent.width
              spacing: 12
              readonly property real cardWidth: home.phone ? width : (width - spacing) / 2
              Repeater {
                model: page.today ? root.todayIds : []
                delegate: Rectangle {
                  id: todayCard
                  required property string modelData
                  readonly property var content: root.todayContents[modelData] || null
                  width: todayColumn.cardWidth
                  height: cardContent.item ? Math.min(cardContent.item.implicitHeight + 16, pages.height - 28) : 60
                  radius: Style.cornerRadius
                  color: Commons.Color.popups.background
                  border.color: Commons.Color.popups.border
                  border.width: 2
                  clip: true
                  Loader {
                    id: cardContent
                    anchors.fill: parent
                    anchors.margins: 8
                    active: !!todayCard.content
                    sourceComponent: todayCard.content
                  }
                }
              }
            }
          }

          // Recent: a small title, so it does not read as a page someone
          // arranged, over the app pages' grid, in line with its first icon.
          IconLabel {
            visible: page.recent
            x: home.sideMargin + Math.max(0, (home.cellWidth - home.iconSize) / 2)
            y: root.pageTopMargin
            width: page.width - 2 * x
            height: home.recentTitleHeight
            text: Commons.I18n.t("home.recent")
            font.weight: Font.DemiBold
            horizontalAlignment: Text.AlignLeft
            verticalAlignment: Text.AlignTop
          }
          Grid {
            visible: page.recent
            x: home.sideMargin
            y: root.pageTopMargin + home.recentTitleHeight
            columns: home.columns
            rowSpacing: root.rowSpacing
            Repeater {
              model: page.recent ? home.recentEntries : []
              delegate: AppIcon {
                required property var modelData
                entry: modelData
                width: home.cellWidth
                height: home.cellHeight
                iconSize: home.iconSize
                menuHost: appMenu
                showLabel: true
                inRecent: true
              }
            }
          }

          Grid {
            visible: page.appPage >= 0 && !page.today
            x: home.sideMargin
            y: root.pageTopMargin
            columns: home.columns
            rowSpacing: root.rowSpacing
            Repeater {
              model: page.appPage >= 0 && page.appPage < home.appPages.length ? home.appPages[page.appPage] : []
              delegate: AppIcon {
                required property var modelData
                entry: modelData
                width: home.cellWidth
                height: home.cellHeight
                iconSize: home.iconSize
                menuHost: appMenu
                showLabel: true
              }
            }
          }
        }
      }

      Row {
        id: dots
        visible: pages.count > 1 && opacity > 0
        opacity: 1 - home.todayAmount
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: dock.top
        anchors.bottomMargin: 10
        height: Style.space(6)
        spacing: Style.space(6)
        // The page you are on is a short accent pill, the others dots.
        Repeater {
          model: pages.count
          delegate: Rectangle {
            required property int index
            readonly property bool current: index === pages.currentIndex
            width: current ? Style.space(18) : Style.space(6)
            height: Style.space(6)
            radius: height / 2
            color: current ? Commons.Color.accent : Commons.Color.muted
          }
        }
      }

      Rectangle {
        id: dock
        visible: root.dockEntries.length > 0 && opacity > 0
        opacity: 1 - home.todayAmount
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.leftMargin: 10
        anchors.rightMargin: 10
        // Clear of the bottom edge, where labwc's swipe starts.
        anchors.bottomMargin: 18
        // Its room is kept while it fades out on Today: the app pages are
        // sized above it.
        height: root.dockEntries.length > 0 ? home.iconSize + Style.space(24) : 0
        // No bar behind it: the home screen sits on the wallpaper as it is.
        color: "transparent"

        // Reordering: a long press opens the app's menu; moving the finger
        // then closes it and lifts the icon, which follows the finger along
        // the dock while the others make room. Letting go keeps the order
        // (omarchy-home-dock). Until the config comes back with it, the new
        // order is held here, so nothing jumps back.
        readonly property real slotWidth: home.phone
          ? (dock.width - 8) / Math.max(home.columns, root.dockEntries.length)
          : Math.min((dock.width - 8) / Math.max(1, root.dockEntries.length), Math.round(home.iconSize * 1.5))
        property string dragId: ""
        property real dragX: 0
        property real grabOffset: 0
        property var dragOrder: []
        property var pendingOrder: null
        readonly property var order: dragId !== "" ? dragOrder : (pendingOrder || root.dockIds)
        Connections {
          target: root
          function onDockIdsChanged() { dock.pendingOrder = null }
        }
        function startDrag(id, fingerX) {
          dock.dragOrder = dock.order.slice()
          dock.grabOffset = fingerX - dock.dragOrder.indexOf(id) * dock.slotWidth
          dock.dragX = fingerX - dock.grabOffset
          dock.dragId = id
        }
        function moveDrag(fingerX) {
          var count = dock.dragOrder.length
          dock.dragX = Math.max(0, Math.min((count - 1) * dock.slotWidth, fingerX - dock.grabOffset))
          var target = Math.round(dock.dragX / dock.slotWidth)
          var from = dock.dragOrder.indexOf(dock.dragId)
          if (target === from) return
          var next = dock.dragOrder.slice()
          next.splice(from, 1)
          next.splice(target, 0, dock.dragId)
          dock.dragOrder = next
        }
        function endDrag() {
          var changed = dock.dragOrder.join(" ") !== root.dockIds.join(" ")
          if (changed) {
            dock.pendingOrder = dock.dragOrder
            Quickshell.execDetached(["omarchy-home-dock"].concat(dock.dragOrder))
          }
          dock.dragId = ""
        }

        Item {
          id: dockRow
          anchors.centerIn: parent
          width: dock.slotWidth * root.dockEntries.length
          height: dock.height
          Repeater {
            model: root.dockEntries
            delegate: AppIcon {
              id: dockIcon
              required property var modelData
              readonly property string key: HomeModel.normalizeId(modelData.id)
              readonly property bool lifted: dock.dragId === key
              entry: modelData
              width: dock.slotWidth
              height: dock.height
              iconSize: home.iconSize
              menuHost: appMenu
              showLabel: false
              reorderable: true
              z: lifted ? 1 : 0
              x: lifted ? dock.dragX : Math.max(0, dock.order.indexOf(key)) * dock.slotWidth
              // A new icon (an app just added) appears in its place; only icons
              // already there slide, as the others make room or close up.
              property bool placed: false
              Component.onCompleted: Qt.callLater(function() { dockIcon.placed = true })
              Behavior on x {
                enabled: dockIcon.placed && !dockIcon.lifted
                NumberAnimation { duration: Style.duration(160); easing.type: Easing.OutCubic }
              }
              onDragStarted: function(fingerX) { dock.startDrag(dockIcon.key, fingerX) }
              onDragMoved: function(fingerX) { dock.moveDrag(fingerX) }
              onDragEnded: dock.endDrag()
            }
          }
        }
      }

      // An app's long-press menu (AppMenu.qml), without the launcher's dark
      // layer: the home screen has none.
      AppMenu {
        id: appMenu
        anchors.fill: parent
        z: 100
        shell: root.shell
        appLibrary: root.appLibrary
        scrim: false
        dock: homeDock
        recent: homeRecent
        below: true
        // Every app's uninstall answer up front, so menus open at once.
        Component.onCompleted: prefetchAll()
        function prefetchAll() {
          prefetch(root.dockEntries.concat(root.looseEntries).map(function(e) { return String(e.id || "") }))
        }
        Connections {
          target: root
          function onLooseEntriesChanged() { appMenu.prefetchAll() }
        }
      }
    }
  }

  component AppIcon: Item {
    id: cell
    property var entry: null
    property bool showLabel: true
    property int iconSize: Style.space(56)
    property var menuHost: null
    // On Recent: its menu also offers Remove from Recent.
    property bool inRecent: false
    // A long press, then a move, drags it (the dock reorders its icons);
    // the finger's x is in the icon's parent.
    property bool reorderable: false
    property bool dragging: false
    signal dragStarted(real fingerX)
    signal dragMoved(real fingerX)
    signal dragEnded()

    Image {
      id: icon
      anchors.horizontalCenter: parent.horizontalCenter
      y: cell.showLabel ? 0 : (cell.height - height) / 2
      width: cell.iconSize
      height: cell.iconSize
      sourceSize: Qt.size(cell.iconSize * 2, cell.iconSize * 2)
      source: root.iconFor(cell.entry)
      fillMode: Image.PreserveAspectFit
      smooth: true
      mipmap: true
      scale: tap.pressed || (reorder.pressed && !cell.dragging) ? 0.88 : 1
      Behavior on scale { NumberAnimation { duration: Style.duration(90) } }
    }

    IconLabel {
      visible: cell.showLabel
      anchors.top: icon.bottom
      anchors.topMargin: Style.space(10)
      anchors.horizontalCenter: parent.horizontalCenter
      width: parent.width - 6
      text: cell.entry && root.appLibrary ? root.appLibrary.entryName(cell.entry) : (cell.entry ? String(cell.entry.name || "") : "")
    }

    // A press that turns into a swipe never launches; the page takes it.
    TapHandler {
      id: tap
      enabled: !cell.reorderable
      gesturePolicy: TapHandler.DragThreshold
      longPressThreshold: 0.4
      onTapped: root.launch(cell.entry)
      onLongPressed: if (cell.menuHost && cell.entry)
        cell.menuHost.show(cell.entry, cell.mapToItem(cell.menuHost, 0, 0, cell.width, cell.height), cell.inRecent)
    }

    // The dock's icons: a tap opens, a long press shows the menu, and a move
    // after it closes the menu and drags the icon.
    MouseArea {
      id: reorder
      enabled: cell.reorderable
      anchors.fill: parent
      property point pressedAt
      property bool held: false
      property bool moved: false
      // Once held, the finger is the icon's: the pages must not take it.
      preventStealing: held
      // A phone's long press, not Qt's 0.8 s: the menu, and dragging, sooner.
      pressAndHoldInterval: 400
      onPressed: function(event) {
        pressedAt = Qt.point(event.x, event.y)
        held = false
        moved = false
        cell.dragging = false
      }
      onPressAndHold: {
        if (moved || !cell.entry) return
        held = true
        if (cell.menuHost)
          cell.menuHost.show(cell.entry, cell.mapToItem(cell.menuHost, 0, 0, cell.width, cell.height))
      }
      onPositionChanged: function(event) {
        var distance = Math.hypot(event.x - pressedAt.x, event.y - pressedAt.y)
        if (!held) {
          if (distance > Qt.styleHints.startDragDistance) moved = true
          return
        }
        var fingerX = cell.mapToItem(cell.parent, event.x, event.y).x
        if (!cell.dragging && distance > Qt.styleHints.startDragDistance) {
          if (cell.menuHost) cell.menuHost.close()
          cell.dragging = true
          cell.dragStarted(fingerX)
        }
        if (cell.dragging) cell.dragMoved(fingerX)
      }
      onReleased: {
        if (cell.dragging) { cell.dragging = false; cell.dragEnded() }
      }
      onCanceled: {
        if (cell.dragging) { cell.dragging = false; cell.dragEnded() }
      }
      onClicked: if (!held && !moved) root.launch(cell.entry)
    }
  }

  // A label on the wallpaper: an app's name, Recent's title.
  // White and a soft dark shadow, so a label reads on any wallpaper without a
  // panel behind the icons; on a light theme (its wallpapers are light) the
  // theme's own text colour and a light shadow instead. The software renderer
  // cannot draw the shadow; a label there stays plain.
  component IconLabel: Text {
    textFormat: Text.PlainText
    color: root.lightTheme ? Commons.Color.foreground : "white"
    font.family: Style.font.menuFamily
    font.weight: Font.Medium
    font.pixelSize: Math.max(12, Style.font.body)
    layer.enabled: GraphicsInfo.api !== GraphicsInfo.Software
    layer.effect: MultiEffect {
      shadowEnabled: true
      shadowColor: root.lightTheme ? Qt.rgba(1, 1, 1, 0.7) : Qt.rgba(0, 0, 0, 0.6)
      shadowVerticalOffset: 1
      shadowHorizontalOffset: 0
      shadowBlur: 0.25
    }
    horizontalAlignment: Text.AlignHCenter
    elide: Text.ElideRight
    maximumLineCount: 1
  }
}
