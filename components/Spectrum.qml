import QtQuick
import qs.Commons

// Ten smoothed bands from cliamp's real visualizer stream. The service runs
// visstream only while this view is visible and playback is running.
Item {
  id: root

  property var bands: []
  property color color: "#ffffff"
  property bool active: false

  implicitHeight: Style.space(34)

  Row {
    anchors.fill: parent
    spacing: Math.max(1, Style.space(2))

    Repeater {
      model: 10
      Item {
        required property int index
        width: (root.width - (9 * Math.max(1, Style.space(2)))) / 10
        height: root.height

        Rectangle {
          anchors.bottom: parent.bottom
          width: parent.width
          height: root.active
            ? Math.max(Style.space(2), root.height * Math.max(0.03, Number(root.bands[index] || 0)))
            : Math.max(Style.space(1), root.height * 0.04)
          radius: Math.min(width / 2, Style.space(2))
          color: root.color
          opacity: root.active ? 0.35 + 0.65 * Math.min(1, Number(root.bands[index] || 0) * 1.6) : 0.18
        }
      }
    }
  }
}
