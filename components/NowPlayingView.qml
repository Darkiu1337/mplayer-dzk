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
  property bool showAlbumArt: true
  property bool textEditing: false

  readonly property bool online: service ? (service.connected && service.installed) : false
  readonly property bool playing: service ? service.playing : false
  readonly property bool muted: service ? service.muted : false
  readonly property bool live: service ? service.live : false
  readonly property real position: service ? service.position : 0
  readonly property real duration: service ? service.duration : 0
  readonly property var lyrics: service ? service.lyrics : []
  readonly property bool lyricsSynced: service ? service.lyricsSynced : false

  readonly property int activeLyric: service ? service.activeLyricIndex : -1

  readonly property string volumeGlyph: {
    if (!service) return "󰕾"
    if (muted) return "󰖁"
    if (service.volume <= 33) return "󰕿"
    if (service.volume <= 66) return "󰖀"
    return "󰕾"
  }

  readonly property string metaLine: {
    if (!service) return ""
    var parts = []
    if (service.sourceLabel) parts.push(service.sourceLabel)
    if (service.trackPositionLabel) parts.push(service.trackPositionLabel)
    return parts.join(" · ")
  }

  property bool userScrolledLyrics: false

  implicitHeight: column.implicitHeight

  function moveCursor(dx, dy) {
    if (!service || !online) return
    if (dy < 0) service.adjustVolume(3)
    else if (dy > 0) service.adjustVolume(-3)
    else if (dx < 0) service.seekBy(-10)
    else if (dx > 0) service.seekBy(10)
  }

  function activate(modifiers) {
    if (!service) return
    if (online) service.toggle()
    else service.startDaemon()
  }

  function handleText(text, modifiers) {
    if (!service || !online) return
    if (text === "s") service.toggleShuffle()
    else if (text === "r") service.cycleRepeat()
    else if (text === "f") service.toggleFavorite()
    else if (text === "d") service.saveCurrent()
    else if (text === "y") service.setLyricsVisible(!service.lyricsVisible)
    else if (text === "m") service.toggleMute()
    else if (text === "[") service.adjustSpeed(-0.25)
    else if (text === "]") service.adjustSpeed(0.25)
  }

  function removeSelected() {}
  function reorder(direction) {}

  function cycleDevice() {
    if (service) service.cycleDevice()
  }

  function volumeLabel(value) {
    var number = Math.round(Model.clamp(Number(value), 0, 100))
    return Commons.I18n.formatNumber(number, 0) + "%"
  }

  function scrollLyricsToActive(immediate) {
    if (!lyricsList || !lyricsSynced || activeLyric < 0) return
    if (userScrolledLyrics && !immediate) return
    if (activeLyric >= lyricsList.count) return
    var item = lyricsList.itemAtIndex(activeLyric)
    var maxY = Math.max(0, lyricsList.contentHeight - lyricsList.height)
    if (item) {
      var desired = Math.max(0, Math.min(maxY, item.y - lyricsList.height * 0.34))
      if (immediate || Style.reduceMotion) {
        lyricsScrollAnim.stop()
        lyricsList.contentY = desired
      } else {
        lyricsScrollAnim.stop()
        lyricsScrollAnim.to = desired
        lyricsScrollAnim.start()
      }
    } else {
      lyricsList.positionViewAtIndex(activeLyric, ListView.Center)
    }
  }

  onActiveLyricChanged: scrollLyricsToActive(false)
  onLyricsChanged: {
    userScrolledLyrics = false
    manualScrollCooldown.stop()
    Qt.callLater(function() { if (root && root.scrollLyricsToActive) root.scrollLyricsToActive(true) })
  }

  Timer {
    id: manualScrollCooldown
    interval: 4000
    repeat: false
    onTriggered: {
      root.userScrolledLyrics = false
      root.scrollLyricsToActive(false)
    }
  }

  component PlayerButton: Button {
    property bool toggled: false
    property string glyph: ""
    bordered: false
    focusable: false
    selected: toggled
    iconText: glyph
    horizontalPadding: Style.space(7)
    verticalPadding: Style.space(5)
    fontSize: Style.font.body
    iconSize: Style.font.icon
  }

  Column {
    id: column
    width: parent.width
    spacing: Style.space(9)

    // --------------------------------------------------------------- offline
    Column {
      width: parent.width
      visible: !root.online
      spacing: Style.space(10)

      Row {
        spacing: Style.space(8)
        Text {
          textFormat: Text.PlainText
          text: "󰝚"
          color: Qt.darker(root.foreground, 1.4)
          font.family: Style.font.family
          font.pixelSize: Style.font.display
        }
        Text {
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.strings.t("offline.title")
          color: root.foreground
          font.family: Style.font.family
          font.pixelSize: Style.font.subtitle
          font.bold: true
        }
      }

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: root.service && !root.service.installed
          ? (root.service.missingDeps && root.service.missingDeps.length > 0
              ? root.strings.t("offline.missingDeps").arg(root.service.missingDeps.join(", "))
              : root.strings.t("offline.notInstalled"))
          : root.strings.t("offline.body")
        color: Qt.darker(root.foreground, 1.35)
        font.family: Style.font.family
        font.pixelSize: Style.font.body
        wrapMode: Text.WordWrap
      }

      Row {
        spacing: Style.space(8)
        Button {
          anchors.verticalCenter: parent.verticalCenter
          visible: !!(root.service && root.service.installed)
          text: root.strings.t("offline.start")
          bordered: true
          focusable: false
          onClicked: if (root.service) root.service.startDaemon()
        }
        Button {
          anchors.verticalCenter: parent.verticalCenter
          text: root.strings.t("offline.setup")
          bordered: !(root.service && root.service.installed)
          focusable: false
          onClicked: if (root.service) root.service.runSetup()
        }
      }
    }

    // ------------------------------------------------------------- now playing
    Row {
      width: parent.width
      spacing: Style.space(12)
      visible: root.online

      BorderSurface {
        width: Style.space(84)
        height: Style.space(84)
        radius: Style.spacing.labelGap
        color: Style.normalFillFor(root.foreground, root.accent)
        borderSpec: Border.controlSpec("normal", root.foreground, root.accent)

        SizedImage {
          id: cover
          anchors.fill: parent
          anchors.margins: Style.space(2)
          crop: true
          cache: false
          url: root.showAlbumArt && root.service ? root.service.artUrl : ""
          visible: String(url) !== "" && status === Image.Ready
        }

        Text {
          anchors.centerIn: parent
          visible: !cover.visible
          textFormat: Text.PlainText
          text: "󰝚"
          color: root.foreground
          font.family: Style.font.family
          font.pixelSize: Style.font.displayLarge
        }
      }

      Column {
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width - Style.space(96)
        spacing: Style.space(3)

        Text {
          width: parent.width
          textFormat: Text.PlainText
          text: root.service ? (root.service.title || root.strings.t("now.nothing")) : ""
          color: root.foreground
          font.family: Style.font.family
          font.pixelSize: Style.font.subtitle
          font.bold: true
          elide: Text.ElideRight
        }

        Text {
          width: parent.width
          visible: text !== ""
          textFormat: Text.PlainText
          text: root.service ? root.service.artist : ""
          color: Qt.darker(root.foreground, 1.25)
          font.family: Style.font.family
          font.pixelSize: Style.font.body
          elide: Text.ElideRight
        }

        Text {
          width: parent.width
          visible: text !== ""
          textFormat: Text.PlainText
          text: root.service ? root.service.album : ""
          color: Qt.darker(root.foreground, 1.5)
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }

        Row {
          spacing: Style.space(6)
          topPadding: Style.space(2)

          Rectangle {
            visible: root.service && root.service.live
            width: liveText.implicitWidth + Style.space(8)
            height: liveText.implicitHeight + Style.space(2)
            radius: height / 2
            color: root.accent
            Text {
              id: liveText
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: "LIVE"
              color: Commons.Color.background
              font.family: Style.font.family
              font.pixelSize: Style.font.caption
              font.bold: true
            }
          }

          Text {
            anchors.verticalCenter: parent.verticalCenter
            textFormat: Text.PlainText
            text: root.metaLine
            color: Qt.darker(root.foreground, 1.6)
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
          }
        }
      }
    }

    // ---------------------------------------------------------------- progress
    Column {
      width: parent.width
      visible: root.online && !!(root.service && root.service.track)
      spacing: Style.space(2)

      ProgressSlider {
        width: parent.width
        visible: !root.live && (root.service ? root.service.seekable : false)
        maximum: Math.max(1, root.duration)
        enabled: root.service ? root.service.seekable : false
        value: root.position
        onScrub: function(value) { if (root.service) root.service.scrubPreview(value) }
        onScrubCanceled: if (root.service) root.service.cancelScrub()
        onSeek: function(value) { if (root.service) root.service.seekTo(value) }
      }

      Text {
        visible: root.live
        textFormat: Text.PlainText
        text: root.strings.t("now.live")
        color: root.accent
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
        font.bold: true
      }

      Item {
        width: parent.width
        height: Math.max(elapsedText.implicitHeight, totalText.implicitHeight)
        visible: !root.live

        Text {
          id: elapsedText
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: Model.formatTime(root.position)
          color: Qt.darker(root.foreground, 1.5)
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
        }

        Text {
          id: totalText
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.duration > 0 ? Model.formatTime(root.duration) : ""
          color: Qt.darker(root.foreground, 1.5)
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
        }
      }
    }

    // --------------------------------------------------------------- transport
    Item {
      width: parent.width
      height: Math.max(transportLeft.implicitHeight, transportRight.implicitHeight)
      visible: root.online

      Row {
        id: transportLeft
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(2)

        PlayerButton {
          anchors.verticalCenter: parent.verticalCenter
          glyph: "󰒝"
          toggled: root.service ? root.service.shuffle : false
          tooltipText: root.strings.t("now.shuffle")
          onClicked: if (root.service) root.service.toggleShuffle()
        }

        PlayerButton {
          anchors.verticalCenter: parent.verticalCenter
          glyph: "󰒮"
          tooltipText: root.strings.t("now.previous")
          onClicked: if (root.service) root.service.previous()
        }

        Button {
          anchors.verticalCenter: parent.verticalCenter
          iconText: root.playing ? "󰏤" : "󰐊"
          bordered: true
          selected: root.playing
          focusable: false
          iconSize: Style.font.display
          horizontalPadding: Style.space(12)
          verticalPadding: Style.space(6)
          tooltipText: root.playing ? root.strings.t("now.pause") : root.strings.t("now.play")
          onClicked: if (root.service) root.service.toggle()
        }

        PlayerButton {
          anchors.verticalCenter: parent.verticalCenter
          glyph: "󰒭"
          tooltipText: root.strings.t("now.next")
          onClicked: if (root.service) root.service.next()
        }

        PlayerButton {
          anchors.verticalCenter: parent.verticalCenter
          glyph: root.service && Model.repeatLabel(root.service.repeat) === "one" ? "󰑘" : "󰑖"
          toggled: root.service ? Model.repeatLabel(root.service.repeat) !== "off" : false
          tooltipText: root.strings.t("now.repeat")
          onClicked: if (root.service) root.service.cycleRepeat()
        }
      }

      Row {
        id: transportRight
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(2)

        PlayerButton {
          anchors.verticalCenter: parent.verticalCenter
          glyph: root.service && root.service.favorite ? "󰋑" : "󰋕"
          toggled: root.service ? root.service.favorite : false
          tooltipText: root.strings.t("now.favorite")
          onClicked: if (root.service) root.service.toggleFavorite()
        }

        PlayerButton {
          anchors.verticalCenter: parent.verticalCenter
          glyph: "󰇚"
          tooltipText: root.strings.t("now.download")
          onClicked: if (root.service) root.service.saveCurrent()
        }

        PlayerButton {
          anchors.verticalCenter: parent.verticalCenter
          glyph: "󰯂"
          toggled: root.service ? root.service.lyricsVisible : false
          tooltipText: root.strings.t("now.lyrics")
          onClicked: if (root.service) root.service.setLyricsVisible(!root.service.lyricsVisible)
        }

        PlayerButton {
          anchors.verticalCenter: parent.verticalCenter
          glyph: "󰒲"
          toggled: root.service ? root.service.sleepMinutes > 0 : false
          text: root.service && root.service.sleepMinutes > 0 ? root.service.sleepMinutes + "m" : ""
          tooltipText: root.strings.t("now.sleep")
          onClicked: if (root.service) root.service.cycleSleep()
        }
      }
    }

    Rectangle {
      width: parent.width
      height: 1
      visible: root.online
      color: root.foreground
      opacity: 0.1
    }

    // ------------------------------------------------------------------ volume
    Column {
      width: parent.width
      visible: root.online
      spacing: Style.space(5)

      Item {
        width: parent.width
        height: volHeaderLabel.implicitHeight

        Text {
          id: volHeaderLabel
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.strings.t("now.volume").toUpperCase()
          color: Qt.darker(root.foreground, 1.45)
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
          font.letterSpacing: 0.8
        }

        Text {
          id: volText
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.volumeLabel(root.service ? root.service.volume : 75)
          color: Qt.darker(root.foreground, 1.25)
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
        }
      }

      BorderSurface {
        width: parent.width
        height: Style.space(36)
        radius: Style.cornerRadius
        color: Style.normalFillFor(root.foreground, root.accent)
        borderSpec: Border.controlSpec("normal", root.foreground, root.accent)

        Button {
          id: volButton
          anchors.left: parent.left
          anchors.leftMargin: Style.space(6)
          anchors.verticalCenter: parent.verticalCenter
          iconText: root.volumeGlyph
          bordered: false
          focusable: false
          horizontalPadding: Style.space(4)
          verticalPadding: Style.space(3)
          iconSize: Style.font.icon
          tooltipText: root.muted ? root.strings.t("now.unmute") : root.strings.t("now.mute")
          onClicked: if (root.service) root.service.toggleMute()
        }

        PanelSlider {
          id: volSlider
          anchors.left: volButton.right
          anchors.leftMargin: Style.space(6)
          anchors.right: parent.right
          anchors.rightMargin: Style.space(12)
          anchors.verticalCenter: parent.verticalCenter
          minimum: root.service ? root.service.volumeMin : 0
          maximum: root.service ? root.service.volumeMax : 100
          step: 1
          value: root.service ? root.service.volume : 75
          onMoved: function(value) { if (root.service) root.service.setVolume(value) }
          onReleased: function(value) { if (root.service) { root.service.setVolume(value); root.service.flushVolume() } }
        }
      }
    }

    // ------------------------------------------------------------------- audio
    Item {
      width: parent.width
      height: Style.space(34)
      visible: root.online

      BorderSurface {
        id: deviceCard
        anchors.left: parent.left
        anchors.right: audioRightCards.left
        anchors.rightMargin: Style.space(6)
        anchors.verticalCenter: parent.verticalCenter
        height: parent.height
        radius: Style.cornerRadius
        color: deviceArea.containsMouse
          ? Style.hoverFillFor(root.foreground, root.accent)
          : Style.normalFillFor(root.foreground, root.accent)
        borderSpec: Border.controlSpec(deviceArea.containsMouse ? "hover" : "normal", root.foreground, root.accent)

        Row {
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.leftMargin: Style.space(10)
          anchors.rightMargin: Style.space(10)
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(8)

          Text {
            id: devIcon
            anchors.verticalCenter: parent.verticalCenter
            textFormat: Text.PlainText
            text: "󰓃"
            color: root.foreground
            font.family: Style.font.family
            font.pixelSize: Style.font.icon
          }

          Text {
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width - devIcon.implicitWidth - Style.space(8)
            textFormat: Text.PlainText
            text: root.service && root.service.device
              ? root.service.deviceLabel(root.service.device)
              : root.strings.t("now.device")
            color: root.foreground
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
            elide: Text.ElideRight
          }
        }

        MouseArea {
          id: deviceArea
          anchors.fill: parent
          hoverEnabled: true
          cursorShape: Qt.PointingHandCursor
          onClicked: root.cycleDevice()
        }
      }

      Row {
        id: audioRightCards
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(6)

        BorderSurface {
          width: eqButton.implicitWidth + Style.space(4)
          height: Style.space(34)
          radius: Style.cornerRadius
          color: Style.normalFillFor(root.foreground, root.accent)
          borderSpec: Border.controlSpec("normal", root.foreground, root.accent)

          Button {
            id: eqButton
            anchors.centerIn: parent
            text: (root.service && root.service.eqPreset ? root.service.eqPreset : "EQ")
            bordered: false
            focusable: false
            fontSize: Style.font.caption
            horizontalPadding: Style.space(8)
            verticalPadding: Style.space(4)
            tooltipText: root.strings.t("now.eq")
            onClicked: if (root.service) root.service.cycleEq(1)
            onRightClicked: if (root.service) root.service.cycleEq(-1)
          }
        }

        BorderSurface {
          width: speedRow.implicitWidth + Style.space(4)
          height: Style.space(34)
          radius: Style.cornerRadius
          color: Style.normalFillFor(root.foreground, root.accent)
          borderSpec: Border.controlSpec("normal", root.foreground, root.accent)

          Row {
            id: speedRow
            anchors.centerIn: parent
            spacing: Style.space(1)

            PlayerButton {
              anchors.verticalCenter: parent.verticalCenter
              glyph: "−"
              fontSize: Style.font.caption
              iconSize: Style.font.caption
              horizontalPadding: Style.space(6)
              verticalPadding: Style.space(4)
              tooltipText: root.strings.t("now.slower")
              onClicked: if (root.service) root.service.adjustSpeed(-0.25)
            }

            Button {
              anchors.verticalCenter: parent.verticalCenter
              text: (root.service ? Number(root.service.speed).toFixed(2) : "1.00") + "x"
              bordered: false
              focusable: false
              fontSize: Style.font.caption
              horizontalPadding: Style.space(4)
              verticalPadding: Style.space(4)
              tooltipText: root.strings.t("now.resetSpeed")
              onClicked: if (root.service) root.service.setSpeed(1)
            }

            PlayerButton {
              anchors.verticalCenter: parent.verticalCenter
              glyph: "+"
              fontSize: Style.font.caption
              iconSize: Style.font.caption
              horizontalPadding: Style.space(6)
              verticalPadding: Style.space(4)
              tooltipText: root.strings.t("now.faster")
              onClicked: if (root.service) root.service.adjustSpeed(0.25)
            }
          }
        }
      }
    }

    // ------------------------------------------------------------------ lyrics
    BorderSurface {
      id: lyricsCard
      width: parent.width
      visible: root.online && !!(root.service && root.service.lyricsVisible)
      height: visible ? Style.space(188) : 0
      radius: Style.cornerRadius
      color: Style.normalFillFor(root.foreground, root.accent)
      borderSpec: Border.controlSpec("normal", root.foreground, root.accent)

      Item {
        id: lyricsHeader
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: Style.space(10)
        anchors.rightMargin: Style.space(6)
        anchors.topMargin: Style.space(4)
        height: Style.space(24)

        Row {
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(8)

          Text {
            anchors.verticalCenter: parent.verticalCenter
            textFormat: Text.PlainText
            text: root.strings.t("lyrics.title")
            color: root.foreground
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
            font.bold: true
          }

          Text {
            anchors.verticalCenter: parent.verticalCenter
            visible: root.lyricsSynced && root.lyrics.length > 0 && !(root.service && root.service.lyricsLoading)
            textFormat: Text.PlainText
            text: (root.service && root.service.lyricsWordSynced)
              ? root.strings.t("lyrics.wordSynced")
              : root.strings.t("lyrics.synced")
            color: root.accent
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
            opacity: 0.85
          }
        }

        Row {
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(2)

          Row {
            anchors.verticalCenter: parent.verticalCenter
            visible: root.lyricsSynced && root.lyrics.length > 0 && !(root.service && root.service.lyricsLoading)
            spacing: Style.space(1)

            Button {
              anchors.verticalCenter: parent.verticalCenter
              text: "−"
              bordered: false
              focusable: false
              fontSize: Style.font.caption
              horizontalPadding: Style.space(4)
              verticalPadding: Style.space(2)
              tooltipText: root.strings.t("lyrics.syncEarlier")
              onClicked: if (root.service) root.service.nudgeLyricsOffset(-0.2)
              onRightClicked: if (root.service) root.service.nudgeLyricsOffset(-1.0)
            }

            Button {
              anchors.verticalCenter: parent.verticalCenter
              text: {
                var off = root.service ? root.service.trackLyricsNudgeSec : 0
                return (off >= 0 ? "+" : "") + off.toFixed(1) + "s"
              }
              bordered: false
              focusable: false
              fontSize: Style.font.caption
              horizontalPadding: Style.space(3)
              verticalPadding: Style.space(2)
              tooltipText: root.strings.t("lyrics.syncReset")
              onClicked: if (root.service) root.service.resetLyricsOffset()
            }

            Button {
              anchors.verticalCenter: parent.verticalCenter
              text: "+"
              bordered: false
              focusable: false
              fontSize: Style.font.caption
              horizontalPadding: Style.space(4)
              verticalPadding: Style.space(2)
              tooltipText: root.strings.t("lyrics.syncLater")
              onClicked: if (root.service) root.service.nudgeLyricsOffset(0.2)
              onRightClicked: if (root.service) root.service.nudgeLyricsOffset(1.0)
            }
          }

          Button {
            anchors.verticalCenter: parent.verticalCenter
            iconText: "󰑐"
            bordered: false
            focusable: false
            iconSize: Style.font.caption
            horizontalPadding: Style.space(5)
            verticalPadding: Style.space(3)
            tooltipText: root.strings.t("lyrics.reload")
            onClicked: if (root.service) root.service.reloadLyrics()
          }
        }
      }

      Rectangle {
        id: lyricsDivider
        anchors.top: lyricsHeader.bottom
        anchors.topMargin: Style.space(2)
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: Style.space(8)
        anchors.rightMargin: Style.space(8)
        height: 1
        color: root.foreground
        opacity: 0.1
      }

      Item {
        anchors.top: lyricsDivider.bottom
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: Style.space(8)
        anchors.topMargin: Style.space(6)
        clip: true

        Text {
          anchors.centerIn: parent
          width: parent.width - Style.space(16)
          visible: !!(root.service && root.service.lyricsLoading)
          textFormat: Text.PlainText
          text: root.strings.t("lyrics.loading")
          color: Qt.darker(root.foreground, 1.35)
          font.family: Style.font.family
          font.pixelSize: Style.font.body
          horizontalAlignment: Text.AlignHCenter
        }

        Text {
          anchors.centerIn: parent
          width: parent.width - Style.space(16)
          visible: !!(root.service && !root.service.lyricsLoading && root.service.lyricsError !== "")
          textFormat: Text.PlainText
          text: root.service ? root.service.lyricsError : ""
          color: Qt.darker(root.foreground, 1.3)
          font.family: Style.font.family
          font.pixelSize: Style.font.body
          horizontalAlignment: Text.AlignHCenter
          wrapMode: Text.WordWrap
        }

        ListView {
          id: lyricsList
          anchors.fill: parent
          visible: root.lyrics.length > 0 && !(root.service && root.service.lyricsLoading)
          clip: true
          cacheBuffer: Style.space(260)
          spacing: Style.space(4)
          header: Item { width: 1; height: Style.space(4) }
          footer: Item { width: 1; height: Style.space(12) }
          model: root.service && root.service.lyricsVisible ? root.lyrics : []
          boundsBehavior: Flickable.StopAtBounds
          interactive: contentHeight > height

          onHeightChanged: if (height > 0 && !root.userScrolledLyrics) Qt.callLater(function() { root.scrollLyricsToActive(true) })
          onCountChanged: if (count > 0 && !root.userScrolledLyrics) Qt.callLater(function() { root.scrollLyricsToActive(true) })

          onMovementStarted: {
            lyricsScrollAnim.stop()
            root.userScrolledLyrics = true
            manualScrollCooldown.restart()
          }

          WheelHandler {
            onWheel: function(event) {
              lyricsScrollAnim.stop()
              root.userScrolledLyrics = true
              manualScrollCooldown.restart()
              event.accepted = false
            }
          }

          NumberAnimation {
            id: lyricsScrollAnim
            target: lyricsList
            property: "contentY"
            duration: Style.duration(260)
            easing.type: Easing.OutCubic
          }

          delegate: Item {
            id: lyricLine
            required property var modelData
            required property int index

            readonly property real liveSyncPos: root.position + (root.service ? root.service.effectiveLyricsOffsetSec : 0)
            readonly property bool isCurrent: root.lyricsSynced && index === root.activeLyric
            readonly property bool isPast: root.lyricsSynced && root.activeLyric >= 0 && index < root.activeLyric
            // Keep overlapping word-synced vocal tails alive until their real end timestamp
            // so trailing words aren't skipped when the next line starts mid-phrase.
            readonly property bool isOverlappingTail: isPast
              && !!(modelData.words && modelData.words.length > 0)
              && Number(modelData.end || 0) > Number(modelData.start || 0)
              && liveSyncPos < Number(modelData.end || 0)
              && (Number(modelData.end || 0) - Number(modelData.start || 0)) <= 20.0
            readonly property bool showWords: isCurrent || isOverlappingTail
            readonly property bool canSeek: root.lyricsSynced && !root.live && (root.service ? root.service.seekable : false)
            readonly property bool hasRealWords: showWords && !!(modelData.words && modelData.words.length > 0)
            readonly property var timedWords: hasRealWords ? Model.groupSyllables(modelData.words) : []
            readonly property var fallbackWords: (isCurrent && !hasRealWords)
              ? String(modelData.text || "").split(/\s+/).filter(function(w) { return w !== "" })
              : []
            readonly property var displayWords: hasRealWords ? timedWords : fallbackWords
            readonly property int totalChars: {
              if (hasRealWords) return 1
              var s = 0
              for (var k = 0; k < fallbackWords.length; k++) s += fallbackWords[k].length + 1
              return Math.max(1, s)
            }
            readonly property real sungChars: isCurrent && !hasRealWords && root.service
              ? (root.service.currentLyricProgress * totalChars)
              : 0
            readonly property real syncPos: showWords ? liveSyncPos : 0

            width: lyricsList.width
            height: (showWords && wordFlow.visible ? wordFlow.implicitHeight : lyricText.implicitHeight) + Style.space(6)

            Rectangle {
              anchors.fill: parent
              radius: Style.cornerRadius
              color: lyricArea.containsMouse && lyricLine.canSeek
                ? Style.hoverFillFor(root.foreground, root.accent)
                : (lyricLine.isCurrent ? Style.selectedFillFor(root.foreground, root.accent) : "transparent")
              opacity: lyricLine.isCurrent && !lyricArea.containsMouse ? 0.5 : 1.0
            }

            Flow {
              id: wordFlow
              visible: lyricLine.showWords && lyricLine.displayWords.length > 0
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.leftMargin: Style.space(6)
              anchors.rightMargin: Style.space(6)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(4)

              Repeater {
                model: lyricLine.displayWords
                Text {
                  required property var modelData
                  required property int index
                  readonly property int charOffset: {
                    if (lyricLine.hasRealWords) return 0
                    var sum = 0
                    for (var c = 0; c < index; c++) sum += lyricLine.fallbackWords[c].length + 1
                    return sum
                  }
                  readonly property bool sung: lyricLine.hasRealWords
                    ? (lyricLine.syncPos >= Number(modelData.start || 0))
                    : (lyricLine.sungChars >= charOffset)
                  textFormat: Text.PlainText
                  text: lyricLine.hasRealWords ? String(modelData.text || "") : String(modelData || "")
                  color: sung ? (lyricLine.isCurrent ? root.accent : root.foreground) : root.foreground
                  opacity: sung ? (lyricLine.isCurrent ? 1.0 : 0.72) : (lyricLine.isCurrent ? 0.45 : 0.36)
                  font.family: Style.font.family
                  font.pixelSize: Style.font.body
                  font.bold: true
                  Behavior on opacity {
                    enabled: !Style.reduceMotion
                    NumberAnimation { duration: 80; easing.type: Easing.OutCubic }
                  }
                }
              }
            }

            Text {
              id: lyricText
              visible: !wordFlow.visible
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.leftMargin: Style.space(6)
              anchors.rightMargin: Style.space(6)
              anchors.verticalCenter: parent.verticalCenter
              textFormat: Text.PlainText
              text: String(lyricLine.modelData.text || "")
              color: lyricLine.isCurrent ? root.accent : root.foreground
              opacity: !root.lyricsSynced ? 0.9 : (lyricLine.isCurrent ? 1.0 : (lyricLine.isPast ? 0.44 : 0.78))
              font.family: Style.font.family
              font.pixelSize: Style.font.body
              font.bold: lyricLine.isCurrent
              wrapMode: Text.WordWrap
              Behavior on opacity {
                enabled: !Style.reduceMotion
                NumberAnimation { duration: Style.duration(180) }
              }
            }

            MouseArea {
              id: lyricArea
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: lyricLine.canSeek ? Qt.PointingHandCursor : Qt.ArrowCursor
              onClicked: {
                if (!lyricLine.canSeek || !root.service) return
                root.userScrolledLyrics = false
                manualScrollCooldown.stop()
                root.service.seekTo(Number(lyricLine.modelData.start || 0))
              }
            }
          }
        }
      }
    }

    // -------------------------------------------------------------- error line
    Text {
      width: parent.width
      visible: root.online && !!(root.service && root.service.streamError !== "")
      textFormat: Text.PlainText
      text: root.service ? root.service.streamError : ""
      color: Commons.Color.urgent
      font.family: Style.font.family
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }
  }
}
