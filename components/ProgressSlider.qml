import QtQuick
import qs.Commons
import qs.Commons as Commons

// Direct-bound playback progress slider. Unlike PanelSlider, its knob/fill
// always track `value` (the live service position) without relying on an
// internal liveValue copy that can stop following value changes.
Item {
  id: root

  property real value: 0
  property real maximum: 1
  property bool dragging: false
  property real scrubValue: 0
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent

  signal scrub(real value)
  signal scrubCanceled()
  signal seek(real value)

  readonly property real range: Math.max(0.0001, maximum)
  readonly property real progress: {
    var shown = dragging ? scrubValue : value
    return Math.max(0, Math.min(1, shown / range))
  }
  readonly property bool _hot: mouseArea.containsMouse || root.dragging
  readonly property bool mirrored: LayoutMirroring.enabled
  readonly property color trackColor: Util.alpha(root.foreground, 0.16)
  readonly property color knobBorderColor: root.accent
  readonly property real baseTrackHeight: Math.max(4, Math.round(Style.spacing.controlHeight * 0.11))
  readonly property real activeTrackHeight: _hot ? baseTrackHeight + Style.space(2) : baseTrackHeight
  readonly property real idleKnobSize: Style.space(12)
  readonly property real hotKnobSize: Style.space(14)
  readonly property real knobSize: _hot ? hotKnobSize : idleKnobSize

  implicitWidth: Style.space(200)
  implicitHeight: Math.max(Style.space(22), hotKnobSize + Style.spacing.md)

  function trackX(fraction) {
    return track.x + track.width * (root.mirrored ? 1 - fraction : fraction)
  }

  function valueFromX(x) {
    if (track.width <= 0) return 0
    var fraction = Math.max(0, Math.min(1, (x - track.x) / track.width))
    if (root.mirrored) fraction = 1 - fraction
    return fraction * range
  }

  Rectangle {
    id: track
    anchors.verticalCenter: parent.verticalCenter
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.leftMargin: root.hotKnobSize / 2
    anchors.rightMargin: root.hotKnobSize / 2
    height: root.activeTrackHeight
    radius: height / 2
    color: root.trackColor

    Behavior on height {
      enabled: !Style.reduceMotion
      NumberAnimation { duration: Style.duration(90); easing.type: Easing.OutCubic }
    }
  }

  Rectangle {
    id: fill
    anchors.verticalCenter: track.verticalCenter
    anchors.left: track.left
    height: track.height
    radius: track.radius
    color: root.accent
    width: track.width * root.progress
  }

  Rectangle {
    id: knob
    width: root.knobSize
    height: root.knobSize
    radius: width / 2
    color: root.foreground
    border.color: root.knobBorderColor
    border.width: Math.max(2, Style.space(2))
    anchors.verticalCenter: track.verticalCenter
    x: root.trackX(root.progress) - width / 2

    Behavior on width {
      enabled: !Style.reduceMotion
      NumberAnimation { duration: Style.duration(90); easing.type: Easing.OutCubic }
    }

    Behavior on height {
      enabled: !Style.reduceMotion
      NumberAnimation { duration: Style.duration(90); easing.type: Easing.OutCubic }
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
      if (!root.enabled || wheel.angleDelta.y === 0) return
      var delta = wheel.angleDelta.y > 0 ? 1 : -1
      root.seek(Math.max(0, Math.min(root.maximum, root.value + delta)))
    }
  }
}
