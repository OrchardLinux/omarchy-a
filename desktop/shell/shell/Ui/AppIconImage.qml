import QtQuick
import qs.Commons

Image {
  property real outputScale: Screen.devicePixelRatio
  readonly property int pixelSize: Math.round(width * outputScale)
  // Qt applies DPR itself to SVGs and image providers. Ordinary PNGs
  // (including the raster cache) take a sourceSize in physical pixels.
  readonly property bool scalable: /^image:|\.(svgz?|pdf)([?#]|$)/i.test(String(source))
  sourceSize: Qt.size(scalable ? width : pixelSize, scalable ? height : Math.round(height * outputScale))
  cache: true
  fillMode: Image.PreserveAspectFit
  smooth: true
  mipmap: !Lite.enabled
}
