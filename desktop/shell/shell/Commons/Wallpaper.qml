pragma Singleton

import QtQuick

// Qt shares a decoded image by URL and requested size. The desktop, lock
// surface and its wake preload all display the same still on a given output.
QtObject {
  property int revision: 0

  function decodeSize(native, width, height) {
    if (native && native.width > 0 && native.height > 0
        && (native.width < width || native.height < height))
      return Qt.size(native.width, native.height)
    return Qt.size(width, height)
  }
}
