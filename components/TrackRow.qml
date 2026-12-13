import QtQuick
import qs.Commons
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
  property color foreground: "#ffffff"
  property color accent: "#88aaff"

  signal activated()
  signal removeRequested()
  signal queueRequested()

  implicitHeight: Style.space(46)

  Rectangle {
    anchors.fill: parent
    radius: Style.cornerRadius
    color: root.active
      ? Style.selectedFillFor(root.foreground, root.accent)
      : ((mouseArea.containsMouse || root.selected) ? Style.hoverFillFor(root.foreground, root.accent) : "transparent")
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
    anchors.leftMargin: Style.space(8)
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
        color: root.active ? root.accent : Qt.darker(root.foreground, 1.5)
        font.family: Style.font.family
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
        font.family: Style.font.family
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
        color: Qt.darker(root.foreground, 1.6)
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
      }

      Row {
        id: actions
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(1)

        Button {
          visible: root.showQueue
          iconText: "󰐑"
          bordered: false
          focusable: false
          horizontalPadding: Style.space(4)
          verticalPadding: Style.space(4)
          tooltipText: root.queueTooltip
          onClicked: root.queueRequested()
        }

        Button {
          visible: root.showRemove
          iconText: "󰅖"
          bordered: false
          focusable: false
          horizontalPadding: Style.space(4)
          verticalPadding: Style.space(4)
          tooltipText: root.removeTooltip
          onClicked: root.removeRequested()
        }

        Text {
          anchors.verticalCenter: parent.verticalCenter
          visible: root.trailing !== ""
          textFormat: Text.PlainText
          text: root.trailing
          color: Qt.darker(root.foreground, 1.55)
          font.family: Style.font.family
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
      spacing: Style.space(1)

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: root.title || Model.basename(root.track ? root.track.path : "")
        color: root.foreground
        font.family: Style.font.family
        font.pixelSize: Style.font.body
        font.bold: root.active
        elide: Text.ElideRight
      }

      Text {
        width: parent.width
        visible: text !== ""
        textFormat: Text.PlainText
        text: root.subtitle
        color: Qt.darker(root.foreground, 1.5)
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }
    }
  }
}
