import QtQuick
import QtQuick.Controls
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

  readonly property string uiFont: Style.font.family
  readonly property string monoFont: Style.font.family
  readonly property int controlRadius: Math.max(Style.cornerRadius, 6)
  readonly property color secondaryForeground: Util.alpha(root.foreground, 0.72)
  readonly property color mutedForeground: Util.alpha(root.foreground, 0.48)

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
      height: Style.space(28)

      Row {
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(8)

        Text {
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.strings.tn("queue.count", root.service ? root.service.queueTotal : root.queue.length).arg(Commons.I18n.formatNumber(root.service ? root.service.queueTotal : root.queue.length))
          color: root.foreground
          font.family: root.uiFont
          font.pixelSize: Style.font.body
          font.weight: Font.Medium
        }

        Text {
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          visible: text !== ""
          text: root.totalLabel()
          color: root.mutedForeground
          font.family: root.monoFont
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
        radius: root.controlRadius
        foreground: root.secondaryForeground
        accent: root.accent
        fontFamily: root.uiFont
        fontSize: Style.font.caption
        horizontalPadding: Style.space(8)
        verticalPadding: Style.space(4)
        onClicked: if (root.service) root.service.clearQueue()
      }
    }

    PanelSeparator {
      id: headerSep
      anchors.top: header.bottom
      anchors.topMargin: Style.space(4)
      width: parent.width
      foreground: root.foreground
      strength: 0.11
    }

    Text {
      anchors.centerIn: queueContainer
      visible: root.queue.length === 0
      width: parent.width - Style.space(24)
      textFormat: Text.PlainText
      text: root.strings.t("queue.empty")
      color: root.mutedForeground
      font.family: root.uiFont
      font.pixelSize: Style.font.body
      horizontalAlignment: Text.AlignHCenter
      wrapMode: Text.WordWrap
    }

    Item {
      id: queueContainer
      anchors.top: headerSep.bottom
      anchors.topMargin: Style.space(6)
      anchors.bottom: nextBox.visible ? nextBox.top : parent.bottom
      anchors.bottomMargin: nextBox.visible ? Style.space(6) : 0
      anchors.left: parent.left
      anchors.right: parent.right

      ListView {
        id: queueList
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.rightMargin: queueScrollBar.visible ? Style.space(10) : 0
        clip: true
        pixelAligned: true
        spacing: Style.space(2)
        model: root.queue
        boundsBehavior: Flickable.StopAtBounds
        currentIndex: 0
        ScrollBar.vertical: queueScrollBar

        WheelScroll {
          flickable: queueList
          stepHeight: Style.space(48)
        }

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

      RuneScrollBar {
        id: queueScrollBar
        anchors.top: queueList.top
        anchors.bottom: queueList.bottom
        anchors.right: parent.right
        target: queueList
        foreground: root.foreground
        accent: root.accent
      }
    }

    Column {
      id: nextBox
      width: parent.width
      anchors.bottom: parent.bottom
      spacing: Style.space(4)
      visible: root.nextUp.length > 0
      // TrackRow.implicitHeight is Style.space(46) + Style.space(2) spacing = Style.space(48).
      height: visible ? Math.min(Style.space(178), Style.space(34) + root.nextUp.length * Style.space(48)) : 0

      PanelSeparator {
        id: nextSep
        width: parent.width
        foreground: root.foreground
        strength: 0.11
      }

      Item {
        id: nextHeader
        width: parent.width
        height: Style.space(24)

        PanelSectionHeader {
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          text: root.strings.t("queue.next").toUpperCase()
          foreground: root.foreground
          color: root.mutedForeground
          fontFamily: root.uiFont
          font.letterSpacing: 0.8
          font.weight: Font.Medium
        }

        Button {
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          text: root.strings.t("queue.clearNext")
          bordered: false
          focusable: false
          radius: root.controlRadius
          foreground: root.secondaryForeground
          accent: root.accent
          fontFamily: root.uiFont
          fontSize: Style.font.caption
          horizontalPadding: Style.space(8)
          verticalPadding: Style.space(3)
          onClicked: if (root.service) root.service.clearPlayNext()
        }
      }

      Item {
        width: parent.width
        height: Math.max(0, nextBox.height - nextSep.height - nextHeader.height - Style.space(8))

        ListView {
          id: nextUpList
          anchors.top: parent.top
          anchors.bottom: parent.bottom
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.rightMargin: nextUpScrollBar.visible ? Style.space(10) : 0
          clip: true
          pixelAligned: true
          spacing: Style.space(2)
          model: root.nextUp
          boundsBehavior: Flickable.StopAtBounds
          ScrollBar.vertical: nextUpScrollBar

          WheelScroll {
            flickable: nextUpList
            stepHeight: Style.space(48)
          }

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

        RuneScrollBar {
          id: nextUpScrollBar
          anchors.top: nextUpList.top
          anchors.bottom: nextUpList.bottom
          anchors.right: parent.right
          target: nextUpList
          foreground: root.foreground
          accent: root.accent
        }
      }
    }
  }
}
