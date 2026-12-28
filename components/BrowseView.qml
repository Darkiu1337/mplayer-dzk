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
  readonly property int controlRadius: Math.max(Style.cornerRadius, 6)
  readonly property color secondaryForeground: Util.alpha(root.foreground, 0.72)
  readonly property color mutedForeground: Util.alpha(root.foreground, 0.48)

  readonly property var items: service ? service.browseItems : []
  readonly property bool loading: service ? service.browseLoading : false
  readonly property string errorText: service ? service.browseError : ""

  implicitHeight: content.implicitHeight

  function moveCursor(dx, dy) {
    if (dy === 0 || items.length === 0) return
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
        radius: root.controlRadius
        foreground: root.secondaryForeground
        accent: root.accent
        horizontalPadding: Style.space(6)
        verticalPadding: Style.space(4)
        tooltipText: root.strings.t("browse.back")
        onClicked: if (root.service) root.service.browseBack()
      }

      Button {
        id: refreshButton
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        visible: !!(root.service && root.service.browseStack.length > 0)
        enabled: !root.loading
        iconText: "󰑐"
        bordered: false
        focusable: false
        radius: root.controlRadius
        foreground: root.secondaryForeground
        accent: root.accent
        horizontalPadding: Style.space(6)
        verticalPadding: Style.space(4)
        tooltipText: root.strings.t("browse.refresh")
        onClicked: if (root.service && root.service.refreshBrowse) root.service.refreshBrowse()
      }

      Button {
        id: playAllButton
        anchors.right: refreshButton.visible ? refreshButton.left : parent.right
        anchors.rightMargin: refreshButton.visible ? Style.space(2) : 0
        anchors.verticalCenter: parent.verticalCenter
        visible: !!(root.service && root.service.browseCanPlayAll && root.service.browseCanPlayAll())
        iconText: "󰐊"
        text: root.strings.t("browse.playAll")
        bordered: false
        focusable: false
        radius: root.controlRadius
        foreground: root.accent
        accent: root.accent
        fontFamily: root.uiFont
        fontSize: Style.font.caption
        horizontalPadding: Style.space(8)
        verticalPadding: Style.space(4)
        onClicked: if (root.service) root.service.playBrowseAll()
      }

      Text {
        anchors.left: backButton.visible ? backButton.right : parent.left
        anchors.leftMargin: backButton.visible ? Style.space(6) : 0
        anchors.right: playAllButton.visible ? playAllButton.left : (refreshButton.visible ? refreshButton.left : parent.right)
        anchors.rightMargin: (playAllButton.visible || refreshButton.visible) ? Style.space(6) : 0
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: root.service && root.service.browseTitle !== ""
          ? root.service.browseTitle
          : root.strings.t("browse.title")
        color: root.foreground
        font.family: root.uiFont
        font.pixelSize: Style.font.body
        font.weight: Font.Medium
        elide: Text.ElideRight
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

    PanelSectionHeader {
      id: status
      anchors.top: headerSep.bottom
      anchors.topMargin: visible ? Style.space(6) : 0
      width: parent.width
      height: visible ? Math.max(Style.space(18), implicitHeight) : 0
      text: root.loading ? root.strings.t("browse.loading") : root.errorText
      visible: root.loading || root.errorText !== ""
      foreground: root.foreground
      color: root.errorText !== "" ? Commons.Color.urgent : root.mutedForeground
      fontFamily: root.uiFont
      fontSize: Style.font.caption
      font.weight: Font.Normal
      elide: Text.ElideRight
    }

    Text {
      anchors.centerIn: browseContainer
      visible: !root.loading && root.items.length === 0 && root.errorText === ""
      width: parent.width - Style.space(24)
      textFormat: Text.PlainText
      text: root.strings.t("browse.empty")
      color: root.mutedForeground
      font.family: root.uiFont
      font.pixelSize: Style.font.body
      horizontalAlignment: Text.AlignHCenter
      wrapMode: Text.WordWrap
    }

    Item {
      id: browseContainer
      anchors.top: status.visible ? status.bottom : headerSep.bottom
      anchors.topMargin: Style.space(6)
      anchors.bottom: parent.bottom
      anchors.left: parent.left
      anchors.right: parent.right

      ListView {
        id: browseList
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.rightMargin: browseScrollBar.visible ? Style.space(10) : 0
        clip: true
        pixelAligned: true
        spacing: Style.space(2)
        model: root.items
        currentIndex: 0
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: browseScrollBar

        WheelScroll {
          flickable: browseList
          stepHeight: Style.space(48)
        }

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

      RuneScrollBar {
        id: browseScrollBar
        anchors.top: browseList.top
        anchors.bottom: browseList.bottom
        anchors.right: parent.right
        target: browseList
        foreground: root.foreground
        accent: root.accent
      }
    }
  }
}
