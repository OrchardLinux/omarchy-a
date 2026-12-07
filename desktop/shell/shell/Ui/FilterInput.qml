import QtQuick
import Quickshell

// The search line of a keyboard-driven panel. It is a TextInput because Qt
// hands input-method text (fcitx5 composing Japanese, Chinese or Korean) only
// to text-input items; a Text fed by Keys.onPressed never receives it.
TextInput {
  id: root

  // Sees every key first; whatever it leaves unaccepted is typed here.
  property Item keyHandler: null

  // Panels open with focus here, so typing filters at once; on a touch
  // screen they do not: a field with focus brings up the on-screen keyboard
  // (the keyboard service's rule), and a panel opening is no one asking to
  // type. A tap on it gives it focus there, and the panel's own key handler
  // has the keys meanwhile.
  focus: Quickshell.env("OMARCHY_TOUCH_MODE") !== "1"
  clip: true
  activeFocusOnPress: false
  TapHandler {
    onTapped: {
      root.forceActiveFocus()
      // Qt asks only when it thinks the keyboard is hidden, and it is not told
      // when the person swipes it away: hide first, so show asks again. The
      // policy holds a hide back a moment, so an open keyboard does not blink.
      Qt.inputMethod.hide()
      Qt.inputMethod.show()
    }
  }
  Keys.priority: Keys.BeforeItem
  Keys.forwardTo: keyHandler ? [keyHandler] : []
  // Alt and Super chords are shortcuts, never text.
  Keys.onPressed: function(event) {
    if (event.modifiers & (Qt.AltModifier | Qt.MetaModifier)) event.accepted = true
  }

  // Append-only: the panel owns Left and Right, so the caret stays hidden at
  // the end. An empty delegate holds it hidden; cursorVisible returns on focus.
  cursorDelegate: Item {}
  onCursorPositionChanged: if (cursorPosition !== length) cursorPosition = length
  onSelectedTextChanged: if (selectedText) deselect()
}
