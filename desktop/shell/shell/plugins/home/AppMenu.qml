import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// An app's long-press menu: the app's own actions, the defaults it can be
// (Setup › Defaults, with a ✓ for the current one), the dock, and Uninstall
// where the app may go. The home screen shows it on its icons, and the
// launcher on its tiles and rows while it still exists. It fills its host
// and places itself beside the app, or below it.
Item {
  id: root

  property var shell: null
  property var appLibrary: null
  // A dark layer under the menu, as in the launcher. The home screen has
  // none: the menu sits on the wallpaper like everything else there.
  property bool scrim: false
  // Keep in Dock / Remove from Dock, where there is a dock: anything with
  // isPinned(id) and setPinned(id, pinned).
  property var dock: null
  // Always below the app (above when there is no room), centred on it, as
  // the home screen has it: a menu beside an icon covers its neighbours.
  property bool below: false

  property var app: null
  // The app's icon, in this item's coordinates: the menu goes beside it.
  property rect source
  // The app drawn again above the dark layer, where it was (the launcher's
  // tile or row); nothing on the home screen, which has no dark layer.
  property Component lifted: null
  // The keyboard walks the rows: keys shows its highlight on row cursor.
  property bool keys: false
  property int cursor: 0
  readonly property var entries: menu.entries
  // Uninstall asked first; the host may forget the app (its recent list).
  property var uninstallEntry: null
  signal aboutToUninstall(var app)
  signal confirmClosed()
  function confirmKey(event) { return uninstallConfirm.handleKey(event) }
  // Whether each app may be uninstalled, asked of pacman once for all of
  // them (prefetch) so a menu opens at once and complete. An app not asked
  // yet is asked when its menu opens; the menu waits a moment for it rather
  // than growing a row later.
  property var removableById: ({})
  property bool ready: false
  readonly property bool open: !!root.app && root.ready && menu.entries.length > 0

  function prefetch(ids) {
    var wanted = ids.filter(function(id) { return id && root.removableById[id] === undefined })
    if (wanted.length === 0 || prefetchProc.running) return
    prefetchProc.command = ["bash", "-c", root.removableScript, "bash"].concat(wanted)
    prefetchProc.running = true
  }
  Process {
    id: prefetchProc
    stdout: StdioCollector {
      onStreamFinished: {
        var next = ({})
        for (var key in root.removableById) next[key] = root.removableById[key]
        var lines = text.split("\n")
        for (var i = 0; i < lines.length; i++) {
          var parts = lines[i].split(" ")
          if (parts.length === 2) next[parts[0]] = parts[1] === "removable"
        }
        root.removableById = next
      }
    }
  }

  readonly property var omarchyMenu: {
    var loaders = root.shell ? root.shell.panelLoaders : null
    var loader = loaders ? loaders["omarchy.menu"] : null
    return loader ? loader.item : null
  }

  function show(app, source) {
    var id = String(app.id || "")
    root.keys = false
    root.cursor = 0
    root.source = source
    var known = root.removableById[id]
    root.removable = known === true
    root.ready = known !== undefined
    root.app = app
    if (known === undefined) {
      readyAnyway.restart()
      removableProc.running = false
      removableProc.command = ["bash", "-c", root.removableScript, "bash", id]
      removableProc.running = true
    }
  }
  function close() { root.app = null }

  visible: root.open || uninstallConfirm.opened

  // ------------------------------------------------------------ entries

  function visibleEntry(e) {
    var m = root.omarchyMenu
    if (!e || !m || m.whenResults === undefined || !m.isVisible(e)) return false
    var guards = m.whenResults
    var current = m.items[e.parent]
    for (var guard = 0; current && current.id !== "root" && guard < 32; guard++) {
      if (current.when && guards && guards[current.id] === false) return false
      current = m.items[current.parent]
    }
    return true
  }

  // The Setup › Defaults rows that name this app, e.g. Firefox under
  // Default Browser.
  function defaultRowsFor(app) {
    var m = root.omarchyMenu
    if (!m || !m.items || !app) return []
    var name = String(root.appLibrary ? root.appLibrary.entryName(app) : "").toLowerCase()
    var id = String(app.id || "").toLowerCase().replace(/\.desktop$/, "")
    var out = []
    for (var i = 0; i < m.itemOrder.length; i++) {
      var e = m.items[m.itemOrder[i]]
      if (!e || e.kind !== "action") continue
      var kind = m.items[e.parent]
      if (!kind || kind.parent !== "setup.default" || !root.visibleEntry(e)) continue
      var leaf = e.id.substring(e.id.lastIndexOf(".") + 1)
      if (e.label.toLowerCase() !== name && leaf !== id) continue
      out.push({ entry: e, label: kind.title || kind.label, checked: !!(m.checkedResults && m.checkedResults[e.id]) })
    }
    return out
  }

  property bool removable: false
  // Whether an app may be uninstalled from here: not when its desktop file
  // comes from omarchy-a itself or a package omarchy-a depends on.
  // Prints "ID removable" or "ID kept" for each desktop id it is given.
  readonly property string removableScript: '
IFS=: read -ra dirs <<<"${XDG_DATA_HOME:-$HOME/.local/share}:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
deps=$(LC_ALL=C pacman -Qi omarchy-a 2>/dev/null | awk \'/^Depends On/ { on = 1 } /^Optional Deps/ { on = 0 } on { sub(/^Depends On *: /, ""); print }\' \\
  | tr -s " " "\\n" | sed "s/[<>=].*//")
for arg; do
  id=${arg%.desktop}.desktop
  file=""
  for dir in "${dirs[@]}"; do [[ -f $dir/applications/$id ]] && { file=$dir/applications/$id; break; }; done
  if [[ -z $file ]]; then echo "$arg kept"; continue; fi
  pkg=$(pacman -Qqo "$file" 2>/dev/null | head -1)
  if [[ -z $pkg ]]; then echo "$arg removable"
  elif [[ $pkg == omarchy-a ]] || grep -qxF -- "$pkg" <<<"$deps"; then echo "$arg kept"
  else echo "$arg removable"; fi
done
'
  Process {
    id: removableProc
    stdout: StdioCollector {
      onStreamFinished: {
        root.removable = text.trim().split(" ").pop() === "removable"
        root.ready = true
      }
    }
  }
  Timer {
    id: readyAnyway
    interval: 400
    onTriggered: root.ready = true
  }

  function trigger(e) {
    if (!e) return
    var app = root.app
    root.close()
    if (e.kind === "action") {
      e.action.execute()
    } else if (e.kind === "default") {
      if (root.omarchyMenu) {
        root.omarchyMenu.runAction(e.entry.action)
        guardRefresh.restart()
      }
    } else if (e.kind === "dock") {
      if (root.dock && app) root.dock.setPinned(String(app.id || ""), !root.dock.isPinned(String(app.id || "")))
    } else if (e.kind === "uninstall") {
      uninstallConfirm.selectedIndex = 1
      root.uninstallEntry = app
    }
  }

  // A default just picked shows its ✓ once the menu has asked again.
  Timer {
    id: guardRefresh
    interval: 600
    onTriggered: if (root.omarchyMenu) root.omarchyMenu.evaluateGuards()
  }

  // ------------------------------------------------------------- surface

  // A tap anywhere else only closes the menu.
  Rectangle {
    anchors.fill: parent
    visible: root.open
    color: root.scrim ? Commons.Color.menu.scrim : "transparent"
    MouseArea {
      anchors.fill: parent
      acceptedButtons: Qt.LeftButton | Qt.RightButton
      onPressed: root.close()
    }
  }

  Loader {
    active: root.open && !!root.lifted
    x: root.source.x
    y: root.source.y
    width: root.source.width
    height: root.source.height
    sourceComponent: root.lifted
  }

  BorderSurface {
    id: menu
    readonly property var app: root.app
    readonly property var desktopActions: {
      var list = app && app.actions ? app.actions : []
      var out = []
      for (var i = 0; i < list.length; i++) out.push(list[i])
      return out
    }
    readonly property var defaults: root.defaultRowsFor(app)
    readonly property bool pinned: !!app && !!root.dock && root.dock.isPinned(String(app.id || ""))
    // The app's own actions, then the defaults it can be, the dock, Uninstall.
    readonly property var entries: {
      var out = []
      for (var i = 0; i < desktopActions.length; i++)
        out.push({ kind: "action", text: desktopActions[i].name, action: desktopActions[i] })
      var own = out.length
      for (var d = 0; d < defaults.length; d++)
        out.push({ kind: "default", text: defaults[d].label, checked: defaults[d].checked, entry: defaults[d].entry })
      // Add to Dock only while it has room (a dock holds five).
      if (root.dock && (pinned || typeof root.dock.canAdd !== "function" || root.dock.canAdd()))
        out.push({ kind: "dock", text: pinned ? Commons.I18n.t("dock.removeFromDock") : Commons.I18n.t("dock.addToDock") })
      if (root.removable)
        out.push({ kind: "uninstall", text: Commons.I18n.t("dock.uninstall") })
      if (own > 0 && out.length > own) out[own].separatorAbove = true
      return out
    }

    visible: root.open
    width: Math.max(Style.space(240), column.implicitWidth) + padding * 2
    height: column.implicitHeight + padding * 2
    // Beside the app, on its right (its left in a right-to-left language)
    // or else the other side; where neither side has room (a phone), below
    // it, or above when it is near the bottom. The app and its menu never
    // cover each other.
    readonly property rect source: root.source
    readonly property real overlap: Style.space(6)
    readonly property real rightX: source.x + source.width - overlap
    readonly property real leftX: source.x + overlap - width
    readonly property bool fitsRight: rightX + width + Style.gapsOut <= root.width
    readonly property bool fitsLeft: leftX >= Style.gapsOut
    readonly property bool stacked: root.below || (!fitsRight && !fitsLeft)
    readonly property bool fitsBelow: source.y + source.height + height + Style.gapsOut <= root.height
    x: stacked
      ? Math.max(Style.gapsOut, Math.min(root.width - width - Style.gapsOut, source.x + source.width / 2 - width / 2))
      : (LayoutMirroring.enabled ? (fitsLeft ? leftX : rightX) : (fitsRight ? rightX : (fitsLeft ? leftX : Math.max(Style.gapsOut, leftX))))
    y: stacked
      ? (fitsBelow ? source.y + source.height - overlap : Math.max(Style.gapsOut, source.y - height + overlap))
      : Math.min(source.y + overlap, root.height - height - Style.gapsOut)
    radius: Style.cornerRadius
    color: Commons.Color.popups.background
    borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Style.normalBorderWidth)
    padding: Style.spacing.sm

    MouseArea { anchors.fill: parent }

    Column {
      id: column
      x: menu.contentLeftInset
      y: menu.contentTopInset
      width: menu.width - menu.contentLeftInset - menu.contentRightInset

      Repeater {
        model: menu.entries
        Column {
          id: menuItem
          required property var modelData
          required property int index
          width: column.width

          Rectangle {
            visible: !!menuItem.modelData.separatorAbove
            width: parent.width
            height: visible ? Math.max(1, Style.space(1)) : 0
            color: Style.normalBorderColor
          }
          MenuRow {
            text: menuItem.modelData.text
            checked: !!menuItem.modelData.checked
            keyed: root.keys && root.cursor === menuItem.index
            onTriggered: root.trigger(menuItem.modelData)
          }
        }
      }
    }
  }

  ConfirmDialog {
    id: uninstallConfirm
    anchors.fill: parent
    opened: !!root.uninstallEntry
    z: 10
    message: Commons.I18n.t("common.uninstallConfirm").arg(root.uninstallEntry && root.appLibrary ? root.appLibrary.entryName(root.uninstallEntry) : "")
    confirmText: Commons.I18n.t("common.uninstall")
    background: Commons.Color.menu.background
    foreground: Commons.Color.menu.text
    scrim: Commons.Color.menu.scrim
    selectedBackground: Commons.Color.menu.selectedBackground
    selectedText: Commons.Color.menu.selectedText
    fontFamily: Style.font.menuFamily
    cornerRadius: Style.cornerRadius
    onCanceled: { root.uninstallEntry = null; root.confirmClosed() }
    onConfirmed: {
      var app = root.uninstallEntry
      root.uninstallEntry = null
      root.confirmClosed()
      if (app && root.appLibrary) {
        root.aboutToUninstall(app)
        root.appLibrary.remove(app.id, root.appLibrary.entryName(app))
      }
    }
  }

  // A finger-sized row, ✓ for the current choice, the keyboard's highlight.
  component MenuRow: Rectangle {
    id: menuRow
    property string text: ""
    property bool checked: false
    property bool keyed: false
    signal triggered()

    width: parent ? parent.width : 0
    height: visible ? Math.max(Style.spacing.popupRowHeight, Style.space(44)) : 0
    radius: Style.cornerRadius
    color: menuRowMouse.pressed ? Style.pressedFillFor(Commons.Color.popups.text, Commons.Color.accent)
      : (keyed ? Commons.Color.menu.selectedBackground : (menuRowHover.hovered ? Style.hoverFill : "transparent"))
    border.width: keyed ? Math.max(1, Style.focusBorderWidth) : 0
    border.color: Commons.Color.accent

    Text {
      anchors.verticalCenter: parent.verticalCenter
      anchors.left: parent.left
      anchors.leftMargin: Style.spacing.controlPaddingX
      anchors.right: check.left
      textFormat: Text.PlainText
      text: menuRow.text
      color: Commons.Color.popups.text
      font.family: Style.font.menuFamily
      font.pixelSize: Style.font.body
      elide: Text.ElideRight
    }
    Text {
      id: check
      anchors.verticalCenter: parent.verticalCenter
      anchors.right: parent.right
      anchors.rightMargin: Style.spacing.controlPaddingX
      text: menuRow.checked ? "✓" : ""
      color: Commons.Color.accent
      font.family: Style.font.menuFamily
      font.pixelSize: Style.font.body
    }
    HoverHandler { id: menuRowHover; acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad }
    MouseArea {
      id: menuRowMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: menuRow.triggered()
    }
  }
}
