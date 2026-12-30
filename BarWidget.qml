import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "components"
import "Model.js" as Model

// Bar entry for mplayer-dzk: leading workspace separator, compact transport cluster
// (previous, play/pause, next), now-playing label with clean elide/marquee,
// animated equalizer, live synced lyrics after the equalizer, and a thin
// progress line underneath the track title.
BarWidget {
  id: root
  moduleName: "mplayer-dzk"

  readonly property var player: bar && bar.shell ? bar.shell.serviceFor(moduleName) : null
  readonly property bool demo: player === null

  // Preview-only state so `omarchy agent look plugin --set ...` can show every
  // visual state without a running player.
  property string demoTitle: "Xtal"
  property string demoArtist: "Aphex Twin"
  property string demoAlbum: "Selected Ambient Works 85–92"
  property string demoState: "playing"
  property string demoLyric: ""
  property real demoLyricProgress: 0.55
  property real demoPosition: 83
  property real demoDuration: 293

  readonly property bool online: player ? player.connected : false
  readonly property bool playing: player ? player.playing : demoState === "playing"
  readonly property bool buffering: player ? player.audioBuffering : false
  readonly property string stateName: player ? player.playbackState : demoState
  readonly property string title: player ? player.title : demoTitle
  readonly property string artist: player ? player.artist : demoArtist
  readonly property string albumName: player ? player.album : demoAlbum
  readonly property string notice: player ? (player.badge !== "" ? player.badge : player.toast) : ""
  readonly property string liveLyric: player ? player.currentLyric : demoLyric
  readonly property int liveLyricIndex: player ? player.activeLyricIndex : (demoLyric !== "" ? 0 : -1)
  readonly property real liveLyricProgress: player ? player.currentLyricProgress : demoLyricProgress
  readonly property real position: player ? player.position : demoPosition
  readonly property real duration: player ? player.duration : demoDuration
  readonly property real progress: duration > 0 ? Math.max(0, Math.min(1, position / duration)) : 0

  readonly property string labelMode: setting("labelMode", "titleArtist")
  readonly property bool verticalBar: bar ? bar.vertical : false
  readonly property int maxLabelWidth: Math.max(60, Number(setting("maxLabelWidth", 200)))
  readonly property bool showBarControls: setting("showBarControls", true) === true
  readonly property bool autoHideControls: setting("autoHideControls", true) === true
  readonly property bool showBarLyrics: setting("showBarLyrics", true) === true
  readonly property int maxBarLyricWidth: Math.max(120, Number(setting("maxBarLyricWidth", 380)))
  readonly property int lyricsOffsetMs: Number(setting("lyricsOffsetMs", 0))
  readonly property bool showProgress: setting("showProgress", true) === true
  readonly property bool showEqualizer: setting("showEqualizer", true) === true
  readonly property bool hideWhenIdle: setting("hideWhenIdle", false) === true
  readonly property bool autoPauseOnOtherMedia: setting("autoPauseOnOtherMedia", true) === true
  readonly property bool autoResumeAfterMedia: setting("autoResumeAfterMedia", true) === true
  readonly property string focusMode: String(setting("focusMode", "hybrid"))
  readonly property string focusIgnoreApps: String(setting("focusIgnoreApps", ""))
  readonly property string primaryClick: setting("primaryClick", "playPause")
  readonly property string scrollAction: setting("scrollAction", "volume")
  readonly property int volumeStep: Math.max(1, Number(setting("volumeStep", 1)))
  readonly property int panelWidth: Math.max(360, Number(setting("panelWidth", 480)))

  readonly property color foreground: bar ? bar.barForeground : Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property string uiFont: root.fontFamily
  readonly property int controlRadius: Math.max(Style.cornerRadius, 6)
  readonly property color hoverFillColor: Style.hoverFillFor(root.foreground, root.accent)
  readonly property color pressedFillColor: Style.selectedFillFor(root.foreground, root.accent)
  readonly property color restFillColor: Util.alpha(hoverFillColor, 0)

  readonly property bool showTransport: showBarControls && !verticalBar && (online || demo)
  readonly property bool canAutoHideTransport: autoHideControls && showTransport && hasLabel && !verticalBar
  property bool controlsExpanded: false
  readonly property bool transportVisible: !canAutoHideTransport || controlsExpanded
  readonly property bool hasLiveLyric: showBarLyrics && !verticalBar && (online || demo) && playing && liveLyric !== ""

  readonly property string displayText: {
    if (notice !== "") return notice
    if (!online && !demo) return ""
    var formatted = Model.barLabel(title, artist, labelMode)
    if (formatted !== "") return formatted
    if (labelMode === "icon") return ""
    return strings.t("bar.idle")
  }

  readonly property string glyph: {
    if (!online && !demo) return "󰝚"
    if (stateName === "playing") return "󰏤"
    if (stateName === "paused") return "󰐊"
    if (stateName === "stopped") return "󰓛"
    return "󰝚"
  }

  readonly property bool hasLabel: !verticalBar && labelMode !== "icon" && displayText !== ""
  readonly property bool hasContent: online || demo || !hideWhenIdle

  property real wheelAccumulator: 0
  readonly property bool opened: panelLoader.item ? panelLoader.item.opened === true : false

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  visible: hasContent
  implicitWidth: visible ? contentRow.implicitWidth + Style.space(10) : 0
  implicitHeight: barSize

  function close() {
    if (panelLoader.item) panelLoader.item.close()
  }
  function open() {
    if (panelLoader.item) panelLoader.item.open()
    else if (player) player.requestPanelData()
  }
  function openLyrics() {
    if (panelLoader.item && panelLoader.item.openLyrics) panelLoader.item.openLyrics()
    else open()
  }
  function togglePanel() { if (opened) close(); else open() }

  function showBarTooltip(extra) {
    if (!root.bar) return
    var parts = []
    if (extra) parts.push(extra)
    if (root.title) {
      parts.push(Model.barLabel(root.title, root.artist, "titleArtist"))
    }
    if (root.albumName) parts.push(root.albumName)
    if (root.online) {
      var state = root.stateName === "playing" ? strings.t("state.playing")
        : root.stateName === "paused" ? strings.t("state.paused") : strings.t("state.stopped")
      var line = state
      if (root.player && root.player.live) line += "  " + strings.t("now.live")
      else if (root.duration > 0) line += "  " + Model.formatTime(root.position) + " / " + Model.formatTime(root.duration)
      if (root.player) line += "  ·  " + Model.formatVolume(root.player.volume)
      parts.push(line)
    } else {
      parts.push(strings.t("bar.offline"))
    }
    parts.push(root.showTransport ? strings.t("tooltip.controlsWithButtons") : strings.t("tooltip.controls"))
    root.bar.showTooltip(root, Model.clean(parts.join("\n")))
  }

  function hideBarTooltip() {
    if (root.bar) root.bar.hideTooltip(root)
  }

  function applySettings() {
    if (!player) return
    player.defaultProvider = String(setting("defaultProvider", "ytmusic"))
    player.setBarLyricsEnabled(root.showBarLyrics)
    player.baseLyricsOffsetMs = root.lyricsOffsetMs
    player.barFrameClockActive = lyricFrameAnim.running
    if (player.setFocusConfig) {
      player.setFocusConfig(
        root.autoPauseOnOtherMedia,
        root.autoResumeAfterMedia,
        root.focusMode,
        root.focusIgnoreApps
      )
    }
    injectPanel()
  }

  function injectPanel() {
    if (!panelLoader.item) return
    panelLoader.item.bar = root.bar
    panelLoader.item.anchorItem = infoBox.visible ? infoBox : root
    panelLoader.item.hostWidget = root
    panelLoader.item.player = root.player
    panelLoader.item.settings = root.settings
    panelLoader.item.preferredWidth = root.panelWidth
  }

  onBarChanged: injectPanel()
  onSettingsChanged: applySettings()
  onPlayerChanged: applySettings()
  onShowBarLyricsChanged: if (player) player.setBarLyricsEnabled(showBarLyrics)
  onLyricsOffsetMsChanged: if (player) player.baseLyricsOffsetMs = lyricsOffsetMs
  onAutoPauseOnOtherMediaChanged: if (player && player.setFocusConfig) player.setFocusConfig(autoPauseOnOtherMedia, autoResumeAfterMedia, focusMode, focusIgnoreApps)
  onAutoResumeAfterMediaChanged: if (player && player.setFocusConfig) player.setFocusConfig(autoPauseOnOtherMedia, autoResumeAfterMedia, focusMode, focusIgnoreApps)
  onFocusModeChanged: if (player && player.setFocusConfig) player.setFocusConfig(autoPauseOnOtherMedia, autoResumeAfterMedia, focusMode, focusIgnoreApps)
  onFocusIgnoreAppsChanged: if (player && player.setFocusConfig) player.setFocusConfig(autoPauseOnOtherMedia, autoResumeAfterMedia, focusMode, focusIgnoreApps)
  Component.onCompleted: applySettings()
  Component.onDestruction: {
    if (player) player.barFrameClockActive = false
  }

  TextMetrics {
    id: labelMetrics
    font.family: root.uiFont
    font.pixelSize: Style.font.baseSize
    text: root.displayText
  }

  TextMetrics {
    id: lyricMetrics
    font.family: root.uiFont
    font.pixelSize: Style.font.caption
    text: root.liveLyric
  }

  FontMetrics {
    id: lyricFontMetrics
    font.family: root.uiFont
    font.pixelSize: Style.font.caption
  }

  component BarIconButton: Item {
    id: btn
    property string iconGlyph: ""
    property bool primary: false
    property string hint: ""
    readonly property bool hovered: btnArea.containsMouse
    signal clicked()

    implicitWidth: Style.space(primary ? 22 : 20)
    implicitHeight: Math.max(Style.space(18), root.barSize - Style.space(6))

    Rectangle {
      anchors.fill: parent
      radius: Math.min(root.controlRadius, Math.floor(height / 2))
      color: btnArea.pressed
        ? root.pressedFillColor
        : (btnArea.containsMouse ? root.hoverFillColor : root.restFillColor)

      Behavior on color {
        enabled: !Style.reduceMotion
        ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
      }
    }

    OpticalGlyph {
      anchors.centerIn: parent
      width: Style.bar.iconCanvas
      height: Style.bar.iconCanvas
      text: btn.iconGlyph
      fontFamily: root.fontFamily
      fontSize: Style.bar.iconFont
      paintedSize: btn.primary ? Style.bar.iconSize : Math.max(10, Style.bar.iconSize - 1)
      scale: btnArea.pressed ? 0.97 : 1.0
      color: btnArea.pressed
        ? root.accent
        : (btnArea.containsMouse
          ? root.foreground
          : (btn.primary
            ? ((root.online || root.demo) ? root.foreground : Util.alpha(root.foreground, 0.56))
            : Util.alpha(root.foreground, 0.84)))

      Behavior on scale {
        enabled: !Style.reduceMotion
        NumberAnimation { duration: Style.duration(70); easing.type: Easing.OutCubic }
      }
      Behavior on color {
        enabled: (!root.bar || root.bar.foregroundAnimationEnabled) && !Style.reduceMotion
        ColorAnimation { duration: Style.duration(140); easing.type: Easing.OutCubic }
      }
    }

    MouseArea {
      id: btnArea
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.MiddleButton
      onClicked: function(mouse) {
        if (mouse.button === Qt.RightButton) root.togglePanel()
        else if (mouse.button === Qt.MiddleButton) { if (root.player) root.player.next() }
        else btn.clicked()
      }
      onEntered: root.showBarTooltip(btn.hint)
      onExited: root.hideBarTooltip()
    }
  }

  WheelHandler {
    acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
    onWheel: function(event) {
      if (!root.player) return
      var step = 0
      if (event.pixelDelta && event.pixelDelta.y !== 0) {
        step = event.pixelDelta.y / 30
      } else if (event.angleDelta && event.angleDelta.y !== 0) {
        step = event.angleDelta.y / 60
      }
      if (step === 0) return
      if ((root.wheelAccumulator > 0 && step < 0) || (root.wheelAccumulator < 0 && step > 0)) {
        root.wheelAccumulator = 0
      }
      root.wheelAccumulator += step
      if (Math.abs(root.wheelAccumulator) < 1) return
      var direction = root.wheelAccumulator > 0 ? 1 : -1
      root.wheelAccumulator = 0
      var action = root.scrollAction
      if (event.modifiers & Qt.ShiftModifier) action = "seek"
      else if (event.modifiers & Qt.ControlModifier) action = "track"
      if (action === "seek") root.player.seekBy(direction * 10)
      else if (action === "track") {
        if (direction > 0) root.player.previous()
        else root.player.next()
      } else root.player.adjustVolume(direction * root.volumeStep)
    }
  }

  readonly property bool transportHovered: triggerArea.containsMouse
    || drawerArea.containsMouse
    || prevBtn.hovered
    || playBtn.hovered
    || nextBtn.hovered

  onTransportHoveredChanged: {
    if (!canAutoHideTransport) return
    if (transportHovered) {
      controlsHideTimer.stop()
      if (!controlsExpanded) controlsShowTimer.restart()
    } else {
      controlsShowTimer.stop()
      if (controlsExpanded) controlsHideTimer.restart()
    }
  }

  Timer {
    id: controlsShowTimer
    interval: 260
    repeat: false
    onTriggered: if (root.transportHovered) root.controlsExpanded = true
  }

  Timer {
    id: controlsHideTimer
    interval: 240
    repeat: false
    onTriggered: if (!root.transportHovered) root.controlsExpanded = false
  }

  Row {
    id: contentRow
    anchors.centerIn: parent
    spacing: Style.space(2)

    // Leading separator + collapsible transport drawer. Hovering the left edge
    // (just after workspaces) reveals Prev / Play-Pause / Next + separator dot;
    // hovering only the song title or lyrics leaves them hidden.
    Item {
      id: transportRevealZone
      anchors.verticalCenter: parent.verticalCenter
      readonly property bool showEdge: !root.verticalBar && root.hasContent
      implicitWidth: transportZoneRow.implicitWidth
      implicitHeight: root.barSize
      width: implicitWidth
      height: implicitHeight

      Row {
        id: transportZoneRow
        anchors.verticalCenter: parent.verticalCenter
        spacing: 0

        // Leading workspace separator + hover trigger pad right after workspaces.
        Item {
          visible: transportRevealZone.showEdge
          anchors.verticalCenter: parent.verticalCenter
          width: visible ? (root.canAutoHideTransport ? Style.space(14) : Style.space(10)) : 0
          height: root.barSize

          Rectangle {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.verticalCenter: parent.verticalCenter
            width: 1
            height: Style.space(14)
            color: root.transportHovered ? root.accent : root.foreground
            opacity: root.transportHovered ? 0.72 : 0.24
            Behavior on opacity {
              enabled: !Style.reduceMotion
              NumberAnimation { duration: Style.duration(140); easing.type: Easing.OutCubic }
            }
          }

          MouseArea {
            id: triggerArea
            anchors.fill: parent
            anchors.leftMargin: -Style.space(4)
            hoverEnabled: true
            acceptedButtons: Qt.RightButton | Qt.MiddleButton
            onClicked: function(mouse) {
              if (mouse.button === Qt.RightButton) root.togglePanel()
              else if (mouse.button === Qt.MiddleButton && root.player) root.player.next()
            }
          }
        }

        // Collapsible drawer holding transport buttons + separator dot.
        // Keep visible: true so QML Row always measures transportInner.implicitWidth;
        // clip + width: 0 + opacity: 0 + enabled handle the collapsed state cleanly.
        Item {
          id: transportDrawer
          anchors.verticalCenter: parent.verticalCenter
          readonly property int targetWidth: root.transportVisible ? transportInner.implicitWidth : 0
          width: targetWidth
          implicitWidth: width
          height: root.barSize
          clip: true
          opacity: root.transportVisible ? 1.0 : 0.0
          enabled: root.transportVisible

          Behavior on width {
            enabled: !Style.reduceMotion
            NumberAnimation { duration: Style.duration(180); easing.type: Easing.OutCubic }
          }
          Behavior on opacity {
            enabled: !Style.reduceMotion
            NumberAnimation { duration: Style.duration(150); easing.type: Easing.OutCubic }
          }

          MouseArea {
            id: drawerArea
            anchors.fill: parent
            hoverEnabled: true
            acceptedButtons: Qt.NoButton
          }

          Row {
            id: transportInner
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.space(6)

            Row {
              id: transportCluster
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(1)

              BarIconButton {
                id: prevBtn
                anchors.verticalCenter: parent.verticalCenter
                visible: root.showTransport
                iconGlyph: "󰒮"
                hint: strings.t("bar.previous")
                onClicked: if (root.player) root.player.previous()
              }

              BarIconButton {
                id: playBtn
                anchors.verticalCenter: parent.verticalCenter
                primary: true
                iconGlyph: root.glyph
                hint: root.online ? (root.playing ? strings.t("now.pause") : strings.t("now.play")) : ""
                onClicked: {
                  if (!root.player || !root.online) {
                    root.togglePanel()
                    return
                  }
                  if (!root.showTransport && root.primaryClick === "panel") root.togglePanel()
                  else root.player.toggle()
                }
              }

              BarIconButton {
                id: nextBtn
                anchors.verticalCenter: parent.verticalCenter
                visible: root.showTransport
                iconGlyph: "󰒭"
                hint: strings.t("bar.next")
                onClicked: if (root.player) root.player.next()
              }
            }

            // Quiet separator dot between transport buttons and the song name.
            Rectangle {
              anchors.verticalCenter: parent.verticalCenter
              visible: root.showTransport && root.hasLabel
              width: Style.space(4)
              height: Style.space(4)
              radius: width / 2
              color: root.foreground
              opacity: 0.45
            }

            Item {
              visible: root.showTransport && root.hasLabel
              width: Style.space(1)
              height: 1
            }
          }
        }
      }
    }

    Item {
      id: infoBox
      anchors.verticalCenter: parent.verticalCenter
      visible: root.hasLabel || barEq.visible
      onVisibleChanged: root.injectPanel()
      implicitWidth: infoRow.implicitWidth + (visible ? Style.space(8) : 0)
      implicitHeight: Math.max(Style.space(18), root.barSize - Style.space(6))
      width: implicitWidth
      height: implicitHeight

      Rectangle {
        anchors.fill: parent
        radius: Math.min(root.controlRadius, Math.floor(height / 2))
        color: infoArea.pressed
          ? root.pressedFillColor
          : (infoArea.containsMouse ? root.hoverFillColor : root.restFillColor)

        Behavior on color {
          enabled: !Style.reduceMotion
          ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
        }
      }

      Row {
        id: infoRow
        anchors.centerIn: parent
        spacing: Style.space(8)

        Item {
          id: labelClip
          y: Math.round((parent.height - height) / 2)
          width: root.hasLabel ? Math.min(root.maxLabelWidth, Math.ceil(labelMetrics.width)) : 0
          height: Math.ceil(labelMetrics.height)
          clip: true
          visible: root.hasLabel

          Text {
            id: labelText
            textFormat: Text.PlainText
            text: root.displayText
            color: (root.online || root.demo) ? root.foreground : Util.alpha(root.foreground, 0.56)
            font.family: root.uiFont
            font.pixelSize: Style.font.baseSize
            y: Math.round((parent.height - height) / 2)
            x: 0

            readonly property int measuredWidth: Math.ceil(labelMetrics.width)
            readonly property bool needsScroll: measuredWidth > labelClip.width
            readonly property bool canScroll: needsScroll && root.playing && !root.opened
              && !root.verticalBar && root.visible && !Style.reduceMotion && !!root.bar
              && !root.bar.barHidden && !root.underFullscreen

            width: canScroll ? measuredWidth : labelClip.width
            elide: canScroll ? Text.ElideNone : Text.ElideRight

            function syncScroll() {
              marquee.stop()
              labelText.x = 0
              if (canScroll) marquee.start()
            }
            onCanScrollChanged: syncScroll()
            onTextChanged: syncScroll()
            onMeasuredWidthChanged: syncScroll()
            Component.onCompleted: syncScroll()

            SequentialAnimation {
              id: marquee
              loops: Animation.Infinite
              PauseAnimation { duration: Style.duration(2400) }
              NumberAnimation {
                target: labelText
                property: "x"
                from: 0
                to: Math.min(0, labelClip.width - labelText.measuredWidth)
                duration: Style.duration(Math.max(2200, Math.abs(labelText.measuredWidth - labelClip.width) * 28))
                easing.type: Easing.OutCubic
              }
              PauseAnimation { duration: Style.duration(1800) }
              NumberAnimation {
                target: labelText
                property: "x"
                from: Math.min(0, labelClip.width - labelText.measuredWidth)
                to: 0
                duration: Style.duration(Math.max(1800, Math.abs(labelText.measuredWidth - labelClip.width) * 22))
                easing.type: Easing.OutCubic
              }
            }
          }
        }

        BarEqualizer {
          id: barEq
          anchors.verticalCenter: parent.verticalCenter
          visible: root.showEqualizer && !root.verticalBar && (root.online || root.demo) && root.playing
          active: visible && !root.buffering && (!root.bar || !root.bar.barHidden) && !root.underFullscreen
          color: Util.alpha(root.accent, 0.85)
          width: visible ? barEq.implicitWidth : 0
        }
      }

      MouseArea {
        id: infoArea
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.MiddleButton

        onClicked: function(mouse) {
          if (mouse.button === Qt.RightButton) {
            root.togglePanel()
            return
          }
          if (!root.player) {
            root.open()
            return
          }
          if (mouse.button === Qt.MiddleButton) {
            root.player.next()
            return
          }
          if (root.showTransport || root.primaryClick === "panel") root.togglePanel()
          else root.player.toggle()
        }

        onEntered: root.showBarTooltip("")
        onExited: root.hideBarTooltip()
      }
    }

    // Live synced lyric right after the animated equalizer with Spotify-style
    // progressive word coloring.
    Item {
      id: lyricBox
      anchors.verticalCenter: parent.verticalCenter
      visible: width > 1
      readonly property int rawTextWidth: root.liveLyric !== ""
        ? Math.ceil(Math.max(lyricMetrics.width, lyricMetrics.advanceWidth))
        : 0
      // Add a small cushion over TextMetrics (width vs advanceWidth/kerning) so
      // fitting lines never get clipped or elided by a few pixels.
      readonly property int measuredLyricWidth: rawTextWidth > 0 ? rawTextWidth + Style.space(6) : 0
      readonly property int padX: Style.space(4)
      readonly property int maxClipWidth: Math.max(Style.space(60), root.maxBarLyricWidth - padX * 2)
      readonly property int targetWidth: root.hasLiveLyric
        ? Math.min(root.maxBarLyricWidth, measuredLyricWidth + padX * 2)
        : 0
      readonly property bool overflows: measuredLyricWidth > maxClipWidth
      width: targetWidth
      implicitWidth: width
      height: Math.max(Style.space(18), root.barSize - Style.space(6))
      clip: true

      Behavior on width {
        enabled: !Style.reduceMotion
        NumberAnimation { duration: Style.duration(180); easing.type: Easing.OutCubic }
      }

      Rectangle {
        anchors.fill: parent
        radius: Math.min(root.controlRadius, Math.floor(height / 2))
        color: lyricBoxArea.pressed
          ? root.pressedFillColor
          : (lyricBoxArea.containsMouse ? root.hoverFillColor : root.restFillColor)

        Behavior on color {
          enabled: !Style.reduceMotion
          ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
        }
      }

      Item {
        id: lyricClip
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: lyricBox.padX
        anchors.rightMargin: lyricBox.padX
        y: Math.round((parent.height - height) / 2)
        height: Math.ceil(lyricMetrics.height)
        clip: true

        // Base layer: upcoming (unsung) words in dim muted foreground.
        Text {
          id: barLyricText
          anchors.verticalCenter: parent.verticalCenter
          x: 0
          textFormat: Text.PlainText
          text: root.liveLyric
          color: Util.alpha(root.foreground, 0.36)
          font.family: root.uiFont
          font.pixelSize: Style.font.caption

          // Only elide when reduced motion prevents scrolling an overflowing line;
          // fitting lines never elide, even while lyricBox.width is animating open.
          readonly property bool canScroll: lyricBox.overflows && root.hasLiveLyric && !Style.reduceMotion
            && !!root.bar && !root.bar.barHidden && !root.underFullscreen
          readonly property bool staticElide: lyricBox.overflows && !canScroll
          width: staticElide ? lyricBox.maxClipWidth : lyricBox.measuredLyricWidth
          elide: staticElide ? Text.ElideRight : Text.ElideNone

          property var wordPixelSegs: []
          property real wordSegTotalWidth: 0
          property real sungWidth: root.demo ? (lyricBox.rawTextWidth * root.demoLyricProgress) : 0
          property double _lastPosPushMs: 0
          property int _lastSyncedIdx: -2
          property string _lastSyncedText: ""

          function rebuildWordPixelSegs() {
            var segs = []
            if (!root.player || !root.player.lyrics || root.liveLyricIndex < 0 || root.liveLyricIndex >= root.player.lyrics.length) {
              wordPixelSegs = segs
              wordSegTotalWidth = 0
              return
            }
            var line = root.player.lyrics[root.liveLyricIndex]
            if (!line || !line.words || line.words.length === 0) {
              wordPixelSegs = segs
              wordSegTotalWidth = 0
              return
            }
            var prefix = ""
            var startFallback = Number(line.start || 0)
            for (var i = 0; i < line.words.length; i++) {
              var w = line.words[i]
              if (!w || !w.text) continue
              var txt = String(w.text)
              if (i === line.words.length - 1) txt = txt.replace(/\s+$/, "")
              var x0 = lyricFontMetrics.advanceWidth(prefix)
              prefix += txt
              var x1 = lyricFontMetrics.advanceWidth(prefix)
              var ws = Number(w.start || startFallback)
              var we = Number(w.end || ws)
              segs.push({ start: ws, end: we, xStart: x0, xEnd: x1, bg: !!w.bg, textLen: txt.trim().length })
            }
            // Keep segments in lyricFontMetrics space so QML binding-order delays on
            // lyricBox.rawTextWidth never stretch/compress word bounds to the previous line.
            wordSegTotalWidth = lyricFontMetrics.advanceWidth(prefix)
            wordPixelSegs = segs
          }

          function updateLyricFrame(dtSec, exactPosOverride) {
            if (root.demo) {
              sungWidth = Math.max(0, lyricBox.rawTextWidth * root.demoLyricProgress)
              return
            }
            if (!root.player || !root.hasLiveLyric) {
              sungWidth = 0
              return
            }
            var idx = root.liveLyricIndex
            var lines = root.player.lyrics
            if (!lines || idx < 0 || idx >= lines.length) {
              sungWidth = 0
              return
            }
            var line = lines[idx]
            var nextStart = (idx + 1 < lines.length)
              ? Number(lines[idx + 1].start || 0)
              : (root.duration > Number(line.start || 0) ? root.duration : 0)
            var basePos = exactPosOverride !== undefined ? exactPosOverride : root.player.exactPosition()
            var pos = basePos + root.player.effectiveLyricsOffsetSec
            var rawW = lyricBox.rawTextWidth
            var px = 0
            if (wordPixelSegs && wordPixelSegs.length > 0 && wordSegTotalWidth > 0) {
              var segPx = Model.linePixelSweep(line, wordPixelSegs, wordSegTotalWidth, pos, nextStart, root.duration)
              px = rawW > 0 ? (segPx * rawW / wordSegTotalWidth) : segPx
            } else {
              px = Model.linePixelSweep(line, [], rawW, pos, nextStart, root.duration)
            }
            sungWidth = px

            // Smooth singing-head-following scroll for overflowing lines so the
            // active word never drifts off-screen.
            if (canScroll) {
              var minX = Math.min(0, lyricBox.maxClipWidth - lyricBox.measuredLyricWidth)
              var anchorPx = lyricBox.maxClipWidth * 0.58
              var targetX = px > anchorPx ? Math.max(minX, anchorPx - px) : 0
              if (dtSec > 0) {
                var alpha = Math.min(1.0, dtSec * 7.5)
                barLyricText.x = barLyricText.x + (targetX - barLyricText.x) * alpha
              } else {
                barLyricText.x = targetX
              }
            } else if (barLyricText.x !== 0) {
              barLyricText.x = 0
            }
          }

          function syncLyricAnim(force) {
            var idx = root.liveLyricIndex
            var txt = root.liveLyric
            if (!force && idx === _lastSyncedIdx && txt === _lastSyncedText) return
            _lastSyncedIdx = idx
            _lastSyncedText = txt
            barLyricText.x = 0
            rebuildWordPixelSegs()
            updateLyricFrame(0)
            if (Style.reduceMotion || txt === "") {
              lyricClip.opacity = 1
            } else {
              lyricFade.restart()
            }
          }

          // Native vsync-locked frame loop (60/120/144Hz): zero 50ms animation
          // lag and zero timer-vs-vsync micro-stutter. Automatically pauses
          // whenever lyrics are off, bar is hidden, or under fullscreen.
          FrameAnimation {
            id: lyricFrameAnim
            running: root.showBarLyrics && !root.verticalBar && !root.demo && root.playing
              && !Style.reduceMotion && !!root.player && root.player.lyricsSynced
              && !root.player.audioBuffering && !root.player.scrubbing
              && (!root.bar || !root.bar.barHidden) && !root.underFullscreen
            onRunningChanged: {
              if (root.player) root.player.barFrameClockActive = running
            }
            onTriggered: {
              if (root.player && root.player.playing && !root.player.scrubbing && !root.player.audioBuffering) {
                var exactPos = root.player.exactPosition()
                var nowMs = Date.now()
                var shouldPush = root.player.panelVisible || (nowMs - barLyricText._lastPosPushMs >= 200)
                if (!shouldPush && root.player.lyricsSynced && root.player.lyrics && root.player.lyrics.length > 0) {
                  var effPos = exactPos + root.player.effectiveLyricsOffsetSec
                  var nextIdx = Model.findActiveLyricIndex(root.player.lyrics, effPos)
                  if (nextIdx !== root.liveLyricIndex) {
                    shouldPush = true
                  } else if (nextIdx >= 0 && root.liveLyric !== "") {
                    var curLine = root.player.lyrics[nextIdx]
                    var nxtStart = (nextIdx + 1 < root.player.lyrics.length)
                      ? Number(root.player.lyrics[nextIdx + 1].start || 0)
                      : 0
                    var clearAt = Model.lineClearAt(curLine, nxtStart)
                    if (clearAt > 0 && effPos > clearAt) shouldPush = true
                  }
                }
                if (shouldPush) {
                  barLyricText._lastPosPushMs = nowMs
                  root.player.position = exactPos
                }
                barLyricText.updateLyricFrame(frameTime, exactPos)
              } else {
                barLyricText.updateLyricFrame(frameTime)
              }
            }
          }

          Connections {
            target: root
            function onLiveLyricIndexChanged() { barLyricText.syncLyricAnim(false) }
            function onLiveLyricChanged() { barLyricText.syncLyricAnim(false) }
            function onLiveLyricProgressChanged() {
              if (!lyricFrameAnim.running) barLyricText.updateLyricFrame(0)
            }
          }

          Connections {
            target: root.player
            ignoreUnknownSignals: true
            function onLyricsChanged() { barLyricText.syncLyricAnim(true) }
            function onEffectiveLyricsOffsetSecChanged() { barLyricText.updateLyricFrame(0) }
          }

          Connections {
            target: lyricBox
            function onRawTextWidthChanged() {
              if (!lyricFrameAnim.running) barLyricText.updateLyricFrame(0)
            }
          }

          onCanScrollChanged: {
            if (!canScroll) barLyricText.x = 0
          }
          Component.onCompleted: syncLyricAnim(true)

          SequentialAnimation {
            id: lyricFade
            NumberAnimation { target: lyricClip; property: "opacity"; from: 0.55; to: 1.0; duration: Style.duration(90); easing.type: Easing.OutCubic }
          }
        }

        // Sung-words overlay: progressively sweeps left-to-right from muted
        // into crisp foreground (accent on hover so the equalizer stays the
        // lone accent pop beside it).
        Item {
          anchors.top: barLyricText.top
          anchors.bottom: barLyricText.bottom
          x: barLyricText.x
          width: Math.max(0, Math.min(lyricBox.rawTextWidth, barLyricText.sungWidth))
          clip: true

          Text {
            anchors.verticalCenter: parent.verticalCenter
            x: 0
            width: barLyricText.width
            textFormat: Text.PlainText
            text: barLyricText.text
            color: lyricBoxArea.containsMouse ? root.accent : root.foreground
            font.family: barLyricText.font.family
            font.pixelSize: barLyricText.font.pixelSize
            elide: barLyricText.elide
          }
        }
      }

      MouseArea {
        id: lyricBoxArea
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.MiddleButton
        onClicked: function(mouse) {
          if (mouse.button === Qt.MiddleButton) {
            if (root.player) root.player.next()
            return
          }
          if (mouse.button === Qt.RightButton) {
            root.togglePanel()
            return
          }
          root.openLyrics()
        }
        onEntered: root.showBarTooltip(strings.t("bar.lyrics"))
        onExited: root.hideBarTooltip()
      }
    }

    // Dynamic trailing separator framing the right end of the player / lyrics.
    Item {
      visible: !root.verticalBar && root.hasContent
      anchors.verticalCenter: parent.verticalCenter
      width: visible ? Style.space(5) : 0
      height: Style.space(14)

      Rectangle {
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        width: 1
        height: parent.height
        color: root.foreground
        opacity: 0.24
      }
    }
  }

  // Progress line (when panel is closed) & dynamic active underline (when panel is open).
  // The progress line aligns directly underneath the song title text (labelClip),
  // stopping before the equalizer icon; the active underline spans infoBox.
  // Both move smoothly whenever the auto-hide controls or live lyrics resize the widget.
  Item {
    id: progressBar
    visible: root.showProgress && root.duration > 0 && !root.verticalBar && !root.opened && (root.online || root.demo)
    x: (infoBox.visible && root.hasLabel)
      ? (contentRow.x + infoBox.x + infoRow.x + labelClip.x)
      : (infoBox.visible ? (contentRow.x + infoBox.x + Style.space(4)) : contentRow.x)
    y: parent.height - height - Style.space(2)
    width: (infoBox.visible && root.hasLabel)
      ? labelClip.width
      : (infoBox.visible ? Math.max(0, infoBox.width - Style.space(8)) : contentRow.width)
    height: Math.max(1, Style.space(2))

    Rectangle {
      anchors.fill: parent
      radius: height / 2
      color: root.foreground
      opacity: 0.14
    }

    Rectangle {
      anchors.left: parent.left
      anchors.top: parent.top
      anchors.bottom: parent.bottom
      width: Math.max(0, parent.width * root.progress)
      radius: height / 2
      color: root.accent
      opacity: 0.85
    }
  }

  Rectangle {
    id: activeUnderline
    visible: root.opened && !root.verticalBar
    readonly property Item targetItem: infoBox.visible ? infoBox : transportRevealZone
    x: contentRow.x + targetItem.x + Style.space(4)
    y: parent.height - height - Style.space(1)
    width: Math.max(Style.space(16), targetItem.width - Style.space(8))
    height: Math.max(2, Style.space(2))
    radius: height / 2
    color: root.accent
    opacity: root.opened ? 1.0 : 0.0
    Behavior on opacity {
      enabled: !Style.reduceMotion
      NumberAnimation { duration: Style.duration(140); easing.type: Easing.OutCubic }
    }
  }

  Loader {
    id: panelLoader
    active: true
    visible: false
    source: Qt.resolvedUrl("Panel.qml")
    onLoaded: root.injectPanel()
  }

  ShellIpc {
    target: "mplayer-dzk"

    function toggle(): void { root.togglePanel() }
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function playPause(): void { if (root.player) root.player.toggle() }
    function play(): void { if (root.player) root.player.play() }
    function pause(): void { if (root.player) root.player.pause() }
    function next(): void { if (root.player) root.player.next() }
    function previous(): void { if (root.player) root.player.previous() }
    function volumeUp(): void { if (root.player) root.player.adjustVolume(root.volumeStep) }
    function volumeDown(): void { if (root.player) root.player.adjustVolume(-root.volumeStep) }
    function search(): void {
      if (panelLoader.item && panelLoader.item.openSearch) panelLoader.item.openSearch()
      else root.open()
    }
    function status(): string { return root.player ? root.player.statusJson() : "{}" }
  }
}
