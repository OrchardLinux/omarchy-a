import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import "HomeModel.js" as HomeModel
import "GridModel.js" as LauncherModel

// A phone's home screen: the page behind the apps where they are found and
// started. The home page is the wallpaper with a dock of a few apps; swiping
// left reaches pages of app icons, swiping right reaches Today. The dock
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
//             "pages": [["omacalc", "omactivity"], [...]] }
// Without "pages", every app the launcher shows and the dock does not is laid
// out by name across as many pages as it takes.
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
  function folderById(id) {
    if (!id || id.indexOf("folder:") !== 0) return null
    var target = id.slice(7).toLowerCase()
    for (var i = 0; i < root.folderItems.length; i++)
      if (root.folderItems[i].name.toLowerCase() === target) return root.folderItems[i]
    return null
  }

  readonly property var dockEntries: {
    var revision = DesktopEntries.applications.values.length
    var out = []
    for (var i = 0; i < root.dockIds.length; i++) {
      var id = root.dockIds[i]
      var folder = root.folderById(id)
      if (folder) { out.push(folder); continue }
      var entry = DesktopEntries.byId(id)
      if (entry) out.push(entry)
    }
    return out
  }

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
  readonly property int homeIndex: HomeModel.homeIndex(root.hasToday)

  function entriesFor(ids) {
    var revision = DesktopEntries.applications.values.length
    var out = []
    for (var i = 0; i < ids.length; i++) {
      var entry = DesktopEntries.byId(ids[i])
      if (entry) out.push(entry)
    }
    return out
  }

  // User-defined Home screen app folders (home.folders in shell.json).
  readonly property var folderItems: {
    var revision = DesktopEntries.applications.values.length
    var defs = root.config && Array.isArray(root.config.folders) ? root.config.folders : []
    var out = []
    for (var i = 0; i < defs.length; i++) {
      var def = defs[i]
      if (!def || !def.name || !Array.isArray(def.apps)) continue
      var entries = root.entriesFor(def.apps)
      if (entries.length > 0)
        out.push({ isFolder: true, id: "folder:" + String(def.name), name: String(def.name), entries: entries })
    }
    return out
  }

  // Every app the launcher would show, by name, without the dock's or folded ones.
  readonly property var looseEntries: {
    var revision = DesktopEntries.applications.values.length
    if (!root.appLibrary) return []
    var hidden = ({})
    for (var d = 0; d < root.dockEntries.length; d++) hidden[root.dockEntries[d].id] = true
    for (var f = 0; f < root.folderItems.length; f++) {
      var fe = root.folderItems[f].entries
      for (var j = 0; j < fe.length; j++) hidden[fe[j].id] = true
    }
    var rows = root.appLibrary.sortedEntries("")
    var out = []
    for (var i = 0; i < rows.length; i++)
      if (!hidden[rows[i].entry.id]) out.push(rows[i].entry)
    for (var k = 0; k < root.folderItems.length; k++)
      if (!hidden[root.folderItems[k].id]) out.push(root.folderItems[k])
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
          item.hostShown = Qt.binding(function() { return root.todayShown })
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

  Variants {
    model: root.screens

    PanelWindow {
      id: home
      required property var modelData
      property var openFolder: null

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
      color: "transparent"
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
      WlrLayershell.layer: WlrLayer.Bottom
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
        // A small threshold, counted off the pull, so the column follows the
        // finger from the start instead of jumping when the drag begins.
        dragThreshold: Style.space(6)
        // The column follows the finger one to one: fully in when the field
        // has come all the way down.
        readonly property real full: Math.max(Style.space(80), search.travel)
        onTranslationChanged: if (active) {
          home.pull = Math.max(0, translation.y - dragThreshold)
          search.follow(home.pull / full)
        }
        onActiveChanged: {
          if (active) {
            pages.positionViewAtIndex(pages.currentIndex, ListView.Beginning)
            return
          }
          search.followEnd(home.pull > full * 0.4)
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
        interactive: !appMenu.open && dock.dragId === "" && !pullDown.active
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
        property int pageCount: HomeModel.pageCount(root.hasToday, home.appPages.length)
        model: pageCount
        onCurrentIndexChanged: root.todayShown = root.hasToday && currentIndex === 0
        function goHome() {
          pages.currentIndex = root.homeIndex
          pages.positionViewAtIndex(root.homeIndex, ListView.Beginning)
        }
        Connections {
          target: root
          function onHomeRequested() { pages.currentIndex = root.homeIndex }
          // Today came or went: the home page moved with it.
          function onHomeIndexChanged() { pages.goHome() }
        }
        // Start on the home page, not Today, once the view has its pages
        // (it has no size until the surface is configured).
        Timer {
          running: true
          interval: 300
          onTriggered: pages.goHome()
        }

        delegate: Item {
          id: page
          required property int index
          readonly property bool today: root.hasToday && index === 0
          // The home page is the first page of apps.
          readonly property int appPage: index - root.homeIndex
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

          Grid {
            visible: page.appPage >= 0 && !page.today
            x: home.sideMargin
            y: root.pageTopMargin
            columns: home.columns
            rowSpacing: root.rowSpacing
            Repeater {
              model: page.appPage >= 0 && page.appPage < home.appPages.length ? home.appPages[page.appPage] : []
              delegate: Item {
                id: gridCell
                required property var modelData
                readonly property bool isFolder: !!(modelData && modelData.isFolder)
                width: home.cellWidth
                height: home.cellHeight

                AppIcon {
                  visible: !gridCell.isFolder
                  anchors.fill: parent
                  entry: gridCell.isFolder ? null : gridCell.modelData
                  iconSize: home.iconSize
                  menuHost: appMenu
                  showLabel: true
                }

                Item {
                  visible: gridCell.isFolder
                  anchors.fill: parent

                  Rectangle {
                    id: folderBox
                    anchors.top: parent.top
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: home.iconSize
                    height: home.iconSize
                    radius: Math.max(Style.cornerRadius, 14)
                    color: Qt.rgba(Commons.Color.popups.background.r, Commons.Color.popups.background.g, Commons.Color.popups.background.b, 0.85)
                    border.color: Commons.Color.popups.border
                    border.width: 1.5

                    Grid {
                      anchors.centerIn: parent
                      columns: 2
                      spacing: 4
                      readonly property int miniSize: Math.floor((folderBox.width - 18) / 2)
                      Repeater {
                        model: gridCell.isFolder ? gridCell.modelData.entries.slice(0, 4) : []
                        delegate: Image {
                          required property var modelData
                          width: parent.miniSize
                          height: parent.miniSize
                          source: root.iconFor(modelData)
                          sourceSize.width: parent.miniSize * 2
                          sourceSize.height: parent.miniSize * 2
                          fillMode: Image.PreserveAspectFit
                          smooth: true
                        }
                      }
                    }
                  }

                  Text {
                    anchors.top: folderBox.bottom
                    anchors.topMargin: Style.space(10)
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: parent.width - 6
                    text: gridCell.isFolder ? gridCell.modelData.name : ""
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

                  TapHandler {
                    gesturePolicy: TapHandler.DragThreshold
                    onTapped: home.openFolder = gridCell.modelData
                  }
                }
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
            delegate: Item {
              id: dockCell
              required property var modelData
              readonly property bool isFolder: !!(modelData && modelData.isFolder)
              readonly property string key: isFolder ? modelData.id : HomeModel.normalizeId(modelData.id)
              readonly property bool lifted: dock.dragId === key
              width: dock.slotWidth
              height: dock.height
              z: lifted ? 1 : 0
              x: lifted ? dock.dragX : Math.max(0, dock.order.indexOf(key)) * dock.slotWidth
              property bool placed: false
              Component.onCompleted: Qt.callLater(function() { dockCell.placed = true })
              Behavior on x {
                enabled: dockCell.placed && !dockCell.lifted
                NumberAnimation { duration: Style.duration(160); easing.type: Easing.OutCubic }
              }

              AppIcon {
                visible: !dockCell.isFolder
                anchors.fill: parent
                entry: dockCell.isFolder ? null : dockCell.modelData
                iconSize: home.iconSize
                menuHost: appMenu
                showLabel: false
                reorderable: true
                onDragStarted: function(fingerX) { dock.startDrag(dockCell.key, fingerX) }
                onDragMoved: function(fingerX) { dock.moveDrag(fingerX) }
                onDragEnded: dock.endDrag()
              }

              Item {
                visible: dockCell.isFolder
                anchors.fill: parent

                Rectangle {
                  id: dockFolderBox
                  anchors.centerIn: parent
                  width: home.iconSize
                  height: home.iconSize
                  radius: Math.max(Style.cornerRadius, 14)
                  color: Qt.rgba(Commons.Color.popups.background.r, Commons.Color.popups.background.g, Commons.Color.popups.background.b, 0.85)
                  border.color: Commons.Color.popups.border
                  border.width: 1.5

                  Grid {
                    anchors.centerIn: parent
                    columns: 2
                    spacing: 4
                    readonly property int miniSize: Math.floor((dockFolderBox.width - 18) / 2)
                    Repeater {
                      model: dockCell.isFolder ? dockCell.modelData.entries.slice(0, 4) : []
                      delegate: Image {
                        required property var modelData
                        width: parent.miniSize
                        height: parent.miniSize
                        source: root.iconFor(modelData)
                        sourceSize.width: parent.miniSize * 2
                        sourceSize.height: parent.miniSize * 2
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                      }
                    }
                  }
                }

                TapHandler {
                  onTapped: home.openFolder = dockCell.modelData
                }
              }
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
      Rectangle {
        id: folderOverlay
        visible: home.openFolder !== null
        anchors.fill: parent
        z: 50
        color: Qt.rgba(0, 0, 0, 0.45)

        MouseArea {
          anchors.fill: parent
          onClicked: home.openFolder = null
        }

        Rectangle {
          id: folderCard
          readonly property int cols: home.phone ? 3 : 4
          readonly property int pad: 20
          readonly property int fCellW: Math.floor(home.iconSize + 36)
          readonly property int fCellH: home.iconSize + Style.space(34)
          anchors.centerIn: parent
          width: Math.min(parent.width - 40, cols * fCellW + pad * 2)
          height: Math.min(parent.height - 120, folderTitle.implicitHeight + folderGrid.implicitHeight + pad * 2 + 20)
          radius: Math.max(Style.cornerRadius, 16)
          color: Commons.Color.popups.background
          border.color: Commons.Color.popups.border
          border.width: 2

          MouseArea { anchors.fill: parent }

          Text {
            id: folderTitle
            anchors.top: parent.top
            anchors.topMargin: folderCard.pad
            anchors.horizontalCenter: parent.horizontalCenter
            text: home.openFolder ? home.openFolder.name : ""
            textFormat: Text.PlainText
            color: Commons.Color.foreground
            font.family: Style.font.menuFamily
            font.weight: Font.DemiBold
            font.pixelSize: Math.max(16, Style.font.body + 4)
          }

          Grid {
            id: folderGrid
            anchors.top: folderTitle.bottom
            anchors.topMargin: 16
            anchors.horizontalCenter: parent.horizontalCenter
            columns: folderCard.cols
            rowSpacing: 14
            Repeater {
              model: home.openFolder ? home.openFolder.entries : []
              delegate: Item {
                id: fApp
                required property var modelData
                width: folderCard.fCellW
                height: folderCard.fCellH

                Image {
                  id: fIcon
                  anchors.top: parent.top
                  anchors.horizontalCenter: parent.horizontalCenter
                  width: home.iconSize
                  height: home.iconSize
                  source: root.iconFor(fApp.modelData)
                  sourceSize.width: home.iconSize * 2
                  sourceSize.height: home.iconSize * 2
                  fillMode: Image.PreserveAspectFit
                  smooth: true
                }

                Text {
                  anchors.top: fIcon.bottom
                  anchors.topMargin: Style.space(8)
                  anchors.horizontalCenter: parent.horizontalCenter
                  width: parent.width - 6
                  text: root.appLibrary ? root.appLibrary.entryName(fApp.modelData) : String(fApp.modelData.name || "")
                  textFormat: Text.PlainText
                  color: Commons.Color.foreground
                  font.family: Style.font.menuFamily
                  font.weight: Font.Medium
                  font.pixelSize: Math.max(12, Style.font.body)
                  horizontalAlignment: Text.AlignHCenter
                  elide: Text.ElideRight
                  maximumLineCount: 1
                }

                MouseArea {
                  anchors.fill: parent
                  onClicked: {
                    var e = fApp.modelData
                    root.launch(e)
                    Qt.callLater(function() { home.openFolder = null })
                  }
                }
              }
            }
          }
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

    Text {
      visible: cell.showLabel
      anchors.top: icon.bottom
      anchors.topMargin: Style.space(10)
      anchors.horizontalCenter: parent.horizontalCenter
      width: parent.width - 6
      text: cell.entry && root.appLibrary ? root.appLibrary.entryName(cell.entry) : (cell.entry ? String(cell.entry.name || "") : "")
      textFormat: Text.PlainText
      // White and a soft dark shadow, so a label reads on any wallpaper
      // without a panel behind the icons; on a light theme (its wallpapers
      // are light) the theme's own text colour and a light shadow instead.
      // The software renderer cannot draw the shadow; a label there stays
      // plain.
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

    // A press that turns into a swipe never launches; the page takes it.
    TapHandler {
      id: tap
      enabled: !cell.reorderable
      gesturePolicy: TapHandler.DragThreshold
      longPressThreshold: 0.4
      onTapped: root.launch(cell.entry)
      onLongPressed: if (cell.menuHost && cell.entry)
        cell.menuHost.show(cell.entry, cell.mapToItem(cell.menuHost, 0, 0, cell.width, cell.height))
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
}
