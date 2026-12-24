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
  property bool textEditing: searchField.activeFocus

  readonly property string uiFont: Style.font.family
  readonly property int controlRadius: Math.max(Style.cornerRadius, 6)
  readonly property color secondaryForeground: Util.alpha(root.foreground, 0.72)
  readonly property color mutedForeground: Util.alpha(root.foreground, 0.48)
  readonly property color surfaceColor: Util.alpha(root.foreground, 0.045)
  readonly property color surfaceElevated: Util.alpha(root.foreground, 0.085)

  readonly property var providerList: service ? service.searchableProviders() : []
  readonly property var results: service ? service.searchResults : []
  readonly property bool searching: service ? service.searching : false
  readonly property string errorText: service ? service.searchError : ""

  signal closeRequested()
  signal tabRequested(int direction)

  implicitHeight: content.implicitHeight

  function focusSearch() {
    searchField.forceActiveFocus()
    searchField.selectAll()
  }

  function moveCursor(dx, dy) {
    if (dy === 0) return
    if (dy < 0 && resultList.currentIndex === 0) {
      focusSearch()
      return
    }
    if (results.length === 0) return
    var next = Math.max(0, Math.min(results.length - 1, resultList.currentIndex + dy))
    resultList.currentIndex = next
    resultList.positionViewAtIndex(next, ListView.Contain)
  }

  function activate(modifiers) {
    if (!service || results.length === 0) return
    var track = results[resultList.currentIndex]
    if (!track) return
    if ((modifiers & Qt.ShiftModifier) && !Model.isPlaylistItem(track)) service.queueTrack(track)
    else service.playTrack(track)
  }

  function removeSelected() {}
  function reorder(direction) {}

  function cycleProvider(direction) {
    if (!service || providerList.length === 0) return
    var at = 0
    for (var i = 0; i < providerList.length; i++) {
      if (providerList[i].key === service.searchProvider) at = i
    }
    var next = providerList[(at + direction + providerList.length) % providerList.length]
    service.selectSearchProvider(next.key)
  }

  function handleText(text, modifiers) {
    if (!text) return
    if (!searchField.activeFocus) {
      searchField.forceActiveFocus()
      searchField.text = searchField.text + text
    }
  }

  function syncFieldFromService() {
    if (!service) return
    if (searchField.text === "" && service.searchQuery !== "") {
      searchField.text = service.searchQuery
      if (results.length > 0) resultList.currentIndex = 0
    }
  }

  Component.onCompleted: syncFieldFromService()
  onServiceChanged: syncFieldFromService()

  onResultsChanged: {
    if (root.service && root.service.lastSearchAppended) return
    resultList.currentIndex = 0
    if (results.length > 0) resultList.positionViewAtBeginning()
  }

  Item {
    id: content
    anchors.fill: parent

    Row {
      id: searchRow
      width: parent.width
      spacing: Style.space(6)

      TextField {
        id: searchField
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width - searchButton.width - Style.space(6)
        placeholderText: root.strings.t("search.placeholder").arg(Model.providerLabel(root.service ? root.service.searchProvider : "ytmusic"))
        placeholderTextColor: root.mutedForeground
        font.family: root.uiFont
        foreground: root.foreground
        accent: root.accent
        onAccepted: if (root.service) root.service.search(text)
        Keys.onEscapePressed: function(event) {
          root.closeRequested()
          event.accepted = true
        }
        Keys.onTabPressed: function(event) {
          root.tabRequested((event.modifiers & Qt.ShiftModifier) ? -1 : 1)
          event.accepted = true
        }
        Keys.onDownPressed: function(event) {
          if (root.results.length > 0) {
            resultList.currentIndex = 0
            resultList.forceActiveFocus()
          }
          event.accepted = true
        }
        Keys.onPressed: function(event) {
          if ((event.modifiers & Qt.ControlModifier) && event.key === Qt.Key_Right) {
            root.cycleProvider(1)
            event.accepted = true
          } else if ((event.modifiers & Qt.ControlModifier) && event.key === Qt.Key_Left) {
            root.cycleProvider(-1)
            event.accepted = true
          }
        }
        Keys.onBacktabPressed: function(event) {
          root.tabRequested(-1)
          event.accepted = true
        }
      }

      Button {
        id: searchButton
        anchors.verticalCenter: parent.verticalCenter
        height: searchField.height
        iconText: "󰍉"
        bordered: true
        focusable: false
        radius: root.controlRadius
        foreground: root.foreground
        accent: root.accent
        background: root.surfaceColor
        onClicked: if (root.service) root.service.search(searchField.text)
      }
    }

    Flickable {
      id: providers
      anchors.top: searchRow.bottom
      anchors.topMargin: Style.space(6)
      width: parent.width
      height: Style.space(26)
      contentWidth: providerRow.implicitWidth
      contentHeight: height
      clip: true
      boundsBehavior: Flickable.StopAtBounds

      Row {
        id: providerRow
        spacing: Style.space(4)

        Repeater {
          model: root.providerList
          Button {
            required property var modelData
            readonly property bool isSelected: !!(root.service && root.service.searchProvider === modelData.key)
            text: Model.providerLabel(modelData.key)
            active: isSelected
            bordered: false
            focusable: false
            radius: root.controlRadius
            foreground: isSelected ? root.foreground : root.secondaryForeground
            accent: root.accent
            background: isSelected ? root.surfaceElevated : Util.alpha(root.foreground, 0)
            fontFamily: root.uiFont
            fontSize: Style.font.caption
            horizontalPadding: Style.space(8)
            verticalPadding: Style.space(3)
            onClicked: {
              if (!root.service) return
              root.service.selectSearchProvider(modelData.key)
              var q = searchField.text.trim()
              if (q !== "" && !Model.isUrl(q)) root.service.search(q)
            }
          }
        }
      }
    }

    PanelSeparator {
      id: searchSep
      anchors.top: providers.bottom
      anchors.topMargin: Style.space(4)
      width: parent.width
      foreground: root.foreground
      strength: 0.11
    }

    PanelSectionHeader {
      id: status
      anchors.top: searchSep.bottom
      anchors.topMargin: Style.space(6)
      width: parent.width
      height: visible ? Math.max(Style.space(18), implicitHeight) : 0
      text: {
        if (root.searching) return root.strings.t("search.searching")
        if (root.errorText !== "") return root.errorText
        if (root.results.length > 0) return root.strings.tn("search.results", root.results.length).arg(Commons.I18n.formatNumber(root.results.length))
        if (root.service && root.service.searchQuery !== "") return root.strings.t("search.empty")
        return root.strings.t("search.hint")
      }
      foreground: root.foreground
      color: root.errorText !== "" ? Commons.Color.urgent : root.mutedForeground
      fontFamily: root.uiFont
      fontSize: Style.font.caption
      font.weight: (root.results.length > 0 && root.errorText === "") ? Font.Medium : Font.Normal
      elide: Text.ElideRight
    }

    Item {
      id: resultContainer
      anchors.top: status.bottom
      anchors.topMargin: Style.space(4)
      anchors.bottom: moreRow.visible ? moreRow.top : parent.bottom
      anchors.left: parent.left
      anchors.right: parent.right

      ListView {
        id: resultList
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.rightMargin: resultScrollBar.visible ? Style.space(10) : 0
        clip: true
        pixelAligned: true
        spacing: Style.space(2)
        model: root.results
        currentIndex: 0
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: resultScrollBar

        WheelScroll {
          flickable: resultList
          stepHeight: Style.space(48)
        }

        delegate: TrackRow {
          required property var modelData
          required property int index
          readonly property bool isPlaylist: Model.isPlaylistItem(modelData)
          width: resultList.width
          track: modelData
          indexText: ""
          subtitle: modelData ? (modelData.artist || modelData.genre || "") : ""
          detail: isPlaylist ? root.strings.t("search.playlist")
            : (Model.isLive(modelData) ? root.strings.t("now.live") : "")
          active: !!(root.service && root.service.track && modelData && root.service.track.path === modelData.path)
          selected: index === resultList.currentIndex
          showQueue: !isPlaylist
          showRemove: false
          foreground: root.foreground
          accent: root.accent
          queueTooltip: root.strings.t("search.queue")
          onActivated: {
            resultList.currentIndex = index
            if (root.service) root.service.playTrack(modelData)
          }
          onQueueRequested: if (root.service) root.service.queueTrack(modelData)
        }
      }

      RuneScrollBar {
        id: resultScrollBar
        anchors.top: resultList.top
        anchors.bottom: resultList.bottom
        anchors.right: parent.right
        target: resultList
        foreground: root.foreground
        accent: root.accent
      }
    }

    Item {
      id: moreRow
      anchors.bottom: parent.bottom
      width: parent.width
      height: Style.space(32)
      visible: !!(root.service && root.results.length > 0 && (root.service.searchHasMore || root.results.length < root.service.searchTotal))

      PanelSeparator {
        anchors.top: parent.top
        width: parent.width
        foreground: root.foreground
        strength: 0.11
      }

      Button {
        id: moreButton
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.verticalCenterOffset: Style.space(2)
        text: root.strings.t("search.more")
        bordered: false
        focusable: false
        radius: root.controlRadius
        foreground: root.accent
        accent: root.accent
        fontFamily: root.uiFont
        fontSize: Style.font.caption
        horizontalPadding: Style.space(8)
        verticalPadding: Style.space(4)
        onClicked: if (root.service) root.service.searchMore()
      }
    }
  }
}
