import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Commons as Commons

// Slim non-overlapping Rune-styled vertical scrollbar attached to a sibling
// ListView/Flickable via `ScrollBar.vertical: <id>`.
ScrollBar {
  id: root

  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property Flickable target: null

  readonly property bool needed: target ? (target.contentHeight > target.height + 1) : false

  orientation: Qt.Vertical
  visible: needed
  width: needed ? Style.space(8) : 0
  policy: ScrollBar.AlwaysOn
  hoverEnabled: true
  topPadding: Style.space(2)
  bottomPadding: Style.space(2)
  leftPadding: Style.space(2)
  rightPadding: Style.space(2)

  contentItem: Rectangle {
    visible: root.needed
    implicitWidth: Style.space(4)
    radius: width / 2
    color: root.pressed
      ? root.accent
      : (root.hovered ? Util.alpha(root.foreground, 0.48) : Util.alpha(root.foreground, 0.22))

    Behavior on color {
      enabled: !Style.reduceMotion
      ColorAnimation { duration: Style.duration(110); easing.type: Easing.OutCubic }
    }
  }

  background: Rectangle {
    color: "transparent"
  }
}
