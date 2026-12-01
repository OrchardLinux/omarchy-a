import QtQuick

// A cancellable asynchronous GET. A superseded response belongs to the old
// location and must not update the card or consume the new retry budget.
QtObject {
  id: root
  required property int timeoutMs
  property string userAgent: ""
  property var request: null
  readonly property bool running: request !== null
  signal finished(string text)

  function cancel() {
    var previous = request
    request = null
    deadline.stop()
    if (previous) previous.abort()
  }
  function get(url) {
    cancel()
    var xhr = new XMLHttpRequest()
    request = xhr
    xhr.onreadystatechange = function() {
      if (root.request !== xhr || xhr.readyState !== XMLHttpRequest.DONE) return
      deadline.stop()
      root.request = null
      root.finished(xhr.status >= 200 && xhr.status < 300 ? xhr.responseText : "")
    }
    xhr.open("GET", url)
    if (userAgent) xhr.setRequestHeader("User-Agent", userAgent)
    deadline.restart()
    xhr.send()
  }
  readonly property Timer deadline: Timer {
    interval: root.timeoutMs
    onTriggered: { root.cancel(); root.finished("") }
  }
  Component.onDestruction: cancel()
}
