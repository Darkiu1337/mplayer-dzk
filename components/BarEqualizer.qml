import QtQuick
import qs.Commons
import qs.Commons as Commons

// A calm four-bar equalizer for the bar. Kept lightweight and procedural so
// it stays zero-cost while music plays.
Item {
  id: root

  property bool active: false
  property color color: Util.alpha(Commons.Color.accent, 0.85)
  property int barCount: 4
  property real phase: 0

  implicitWidth: eqRow.implicitWidth
  implicitHeight: Style.space(13)

  Timer {
    interval: 70
    repeat: true
    running: root.active && !Style.reduceMotion
    onTriggered: root.phase = (root.phase + 0.24) % (Math.PI * 2)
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

        Behavior on height {
          enabled: !Style.reduceMotion
          NumberAnimation { duration: Style.duration(70); easing.type: Easing.OutCubic }
        }
      }
    }
  }
}
