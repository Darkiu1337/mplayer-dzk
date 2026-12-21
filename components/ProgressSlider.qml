import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Direct-bound playback progress slider. Unlike PanelSlider, its knob/fill
// always track `value` (the live service position) without relying on an
// internal liveValue copy that can stop following value changes.
Item {
  id: root

  property real value: 0
  property real maximum: 1
  property bool dragging: false
  property real scrubValue: 0

  signal scrub(real value)
  signal scrubCanceled()
  signal seek(real value)

  readonly property real range: Math.max(0.0001, maximum)
  readonly property real progress: {
    var shown = dragging ? scrubValue : value
    return Math.max(0, Math.min(1, shown / range))
  }
  readonly property color foreground: Commons.Color.foreground
  readonly property color trackColor: Qt.rgba(foreground.r, foreground.g, foreground.b, 0.22)
  readonly property color knobBorderColor: Commons.Color.background
  readonly property real trackHeight: Math.max(4, Math.round(Style.spacing.controlHeight * 0.11))
  readonly property real knobSize: Math.max(14, Math.round(Style.spacing.controlHeight * 0.38))

  implicitWidth: Style.space(200)
  implicitHeight: Math.max(Style.space(22), knobSize + Style.spacing.md)

  function valueFromX(x) {
    if (track.width <= 0) return 0
    var fraction = Math.max(0, Math.min(1, (x - track.x) / track.width))
    return fraction * range
  }

  Rectangle {
    id: track
    anchors.verticalCenter: parent.verticalCenter
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.leftMargin: root.knobSize / 2
    anchors.rightMargin: root.knobSize / 2
    height: root.trackHeight
    radius: height / 2
    color: root.trackColor
  }

  Rectangle {
    id: fill
    anchors.verticalCenter: track.verticalCenter
    anchors.left: track.left
    height: track.height
    radius: track.radius
    color: root.foreground
    width: track.width * root.progress
  }

  Rectangle {
    id: knob
    width: root.knobSize
    height: root.knobSize
    radius: root.knobSize / 2
    color: root.foreground
    border.color: root.knobBorderColor
    border.width: Math.max(1, Style.space(2))
    anchors.verticalCenter: track.verticalCenter
    x: track.x + track.width * root.progress - width / 2
    scale: mouseArea.containsMouse || root.dragging ? 1.15 : 1.0

    Behavior on scale {
      enabled: !Style.reduceMotion
      NumberAnimation { duration: 110; easing.type: Easing.OutCubic }
    }
  }

  MouseArea {
    id: mouseArea
    anchors.fill: parent
    hoverEnabled: true
    cursorShape: root.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
    acceptedButtons: Qt.LeftButton

    onPressed: function(mouse) {
      if (!root.enabled) return
      root.dragging = true
      root.scrubValue = root.valueFromX(mouse.x)
      root.scrub(root.scrubValue)
    }
    onPositionChanged: function(mouse) {
      if (!root.dragging) return
      var next = root.valueFromX(mouse.x)
      if (next !== root.scrubValue) {
        root.scrubValue = next
        root.scrub(next)
      }
    }
    onReleased: function(mouse) {
      if (!root.dragging) return
      root.dragging = false
      root.seek(root.scrubValue)
    }
    onCanceled: {
      if (!root.dragging) return
      root.dragging = false
      root.scrubCanceled()
    }
    onWheel: function(wheel) {
      if (!root.enabled) return
      var delta = wheel.angleDelta.y > 0 ? 1 : -1
      root.seek(Math.max(0, Math.min(root.maximum, root.value + delta)))
    }
  }
}
