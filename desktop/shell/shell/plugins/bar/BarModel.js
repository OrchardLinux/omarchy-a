// The bar's sections in the order they run along it, and tray, drawn inside
// the tray's drawer, as Util.barSections has them. The center box sits in
// the middle of the bar, holding whatever the center section does as one
// centered group; centerBegin and centerEnd hang off its two edges.
var sections = ["left", "centerBegin", "center", "centerEnd", "right", "tray"]
var centerSections = ["centerBegin", "center", "centerEnd"]

function isPlainObject(value) {
  return !!value && typeof value === "object" && !Array.isArray(value)
}

function normalizePosition(value) {
  var next = String(value || "").trim()
  return /^(top|bottom|left|right)$/.test(next) ? next : "top"
}

function entrySettings(entry) {
  if (!isPlainObject(entry)) return {}
  var copy = {}
  for (var key in entry) {
    if (key === "id") continue
    copy[key] = entry[key]
  }
  return copy
}

function entryId(entry) {
  if (typeof entry === "string") return entry
  if (isPlainObject(entry)) {
    var id = entry["id"]
    if (id !== undefined && id !== null && String(id) !== "") return String(id)
  }
  return ""
}

function moduleString(entry, key, fallback) {
  var settings = entrySettings(entry)
  var value = settings[key]
  return value === undefined || value === null ? fallback : String(value)
}

// Panel tabbing and positional hotkeys take the center as one section: the
// box and the two sections hanging off it, in the order they read.
function navigationRegions(region) {
  var name = String(region || "")
  return centerSections.indexOf(name) !== -1 ? centerSections.slice() : [name]
}

// The edge the widget at `index` of the `count` in a section grows from: the
// section's own, or for the first and last of several, `firstEdge` and
// `lastEdge` where given. By the layout's order, so a widget hiding itself
// or a drag doesn't turn its neighbour around.
function slotEdge(count, index, fixedEdge, firstEdge, lastEdge) {
  if (count < 2) return fixedEdge
  if (firstEdge && index === 0) return firstEdge
  if (lastEdge && index === count - 1) return lastEdge
  return fixedEdge
}

function expandPath(value, home) {
  var path = String(value || "")
  if (path === "") return ""
  if (path.indexOf("~/") === 0) return home + path.substring(1)
  if (path.indexOf("$HOME/") === 0) return home + path.substring(5)
  return path
}

function customModuleSafeName(name) {
  var value = String(name || "")
  return value !== "" && value.indexOf("..") === -1 && value[0] !== "/"
}

function customModuleType(entry) {
  var settings = entrySettings(entry)
  var type = String(settings.type || "")
  if (type) return type
  if (settings.exec) return "command"
  if (settings.source) return "qml"
  return ""
}

function customModulePath(entry, home, configDir) {
  var settings = entrySettings(entry)
  var name = entryId(entry)
  var source = settings.source ? expandPath(settings.source, home) : ""
  if (!source && customModuleSafeName(name))
    source = String(configDir || "") + "/bar/modules/" + String(name) + ".qml"
  return source
}

// A widget's slot can be on a bar without being drawn: the widget has hidden
// itself, or a drag has folded its slot away. Panel routing has to pick a
// drawn one — it is the only one that can anchor a popup, carry the
// open-panel mark, or be found again by switchPanelFrom — and fall back to
// an undrawn one only when nothing is on screen.
function isDrawnSlot(slot) {
  return !!slot && slot.visible === true && slot.width > 0 && slot.height > 0
}

function pickDrawnSlot(slots) {
  var placeholder = null
  var list = slots || []
  for (var i = 0; i < list.length; i++) {
    if (!list[i]) continue
    if (isDrawnSlot(list[i])) return list[i]
    if (!placeholder) placeholder = list[i]
  }
  return placeholder
}

// A bar surface is built per monitor, so a panel hotkey has several live
// copies of the same widget to route to, and the panel opens on whichever
// monitor's copy answers. Candidates are `{ slot, screenName, opened }`.
//
// An open copy wins first: hide and toggle have to reach the panel the user
// can actually see, wherever it was opened from. Otherwise the focused
// monitor's copy wins, so a summon lands where the user is working instead of
// on whichever output registered its slot first. Neither narrowing applies on
// a single monitor, or when the focused output has no bar of its own.
function pickPanelSlot(candidates, focusedScreen) {
  var rows = Array.isArray(candidates) ? candidates : []
  var pool = rows.filter(function(row) { return row && row.opened === true })
  if (pool.length === 0) pool = rows.filter(function(row) { return !!row })

  var focused = String(focusedScreen || "")
  if (focused) {
    var onFocused = pool.filter(function(row) { return row.screenName === focused })
    if (onFocused.length > 0) pool = onFocused
  }

  return pickDrawnSlot(pool.map(function(row) { return row.slot }))
}

// Resolve a pointer anywhere along the bar to the closest insertion edge.
// Requiring the pointer to sit inside another widget makes the empty space
// around a centered group a dead zone, even though it visually reads as the
// most natural place to drop.
function nearestDropTarget(candidates, point, vertical) {
  var axis = vertical ? Number(point && point.y) : Number(point && point.x)
  var nearest = nearestEdge(candidates, axis, vertical)
  return nearest ? nearest.target : null
}

function nearestEdge(candidates, axis, vertical) {
  var rows = Array.isArray(candidates) ? candidates : []
  if (!isFinite(axis)) return null

  var best = null
  for (var i = 0; i < rows.length; i++) {
    var row = rows[i]
    if (!row || !row.slot) continue

    var start = Number(vertical ? row.y : row.x)
    // A widget lifted out by a drag has no room left, but still answers at
    // the point it left, so the pointer can put it back.
    var size = Number(vertical ? row.height : row.width)
    if (!isFinite(start) || !isFinite(size) || size < 0) continue

    var beforeDistance = Math.abs(axis - start)
    var afterDistance = Math.abs(axis - (start + size))
    var after = afterDistance < beforeDistance
    var distance = after ? afterDistance : beforeDistance
    if (!best || distance < best.distance)
      best = { target: { slot: row.slot, after: after }, distance: distance }
  }
  return best
}

// A drop over the room the dragged widget (`source`, a candidate's slot)
// still holds, which puts it back, or null off it.
function ownRoomTarget(rows, axis, vertical, source) {
  var own = source ? rows.filter(function(row) { return row && row.slot === source })[0] : null
  if (!own) return null
  var start = Number(vertical ? own.y : own.x)
  var size = Number(vertical ? own.height : own.width)
  return size > 0 && axis >= start && axis <= start + size ? { slot: source, after: false } : null
}

// nearestDropTarget for a bar that draws the center box, given as where a
// drop lands in it ({ x, y, width, height }, centerDropZone). Over the box, a
// drop lands among the widgets it holds, or in it when it holds none. Off it,
// those widgets are out of reach, and the box's outer edges stand for the
// inner ends of centerBegin and centerEnd, which may be empty. A drop at the
// end of a section rather than beside a widget comes back as
// { region, after }: after its last widget, or before its first. Over the
// room the dragged widget (`source`, a candidate's slot) still holds, a drop
// puts it back, so a widget picked up beside an empty box, whose reach
// covers its inner end, isn't thrown into it as the drag starts.
function centerDropTarget(candidates, box, point, vertical, source) {
  var rows = Array.isArray(candidates) ? candidates : []
  if (!box) return nearestDropTarget(rows, point, vertical)
  var axis = vertical ? Number(point && point.y) : Number(point && point.x)
  var start = Number(vertical ? box.y : box.x)
  var end = start + Number(vertical ? box.height : box.width)
  if (!isFinite(axis) || !isFinite(start) || !isFinite(end)) return null

  var own = ownRoomTarget(rows, axis, vertical, source)
  if (own) return own

  if (axis >= start && axis <= end) {
    var inside = nearestEdge(rows.filter(function(row) { return row && row.region === "center" }), axis, vertical)
    return inside ? inside.target : { region: "center", after: true }
  }

  var outside = nearestEdge(rows.filter(function(row) { return row && row.region !== "center" }), axis, vertical)
  var beginDistance = Math.abs(axis - start)
  var endDistance = Math.abs(axis - end)
  var edge = beginDistance <= endDistance
    ? { target: { region: "centerBegin", after: true }, distance: beginDistance }
    : { target: { region: "centerEnd", after: false }, distance: endDistance }
  return outside && outside.distance <= edge.distance ? outside.target : edge.target
}

// The stretch of the bar over which a drop lands in the center box: the box
// ({ x, y, width, height }), or where it is shorter along the bar than
// `reach`, that length centered on it, so an empty box, which takes no room,
// can still be hit.
function centerDropZone(box, reach, vertical) {
  if (!box) return null
  var length = Number(vertical ? box.height : box.width)
  var grown = Math.max(length, Number(reach) || 0)
  var shift = (length - grown) / 2
  return vertical
    ? { x: box.x, y: box.y + shift, width: box.width, height: grown }
    : { x: box.x + shift, y: box.y, width: grown, height: box.height }
}

// The stretch of the bar over which a drop lands in the tray's drawer
// section ({ x, y, width, height }): the section and half of `reach`, the
// bar's thickness, past either end of it, so an empty section, which takes no
// room, is hit across the bar's thickness, as the empty center box is. The
// section grows from one end as room opens in it, and the stretch with it,
// so it always covers where it reached before. It stops that same half short
// of the tray's own ends (`tray`, where given), so a drop there lands beside
// the tray even where the section reaches them, with no pinned icons between;
// the stretch then runs on inward for the bar's thickness, as far as the
// tray allows.
function sectionDropZone(section, reach, vertical, tray) {
  if (!section) return null
  var pad = (Number(reach) || 0) / 2
  var start = (vertical ? section.y : section.x) - pad
  var end = (vertical ? section.y + section.height : section.x + section.width) + pad
  if (tray) {
    var low = (vertical ? tray.y : tray.x) + pad
    var high = Math.max(low, (vertical ? tray.y + tray.height : tray.x + tray.width) - pad)
    if (start < low) {
      start = low
      end = Math.max(end, Math.min(low + pad * 2, high))
    }
    if (end > high) {
      end = high
      start = Math.max(low, Math.min(start, high - pad * 2))
    }
  }
  return vertical
    ? { x: section.x, y: start, width: section.width, height: end - start }
    : { x: start, y: section.y, width: end - start, height: section.height }
}

// A drop over the tray's drawer section, given as where a drop lands in it
// (sectionDropZone): among the widgets in the section, or in it when it holds
// none. Over the room the dragged widget (`source`) still holds, it goes
// back. Null off the section, where the widgets in it are out of reach.
function traySectionDropTarget(candidates, zone, point, vertical, source) {
  if (!zone) return null
  var rows = Array.isArray(candidates) ? candidates : []
  var axis = vertical ? Number(point && point.y) : Number(point && point.x)
  var start = Number(vertical ? zone.y : zone.x)
  var end = start + Number(vertical ? zone.height : zone.width)
  if (!isFinite(axis) || !isFinite(start) || !isFinite(end) || axis < start || axis > end) return null

  var own = ownRoomTarget(rows, axis, vertical, source)
  if (own) return own

  var inside = nearestEdge(rows.filter(function(row) { return row && row.region === "tray" }), axis, vertical)
  return inside ? inside.target : { region: "tray", after: true }
}

// Where a drop opens room for the dragged widget (`source`, { key, region }):
// its section, and the index there of the widget the room goes before, or
// the section's length for its end, among the keys each section shows
// (`sections`, layoutWidgets). A place counts back over the widgets that
// draw nothing (missing from `drawn`, a set of keys, when given) and over the
// dragged widget, so after one widget and before the next drawn one are the
// same place, and the room cannot jump between the two as the pointer
// crosses it; either side of the dragged widget is where it already is,
// `home`. No drop, the pointer off the bar, is home too.
function dropRoom(drop, source, sections, drawn) {
  var keys = sections || {}
  function place(region, index) {
    var list = keys[region] || []
    while (index > 0 && (list[index - 1] === source.key || (drawn && !drawn[list[index - 1]]))) index--
    return index
  }
  var home = { region: source.region, index: place(source.region, (keys[source.region] || []).indexOf(source.key)), home: true }
  if (!drop || (drop.slot && drop.slot.widgetKey === source.key)) return home

  var region = drop.slot ? drop.slot.region : drop.region
  var list = keys[region] || []
  var index = drop.after ? list.length : 0
  if (drop.slot) {
    var at = list.indexOf(drop.slot.widgetKey)
    if (at === -1) return home
    index = at + (drop.after ? 1 : 0)
  }
  index = place(region, index)
  return { region: region, index: index, home: region === home.region && index === home.index }
}

// An entry as JSON with its keys in order, so a config written back with its
// keys sorted (omarchy-shell-config does) reads as the same entry.
function entryJson(value) {
  if (Array.isArray(value)) return "[" + value.map(entryJson).join(",") + "]"
  if (isPlainObject(value))
    return "{" + Object.keys(value).sort().map(function(key) { return JSON.stringify(key) + ":" + entryJson(value[key]) }).join(",") + "}"
  var json = JSON.stringify(value)
  return json === undefined ? "null" : json
}

// Every widget on the bar, under a key it keeps wherever it moves, so that a
// widget moved to another section can be handed over rather than built again.
// `memo` holds the last layout's widgets. A move the bar writes itself sets
// `memo.expected` to the keys each section will show, so every widget keeps
// its own key, even beside another of the same id and settings. A layout
// written from elsewhere says nothing of which widget went where, so it is
// matched by entry: one that hasn't changed keeps its widget, and its entry
// object, so the widget hears of nothing; one whose settings changed takes a
// widget of its id the layout no longer needs, and is updated in place.
// Either looks in the entry's own section first, and there at the widget in
// the entry's place, so entries with one id don't trade widgets when one of
// them changes.
// Anything else is a new widget under a new key, as is a custom module whose
// entry changed, since it reads its entry directly and has to be rebuilt to
// pick a change up. Gives back the keys each section shows, in order, every
// key in a fixed order, and each key's entry. A widget the layout has just
// dropped keeps its entry there too, as it was, so it isn't handed empty
// settings on its way out. Maps keyed by id have no prototype, so an id like
// "constructor" is just an id.
function layoutWidgets(layout, memo) {
  var source = isPlainObject(layout) ? layout : {}
  var state = memo || {}
  var previous = state.widgets || Object.create(null)
  var planned = []
  for (var s = 0; s < sections.length; s++) {
    var list = Array.isArray(source[sections[s]]) ? source[sections[s]] : []
    for (var i = 0; i < list.length; i++)
      planned.push({ section: sections[s], index: i, id: entryId(list[i]), json: entryJson(list[i]), entry: list[i], custom: !!customModuleType(list[i]), key: "" })
  }

  var byId = Object.create(null)
  for (var old in previous) (byId[previous[old].id] || (byId[previous[old].id] = [])).push(old)
  var taken = Object.create(null)
  var expected = state.expected
  state.expected = null
  if (expected) planned.forEach(function(plan) {
    var key = (expected[plan.section] || [])[plan.index]
    var widget = key ? previous[key] : null
    if (!widget || taken[key] || widget.id !== plan.id || ((plan.custom || widget.custom) && widget.json !== plan.json)) return
    taken[key] = true
    plan.key = key
  })
  function take(fits) {
    planned.forEach(function(plan) {
      var keys = (plan.key ? [] : byId[plan.id] || []).filter(function(key) { return !taken[key] && fits(plan, previous[key]) })
      var inPlace = keys.filter(function(key) { return previous[key].section === plan.section && previous[key].index === plan.index })
      var key = inPlace[0] || keys[0]
      if (!key) return
      taken[key] = true
      plan.key = key
    })
  }
  take(function(plan, widget) { return widget.json === plan.json && widget.section === plan.section && widget.index === plan.index })
  take(function(plan, widget) { return widget.json === plan.json && widget.section === plan.section })
  take(function(plan, widget) { return widget.json === plan.json })
  take(function(plan, widget) { return !plan.custom && !widget.custom && widget.section === plan.section })
  take(function(plan, widget) { return !plan.custom && !widget.custom })

  var next = Object.create(null)
  var bySection = {}
  var entries = Object.create(null)
  for (var r = 0; r < sections.length; r++) bySection[sections[r]] = []
  for (var gone in previous) entries[gone] = previous[gone].entry
  planned.forEach(function(plan) {
    if (!plan.key) plan.key = plan.id + "#" + (state.serial = (state.serial || 0) + 1)
    var kept = previous[plan.key]
    var entry = kept && kept.json === plan.json ? kept.entry : plan.entry
    next[plan.key] = { id: plan.id, json: plan.json, entry: entry, custom: plan.custom, section: plan.section, index: plan.index }
    bySection[plan.section].push(plan.key)
    entries[plan.key] = entry
  })
  state.widgets = next
  return { sections: bySection, keys: Object.keys(next).sort(), entries: entries }
}

// The layout a narrow bar shows, such as a phone's in portrait, where the
// widgets of a tablet's bar run into the clock. It is made from the one layout
// in shell.json by each entry's `narrow` setting: false takes the widget
// off the first page, a section's name moves it to the end of that section,
// "hidden" leaves it out of a narrow bar altogether (Orchard: a phone reaches
// it through the control center instead), and an entry without the setting
// stays where it is. The entries themselves
// are passed on untouched, so a widget keeps its settings in either layout.
//
// No widget is dropped for good: when some are off the first page, the right
// section ends in the overflow widget, and each press of it turns to the next
// page. Page 1 and up show the widgets taken off: the left section keeps the
// widgets that are its own and fills up to narrowSlots with them, the right
// section takes the next ones beside the overflow widget. After the last page
// comes the first again.
var overflowId = "omarchy.overflow"
// Touch slots beside a centered clock on the narrowest bars (320 to 430 px).
var narrowSlots = 3

function narrowOverflow(layout) {
  var source = isPlainObject(layout) ? layout : {}
  var held = []
  var ownLeft = 0
  for (var r = 0; r < sections.length; r++) {
    var list = Array.isArray(source[sections[r]]) ? source[sections[r]] : []
    for (var i = 0; i < list.length; i++) {
      var hint = isPlainObject(list[i]) ? list[i].narrow : undefined
      if (hint === "hidden") continue
      if (hint === false) held.push(list[i])
      else if (sections[r] === "left" && (hint === undefined || hint === "left")) ownLeft++
    }
  }
  var leftRoom = Math.max(0, narrowSlots - ownLeft)
  return { held: held, leftRoom: leftRoom, pageSize: leftRoom + narrowSlots - 1 }
}

function narrowPages(layout) {
  var overflow = narrowOverflow(layout)
  return 1 + Math.ceil(overflow.held.length / overflow.pageSize)
}

// The page a narrow bar shows the widget on, or -1 when the layout lacks it.
function narrowPageOf(layout, id) {
  var overflow = narrowOverflow(layout)
  for (var h = 0; h < overflow.held.length; h++)
    if (entryId(overflow.held[h]) === id) return 1 + Math.floor(h / overflow.pageSize)
  var source = isPlainObject(layout) ? layout : {}
  for (var r = 0; r < sections.length; r++) {
    var list = Array.isArray(source[sections[r]]) ? source[sections[r]] : []
    for (var i = 0; i < list.length; i++) if (entryId(list[i]) === id) return 0
  }
  return -1
}

function overflowPageIndex(page, count) {
  var index = Math.floor(Number(page) || 0)
  return index >= 0 && index < count ? index : 0
}

function narrowLayout(layout, page) {
  var source = isPlainObject(layout) ? layout : {}
  var overflow = narrowOverflow(source)
  var shown = overflowPageIndex(page, narrowPages(source))
  var out = {}
  for (var s = 0; s < sections.length; s++) out[sections[s]] = []
  for (var r = 0; r < sections.length; r++) {
    var list = Array.isArray(source[sections[r]]) ? source[sections[r]] : []
    for (var i = 0; i < list.length; i++) {
      var hint = isPlainObject(list[i]) ? list[i].narrow : undefined
      if (hint === false || hint === "hidden") continue
      var target = sections.indexOf(hint) !== -1 ? hint : sections[r]
      if (shown > 0 && (target === "right" || (target === "left" && target !== sections[r]))) continue
      out[target].push(list[i])
    }
  }
  if (shown > 0) {
    var turned = overflow.held.slice((shown - 1) * overflow.pageSize, shown * overflow.pageSize)
    out.left = out.left.concat(turned.slice(0, overflow.leftRoom))
    out.right = turned.slice(overflow.leftRoom)
  }
  if (overflow.held.length > 0) out.right.push({ id: overflowId })
  return out
}

// Orchard: the notch ears' layout.
// Keep the narrow hints, even when the full screen would be wide enough for
// a centered clock. The right section's last key is the bar's overflow button.
function notchWidgetLayout(layout) {
  var out = {}
  sections.forEach(function(region) { out[region] = [] })
  sections.forEach(function(region) {
    (layout[region] || []).forEach(function(entry) {
      var hint = isPlainObject(entry) ? entry.narrow : undefined
      if (hint === "hidden" || entryId(entry) === overflowId) return
      var target = sections.indexOf(hint) !== -1 ? hint : region
      if (target === "left" && centerSections.indexOf(region) !== -1) target = region
      if (target === "tray" && hint === false) target = "right"
      out[target].push(entry)
    })
  })
  out.right.push({ id: overflowId })
  return out
}

// Widgets that keep the first page when an ear can't hold everything, in
// order: the launcher button, the clock, the battery.
// The battery percentage is the power widget (omarchy.battery is a plugin
// that is off by default).
var notchClockId = "omarchy.clock"
var notchPriority = ["omarchy.menu", notchClockId, "omarchy.power", "omarchy.battery"]

// Orchard: the notch ears and their paging; upstream has no notched bars.
// Page the same overflow control by measured slot width instead of a fixed
// slot count. On the first page favor the clock and the outer status icons.
// Keep each widget in its section, including the center sections in the left ear.
// `compactWidthForKey(key)` is the width a widget takes in its compact form
// (the power widget drops its percentage), or a non-positive number or
// nothing for a widget without one. Compact forms are used on the first page
// only, when that keeps more priority widgets there.
function notchPages(widgets, ears, widthForKey, compactWidthForKey) {
  var overflowKey = widgets.sections.right[widgets.sections.right.length - 1]
  var overflowWidth = Math.ceil(widthForKey(overflowKey))
  var leftWidth = ears.left.width
  var rightWidth = ears.right.width
  function compactWidth(key, natural) {
    var width = compactWidthForKey ? Math.ceil(Number(compactWidthForKey(key))) : 0
    return width > 0 && width < Math.ceil(natural) ? width : 0
  }
  function row(region, key) {
    return { naturalWidth: Math.ceil(widthForKey(key)), region: region, key: key, id: entryId(widgets.entries[key]), width: Math.ceil(widthForKey(key)), compactWidth: compactWidth(key, widthForKey(key)), later: widgets.entries[key].narrow === false }
  }
  var left = ["center", "left", "centerBegin", "centerEnd"].reduce(function(rows, region) {
    return rows.concat(widgets.sections[region].map(function(key) { return row(region, key) }))
  }, [])
  var right = widgets.sections.right.slice(0, -1).map(function(key) { return row("right", key) })
  function needsOverflow(rows, width, compact) {
    return rows.some(function(item) { return item.later }) ||
      rows.reduce(function(sum, item) { return sum + (compact && item.compactWidth ? item.compactWidth : item.width) }, 0) > width
  }
  var overflow = needsOverflow(left, leftWidth) || needsOverflow(right, rightWidth)
  // Everything fits once the compact forms are used: one page, no button.
  var compactOnly = overflow && !(needsOverflow(left, leftWidth, true) || needsOverflow(right, rightWidth, true))
  if (compactOnly) overflow = false
  var pages = []
  do {
    var first = pages.length === 0
    var page = {}
    sections.forEach(function(region) { page[region] = [] })
    page.tray = widgets.sections.tray

    // If the right ear cannot show its next widget beside the button, give
    // that widget the entire ear and put the button in the other ear.
    // On the first page the priority widgets keep their ear: when they leave
    // no room for the button there, it goes to the other ear if it fits.
    function priorityWidth(rows) {
      return rows.reduce(function(sum, item) {
        return sum + (notchPriority.indexOf(item.id) !== -1 ? item.width : 0)
      }, 0)
    }
    var buttonLeft = overflow && overflowWidth <= leftWidth && (overflowWidth > rightWidth ||
      (!first && right.length && right[0].width > rightWidth - overflowWidth) ||
      (first && priorityWidth(right) + overflowWidth > rightWidth &&
        priorityWidth(left) + overflowWidth <= leftWidth))
    var compacted = []
    if (first && compactOnly) {
      left.concat(right).forEach(function(item) {
        if (item.compactWidth) { item.width = item.compactWidth; compacted.push(item) }
      })
    }
    var movedClock = null
    var clockRegion = ""
    if (first && overflow) {
      // Choose how the button, the compact forms and the clock share the two
      // ears so the most priority widgets (menu, clock, battery) stay on this
      // page: compact forms are tried battery first, then the clock too; the
      // clock is tried in the left ear first, then the right; the button in
      // the right ear first, then the left. The first arrangement that
      // scores best wins, so a roomy ear compacts nothing.
      // A clock the layout put in the right section stays in the right ear.
      var clockRow = left.concat(right).filter(function(item) { return item.id === notchClockId })[0] || null
      var clockMovable = !!clockRow && clockRow.region !== "right"
      var best = null
      function compactAt(item, level) {
        return !!item.compactWidth && (level === 2 || (level === 1 && item.id !== notchClockId))
      }
      ;[0, 1, 2].forEach(function(level) {
        ;(clockMovable ? ["left", "right"] : ["left"]).forEach(function(clockEar) {
          ;[false, true].forEach(function(left_) {
            if (left_ && overflowWidth > leftWidth) return
            var room = { left: leftWidth - (left_ ? overflowWidth : 0), right: rightWidth - (left_ ? 0 : overflowWidth) }
            // A higher priority outweighs every lower one together.
            var score = left.concat(right)
              .filter(function(item) { return notchPriority.indexOf(item.id) !== -1 })
              .sort(function(a, b) { return notchPriority.indexOf(a.id) - notchPriority.indexOf(b.id) })
              .reduce(function(sum, item) {
                var ear = item === clockRow && clockMovable ? clockEar : (item.region === "right" ? "right" : "left")
                var width = compactAt(item, level) ? item.compactWidth : item.width
                if (width > room[ear]) return sum
                room[ear] -= width
                return sum + Math.pow(2, notchPriority.length - notchPriority.indexOf(item.id))
              }, 0)
            if (!best || score > best.score) best = { score: score, level: level, clockEar: clockEar, buttonLeft: left_ }
          })
        })
      })
      buttonLeft = best.buttonLeft
      left.concat(right).forEach(function(item) {
        if (compactAt(item, best.level)) { item.width = item.compactWidth; compacted.push(item) }
      })
      if (clockMovable && best.clockEar === "right") {
        movedClock = clockRow
        clockRegion = clockRow.region
        left.splice(left.indexOf(clockRow), 1)
        clockRow.region = "right"
        right.unshift(clockRow)
      }
    }
    function take(rows, remaining, fromEnd) {
      // Priority widgets are offered room first, then the rest in their
      // normal order (outermost first on the right of the first page).
      var normal = fromEnd ? rows.slice().reverse() : rows
      var ordered = normal.filter(function(item) { return notchPriority.indexOf(item.id) !== -1 })
        .sort(function(a, b) { return notchPriority.indexOf(a.id) - notchPriority.indexOf(b.id) })
        .concat(normal.filter(function(item) { return notchPriority.indexOf(item.id) === -1 }))
      var taken = ordered.filter(function(item) {
        if ((first && item.later && notchPriority.indexOf(item.id) === -1) || item.width > remaining) return false
        remaining -= item.width
        return true
      })
      rows.forEach(function(item) {
        if (taken.indexOf(item) !== -1) page[item.region].push(item.key)
      })
      return rows.filter(function(item) { return taken.indexOf(item) === -1 })
    }
    var leftRest = take(left, leftWidth - (buttonLeft ? overflowWidth : 0), false)
    var rightRest = take(right, rightWidth - (overflow && !buttonLeft ? overflowWidth : 0), first)
    compacted.forEach(function(item) {
      if (leftRest.indexOf(item) !== -1 || rightRest.indexOf(item) !== -1) item.width = item.naturalWidth
    })
    if (movedClock) {
      // Moved into the right ear for this page only; if it didn't fit, it
      // waits in its own section.
      if (rightRest.indexOf(movedClock) !== -1) {
        rightRest.splice(rightRest.indexOf(movedClock), 1)
        leftRest.unshift(movedClock)
      }
    }
    page.compact = compacted.filter(function(item) {
      return page[item.region].indexOf(item.key) !== -1
    }).map(function(item) { return item.key })
    if (movedClock) movedClock.region = clockRegion
    if (!first && leftRest.length === left.length && rightRest.length === right.length) {
      // A single wide/custom widget can exceed an entire ear. Give it a page
      // of its own and let the ear clip it rather than dropping it.
      buttonLeft = rightRest.length > 0
      var wide = (buttonLeft ? rightRest : leftRest).shift()
      page[wide.region].push(wide.key)
    }
    if (overflow) {
      if (buttonLeft) page.left.unshift(overflowKey)
      else page.right.push(overflowKey)
    }
    pages.push(page)
    left = leftRest
    right = rightRest
  } while (left.length || right.length)
  // A lone page has nothing to turn to.
  if (pages.length === 1) {
    sections.forEach(function(region) {
      pages[0][region] = pages[0][region].filter(function(key) { return key !== overflowKey })
    })
  }
  return pages
}

// The rows a section's model shows: one per widget, under its key
// (layoutWidgets), and a spacer before the widget at each index in `places`,
// or after the last for the section's length. A row holds nothing but its
// key and what kind it is, so a row comes back from `memo` as the same
// object for as long as it is shown, and a rebuilt layout signals only the
// rows added, moved and removed.
function sectionRows(keys, places, memo) {
  var list = Array.isArray(keys) ? keys : []
  var gaps = (Array.isArray(places) ? places : []).slice().sort(function(a, b) { return a - b })
  var state = memo || {}
  var cache = state.rows || Object.create(null)
  var next = Object.create(null)
  var rows = []

  function show(key, row) {
    next[key] = cache[key] || row
    rows.push(next[key])
  }

  var g = 0
  for (var i = 0; i <= list.length; i++) {
    for (; g < gaps.length && gaps[g] <= i; g++)
      show("room:" + gaps[g], { key: "room:" + gaps[g], kind: "spacer", place: gaps[g] })
    if (i === list.length) break
    show(String(list[i]), { key: String(list[i]), kind: "widget" })
  }
  state.rows = next
  return rows
}

// One frame of the room moving: every place but the target gives up `step`
// of the whole room, and the target holds what is left. A move crossfades
// the place left behind into the new one, however far apart, and the places
// together always hold the whole room, so a section keeps its length even
// when the target changes again before the last move has finished. Shares
// are keyed "region:index" (dropRoom); a place that has given up all of it
// is dropped.
function fadeShares(shares, target, step) {
  var next = {}
  var others = 0
  for (var key in shares || {}) {
    if (key === target) continue
    var share = Number(shares[key]) - step
    if (share > 0) {
      next[key] = share
      others += share
    }
  }
  if (target) next[target] = Math.max(0, 1 - others)
  return next
}

// The length each place takes of a room `extent` long, in whole pixels, since
// a layout places its items on whole pixels: the room's rounded length shared
// out by largest remainder, so the places add up to it exactly.
function roomLengths(extent, shares) {
  var places = Object.keys(shares || {})
  var raw = places.map(function(place) { return Number(extent) * Number(shares[place]) })
  var lengths = {}
  var total = Math.round(raw.reduce(function(sum, value) { return sum + value }, 0))
  var given = 0
  for (var i = 0; i < places.length; i++) {
    lengths[places[i]] = Math.floor(raw[i])
    given += lengths[places[i]]
  }
  var byRemainder = places.map(function(place, at) { return at })
  byRemainder.sort(function(a, b) { return (raw[b] - Math.floor(raw[b])) - (raw[a] - Math.floor(raw[a])) })
  for (var r = 0; r < total - given; r++) lengths[places[byRemainder[r]]]++
  return lengths
}

// The bar leaves out layout entries that aren't widgets, so it counts a
// section by the widgets in it. Where the widget the bar draws at `index`
// sits among a section's raw entries, or past them all for one past the last
// widget; -1 for an index further out than that.
function rawEntryIndex(entries, index, normalize) {
  var widgets = 0
  for (var i = 0; i < entries.length; i++) {
    if (!normalize(entries[i])) continue
    if (widgets === index) return i
    widgets++
  }
  return index === widgets ? entries.length : -1
}

function entryNormalizer(normalizeEntry) {
  return typeof normalizeEntry === "function" ? normalizeEntry : function(entry) { return entryId(entry) ? entry : null }
}

// Moves a dragged widget's entry in a shell config. `move` is
// { from: { region, index, id }, to: { region, index } }, with indexes into
// the sections as the bar draws them (rawEntryIndex) and `to.index` -1 for
// the end of the section. An entry at `from` that doesn't have the dragged
// widget's id leaves the config alone. Returns whether the layout changed.
function moveEntry(config, move, normalizeEntry) {
  var normalize = entryNormalizer(normalizeEntry)
  if (!isPlainObject(config) || !move || !move.from || !move.to) return false
  if (sections.indexOf(move.from.region) === -1 || sections.indexOf(move.to.region) === -1) return false
  if (!isPlainObject(config.bar)) config.bar = {}
  if (!isPlainObject(config.bar.layout)) config.bar.layout = {}
  var layout = config.bar.layout
  if (!Array.isArray(layout[move.from.region])) layout[move.from.region] = []
  if (!Array.isArray(layout[move.to.region])) layout[move.to.region] = []

  var fromEntries = layout[move.from.region]
  var toEntries = layout[move.to.region]
  var fromIndex = rawEntryIndex(fromEntries, Number(move.from.index), normalize)
  if (fromIndex < 0 || fromIndex >= fromEntries.length || entryId(normalize(fromEntries[fromIndex])) !== String(move.from.id)) return false

  var toIndex = Number(move.to.index) >= 0 ? rawEntryIndex(toEntries, Number(move.to.index), normalize) : toEntries.length
  if (toIndex < 0) toIndex = toEntries.length
  var sameSection = fromEntries === toEntries
  if (sameSection && fromIndex < toIndex) toIndex -= 1
  if (sameSection && fromIndex === toIndex) return false

  var entry = fromEntries.splice(fromIndex, 1)[0]
  toEntries.splice(toIndex, 0, entry)
  return true
}

// Drops a widget dragged off the bar from a shell config. `from` is
// { region, index, id }, as moveEntry's. Just the layout entry goes, the way
// a move only moves it: a clone dragged off vanishes rather than bringing
// back the widget it shadows, as disabling it in settings would. Returns
// whether the layout changed.
function removeEntry(config, from, normalizeEntry) {
  var normalize = entryNormalizer(normalizeEntry)
  if (!isPlainObject(config) || !from || sections.indexOf(from.region) === -1) return false
  var layout = isPlainObject(config.bar) && isPlainObject(config.bar.layout) ? config.bar.layout : null
  var entries = layout && Array.isArray(layout[from.region]) ? layout[from.region] : null
  if (!entries) return false

  var index = rawEntryIndex(entries, Number(from.index), normalize)
  if (index < 0 || index >= entries.length || entryId(normalize(entries[index])) !== String(from.id)) return false
  entries.splice(index, 1)
  return true
}

// How far a point sits outside a bar strip `width` by `height` at the
// origin, in pixels. Zero anywhere over the strip, so a drag along the bar
// never arms removal; past it, the straight-line distance to the nearest
// edge, so escaping by a corner takes the same pull as going straight off.
function dragDistanceOutside(point, width, height) {
  var x = Number(point && point.x)
  var y = Number(point && point.y)
  var w = Number(width)
  var h = Number(height)
  if (!isFinite(x) || !isFinite(y) || !isFinite(w) || !isFinite(h)) return 0

  var dx = x < 0 ? -x : (x > w ? x - w : 0)
  var dy = y < 0 ? -y : (y > h ? y - h : 0)
  return Math.sqrt(dx * dx + dy * dy)
}

// Display cutouts (a camera notch at the top of a laptop panel) are described
// by the platform's own package, in /usr/share/omarchy-platform/display-cutouts.json:
//
//   { "panels": [ { "connector": "eDP", "width": 3024, "height": 1964, "top": 64 } ] }
//
// A panel matches a screen whose connector name starts with `connector` and
// whose mode is width x height physical pixels; `top` is how many physical rows
// at its top the cutout covers. Anything malformed is dropped.
// Orchard: `corner` is an optional physical radius; panels with corners
// but no notch have `top: 0`. `notchLeft` and `notchRight` bound a notch
// horizontally in physical pixels. Orchard's boards get the same shape from
// orchard's own screen data instead (parseScreens).
function parseCutouts(text) {
  var parsed
  try {
    parsed = JSON.parse(String(text || ""))
  } catch (error) {
    return []
  }
  var panels = parsed && Array.isArray(parsed.panels) ? parsed.panels : []
  var cutouts = []
  for (var i = 0; i < panels.length; i++) {
    var panel = panels[i] || {}
    var width = Number(panel.width)
    var height = Number(panel.height)
    var top = Number(panel.top)
    var corner = panel.corner === undefined ? 0 : Number(panel.corner)
    if (typeof panel.connector !== "string" || panel.connector === "") continue
    if (!isFinite(width) || !isFinite(height) || !(width > 0) || !(height > 0)) continue
    if (panel.top == null || !(top >= 0) || top >= height) continue
    if (!isFinite(corner) || corner < 0 || (top === 0 && corner === 0)) continue
    var cutout = { connector: panel.connector, width: width, height: height, top: top }
    if (top > 0 && panel.notchLeft > 0 && panel.notchLeft < panel.notchRight && panel.notchRight < width) {
      cutout.notchLeft = Number(panel.notchLeft)
      cutout.notchRight = Number(panel.notchRight)
    }
    if (corner > 0) cutout.corner = corner
    cutouts.push(cutout)
  }
  return cutouts
}

// Orchard: the shape of this board's own screen, from the screen data orchard
// installs on every system, /usr/lib/orchard/screens.json (orchard's
// producers/platform_layer.py). It comes from Apple: the device tree's corner
// radius, in points (`scale` physical pixels each), and Xcode's screen mask,
// whose notch orchard gives as { left, right, bottom } in physical pixels of
// the upright panel. Entries are keyed by device-tree compatible; the board's
// own list (/sys/firmware/devicetree/base/compatible, most specific first)
// picks the first one described. The built-in panel is then the output whose
// physical mode is that screen's size, whatever its connector is called, so
// the result has the cutouts' shape (parseCutouts) with an empty connector. A
// board orchard describes no shape for, or a file without the fields, gives
// nothing, and its bar stays as it is.
function parseScreens(text, compatibles) {
  var parsed
  try {
    parsed = JSON.parse(String(text || ""))
  } catch (error) {
    return []
  }
  if (!parsed || parsed.schema !== 1 || !Array.isArray(parsed.screens)) return []
  var board = Array.isArray(compatibles) ? compatibles : []
  for (var i = 0; i < board.length; i++) {
    var compatible = String(board[i] || "")
    if (compatible === "") continue
    var screen = parsed.screens.find(function(entry) { return !!entry && entry.compatible === compatible })
    if (!screen) continue
    var width = Number(screen.width)
    var height = Number(screen.height)
    if (!isFinite(width) || !isFinite(height) || !(width > 0) || !(height > 0)) return []
    var cutout = { connector: "", width: width, height: height, top: 0 }
    var corner = Number(screen.corner_radius) * Number(screen.scale)
    if (isFinite(corner) && corner > 0) cutout.corner = corner
    var notch = screen.notch || {}
    var left = Number(notch.left)
    var right = Number(notch.right)
    var bottom = Number(notch.bottom)
    if (bottom > 0 && bottom < height && left > 0 && left < right && right < width) {
      cutout.top = bottom
      cutout.notchLeft = left
      cutout.notchRight = right
    }
    return cutout.top > 0 || cutout.corner > 0 ? [cutout] : []
  }
  return []
}

// Orchard: Match the physical mode for both the notch and the corners.
// `mode` is the compositor's { width, height, transform }.
// Qt's devicePixelRatio is a whole number even at a fractional scale, so the
// logical size times it rebuilds the mode only at whole scales; that stands in
// just until the compositor's answer arrives.
function matchPanel(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode, anyRotation) {
  var name = String(screenName || "")
  var logical = Number(logicalWidth)
  var logicalTall = Number(logicalHeight)
  if (!(logical > 0) || !(logicalTall > 0)) return null
  var width = Number(mode && mode.width)
  var height = Number(mode && mode.height)
  if (width > 0 && height > 0) {
    // Turned a quarter or upside down, the cutout is on another edge.
    var transform = Number(mode.transform) || 0
    if (!anyRotation && transform !== 0 && transform !== 4) return null
    if (!anyRotation && (width > height) !== (logical > logicalTall)) return null
  } else {
    var scale = Number(devicePixelRatio) > 0 ? Number(devicePixelRatio) : 1
    width = Math.round(logical * scale)
    height = Math.round(logicalTall * scale)
  }
  var list = Array.isArray(cutouts) ? cutouts : []
  for (var i = 0; i < list.length; i++) {
    var panel = list[i]
    if (name.indexOf(panel.connector) !== 0) continue
    // Logical sizes are rounded, so a rebuilt mode can be a couple of pixels off.
    var upright = Math.abs(width - panel.width) <= 4 && Math.abs(height - panel.height) <= 4
    var sideways = anyRotation && Math.abs(width - panel.height) <= 4 && Math.abs(height - panel.width) <= 4
    if (upright || sideways) {
      // Align the physical dimensions with the logical screen's axes.
      var swapAxes = anyRotation && ((width > height) !== (logical > logicalTall))
      return { panel: panel, width: swapAxes ? height : width, height: swapAxes ? width : height }
    }
  }
  return null
}

// The cutout at the top of this screen, in logical pixels, or 0.
function cutoutTop(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode) {
  var match = matchPanel(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode, false)
  return match ? Math.ceil(match.panel.top * logicalWidth / match.width) : 0
}

// Orchard: The lit edge moves inward toward each corner. Measure the inset
// at the edge of the centered icon canvas closest to the edge of the bar.
function cornerInset(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode, thickness, content, vertical) {
  var match = matchPanel(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode, true)
  if (!match || !match.panel.corner) return 0
  var scale = vertical ? logicalHeight / match.height : logicalWidth / match.width
  var radius = match.panel.corner * scale
  var depth = Math.max(0, (thickness - content) / 2)
  return depth >= radius ? 0 : radius - Math.sqrt(radius * radius - (radius - depth) * (radius - depth))
}

// Orchard: Labwc reports physical modes through wlr-randr. Use the same
// transform numbers as omarchy-monitor-state and the Hyprland mode.
function parseRandrModes(text) {
  var modes = Object.create(null)
  var outputs
  try {
    outputs = JSON.parse(String(text || ""))
  } catch (error) {
    return modes
  }
  if (!Array.isArray(outputs)) return modes
  var transforms = ["normal", "90", "180", "270", "flipped", "flipped-90", "flipped-180", "flipped-270"]
  for (var i = 0; i < outputs.length; i++) {
    var output = outputs[i]
    if (!output || output.enabled !== true || typeof output.name !== "string" || !output.name || !Array.isArray(output.modes)) continue
    var current = output.modes.find(function(mode) { return mode && mode.current === true })
    if (!current || !isFinite(current.width) || !isFinite(current.height) || !(current.width > 0) || !(current.height > 0)) continue
    modes[output.name] = {
      width: Number(current.width),
      height: Number(current.height),
      transform: Math.max(0, transforms.indexOf(output.transform))
    }
    if (Number(output.scale) > 0) modes[output.name].scale = Number(output.scale)
  }
  return modes
}

// The height a top bar on this screen must reach to cover its cutout, or a
// calibrated [bar] notch-height in its place. A screen without a cutout, or a
// bar on another edge, has no floor, so a calibration never reaches an
// external monitor.
function notchFloor(cutouts, position, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode, calibrated) {
  if (position !== "top") return 0
  var top = cutoutTop(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode)
  if (!(top > 0)) return 0
  return Number(calibrated) > 0 ? Math.round(Number(calibrated)) : top
}

// Orchard: where a notched panel's cutout is once the output is turned, as the
// logical edge of the screen and the strip it covers, in logical pixels at the
// current scale. A bar on a long edge never meets the notch then, but a
// maximized window spans the full width and its content at one short edge
// lies under it. The compositor's transform (wl_output, as wlr-randr and
// parseRandrModes number them: 0..3 normal, 90, 180, 270, 4..7 the same
// after a mirror) says where the physical top went. A turn by 90 puts it on
// the logical right, by 270 on the left, by 180 at the bottom. A mirror is
// applied first, across the logical vertical axis: it swaps the left and the
// right for a quarter turn and leaves the bottom alone. Upright (0, 4) the
// top bar's own floor covers it, so null. Without the compositor's mode there
// is no rotation to read, so null.
function notchSafeArea(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode) {
  if (!(Number(mode && mode.width) > 0) || !(Number(mode && mode.height) > 0)) return null
  var transform = Number(mode.transform) || 0
  if (transform < 0 || transform > 7 || transform === 0 || transform === 4) return null
  var match = matchPanel(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode, true)
  if (!match || !(match.panel.top > 0)) return null
  var flipped = transform >= 4
  var turn = transform % 4
  var edge = turn === 2 ? "bottom" : (turn === 1) !== flipped ? "right" : "left"
  // Physical pixels per logical pixel along the edge's normal: the scale the
  // compositor reports, else the one the aligned mode implies.
  var vertical = edge === "left" || edge === "right"
  var scale = Number(mode.scale) > 0 ? Number(mode.scale)
    : (vertical ? match.width / logicalWidth : match.height / logicalHeight)
  return { edge: edge, depth: Math.ceil(match.panel.top / scale) }
}

// Narrow laptop cutouts without measured extents keep the upstream layout.
function centerBesideRight(cutouts, position, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode) {
  if (position !== "top") return false
  var match = matchPanel(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode, false)
  return !!match && match.panel.top > 0 && match.panel.notchLeft === undefined
}

// Safe spans for a top bar beside a wide notch. Snap both boundaries away
// from the cutout so a fractional scale cannot round a slot into the notch.
function notchEars(cutouts, position, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode, inset) {
  if (position !== "top") return null
  var match = matchPanel(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode, false)
  if (!match || match.panel.notchLeft === undefined) return null
  var panel = match.panel
  var flipped = Number(mode && mode.transform) === 4
  var left = flipped ? panel.width - panel.notchRight : panel.notchLeft
  var right = flipped ? panel.width - panel.notchLeft : panel.notchRight
  var scale = Number(mode && mode.scale) || match.width / logicalWidth
  var leftEnd = Math.floor(left / scale)
  var rightStart = Math.ceil(right / scale)
  return {
    left: { x: inset, width: Math.max(0, leftEnd - inset) },
    right: { x: rightStart, width: Math.max(0, logicalWidth - inset - rightStart) }
  }
}

// Whether a top bar can't tell its floor yet: neither the compositor's mode
// nor Qt's reconstructed mode is available to settle it. Orchard: simpledrm
// shares a connector prefix across panels. Wait only if the logical aspect
// ratio could be a notched panel, allowing for rounding at fractional scales.
function cutoutPending(cutouts, position, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode) {
  if (position !== "top") return false
  if (Number(mode && mode.width) > 0 && Number(mode && mode.height) > 0) return false
  if (!(logicalWidth > 0) || !(logicalHeight > 0)) return false
  if (matchPanel(cutouts, screenName, logicalWidth, logicalHeight, devicePixelRatio, mode, true)) return false
  var aspect = Math.min(logicalWidth, logicalHeight) / Math.max(logicalWidth, logicalHeight)
  var name = String(screenName || "")
  var list = Array.isArray(cutouts) ? cutouts : []
  for (var i = 0; i < list.length; i++) {
    var panel = list[i]
    if (!(panel.top > 0) || name.indexOf(panel.connector) !== 0) continue
    var panelAspect = Math.min(panel.width, panel.height) / Math.max(panel.width, panel.height)
    if (Math.abs(aspect - panelAspect) < 0.01) return true
  }
  return false
}

// The bar's thickness on the screen with this name, from the sizes a bar
// publishes by screen name, or `fallback` (its configured size) for a screen
// it has none for.
function barSizeFor(sizes, screenName, fallback) {
  var name = String(screenName || "")
  var size = sizes && Object.prototype.hasOwnProperty.call(sizes, name) ? Number(sizes[name]) : 0
  return size > 0 ? size : fallback
}

// Only a real fullscreen window covering the output takes the bar's clicks.
// Scrolling keeps fullscreen flags on columns outside the viewport.
function fullscreenOn(toplevels, workspaceId, hasFullscreen, specialWorkspaceName, screen) {
  if (!specialWorkspaceName && !hasFullscreen) return false
  var list = toplevels || []
  for (var i = 0; i < list.length; i++) {
    var toplevel = list[i]
    if (!toplevel || !toplevel.workspace) continue
    if (specialWorkspaceName) {
      if (toplevel.workspace.name !== specialWorkspaceName) continue
    } else if (toplevel.workspace.id !== workspaceId) continue
    var ipc = toplevel.lastIpcObject
    if (!ipc || (Number(ipc.fullscreen) & 2) === 0 || !ipc.at || !ipc.size) continue
    // IPC geometry rounds logical pixels at fractional scales.
    if (ipc.at[0] <= screen.x + 1 && ipc.at[1] <= screen.y + 1
        && ipc.at[0] + ipc.size[0] >= screen.x + screen.width - 1
        && ipc.at[1] + ipc.size[1] >= screen.y + screen.height - 1) return true
  }
  return false
}

if (typeof module !== "undefined") {
  module.exports = {
    barSizeFor: barSizeFor,
    fullscreenOn: fullscreenOn,
    centerBesideRight: centerBesideRight,
    cornerInset: cornerInset,
    cutoutPending: cutoutPending,
    cutoutTop: cutoutTop,
    isDrawnSlot: isDrawnSlot,
    matchPanel: matchPanel,
    notchEars: notchEars,
    notchSafeArea: notchSafeArea,
    notchFloor: notchFloor,
    parseCutouts: parseCutouts,
    parseScreens: parseScreens,
    parseRandrModes: parseRandrModes,
    pickDrawnSlot: pickDrawnSlot,
    pickPanelSlot: pickPanelSlot,
    nearestDropTarget: nearestDropTarget,
    centerDropTarget: centerDropTarget,
    centerDropZone: centerDropZone,
    traySectionDropTarget: traySectionDropTarget,
    sectionDropZone: sectionDropZone,
    dropRoom: dropRoom,
    sectionRows: sectionRows,
    layoutWidgets: layoutWidgets,
    narrowLayout: narrowLayout,
    narrowPages: narrowPages,
    narrowPageOf: narrowPageOf,
    notchPages: notchPages,
    notchWidgetLayout: notchWidgetLayout,
    overflowPageIndex: overflowPageIndex,
    fadeShares: fadeShares,
    roomLengths: roomLengths,
    moveEntry: moveEntry,
    removeEntry: removeEntry,
    dragDistanceOutside: dragDistanceOutside,
    navigationRegions: navigationRegions,
    slotEdge: slotEdge,
    sections: sections,
    normalizePosition: normalizePosition,
    entrySettings: entrySettings,
    entryId: entryId,
    moduleString: moduleString,
    expandPath: expandPath,
    customModuleSafeName: customModuleSafeName,
    customModuleType: customModuleType,
    customModulePath: customModulePath
  }
}
