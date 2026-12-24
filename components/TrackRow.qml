import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "../Model.js" as Model

// One queue, search or browse row. Text is always plain: titles, artists and
// radio metadata arrive from providers and embedded tags.
Item {
  id: root

  property var track: null
  property string indexText: ""
  property string title: track ? Model.trackTitle(track) : ""
  property string subtitle: ""
  property string detail: ""
  property bool active: false
  property bool selected: false
  property bool showRemove: false
  property bool showQueue: false
  property string queueTooltip: ""
  property string removeTooltip: ""
  property string trailing: ""
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent

  readonly property string uiFont: Style.font.family
  readonly property string monoFont: Style.font.family
  readonly property int controlRadius: Math.max(Style.cornerRadius, 6)
  readonly property color secondaryForeground: Util.alpha(root.foreground, 0.72)
  readonly property color mutedForeground: Util.alpha(root.foreground, 0.48)
  readonly property color restFill: Util.alpha(root.foreground, 0)
  readonly property color restBorder: Util.alpha(root.foreground, 0)
  readonly property bool rowHovered: mouseArea.containsMouse || queueBtn.hot || removeBtn.hot
  readonly property bool revealActions: rowHovered || root.selected

  signal activated()
  signal removeRequested()
  signal queueRequested()

  implicitHeight: Style.space(46)

  Item {
    id: visualRow
    anchors.fill: parent
    scale: mouseArea.pressed ? 0.99 : 1.0

    Behavior on scale {
      enabled: !Style.reduceMotion
      NumberAnimation { duration: Style.duration(90); easing.type: Easing.OutCubic }
    }

    Rectangle {
      id: bg
      anchors.fill: parent
      radius: root.controlRadius
      color: mouseArea.pressed
        ? Util.alpha(root.foreground, 0.12)
        : (root.active
          ? Util.alpha(root.accent, 0.13)
          : ((root.rowHovered || root.selected) ? Util.alpha(root.foreground, 0.075) : root.restFill))
      border.width: 1
      border.color: root.active
        ? Util.alpha(root.accent, 0.24)
        : ((root.rowHovered || root.selected) ? Util.alpha(root.foreground, 0.12) : root.restBorder)

      Behavior on color {
        enabled: !Style.reduceMotion
        ColorAnimation { duration: Style.duration(110); easing.type: Easing.OutCubic }
      }
      Behavior on border.color {
        enabled: !Style.reduceMotion
        ColorAnimation { duration: Style.duration(110); easing.type: Easing.OutCubic }
      }
    }

    // Thin left accent indicator bar on the currently playing track.
    Rectangle {
      id: activeBar
      visible: root.active
      anchors.left: parent.left
      anchors.leftMargin: Style.space(2)
      anchors.verticalCenter: parent.verticalCenter
      width: Math.max(2, Style.space(3))
      height: Math.max(Style.space(16), parent.height - Style.space(16))
      radius: width / 2
      color: root.accent
    }

    MouseArea {
      id: mouseArea
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: root.activated()
    }

    Item {
      id: row
      anchors.fill: parent
      anchors.leftMargin: root.active ? Style.space(10) : Style.space(8)
      anchors.rightMargin: Style.space(6)

      readonly property real trackDuration: root.track ? Number(root.track.duration_secs || root.track.duration || 0) : 0

      Row {
        id: leftGroup
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(6)

        Text {
          visible: root.indexText !== ""
          width: visible ? Style.space(22) : 0
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.indexText
          color: root.active ? root.accent : root.mutedForeground
          font.family: root.monoFont
          font.pixelSize: Style.font.caption
          horizontalAlignment: Text.AlignRight
        }

        Text {
          visible: root.active
          width: visible ? Style.space(12) : 0
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: "󰐊"
          color: root.accent
          font.family: root.monoFont
          font.pixelSize: Style.font.caption
        }
      }

      Row {
        id: rightGroup
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(6)

        Text {
          id: durationText
          anchors.verticalCenter: parent.verticalCenter
          visible: text !== ""
          textFormat: Text.PlainText
          text: root.detail !== "" ? root.detail
            : (row.trackDuration > 0 ? Model.formatTime(row.trackDuration) : "")
          color: root.mutedForeground
          font.family: root.detail !== "" ? root.uiFont : root.monoFont
          font.pixelSize: Style.font.caption
        }

        Row {
          id: actions
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(2)

          Button {
            id: queueBtn
            visible: root.showQueue
            enabled: root.showQueue && root.revealActions
            opacity: root.revealActions ? 1.0 : 0.0
            iconText: "󰐑"
            bordered: false
            focusable: false
            radius: root.controlRadius
            foreground: root.secondaryForeground
            accent: root.accent
            horizontalPadding: Style.space(5)
            verticalPadding: Style.space(4)
            tooltipText: root.queueTooltip
            onClicked: root.queueRequested()

            Behavior on opacity {
              enabled: !Style.reduceMotion
              NumberAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
            }
          }

          Button {
            id: removeBtn
            visible: root.showRemove
            enabled: root.showRemove && root.revealActions
            opacity: root.revealActions ? 1.0 : 0.0
            iconText: "󰅖"
            bordered: false
            focusable: false
            radius: root.controlRadius
            foreground: root.secondaryForeground
            accent: root.accent
            horizontalPadding: Style.space(5)
            verticalPadding: Style.space(4)
            tooltipText: root.removeTooltip
            onClicked: root.removeRequested()

            Behavior on opacity {
              enabled: !Style.reduceMotion
              NumberAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
            }
          }

          Text {
            anchors.verticalCenter: parent.verticalCenter
            visible: root.trailing !== ""
            textFormat: Text.PlainText
            text: root.trailing
            color: root.mutedForeground
            font.family: root.monoFont
            font.pixelSize: Style.font.caption
          }
        }
      }

      Column {
        anchors.left: leftGroup.right
        anchors.leftMargin: leftGroup.width > 0 ? Style.space(8) : 0
        anchors.right: rightGroup.left
        anchors.rightMargin: rightGroup.width > 0 ? Style.space(8) : 0
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(2)

        Text {
          width: parent.width
          textFormat: Text.PlainText
          text: root.title || Model.basename(root.track ? root.track.path : "")
          color: root.active ? root.accent : root.foreground
          font.family: root.uiFont
          font.pixelSize: Style.font.body
          font.weight: root.active ? Font.Medium : Font.Normal
          elide: Text.ElideRight
        }

        Text {
          width: parent.width
          visible: text !== ""
          textFormat: Text.PlainText
          text: root.subtitle
          color: root.secondaryForeground
          font.family: root.uiFont
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }
    }
  }
}
