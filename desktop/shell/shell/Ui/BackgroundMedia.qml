import QtQuick
import qs.Commons

// The shell draws stills only. OWE owns video backgrounds on the desktop, and
// it feeds the lock screen through its own socket.
Item {
  id: root

  property string path: ""
  property int version: 0
  // Unversioned images cache by path. A caller whose version changes with every
  // new file, as the lock's does, may cache too: the version is in the URL.
  property bool asynchronous: true
  property bool cached: version === 0
  // A caller that knows the size its screen needs, in physical pixels, sets
  // constrainDecode and decodeSize. The image then waits for that size rather
  // than decoding at the file's native size first.
  property bool constrainDecode: false
  property size decodeSize: Qt.size(0, 0)
  // Draw from a frame of the image kept in a texture, and unload the image:
  // a loaded image keeps its decoded pixels in RAM beside its texture.
  property bool grabbed: false
  // A compressed texture is small in RAM as it is; a frame of it is not.
  readonly property bool keepsFrame: grabbed && !path.endsWith(".ktx")
  readonly property var current: imageLoader.item
  readonly property bool ready: still.held || (current ? current.ready : false)
  // The file behind path could not be loaded, as when it was deleted.
  readonly property bool failed: current ? current.failed : false
  readonly property bool video: Util.isVideoPath(path)
  // Cache-bust images selected in a running lock session, so a theme switch
  // that replaces the file behind an unchanged path shows the new pixels.
  readonly property url imageUrl: path && !video ? Util.fileUrl(path) + (version ? "?v=" + version : "") : ""

  readonly property bool wanted: path !== "" && !video

  // The whole decode, so a turned screen draws from the same frame.
  Item {
    id: frame
    readonly property real cover: root.keepsFrame && root.decodeSize.width > 0 && root.decodeSize.height > 0
      ? Math.max(root.width / root.decodeSize.width, root.height / root.decodeSize.height) : 0
    anchors.centerIn: parent
    width: cover > 0 ? root.decodeSize.width * cover : root.width
    height: cover > 0 ? root.decodeSize.height * cover : root.height

    Loader {
      id: imageLoader
      anchors.fill: parent
      active: root.wanted && !still.held
      sourceComponent: imageComponent
    }
  }

  ShaderEffectSource {
    id: still
    property bool held: false
    property int grabs: 0
    readonly property string key: root.imageUrl + " " + root.decodeSize.width + "x" + root.decodeSize.height
    onKeyChanged: held = false
    anchors.fill: frame
    visible: root.keepsFrame && root.wanted
    sourceItem: root.keepsFrame ? frame : null
    hideSource: true
    live: false
    textureSize: root.constrainDecode ? root.decodeSize : Qt.size(0, 0)
    function grab() {
      grabs = 0
      scheduleUpdate()
    }
    // The first report after the image is ready can be of a frame grabbed
    // before it was: the image goes after the second.
    onScheduledUpdateCompleted: {
      if (!root.current || !root.current.ready) return
      grabs += 1
      if (grabs < 2) scheduleUpdate()
      else held = true
    }
  }

  // Another window, or a new scene graph, has lost the frame.
  Window.onWindowChanged: still.held = false
  Connections {
    target: root.Window.window
    function onSceneGraphInitialized() { still.held = false }
  }

  Component {
    id: imageComponent

    Image {
      readonly property bool ready: status === Image.Ready
      readonly property bool failed: status === Image.Error
      readonly property int targetWidth: root.constrainDecode ? root.decodeSize.width : Math.ceil(width * Screen.devicePixelRatio)
      readonly property int targetHeight: root.constrainDecode ? root.decodeSize.height : Math.ceil(height * Screen.devicePixelRatio)
      onReadyChanged: if (ready && root.keepsFrame) still.grab()
      source: targetWidth > 0 && targetHeight > 0 ? root.imageUrl : ""
      fillMode: Image.PreserveAspectCrop
      asynchronous: root.asynchronous
      retainWhileLoading: root.asynchronous
      cache: root.cached
      sourceSize.width: targetWidth
      sourceSize.height: targetHeight
    }
  }
}
