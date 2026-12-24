import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "components"

// The player panel: now playing, live queue, provider search and a small
// browser. It hangs off the bar widget with KeyboardPanel so it gets focus,
// dismissal and the same motion as the built-in panels.
Panel {
  id: root

  moduleName: "mplayer-dzk"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  property var player: null
  property int preferredWidth: 480

  property int tab: 0
  property bool _queueLoaded: false
  property bool _searchLoaded: false
  property bool _browseLoaded: false

  readonly property var service: player
  readonly property bool online: service ? service.connected : false
  property var view: null
  readonly property bool viewTextEditing: !!(root.view && root.view.textEditing === true)
  readonly property color contentForeground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color contentAccent: Commons.Color.accent
  readonly property string uiFont: root.contentFont
  readonly property string contentFont: bar ? bar.fontFamily : Style.font.family
  readonly property int controlRadius: Math.max(Style.cornerRadius, 6)
  readonly property int panelRadius: Math.max(Style.cornerRadius, 10)
  readonly property bool isLightTheme: Util.luminance(Commons.Color.background) > 0.45
  readonly property color secondaryForeground: Util.alpha(contentForeground, 0.72)
  readonly property color surfaceElevated: Util.alpha(contentForeground, 0.085)
  readonly property color surfaceRecessed: isLightTheme ? Util.alpha(contentForeground, 0.06) : Qt.rgba(0, 0, 0, 0.28)
  readonly property color borderSubtle: Util.alpha(contentForeground, 0.11)

  Commons.Translations { id: panelStrings; directory: Qt.resolvedUrl("i18n") }

  function syncVisibility() {
    if (!service) return
    service.panelVisible = root.opened
    service.setQueueVisible(root.opened && root.tab === 1)
  }

  function ensureTabLoaded(index) {
    if (index === 1) _queueLoaded = true
    else if (index === 2) _searchLoaded = true
    else if (index === 3) _browseLoaded = true
  }

  function open() {
    ensureTabLoaded(tab)
    controller.show()
    if (service) service.requestPanelData()
    syncVisibility()
    if (tab === 2) Qt.callLater(focusSearch)
  }

  function close() {
    controller.hide()
  }

  function openSearch() {
    tab = 2
    open()
    Qt.callLater(focusSearch)
  }

  function openLyrics() {
    tab = 0
    if (service) service.setLyricsVisible(true)
    open()
  }

  function openQueue() {
    tab = 1
    open()
  }

  function openBrowse() {
    tab = 3
    open()
  }

  function focusSearch() {
    if (root.view && root.view.focusSearch) root.view.focusSearch()
  }

  function switchTab(direction) {
    tab = (tab + direction + 4) % 4
  }

  function setTab(index) {
    tab = Math.max(0, Math.min(3, Number(index) || 0))
  }

  onOpenedChanged: syncVisibility()
  onServiceChanged: syncVisibility()
  onTabChanged: {
    ensureTabLoaded(tab)
    syncVisibility()
    if (tab === 2) Qt.callLater(focusSearch)
  }
  Component.onDestruction: {
    if (service) {
      service.panelVisible = false
      service.setQueueVisible(false)
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    owner: root
    bar: root.bar
    open: root.opened
    centerOnBar: false
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(Style.space(root.preferredWidth))
    contentHeight: {
      if (root.tab !== 0) return panel.fittedContentHeight(Style.space(496))
      var content = root.view && root.view.implicitHeight > 0 ? root.view.implicitHeight : 0
      return panel.fittedContentHeight(Math.max(Style.space(320), Math.min(Style.space(596), content + Style.space(56))))
    }

    content: PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      blocked: root.viewTextEditing
      reorderable: root.tab === 1
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchTab(direction) }
      onMoveRequested: function(dx, dy) {
        if (root.view && root.view.moveCursor) root.view.moveCursor(dx, dy)
      }
      onActivateRequested: function(modifiers) {
        if (root.view && root.view.activate) root.view.activate(modifiers)
      }
      onDeleteRequested: if (root.view && root.view.removeSelected) root.view.removeSelected()
      onReorderRequested: function(direction) {
        if (root.view && root.view.reorder) root.view.reorder(direction)
      }
      onTextKey: function(text, modifiers) {
        if (root.view && root.view.handleText) root.view.handleText(text, modifiers)
      }

      readonly property Item currentTabItem: root.tab === 0 ? nowLoader.item
        : root.tab === 1 ? queueLoader.item
        : root.tab === 2 ? searchLoader.item
        : browseLoader.item

      onCurrentTabItemChanged: {
        root.view = currentTabItem
        if (root.tab === 2 && currentTabItem && currentTabItem.focusSearch) {
          Qt.callLater(currentTabItem.focusSearch)
        }
      }
      Component.onCompleted: root.view = currentTabItem

      Item {
        id: layout
        anchors.fill: parent

        Column {
          id: header
          width: parent.width
          spacing: Style.space(8)

          Item {
            width: parent.width
            height: Math.max(tabTray.implicitHeight, Style.space(32))

            // Recessed segmented tab pill bar.
            Rectangle {
              id: tabTray
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
              implicitWidth: tabRow.implicitWidth + Style.space(6)
              implicitHeight: tabRow.implicitHeight + Style.space(6)
              width: implicitWidth
              height: implicitHeight
              radius: root.controlRadius + Style.space(2)
              color: root.surfaceRecessed
              border.width: 1
              border.color: root.borderSubtle

              Row {
                id: tabRow
                anchors.centerIn: parent
                spacing: Style.space(2)

                Repeater {
                  model: [
                    { id: 0, label: panelStrings.t("panel.now"), glyph: "󰐊" },
                    { id: 1, label: panelStrings.t("panel.queue"), glyph: "󰐑" },
                    { id: 2, label: panelStrings.t("panel.search"), glyph: "󰍉" },
                    { id: 3, label: panelStrings.t("panel.browse"), glyph: "󰲸" }
                  ]

                  Button {
                    required property var modelData
                    readonly property bool isCurrent: root.tab === modelData.id
                    anchors.verticalCenter: parent.verticalCenter
                    iconText: modelData.glyph
                    text: modelData.label
                    active: isCurrent
                    bordered: false
                    focusable: false
                    radius: root.controlRadius
                    foreground: isCurrent ? root.contentForeground : root.secondaryForeground
                    accent: root.contentAccent
                    background: isCurrent ? root.surfaceElevated : Util.alpha(root.contentForeground, 0)
                    fontFamily: root.uiFont
                    fontSize: Style.font.caption
                    iconSize: Style.font.bodySmall
                    horizontalPadding: Style.space(8)
                    verticalPadding: Style.space(4)
                    onClicked: root.setTab(modelData.id)
                  }
                }
              }
            }

            Text {
              anchors.left: tabTray.right
              anchors.leftMargin: Style.space(8)
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              visible: root.online && !!(root.service && root.service.toast !== "")
              textFormat: Text.PlainText
              text: root.service ? root.service.toast : ""
              color: root.contentAccent
              font.family: root.uiFont
              font.pixelSize: Style.font.caption
              horizontalAlignment: Text.AlignRight
              elide: Text.ElideRight
            }

            Button {
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              visible: !root.online
              iconText: "󰑐"
              bordered: false
              focusable: false
              radius: root.controlRadius
              foreground: root.secondaryForeground
              accent: root.contentAccent
              horizontalPadding: Style.space(6)
              verticalPadding: Style.space(4)
              tooltipText: panelStrings.t("panel.reconnect")
              onClicked: if (root.service) root.service.reconnect()
            }
          }

          PanelSeparator {
            width: parent.width
            foreground: root.contentForeground
            strength: 0.11
          }
        }

        // Cached per-tab loaders preserve view state & scroll position across tab switches.
        Item {
          id: tabStack
          anchors.top: header.bottom
          anchors.topMargin: Style.space(10)
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.bottom: parent.bottom

          Loader {
            id: nowLoader
            anchors.fill: parent
            active: true
            visible: root.tab === 0
            sourceComponent: nowPlayingComponent
          }

          Loader {
            id: queueLoader
            anchors.fill: parent
            active: root._queueLoaded || root.tab === 1
            visible: root.tab === 1
            sourceComponent: queueComponent
          }

          Loader {
            id: searchLoader
            anchors.fill: parent
            active: root._searchLoaded || root.tab === 2
            visible: root.tab === 2
            sourceComponent: searchComponent
          }

          Loader {
            id: browseLoader
            anchors.fill: parent
            active: root._browseLoaded || root.tab === 3
            visible: root.tab === 3
            sourceComponent: browseComponent
          }
        }
      }
    }
  }

  Component {
    id: nowPlayingComponent
    NowPlayingView {
      service: root.service
      strings: panelStrings
      bar: root.bar
      foreground: root.contentForeground
      accent: root.contentAccent
      showAlbumArt: root.setting("showAlbumArt", true) === true
    }
  }
  Component {
    id: queueComponent
    QueueView {
      service: root.service
      strings: panelStrings
      foreground: root.contentForeground
      accent: root.contentAccent
    }
  }
  Component {
    id: searchComponent
    SearchView {
      service: root.service
      strings: panelStrings
      foreground: root.contentForeground
      accent: root.contentAccent
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchTab(direction) }
    }
  }
  Component {
    id: browseComponent
    BrowseView {
      service: root.service
      strings: panelStrings
      foreground: root.contentForeground
      accent: root.contentAccent
    }
  }
}
