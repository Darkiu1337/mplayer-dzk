import QtQuick
import qs.Commons

// A calm four-bar equalizer for the bar. It is intentionally procedural: the
// real spectrum costs a cliamp process, so the audio-reactive version lives in
// the panel where it is only alive while visible.
Item {
  id: root

  property bool active: false
  property color color: Qt.rgba(1, 1, 1, 0.6)
  property int barCount: 4
  property real phase: 0

  implicitWidth: eqRow.implicitWidth
  implicitHeight: Style.space(13)

  Timer {
    interval: 70
    repeat: true
    running: root.active && !Style.reduceMotion
    onTriggered: root.phase += 0.24
  }

  Row {
    id: eqRow
    anchors.centerIn: parent
    spacing: Math.max(1, Style.space(1))

    Repeater {
      model: root.barCount
      Rectangle {
        required property int index
        width: Math.max(1, Style.space(2))
        height: root.active
          ? Style.space(3 + 7 * Math.abs(Math.sin(root.phase + index * 0.85 + 0.4)))
          : Math.max(2, Style.space(2))
        radius: width / 2
        color: root.color
        anchors.verticalCenter: parent.verticalCenter
      }
    }
  }
}
