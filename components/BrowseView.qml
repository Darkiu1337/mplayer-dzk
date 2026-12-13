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

  readonly property var items: service ? service.browseItems : []
  readonly property bool loading: service ? service.browseLoading : false
  readonly property string errorText: service ? service.browseError : ""

  implicitHeight: content.implicitHeight

  function moveCursor(dx, dy) {
    if (dy === 0) return
    var next = Math.max(0, Math.min(items.length - 1, browseList.currentIndex + dy))
    browseList.currentIndex = next
    browseList.positionViewAtIndex(next, ListView.Contain)
  }

  function activate(modifiers) {
    if (!service || items.length === 0) return
    var item = items[browseList.currentIndex]
    if (!item) return
    service.browseOpen(item)
  }

  function removeSelected() {}
  function reorder(direction) {}

  function handleText(text, modifiers) {
    if (!service) return
    if (text === "b") service.browseBack()
    else if (text === "p" && service.browseCanPlayAll && service.browseCanPlayAll()) service.playBrowseAll()
  }

  Component.onCompleted: {
    if (service && items.length === 0) service.browseRoot()
  }

  onItemsChanged: {
    browseList.currentIndex = 0
    if (items.length > 0) browseList.positionViewAtBeginning()
  }

  Item {
    id: content
    anchors.fill: parent

    Item {
      id: header
      width: parent.width
      height: Style.space(28)

      Button {
        id: backButton
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        visible: !!(root.service && root.service.browseStack.length > 0)
        iconText: "󰁍"
        bordered: false
        focusable: false
        tooltipText: root.strings.t("browse.back")
        onClicked: if (root.service) root.service.browseBack()
      }

      Button {
        id: playAllButton
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        visible: !!(root.service && root.service.browseCanPlayAll && root.service.browseCanPlayAll())
        iconText: "󰐊"
        text: root.strings.t("browse.playAll")
        bordered: false
        focusable: false
        fontSize: Style.font.caption
        onClicked: if (root.service) root.service.playBrowseAll()
      }

      Text {
        anchors.left: backButton.visible ? backButton.right : parent.left
        anchors.leftMargin: backButton.visible ? Style.space(6) : 0
        anchors.right: playAllButton.visible ? playAllButton.left : parent.right
        anchors.rightMargin: playAllButton.visible ? Style.space(6) : 0
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: root.service && root.service.browseTitle !== ""
          ? root.service.browseTitle
          : root.strings.t("browse.title")
        color: root.foreground
        font.family: Style.font.family
        font.pixelSize: Style.font.body
        font.bold: true
        elide: Text.ElideRight
      }
    }

    Text {
      id: status
      anchors.top: header.bottom
      width: parent.width
      height: visible ? Style.space(20) : 0
      textFormat: Text.PlainText
      text: root.loading ? root.strings.t("browse.loading") : root.errorText
      visible: root.loading || root.errorText !== ""
      color: root.errorText !== "" ? Commons.Color.urgent : Qt.darker(root.foreground, 1.5)
      font.family: Style.font.family
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }

    Text {
      anchors.centerIn: parent
      visible: !root.loading && root.items.length === 0 && root.errorText === ""
      width: parent.width - Style.space(24)
      textFormat: Text.PlainText
      text: root.strings.t("browse.empty")
      color: Qt.darker(root.foreground, 1.4)
      font.family: Style.font.family
      font.pixelSize: Style.font.body
      horizontalAlignment: Text.AlignHCenter
      wrapMode: Text.WordWrap
    }

    ListView {
      id: browseList
      anchors.top: status.bottom
      anchors.bottom: parent.bottom
      anchors.left: parent.left
      anchors.right: parent.right
      clip: true
      spacing: Style.space(1)
      model: root.items
      currentIndex: 0
      boundsBehavior: Flickable.StopAtBounds

      delegate: TrackRow {
        required property var modelData
        required property int index
        readonly property bool isTrackRow: modelData.kind === "track" || modelData.kind === "history"
        width: browseList.width
        track: modelData.track || null
        title: modelData.title || (track ? Model.trackTitle(track) : "")
        subtitle: modelData.subtitle || (track ? Model.trackArtist(track) : "")
        detail: ""
        trailing: isTrackRow ? "" : "󰅂"
        active: !!(track && root.service && root.service.track && track.path === root.service.track.path)
        selected: index === browseList.currentIndex
        showQueue: isTrackRow
        showRemove: false
        foreground: root.foreground
        accent: root.accent
        queueTooltip: root.strings.t("search.queue")
        onActivated: {
          browseList.currentIndex = index
          if (root.service) root.service.browseOpen(modelData)
        }
        onQueueRequested: if (root.service && track) root.service.queueTrack(track)
      }
    }
  }
}
