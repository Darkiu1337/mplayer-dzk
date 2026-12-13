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

  moduleName: "dzk.cliamp"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  property var cliamp: null
  property int preferredWidth: 480

  property int tab: 0

  readonly property var service: cliamp
  readonly property bool online: service ? service.connected : false
  property var view: null
  readonly property bool viewTextEditing: !!(root.view && root.view.textEditing === true)
  readonly property color contentForeground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color contentAccent: Commons.Color.accent
  readonly property string contentFont: bar ? bar.fontFamily : Style.font.family

  Commons.Translations { id: panelStrings; directory: Qt.resolvedUrl("i18n") }

  function syncVisibility() {
    if (!service) return
    service.setSpectrumVisible(root.opened && root.tab === 0)
    service.setQueueVisible(root.opened && root.tab === 1)
  }

  function open() {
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
    syncVisibility()
    if (tab === 2) Qt.callLater(focusSearch)
  }
  Component.onDestruction: {
    if (service) {
      service.setSpectrumVisible(false)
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
      return panel.fittedContentHeight(Math.max(Style.space(320), Math.min(Style.space(580), content + Style.space(52))))
    }

    content: PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      blocked: root.viewTextEditing
      reorderable: root.tab === 1
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchTab(direction) }
      onMoveRequested: function(dx, dy) {
        if (tabLoader.item && tabLoader.item.moveCursor) tabLoader.item.moveCursor(dx, dy)
      }
      onActivateRequested: function(modifiers) {
        if (tabLoader.item && tabLoader.item.activate) tabLoader.item.activate(modifiers)
      }
      onDeleteRequested: if (tabLoader.item && tabLoader.item.removeSelected) tabLoader.item.removeSelected()
      onReorderRequested: function(direction) {
        if (tabLoader.item && tabLoader.item.reorder) tabLoader.item.reorder(direction)
      }
      onTextKey: function(text, modifiers) {
        if (tabLoader.item && tabLoader.item.handleText) tabLoader.item.handleText(text, modifiers)
      }

      Item {
        id: layout
        anchors.fill: parent

        Column {
          id: header
          width: parent.width
          spacing: Style.space(8)

          Item {
            width: parent.width
            height: Math.max(tabRow.implicitHeight, Style.space(28))

            Row {
              id: tabRow
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(3)

              Repeater {
                model: [
                  { id: 0, label: panelStrings.t("panel.now"), glyph: "󰐊" },
                  { id: 1, label: panelStrings.t("panel.queue"), glyph: "󰐑" },
                  { id: 2, label: panelStrings.t("panel.search"), glyph: "󰍉" },
                  { id: 3, label: panelStrings.t("panel.browse"), glyph: "󰲸" }
                ]

                Button {
                  required property var modelData
                  anchors.verticalCenter: parent.verticalCenter
                  text: modelData.glyph + "  " + modelData.label
                  selected: root.tab === modelData.id
                  bordered: false
                  focusable: false
                  fontSize: Style.font.caption
                  horizontalPadding: Style.space(7)
                  verticalPadding: Style.space(4)
                  onClicked: root.setTab(modelData.id)
                }
              }
            }

            Text {
              anchors.left: tabRow.right
              anchors.leftMargin: Style.space(8)
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              visible: root.online && !!(root.service && root.service.toast !== "")
              textFormat: Text.PlainText
              text: root.service ? root.service.toast : ""
              color: root.contentAccent
              font.family: root.contentFont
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
              horizontalPadding: Style.space(6)
              verticalPadding: Style.space(4)
              tooltipText: panelStrings.t("panel.reconnect")
              onClicked: if (root.service) root.service.reconnect()
            }
          }

          Rectangle {
            width: parent.width
            height: 1
            color: root.contentForeground
            opacity: 0.12
          }
        }

        Loader {
          id: tabLoader
          anchors.top: header.bottom
          anchors.topMargin: Style.space(10)
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.bottom: parent.bottom
          sourceComponent: root.tab === 0 ? nowPlayingComponent
            : root.tab === 1 ? queueComponent
            : root.tab === 2 ? searchComponent
            : browseComponent
          onItemChanged: {
            root.view = item
            if (root.tab === 2 && item && item.focusSearch) Qt.callLater(item.focusSearch)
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
