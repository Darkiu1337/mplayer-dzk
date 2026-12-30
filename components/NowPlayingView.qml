import QtQuick
import QtQuick.Controls
import QtQuick.Effects
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "../Model.js" as Model

Item {
  id: root

  property var service: null
  property var strings: null
  property var bar: null
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property bool showAlbumArt: true
  property bool textEditing: false

  readonly property string uiFont: Style.font.family
  readonly property string monoFont: Style.font.family
  readonly property int controlRadius: Math.max(Style.cornerRadius, 6)
  readonly property int panelRadius: Math.max(Style.cornerRadius, 10)
  readonly property bool isLightTheme: Util.luminance(Commons.Color.background) > 0.45
  readonly property color secondaryForeground: Util.alpha(root.foreground, 0.72)
  readonly property color mutedForeground: Util.alpha(root.foreground, 0.48)
  readonly property color surfaceColor: Util.alpha(root.foreground, 0.045)
  readonly property color surfaceElevated: Util.alpha(root.foreground, 0.085)
  readonly property color surfaceRecessed: isLightTheme ? Util.alpha(root.foreground, 0.06) : Qt.rgba(0, 0, 0, 0.24)
  readonly property color borderSubtle: Util.alpha(root.foreground, 0.11)
  readonly property color borderStrong: Util.alpha(root.foreground, 0.22)
  readonly property color accentContrast: Util.luminance(root.accent) > 0.25 ? "#0a0a0c" : "#ffffff"

  readonly property bool online: service ? (service.connected && service.installed) : false
  readonly property bool playing: service ? service.playing : false
  readonly property bool muted: service ? service.muted : false
  readonly property bool live: service ? service.live : false
  readonly property real position: service ? service.position : 0
  readonly property real duration: service ? service.duration : 0
  readonly property var lyrics: service ? service.lyrics : []
  readonly property bool lyricsSynced: service ? service.lyricsSynced : false
  readonly property bool eqActive: !!(service && service.eqPreset && service.eqPreset !== "Flat")
  readonly property bool speedActive: !!(service && Math.abs(Number(service.speed) - 1.0) > 0.005)
  readonly property bool nudgeActive: !!(service && Math.abs(Number(service.trackLyricsNudgeSec)) > 0.01)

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
    if (!root.service || !root.service.panelVisible) return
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

  Connections {
    target: root.service
    ignoreUnknownSignals: true
    function onPanelVisibleChanged() {
      if (root.service && root.service.panelVisible && root.service.lyricsVisible) {
        root.userScrolledLyrics = false
        manualScrollCooldown.stop()
        Qt.callLater(function() { if (root && root.scrollLyricsToActive) root.scrollLyricsToActive(true) })
      }
    }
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
    active: toggled
    radius: root.controlRadius
    iconText: glyph
    foreground: toggled ? root.accent : root.secondaryForeground
    accent: root.accent
    background: toggled ? Util.alpha(root.accent, 0.14) : Util.alpha(root.foreground, 0)
    fontFamily: root.uiFont
    horizontalPadding: Style.space(7)
    verticalPadding: Style.space(5)
    fontSize: Style.font.caption
    iconSize: Style.font.icon
  }

  Column {
    id: column
    width: parent.width
    spacing: Style.space(10)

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
          color: root.mutedForeground
          font.family: root.monoFont
          font.pixelSize: Style.font.display
        }
        Text {
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.strings.t("offline.title")
          color: root.foreground
          font.family: root.uiFont
          font.pixelSize: Style.font.subtitle
          font.weight: Font.DemiBold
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
        color: root.secondaryForeground
        font.family: root.uiFont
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
          radius: root.controlRadius
          fontFamily: root.uiFont
          foreground: root.foreground
          accent: root.accent
          background: root.surfaceElevated
          onClicked: if (root.service) root.service.startDaemon()
        }
        Button {
          anchors.verticalCenter: parent.verticalCenter
          text: root.strings.t("offline.setup")
          bordered: !(root.service && root.service.installed)
          focusable: false
          radius: root.controlRadius
          fontFamily: root.uiFont
          foreground: root.secondaryForeground
          accent: root.accent
          background: root.surfaceColor
          onClicked: if (root.service) root.service.runSetup()
        }
      }
    }

    // ------------------------------------------------------------- now playing
    Row {
      width: parent.width
      spacing: Style.space(12)
      visible: root.online

      Rectangle {
        id: artBox
        visible: root.showAlbumArt
        width: Style.space(84)
        height: Style.space(84)
        radius: root.panelRadius
        color: root.surfaceColor
        border.width: 1
        border.color: root.borderSubtle

        Item {
          id: coverFrame
          anchors.fill: parent
          anchors.margins: Style.space(2)

          Rectangle {
            id: coverMask
            anchors.fill: parent
            radius: root.controlRadius
            color: "#ffffff"
            visible: false
            layer.enabled: true
          }

          Image {
            id: cover
            anchors.fill: parent
            source: root.showAlbumArt && root.service ? root.service.artUrl : ""
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            cache: true
            smooth: true
            mipmap: true
            sourceSize.width: width > 0 ? Math.ceil(width * 2 * Screen.devicePixelRatio) : 0
            sourceSize.height: height > 0 ? Math.ceil(height * 2 * Screen.devicePixelRatio) : 0
            visible: String(source) !== "" && status === Image.Ready
            layer.enabled: visible
            layer.smooth: true
            layer.effect: MultiEffect {
              maskEnabled: true
              maskSource: coverMask
              maskThresholdMin: 0.5
              maskSpreadAtMin: 0.02
            }
          }

          Text {
            anchors.centerIn: parent
            visible: !cover.visible
            textFormat: Text.PlainText
            text: "󰝚"
            color: Util.alpha(root.foreground, 0.38)
            font.family: root.monoFont
            font.pixelSize: Style.font.displayLarge
          }
        }
      }

      Column {
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width - (artBox.visible ? (artBox.width + Style.space(12)) : 0)
        spacing: Style.space(3)

        Text {
          width: parent.width
          textFormat: Text.PlainText
          text: root.service ? (root.service.title || root.strings.t("now.nothing")) : ""
          color: root.foreground
          font.family: root.uiFont
          font.pixelSize: Style.font.title
          font.weight: Font.DemiBold
          elide: Text.ElideRight
        }

        Text {
          width: parent.width
          visible: text !== ""
          textFormat: Text.PlainText
          text: root.service ? root.service.artist : ""
          color: root.secondaryForeground
          font.family: root.uiFont
          font.pixelSize: Style.font.body
          elide: Text.ElideRight
        }

        Text {
          width: parent.width
          visible: text !== ""
          textFormat: Text.PlainText
          text: root.service ? root.service.album : ""
          color: root.mutedForeground
          font.family: root.uiFont
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }

        Row {
          spacing: Style.space(6)
          topPadding: Style.space(2)
          visible: (root.service && root.service.live) || root.metaLine !== ""

          Rectangle {
            visible: !!(root.service && root.service.live)
            width: liveText.implicitWidth + Style.space(10)
            height: liveText.implicitHeight + Style.space(4)
            radius: height / 2
            color: root.accent
            Text {
              id: liveText
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: root.strings.t("now.live")
              color: root.accentContrast
              font.family: root.monoFont
              font.pixelSize: Style.font.caption
              font.weight: Font.Medium
            }
          }

          Text {
            anchors.verticalCenter: parent.verticalCenter
            visible: root.metaLine !== ""
            textFormat: Text.PlainText
            text: root.metaLine
            color: root.mutedForeground
            font.family: root.uiFont
            font.pixelSize: Style.font.caption
          }
        }
      }
    }

    // ---------------------------------------------------------------- progress
    Column {
      width: parent.width
      visible: root.online && !!(root.service && root.service.track) && !root.live
      spacing: Style.space(2)

      ProgressSlider {
        width: parent.width
        visible: root.service ? root.service.seekable : false
        maximum: Math.max(1, root.duration)
        enabled: root.service ? root.service.seekable : false
        value: root.position
        foreground: root.foreground
        accent: root.accent
        onScrub: function(value) { if (root.service) root.service.scrubPreview(value) }
        onScrubCanceled: if (root.service) root.service.cancelScrub()
        onSeek: function(value) { if (root.service) root.service.seekTo(value) }
      }

      Item {
        width: parent.width
        height: Math.max(elapsedText.implicitHeight, totalText.implicitHeight)

        Text {
          id: elapsedText
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: Model.formatTime(root.position)
          color: root.mutedForeground
          font.family: root.monoFont
          font.pixelSize: Style.font.caption
        }

        Text {
          id: totalText
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.duration > 0 ? Model.formatTime(root.duration) : ""
          color: root.mutedForeground
          font.family: root.monoFont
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
          active: root.playing
          focusable: false
          radius: root.controlRadius
          foreground: root.playing ? root.accent : root.foreground
          accent: root.accent
          background: root.playing ? Util.alpha(root.accent, 0.16) : root.surfaceElevated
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
          fontFamily: root.monoFont
          tooltipText: root.strings.t("now.sleep")
          onClicked: if (root.service) root.service.cycleSleep()
        }
      }
    }

    PanelSeparator {
      width: parent.width
      visible: root.online
      foreground: root.foreground
      strength: 0.11
    }

    // ------------------------------------------------------------------ volume
    Column {
      width: parent.width
      visible: root.online
      spacing: Style.space(5)

      Item {
        width: parent.width
        height: Math.max(volHeaderLabel.implicitHeight, volText.implicitHeight)

        PanelSectionHeader {
          id: volHeaderLabel
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          text: root.strings.t("now.volume").toUpperCase()
          foreground: root.foreground
          color: root.mutedForeground
          fontFamily: root.uiFont
          font.letterSpacing: 0.8
          font.weight: Font.Medium
        }

        Text {
          id: volText
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: root.volumeLabel(root.service ? root.service.volume : 75)
          color: root.secondaryForeground
          font.family: root.monoFont
          font.pixelSize: Style.font.caption
        }
      }

      Rectangle {
        width: parent.width
        height: Style.space(36)
        radius: root.panelRadius
        color: root.surfaceColor
        border.width: 1
        border.color: root.borderSubtle

        Button {
          id: volButton
          anchors.left: parent.left
          anchors.leftMargin: Style.space(6)
          anchors.verticalCenter: parent.verticalCenter
          iconText: root.volumeGlyph
          bordered: false
          focusable: false
          radius: root.controlRadius
          foreground: root.muted ? root.mutedForeground : root.foreground
          accent: root.accent
          horizontalPadding: Style.space(5)
          verticalPadding: Style.space(3)
          iconSize: Style.font.icon
          tooltipText: root.muted ? root.strings.t("now.unmute") : root.strings.t("now.mute")
          onClicked: if (root.service) root.service.toggleMute()
        }

        PanelSlider {
          id: volSlider
          bar: root.bar
          anchors.left: volButton.right
          anchors.leftMargin: Style.space(6)
          anchors.right: parent.right
          anchors.rightMargin: Style.space(12)
          anchors.verticalCenter: parent.verticalCenter
          trackColor: Util.alpha(root.foreground, 0.16)
          fillColor: root.muted ? root.mutedForeground : root.accent
          knobColor: root.muted ? root.mutedForeground : root.foreground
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

      Rectangle {
        id: deviceCard
        anchors.left: parent.left
        anchors.right: audioRightCards.left
        anchors.rightMargin: Style.space(6)
        anchors.verticalCenter: parent.verticalCenter
        height: parent.height
        radius: root.controlRadius
        color: deviceArea.pressed
          ? Util.alpha(root.foreground, 0.13)
          : (deviceArea.containsMouse ? root.surfaceElevated : root.surfaceColor)
        border.width: 1
        border.color: deviceArea.containsMouse ? root.borderStrong : root.borderSubtle
        scale: deviceArea.pressed ? 0.97 : 1.0

        readonly property string tipText: root.service ? root.service.deviceTooltip(root.service.device) : ""

        Behavior on color {
          enabled: !Style.reduceMotion
          ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
        }
        Behavior on border.color {
          enabled: !Style.reduceMotion
          ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
        }
        Behavior on scale {
          enabled: !Style.reduceMotion
          NumberAnimation { duration: Style.duration(110); easing.type: Easing.OutCubic }
        }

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
            color: root.secondaryForeground
            font.family: root.monoFont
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
            font.family: root.uiFont
            font.pixelSize: Style.font.caption
            elide: Text.ElideRight
          }
        }

        ToolTip {
          visible: deviceCard.tipText !== "" && deviceArea.containsMouse
          text: deviceCard.tipText
          delay: 400
          padding: 0
          background: Rectangle {
            color: Commons.Color.tooltip.background
            border.width: 1
            border.color: Commons.Color.tooltip.border
            radius: root.controlRadius
          }
          contentItem: Text {
            textFormat: Text.PlainText
            text: deviceCard.tipText
            color: Commons.Color.tooltip.text
            font.family: root.uiFont
            font.pixelSize: Style.font.bodySmall
            leftPadding: Style.spacing.controlPaddingX
            rightPadding: Style.spacing.controlPaddingX
            topPadding: Style.spacing.controlPaddingY
            bottomPadding: Style.spacing.controlPaddingY
          }
        }

        MouseArea {
          id: deviceArea
          anchors.fill: parent
          scale: 1 / deviceCard.scale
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

        // Single-framed EQ control (no Button-inside-BorderSurface double frame).
        Button {
          id: eqButton
          height: Style.space(34)
          text: (root.service && root.service.eqPreset ? root.service.eqPreset : "EQ")
          bordered: true
          active: root.eqActive
          focusable: false
          radius: root.controlRadius
          foreground: root.eqActive ? root.accent : root.foreground
          accent: root.accent
          background: root.eqActive ? Util.alpha(root.accent, 0.14) : root.surfaceColor
          fontFamily: root.uiFont
          fontSize: Style.font.caption
          horizontalPadding: Style.space(10)
          verticalPadding: Style.space(4)
          tooltipText: root.strings.t("now.eq")
          onClicked: if (root.service) root.service.cycleEq(1)
          onRightClicked: if (root.service) root.service.cycleEq(-1)
        }

        // Single-framed segmented speed pill.
        Rectangle {
          id: speedCard
          width: speedRow.implicitWidth + Style.space(6)
          height: Style.space(34)
          radius: root.controlRadius
          color: root.speedActive ? Util.alpha(root.accent, 0.14) : root.surfaceColor
          border.width: 1
          border.color: root.speedActive ? Util.alpha(root.accent, 0.34) : root.borderSubtle

          Behavior on color {
            enabled: !Style.reduceMotion
            ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
          }
          Behavior on border.color {
            enabled: !Style.reduceMotion
            ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
          }

          Row {
            id: speedRow
            anchors.centerIn: parent
            spacing: Style.space(1)

            Button {
              anchors.verticalCenter: parent.verticalCenter
              text: "−"
              bordered: false
              focusable: false
              radius: Math.max(4, root.controlRadius - 2)
              foreground: root.speedActive ? root.accent : root.secondaryForeground
              accent: root.accent
              fontFamily: root.monoFont
              fontSize: Style.font.caption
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
              radius: Math.max(4, root.controlRadius - 2)
              foreground: root.speedActive ? root.accent : root.foreground
              accent: root.accent
              fontFamily: root.monoFont
              fontSize: Style.font.caption
              horizontalPadding: Style.space(4)
              verticalPadding: Style.space(4)
              tooltipText: root.strings.t("now.resetSpeed")
              onClicked: if (root.service) root.service.setSpeed(1)
            }

            Button {
              anchors.verticalCenter: parent.verticalCenter
              text: "+"
              bordered: false
              focusable: false
              radius: Math.max(4, root.controlRadius - 2)
              foreground: root.speedActive ? root.accent : root.secondaryForeground
              accent: root.accent
              fontFamily: root.monoFont
              fontSize: Style.font.caption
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
    Rectangle {
      id: lyricsCard
      width: parent.width
      visible: root.online && !!(root.service && root.service.lyricsVisible)
      height: visible ? Style.space(192) : 0
      radius: root.panelRadius
      color: root.surfaceRecessed
      border.width: 1
      border.color: root.borderSubtle

      Item {
        id: lyricsHeader
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: Style.space(10)
        anchors.rightMargin: Style.space(6)
        anchors.topMargin: Style.space(5)
        height: Style.space(24)

        Row {
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(8)

          PanelSectionHeader {
            anchors.verticalCenter: parent.verticalCenter
            text: root.strings.t("lyrics.title").toUpperCase()
            foreground: root.foreground
            color: root.secondaryForeground
            fontFamily: root.uiFont
            font.letterSpacing: 0.8
            font.weight: Font.Medium
          }

          Rectangle {
            id: syncBadge
            anchors.verticalCenter: parent.verticalCenter
            visible: root.lyricsSynced && root.lyrics.length > 0 && !(root.service && root.service.lyricsLoading)
            width: syncBadgeText.implicitWidth + Style.space(10)
            height: syncBadgeText.implicitHeight + Style.space(4)
            radius: height / 2
            color: Util.alpha(root.accent, 0.14)

            readonly property string sourceTip: root.service ? String(root.service.lyricsSource || "") : ""

            Text {
              id: syncBadgeText
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: (root.service && root.service.lyricsWordSynced)
                ? root.strings.t("lyrics.wordSynced")
                : root.strings.t("lyrics.synced")
              color: root.accent
              font.family: root.uiFont
              font.pixelSize: Style.font.caption
            }

            MouseArea {
              id: syncBadgeArea
              anchors.fill: parent
              hoverEnabled: true
              acceptedButtons: Qt.NoButton
            }

            ToolTip {
              visible: syncBadge.sourceTip !== "" && syncBadgeArea.containsMouse
              delay: 350
              padding: 0
              background: Rectangle {
                color: Commons.Color.tooltip.background
                border.width: 1
                border.color: Commons.Color.tooltip.border
                radius: root.controlRadius
              }
              contentItem: Text {
                textFormat: Text.PlainText
                text: syncBadge.sourceTip
                color: Commons.Color.tooltip.text
                font.family: root.uiFont
                font.pixelSize: Style.font.bodySmall
                leftPadding: Style.spacing.controlPaddingX
                rightPadding: Style.spacing.controlPaddingX
                topPadding: Style.spacing.controlPaddingY
                bottomPadding: Style.spacing.controlPaddingY
              }
            }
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
              radius: root.controlRadius
              foreground: root.secondaryForeground
              accent: root.accent
              fontFamily: root.monoFont
              fontSize: Style.font.caption
              horizontalPadding: Style.space(4)
              verticalPadding: Style.space(2)
              tooltipText: root.strings.t("lyrics.syncEarlier")
              onClicked: if (root.service) root.service.nudgeLyricsOffset(-0.1)
              onRightClicked: if (root.service) root.service.nudgeLyricsOffset(-0.5)
            }

            Button {
              anchors.verticalCenter: parent.verticalCenter
              text: {
                var off = root.service ? root.service.trackLyricsNudgeSec : 0
                return (off >= 0 ? "+" : "") + off.toFixed(1) + "s"
              }
              bordered: false
              focusable: false
              radius: root.controlRadius
              foreground: root.nudgeActive ? root.accent : root.mutedForeground
              accent: root.accent
              background: root.nudgeActive ? Util.alpha(root.accent, 0.14) : Util.alpha(root.foreground, 0)
              fontFamily: root.monoFont
              fontSize: Style.font.caption
              horizontalPadding: Style.space(4)
              verticalPadding: Style.space(2)
              tooltipText: root.strings.t("lyrics.syncReset")
              onClicked: if (root.service) root.service.resetLyricsOffset()
            }

            Button {
              anchors.verticalCenter: parent.verticalCenter
              text: "+"
              bordered: false
              focusable: false
              radius: root.controlRadius
              foreground: root.secondaryForeground
              accent: root.accent
              fontFamily: root.monoFont
              fontSize: Style.font.caption
              horizontalPadding: Style.space(4)
              verticalPadding: Style.space(2)
              tooltipText: root.strings.t("lyrics.syncLater")
              onClicked: if (root.service) root.service.nudgeLyricsOffset(0.1)
              onRightClicked: if (root.service) root.service.nudgeLyricsOffset(0.5)
            }
          }

          Button {
            anchors.verticalCenter: parent.verticalCenter
            iconText: "󰑐"
            bordered: false
            focusable: false
            radius: root.controlRadius
            foreground: root.secondaryForeground
            accent: root.accent
            iconSize: Style.font.caption
            horizontalPadding: Style.space(5)
            verticalPadding: Style.space(3)
            tooltipText: root.strings.t("lyrics.reload")
            onClicked: if (root.service) root.service.reloadLyrics()
          }
        }
      }

      PanelSeparator {
        id: lyricsDivider
        anchors.top: lyricsHeader.bottom
        anchors.topMargin: Style.space(4)
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: Style.space(8)
        anchors.rightMargin: Style.space(8)
        foreground: root.foreground
        strength: 0.11
      }

      Item {
        id: lyricsViewport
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
          color: root.mutedForeground
          font.family: root.uiFont
          font.pixelSize: Style.font.body
          horizontalAlignment: Text.AlignHCenter
        }

        Text {
          anchors.centerIn: parent
          width: parent.width - Style.space(16)
          visible: !!(root.service && !root.service.lyricsLoading && root.service.lyricsError !== "")
          textFormat: Text.PlainText
          text: root.service ? root.service.lyricsError : ""
          color: root.mutedForeground
          font.family: root.uiFont
          font.pixelSize: Style.font.body
          horizontalAlignment: Text.AlignHCenter
          wrapMode: Text.WordWrap
        }

        ListView {
          id: lyricsList
          anchors.top: parent.top
          anchors.bottom: parent.bottom
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.rightMargin: lyricsScrollBar.visible ? Style.space(10) : 0
          visible: root.lyrics.length > 0 && !(root.service && root.service.lyricsLoading)
          clip: true
          pixelAligned: true
          cacheBuffer: Style.space(260)
          spacing: Style.space(4)
          header: Item { width: 1; height: Style.space(4) }
          footer: Item { width: 1; height: Style.space(12) }
          model: (root.service && root.service.panelVisible && root.service.lyricsVisible) ? root.lyrics : []
          boundsBehavior: Flickable.StopAtBounds
          interactive: contentHeight > height
          ScrollBar.vertical: lyricsScrollBar

          onHeightChanged: if (height > 0 && !root.userScrolledLyrics) Qt.callLater(function() { root.scrollLyricsToActive(true) })
          onCountChanged: if (count > 0 && !root.userScrolledLyrics) Qt.callLater(function() { root.scrollLyricsToActive(true) })

          onMovementStarted: {
            lyricsScrollAnim.stop()
            root.userScrolledLyrics = true
            manualScrollCooldown.restart()
          }

          WheelScroll {
            flickable: lyricsList
            stepHeight: Style.space(28)
            onWheel: function(event) {
              lyricsScrollAnim.stop()
              root.userScrolledLyrics = true
              manualScrollCooldown.restart()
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

            // Scope live-position tracking strictly to the active line and at most
            // 2 immediately preceding lines with word timings, so inactive delegates
            // never re-evaluate at 60-144Hz.
            readonly property bool isCurrent: root.lyricsSynced && index === root.activeLyric
            readonly property bool isPast: root.lyricsSynced && root.activeLyric >= 0 && index < root.activeLyric
            readonly property bool mayOverlap: isPast
              && index >= root.activeLyric - 2
              && !!(modelData.groupedWords && modelData.groupedWords.length > 0)
              && Number(modelData.end || 0) > Number(modelData.start || 0)
              && (Number(modelData.end || 0) - Number(modelData.start || 0)) <= 20.0
            readonly property bool trackLivePos: isCurrent || mayOverlap
            readonly property real syncPos: trackLivePos
              ? (root.position + (root.service ? root.service.effectiveLyricsOffsetSec : 0))
              : 0
            readonly property bool isOverlappingTail: mayOverlap && syncPos < Number(modelData.end || 0)
            readonly property bool showWords: isCurrent || isOverlappingTail
            readonly property bool canSeek: root.lyricsSynced && !root.live && (root.service ? root.service.seekable : false)
            readonly property bool hasRealWords: showWords && !!(modelData.groupedWords && modelData.groupedWords.length > 0)
            readonly property var displayWords: hasRealWords
              ? modelData.groupedWords
              : (isCurrent && modelData.fallbackWords ? modelData.fallbackWords : [])
            readonly property int totalChars: Math.max(1, Number(modelData.totalChars || 1))
            readonly property real sungChars: isCurrent && !hasRealWords && root.service
              ? (root.service.currentLyricProgress * totalChars)
              : 0

            width: lyricsList.width
            height: (showWords && wordFlow.visible ? wordFlow.implicitHeight : lyricText.implicitHeight) + Style.space(6)

            Rectangle {
              anchors.fill: parent
              radius: root.controlRadius
              color: lyricArea.containsMouse && lyricLine.canSeek
                ? Util.alpha(root.foreground, 0.08)
                : (lyricLine.isCurrent ? Util.alpha(root.accent, 0.12) : Util.alpha(root.foreground, 0))

              Behavior on color {
                enabled: !Style.reduceMotion
                ColorAnimation { duration: Style.duration(110); easing.type: Easing.OutCubic }
              }
            }

            Flow {
              id: wordFlow
              visible: lyricLine.showWords && lyricLine.displayWords.length > 0
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.leftMargin: Style.space(8)
              anchors.rightMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(4)

              Repeater {
                model: lyricLine.displayWords
                Text {
                  required property var modelData
                  required property int index
                  readonly property bool sung: lyricLine.hasRealWords
                    ? (lyricLine.syncPos >= Number(modelData.start || 0))
                    : (lyricLine.sungChars >= Number(modelData.charOffset || 0))
                  textFormat: Text.PlainText
                  text: String(modelData.text || "")
                  color: sung ? (lyricLine.isCurrent ? root.accent : root.foreground) : root.foreground
                  opacity: sung ? (lyricLine.isCurrent ? (modelData.bg ? 0.85 : 1.0) : 0.72) : (lyricLine.isCurrent ? (modelData.bg ? 0.36 : 0.45) : 0.36)
                  font.family: root.uiFont
                  font.pixelSize: Style.font.body
                  font.weight: lyricLine.isCurrent ? Font.DemiBold : Font.Normal
                  Behavior on opacity {
                    enabled: !Style.reduceMotion
                    NumberAnimation { duration: Style.duration(80); easing.type: Easing.OutCubic }
                  }
                }
              }
            }

            Text {
              id: lyricText
              visible: !wordFlow.visible
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.leftMargin: Style.space(8)
              anchors.rightMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
              textFormat: Text.PlainText
              text: String(lyricLine.modelData.text || "")
              color: lyricLine.isCurrent ? root.accent : root.foreground
              opacity: !root.lyricsSynced ? 0.9 : (lyricLine.isCurrent ? 1.0 : (lyricLine.isPast ? 0.44 : 0.78))
              font.family: root.uiFont
              font.pixelSize: Style.font.body
              font.weight: lyricLine.isCurrent ? Font.DemiBold : Font.Normal
              wrapMode: Text.WordWrap
              Behavior on opacity {
                enabled: !Style.reduceMotion
                NumberAnimation { duration: Style.duration(180); easing.type: Easing.OutCubic }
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
                var effOff = root.service ? Number(root.service.effectiveLyricsOffsetSec || 0) : 0
                root.service.seekTo(Math.max(0, Number(lyricLine.modelData.start || 0) - effOff))
              }
            }
          }
        }

        RuneScrollBar {
          id: lyricsScrollBar
          anchors.top: lyricsList.top
          anchors.bottom: lyricsList.bottom
          anchors.right: parent.right
          target: lyricsList
          foreground: root.foreground
          accent: root.accent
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
      font.family: root.uiFont
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }
  }
}
