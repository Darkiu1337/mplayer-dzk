import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "../Model.js" as Model

Item {
  id: root

  property var service: null
  property var strings: null
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property bool textEditing: false

  readonly property var queue: service ? service.queue : []
  readonly property var nextUp: service ? service.playNext : []

  implicitHeight: content.implicitHeight

  function setCursor(index) {
    if (!service || queue.length === 0) return
    var next = Math.max(0, Math.min(queue.length - 1, Number(index) || 0))
    queueList.currentIndex = next
    queueList.positionViewAtIndex(next, ListView.Contain)
  }

  function moveCursor(dx, dy) {
    if (dy === 0) return
    setCursor(queueList.currentIndex + dy)
  }

  function activate(modifiers) {
    if (!service || queue.length === 0) return
    service.playQueueIndex(queueList.currentIndex)
  }

  function removeSelected() {
    if (!service || queue.length === 0) return
    service.removeQueueIndex(queueList.currentIndex)
  }

  function reorder(direction) {
    if (!service || queue.length === 0) return
    var target = queueList.currentIndex + Number(direction || 0)
    if (target < 0 || target >= queue.length) return
    service.moveQueueIndex(queueList.currentIndex, direction)
    setCursor(target)
  }

  function handleText(text, modifiers) {}

  function totalLabel() {
    var seconds = Model.totalDuration(queue)
    return seconds > 0 ? Model.formatTime(seconds) : ""
  }

  Component.onCompleted: {
    if (service && service.index >= 0) setCursor(service.index)
  }

  onQueueChanged: if (queueList.currentIndex >= queue.length) setCursor(Math.max(0, queue.length - 1))

  Item {
    id: content
    anchors.fill: parent

    Item {
      id: header
      width: parent.width
      height: Style.space(26)

      Row {
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(8)

        Text {
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.strings.tn("queue.count", root.service ? root.service.queueTotal : root.queue.length).arg(Commons.I18n.formatNumber(root.service ? root.service.queueTotal : root.queue.length))
          color: root.foreground
          font.family: Style.font.family
          font.pixelSize: Style.font.body
          font.bold: true
        }

        Text {
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          visible: text !== ""
          text: root.totalLabel()
          color: Qt.darker(root.foreground, 1.5)
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
        }
      }

      Button {
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        visible: root.queue.length > 0
        text: root.strings.t("queue.clear")
        bordered: false
        focusable: false
        fontSize: Style.font.caption
        onClicked: if (root.service) root.service.clearQueue()
      }
    }

    Text {
      anchors.centerIn: parent
      visible: root.queue.length === 0
      width: parent.width - Style.space(24)
      textFormat: Text.PlainText
      text: root.strings.t("queue.empty")
      color: Qt.darker(root.foreground, 1.4)
      font.family: Style.font.family
      font.pixelSize: Style.font.body
      horizontalAlignment: Text.AlignHCenter
      wrapMode: Text.WordWrap
    }

    ListView {
      id: queueList
      anchors.top: header.bottom
      anchors.bottom: nextBox.visible ? nextBox.top : parent.bottom
      anchors.left: parent.left
      anchors.right: parent.right
      clip: true
      spacing: Style.space(1)
      model: root.queue
      boundsBehavior: Flickable.StopAtBounds
      currentIndex: 0

      delegate: TrackRow {
        required property var modelData
        required property int index
        width: queueList.width
        track: modelData
        indexText: String(index + 1)
        subtitle: modelData ? (modelData.artist || modelData.genre || "") : ""
        active: index === (root.service ? root.service.index : -1)
        selected: index === queueList.currentIndex
        showRemove: true
        showQueue: false
        foreground: root.foreground
        accent: root.accent
        removeTooltip: root.strings.t("queue.remove")
        onActivated: {
          queueList.currentIndex = index
          if (root.service) root.service.playQueueIndex(index)
        }
        onRemoveRequested: if (root.service) root.service.removeQueueIndex(index)
      }
    }

    Column {
      id: nextBox
      width: parent.width
      anchors.bottom: parent.bottom
      spacing: Style.space(2)
      visible: root.nextUp.length > 0
      height: visible ? Math.min(Style.space(138), Style.space(28) + root.nextUp.length * Style.space(40)) : 0

      Item {
        width: parent.width
        height: Style.space(24)

        Text {
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.strings.t("queue.next")
          color: root.foreground
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
          font.bold: true
        }

        Button {
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          text: root.strings.t("queue.clearNext")
          bordered: false
          focusable: false
          fontSize: Style.font.caption
          onClicked: if (root.service) root.service.clearPlayNext()
        }
      }

      ListView {
        id: nextUpList
        width: parent.width
        height: parent.height - Style.space(26)
        clip: true
        spacing: Style.space(1)
        model: root.nextUp
        boundsBehavior: Flickable.StopAtBounds

        delegate: TrackRow {
          required property var modelData
          required property int index
          width: nextUpList.width
          track: modelData
          indexText: ""
          subtitle: modelData ? (modelData.artist || modelData.genre || "") : ""
          showRemove: true
          showQueue: false
          foreground: root.foreground
          accent: root.accent
          removeTooltip: root.strings.t("queue.removeNext")
          onActivated: if (root.service) root.service.playNextItem(index, modelData)
          onRemoveRequested: if (root.service) root.service.removePlayNext(index)
        }
      }
    }
  }
}
