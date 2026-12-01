import QtQuick

// A bar button and its IPC remain live. A host such as Control Center can
// also use content directly without constructing a separate popup window.
OnDemandLoader {
  id: loader
  required property Item anchorItem
  required property QtObject bar
  property var owner: null
  property bool open: false
  property bool centerOnBar: false
  property bool yielding: false
  property Item focusTarget: null
  property int contentWidth: 0
  property int contentHeight: 0
  property Component content
  readonly property Item loadedContent: item ? item.loadedContent : null
  readonly property real loadedContentHeight: item ? item.loadedContentHeight : 0

  function ensureContent() { return load().ensureContent() }
  function fittedContentWidth(width, cap) { return item ? item.fittedContentWidth(width, cap) : width }
  function fittedContentHeight(height, cap) { return item ? item.fittedContentHeight(height, cap) : height }

  keepAlive: !!item && item.visible
  requested: open
  sourceComponent: KeyboardPanel {
    anchorItem: loader.anchorItem
    owner: loader.owner
    bar: loader.bar
    open: !!loader.item && loader.open
    centerOnBar: loader.centerOnBar
    yielding: loader.yielding
    focusTarget: loader.focusTarget
    contentWidth: loader.contentWidth
    contentHeight: loader.contentHeight
    content: loader.content
  }
}
