// Pure helpers for the home screen: where it shows, which apps it holds and
// how its pages are laid out. Kept apart from Home.qml so they read (and test)
// without a window.

// A screen whose shorter side is narrower than this is a phone's, as the
// launcher, the control center and the lock screen count it.
var PHONE_WIDTH = 600

// The home screen shows on every touch screen, a phone's or a tablet's: the
// desktop background is the home screen there. A mouse-driven screen keeps
// its desktop, where windows, the launcher and (on Hyprland) the dock
// already find and start apps.
function shownOn(touchMode, width, height) {
  return !!touchMode && width > 0 && height > 0
}

function normalizeId(id) {
  return String(id || "").trim().replace(/\.desktop$/, "")
}

// The `home:` subtree of shell.json, or the default config's when the user's
// shell.json has none (as the dock reads its `dock:` subtree).
function homeConfig(userConfig, defaultsConfig) {
  function home(config) {
    return config && typeof config.home === "object" && config.home !== null && !Array.isArray(config.home)
      ? config.home : null
  }
  return home(userConfig) || home(defaultsConfig) || {}
}

function uniqueIds(list) {
  var out = []
  for (var i = 0; i < list.length; i++) {
    var id = normalizeId(list[i])
    if (id && out.indexOf(id) === -1) out.push(id)
  }
  return out
}

// The dock without a home.dock of the user's: a settings file is copied
// into a home once, when the tablet is set up, so one from before the home
// screen has none, and its dock would be empty.
// Three, so there is room to add more (a dock holds five).
var DOCK = ["folio", "foot", "org.omarchy.settings"]

// The dock's apps, as desktop ids, at most one row of them.
function dockIds(config, columns) {
  var ids = uniqueIds(Array.isArray(config.dock) ? config.dock : DOCK)
  return ids.slice(0, Math.max(0, columns))
}

// The app pages the user laid out, as lists of desktop ids, or null to lay
// every app out by name.
// Today's cards, in order: the panels a phone most wants at a glance. The
// user's home.today replaces the list (an empty one turns Today off).
var TODAY = ["omarchy.agents", "omarchy.weather", "omarchy.clock"]

function todayIds(config) {
  var out = []
  var ids = Array.isArray(config.today) ? config.today : TODAY
  for (var i = 0; i < ids.length; i++) {
    var id = String(ids[i] || "").trim()
    if (id && out.indexOf(id) === -1) out.push(id)
  }
  return out
}

function pageIds(config) {
  if (!Array.isArray(config.pages)) return null
  var out = []
  for (var i = 0; i < config.pages.length; i++)
    if (Array.isArray(config.pages[i])) out.push(uniqueIds(config.pages[i]))
  return out
}

// How many rows of icons fit a page of this height.
function rowsFor(height, cellHeight, rowSpacing, topMargin) {
  return Math.max(1, Math.floor((height - topMargin + rowSpacing) / (cellHeight + rowSpacing)))
}

// A list cut into pages of perPage; an empty list is no page at all.
function paginate(list, perPage) {
  var size = Math.max(1, perPage)
  var out = []
  for (var i = 0; i < list.length; i += size) out.push(list.slice(i, i + size))
  return out
}

// The pages from left to right: Today (when it has something to show), then
// the app pages, the first of which is the home page: where the screen
// starts and where Home comes back to. Apps start on it, never a page later.
function homeIndex(hasToday) {
  return hasToday ? 1 : 0
}

function pageCount(hasToday, appPages) {
  return homeIndex(hasToday) + Math.max(1, appPages)
}

// The page a finger let go of: the next one the way it was going, or the
// nearest when it was hardly moving. Never more than one from the page the
// drag began on, and a flick back returns there. start: that page; at: where
// the view is, in pages; speed: pages per millisecond.
function settlePage(start, at, speed, count) {
  var page = Math.round(at)
  if (Math.abs(speed) > 0.0004) {
    var way = speed > 0 ? 1 : -1
    page = (at - start) * way < 0 ? start : start + way
  }
  page = Math.max(start - 1, Math.min(start + 1, page))
  return Math.max(0, Math.min(count - 1, page))
}

// How long the rest of the way takes. An OutCubic animation starts at three
// times its average speed, so this long starts it at the finger's.
function settleDuration(distance, speed) {
  if (distance * speed <= 0) return 260
  return Math.max(140, Math.min(320, 3 * distance / speed))
}

if (typeof module !== "undefined") {
  module.exports = {
    PHONE_WIDTH: PHONE_WIDTH,
    shownOn: shownOn,
    normalizeId: normalizeId,
    homeConfig: homeConfig,
    dockIds: dockIds,
    DOCK: DOCK,
    todayIds: todayIds,
    TODAY: TODAY,
    pageIds: pageIds,
    rowsFor: rowsFor,
    paginate: paginate,
    homeIndex: homeIndex,
    pageCount: pageCount,
    settlePage: settlePage,
    settleDuration: settleDuration
  }
}
