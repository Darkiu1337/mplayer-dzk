import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.Mpris
import qs.Commons as Commons
import "Model.js" as Model

// Single source of truth for the cliamp plugin.
//
// The service keeps one event subscription to the running cliamp, sends
// fire-and-forget operations through the CLI, and runs the slower request /
// response calls (search, browse, queue, lyrics) in dedicated processes so a
// slow provider never blocks the transport.
Item {
  id: root

  visible: false
  width: 0
  height: 0

  property var shell: null
  property string defaultProvider: "ytmusic"

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  // ---------------------------------------------------------------- presence

  property bool installed: true
  property bool connected: false
  property string lastError: ""

  readonly property var cliampPlayers: {
    var found = []
    if (!Mpris.players) return found
    var list = Mpris.players.values || []
    for (var i = 0; i < list.length; i++) {
      var player = list[i]
      if (!player) continue
      var identity = String(player.identity || "").toLowerCase()
      var desktop = String(player.desktopEntry || "").toLowerCase()
      if (identity === "cliamp" || desktop === "cliamp") found.push(player)
    }
    return found
  }

  readonly property bool mprisPresent: cliampPlayers.length > 0

  onMprisPresentChanged: if (mprisPresent) ensureConnected()

  // ---------------------------------------------------------------- snapshot

  property var snapshot: ({})
  property string playbackState: "stopped"
  property bool buffering: false
  property bool _seekPending: false
  property real _seekTarget: 0
  property var track: null
  property var logicalTrack: null
  property real position: 0
  property real duration: 0
  property bool seekable: false
  property real volumeDb: 0
  property real volumeMin: -50
  property real volumeMax: 6
  property int index: -1
  property int total: 0
  property bool shuffle: false
  property string repeat: "Off"
  property bool mono: false
  property real speed: 1
  property string eqPreset: ""
  property var eqBands: []
  property string device: ""
  property string playlistName: ""
  property int playNextTotal: 0
  property int playlistRevision: 0
  property bool favorite: false
  property string streamError: ""

  readonly property bool playing: playbackState === "playing"
  readonly property bool audioBuffering: buffering || _seekPending
  readonly property bool muted: volumeDb <= volumeMin + 0.1
  readonly property string title: Model.trackTitle(track)
  readonly property string artist: Model.trackArtist(track)
  readonly property string album: Model.trackAlbum(track)
  readonly property string displayLine: Model.trackLine(track)
  readonly property string sourceLabel: Model.sourceLabel(track)
  readonly property string trackPositionLabel: (total > 1 && index >= 0) ? ((index + 1) + " / " + total) : ""
  readonly property bool live: Model.isLive(track)
  readonly property string artUrl: Model.artUrl(track)
  readonly property string providerKey: Model.guessProvider(track)

  // Position events are deliberately absent from the IPC stream. The clock
  // below interpolates between snapshots and every snapshot re-anchors it.
  property real _posBase: 0
  property double _posAt: 0
  property bool scrubbing: false

  property string badge: ""
  property string toast: ""

  // -------------------------------------------------------------------- queue

  property var queue: []
  property int queueTotal: 0
  property bool queueLoading: false
  property bool queueVisible: false
  property var playNext: []
  property int playNextLoaded: 0
  property bool playNextLoading: false

  // ---------------------------------------------------------------- providers

  property var providers: []
  property bool providersLoaded: false
  property string searchProvider: "ytmusic"

  property var searchResults: []
  property int searchTotal: 0
  property bool searching: false
  property string searchQuery: ""
  property string searchError: ""
  property string _searchPending: ""
  property bool _searchAppend: false
  property bool lastSearchAppended: false

  // ------------------------------------------------------------------- browse

  property string browseTitle: ""
  property var browseItems: []
  property var browseStack: []
  property var browseContext: null
  property bool browseLoading: false
  property string browseError: ""
  property string _browseRequest: ""
  property int _browseToken: 0
  property int _browseRunningToken: 0
  property var _browsePending: null

  // ------------------------------------------------------------------- lyrics

  property var lyrics: []
  property bool lyricsSynced: false
  property bool lyricsWordSynced: false
  property bool lyricsLoading: false
  property string lyricsError: ""
  property bool lyricsVisible: false
  property bool barLyricsEnabled: true
  property int baseLyricsOffsetMs: 100
  property real trackLyricsNudgeSec: 0
  property bool _lyricsPending: false
  property int _lyricsToken: 0
  property int _lyricsRunningToken: 0
  property string _lyricsTrackPath: ""
  property var _lyricsCache: ({})
  property var _lyricsCacheOrder: []

  readonly property real effectiveLyricsOffsetSec: (baseLyricsOffsetMs / 1000.0) + trackLyricsNudgeSec

  readonly property int activeLyricIndex: {
    if (!lyricsSynced || !lyrics || lyrics.length === 0) return -1
    var pos = position + effectiveLyricsOffsetSec
    var at = -1
    for (var j = 0; j < lyrics.length; j++) {
      if (Number(lyrics[j].start || 0) <= pos) at = j
      else break
    }
    return at
  }

  readonly property string currentLyric: {
    if (!playing || !lyricsSynced || activeLyricIndex < 0 || activeLyricIndex >= lyrics.length) return ""
    var line = lyrics[activeLyricIndex]
    if (!line || !line.text) return ""
    // Hide the bar lyric cleanly during long instrumental breaks when we have
    // an exact Apple Music / word-synced line end timestamp.
    var end = Number(line.end || 0)
    if (end > 0) {
      var pos = position + effectiveLyricsOffsetSec
      var nextStart = (activeLyricIndex + 1 < lyrics.length)
        ? Number(lyrics[activeLyricIndex + 1].start || 0)
        : 0
      var longGap = (nextStart <= 0) || (nextStart - end > 3.5)
      if (longGap && pos > end + 1.2) return ""
    }
    return String(line.text)
  }

  readonly property real currentLyricProgress: {
    if (!lyricsSynced || activeLyricIndex < 0 || activeLyricIndex >= lyrics.length) return 0
    var line = lyrics[activeLyricIndex]
    if (!line || !line.text) return 0
    var nextStart = (activeLyricIndex + 1 < lyrics.length)
      ? Number(lyrics[activeLyricIndex + 1].start || 0)
      : (duration > Number(line.start || 0) ? duration : 0)
    return Model.lineWordProgress(line, position + effectiveLyricsOffsetSec, nextStart, duration)
  }

  // ------------------------------------------------------------------- audio

  property var devices: []
  property var sinkMap: ({})
  property bool devicesLoading: false
  property bool _cycleDeviceAfterLoad: false
  property bool _reconnecting: false
  property real _preMuteVolumeDb: 0
  property var eqPresets: [
    "Flat", "Rock", "Pop", "Jazz", "Classical", "Bass Boost",
    "Treble Boost", "Vocal", "Electronic", "Acoustic", "Hip-Hop",
    "R&B", "Loudness", "Late Night", "Podcast", "Small Speakers"
  ]

  // ---------------------------------------------------------------- spectrum

  property var bands: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
  property bool spectrumVisible: false

  // -------------------------------------------------------------------- sleep

  property int sleepMinutes: 0
  property int sleepRemaining: 0

  // ---------------------------------------------------------------- utilities

  function resultOf(text) {
    var parsed = null
    try { parsed = JSON.parse(String(text || "")) } catch (e) { return null }
    if (!parsed || !parsed.ok || !parsed.job || parsed.job.state !== "succeeded") return null
    return parsed.job.result || {}
  }

  function errorOf(text, stderr) {
    return Model.jobError(text, stderr, strings.t("error.generic"))
  }

  function flash(text) {
    if (!text) return
    toast = String(text)
    toastTimer.restart()
  }

  function flashBadge(text) {
    badge = String(text || "")
    badgeTimer.restart()
  }

  function callArgs(operation, params) {
    var args = ["cliamp", "remote", "call", operation]
    if (params !== undefined && params !== null) {
      args.push("--params")
      args.push(JSON.stringify(params))
    }
    args.push("--wait")
    return args
  }

  function fire(operation, params) {
    var args = ["cliamp", "remote", "call", operation]
    if (params !== undefined && params !== null) {
      args.push("--params")
      args.push(JSON.stringify(params))
    }
    Quickshell.execDetached(args)
  }

  function ensureConnected() {
    if (!installed) return
    if (eventProcess.running) return
    eventProcess.running = true
  }

  function reconnect() {
    connected = false
    if (eventProcess.running) {
      _reconnecting = true
      eventProcess.running = false
    } else {
      ensureConnected()
    }
  }

  function handleEvent(line) {
    if (!line) return
    var event = null
    try { event = JSON.parse(line) } catch (e) { return }
    if (!event) return
    if (event.event === "system.overflow") {
      reconnect()
      return
    }
    if (event.event === "runtime.state" && event.data) {
      connected = true
      lastError = ""
      applySnapshot(event.data)
    }
  }

  function applySnapshot(data) {
    var wasRevision = playlistRevision
    var oldPath = track ? String(track.path || "") : ""
    var oldState = playbackState
    var wasBuffering = buffering

    snapshot = data
    playbackState = String(data.state || "stopped")
    buffering = !!data.buffering
    track = data.track || null
    logicalTrack = data.logical_track || data.track || null
    duration = Number(data.duration || (data.track && (data.track.duration_secs || data.track.duration)) || 0)
    seekable = !!data.seekable
    var newPath = track ? String(track.path || "") : ""
    var trackChanged = newPath !== oldPath

    if (_seekPending) {
      var posArrived = data.position !== undefined && data.position !== null
      var nearTarget = posArrived && Math.abs(Number(data.position) - _seekTarget) <= 3.0
      if (buffering || trackChanged || playbackState !== "playing" || nearTarget || (wasBuffering && !buffering)) {
        _seekPending = false
        seekPendingTimeout.stop()
      }
    }

    if (!scrubbing) {
      if (data.position !== undefined && data.position !== null) {
        if (!_seekPending) {
          _posBase = Number(data.position) || 0
          _posAt = Date.now()
          position = _posBase
        }
      } else if (trackChanged || playbackState === "stopped" || (wasBuffering && !buffering)) {
        _posBase = 0
        _posAt = Date.now()
        position = 0
      } else if (oldState !== playbackState || wasBuffering !== buffering) {
        // Re-anchor interpolation when transitioning play/pause or buffering without an explicit position.
        _posBase = position
        _posAt = Date.now()
      }
    }
    index = data.index !== undefined ? Number(data.index) : (data.track ? 0 : -1)
    total = Number(data.total || 0)
    if (!_volumeDirty) volumeDb = data.volume !== undefined ? Number(data.volume) : 0
    shuffle = !!data.shuffle
    repeat = String(data.repeat || "Off")
    mono = !!data.mono
    speed = Number(data.speed || 1)
    eqPreset = String(data.eq_preset || "")
    eqBands = data.eq_bands || []
    if (data.device) device = String(data.device)
    playlistName = String(data.playlist || "")
    playNextTotal = Number(data.play_next_total || 0)
    playlistRevision = Number(data.playlist_revision || 0)
    favorite = !!(data.track && data.track.bookmark)
    streamError = String(data.stream_error || "")

    if (playlistRevision !== wasRevision && queueVisible) requestQueue()
    if (playlistRevision !== wasRevision && playNextLoaded > 0) requestPlayNext()

    if (trackChanged) {
      _lyricsToken += 1
      _lyricsPending = false
      _lyricsTrackPath = ""
      lyrics = []
      lyricsSynced = false
      lyricsWordSynced = false
      lyricsError = ""
      lyricsLoading = false
      if (lyricsProc.running) lyricsProc.running = false
      if (newPath !== "" && !live && (lyricsVisible || barLyricsEnabled)) {
        requestLyrics()
      }
    }
    if (oldState !== playbackState) syncSpectrum()
  }

  // ----------------------------------------------------------- event process

  Process {
    id: eventProcess
    running: false
    command: ["cliamp", "remote", "events", "runtime.state"]
    stdout: SplitParser {
      onRead: function(line) { root.handleEvent(line) }
    }
    stderr: SplitParser {
      onRead: function(line) {
        var text = String(line || "").trim()
        if (text) root.lastError = text
      }
    }
    onExited: function(code, status) {
      root.connected = false
      root.buffering = false
      root._seekPending = false
      seekPendingTimeout.stop()
      if (root._reconnecting) {
        root._reconnecting = false
        eventRetry.restart()
      } else if (root.mprisPresent) {
        eventRetry.restart()
      }
    }
  }

  Timer {
    id: eventRetry
    interval: 2000
    repeat: false
    onTriggered: root.ensureConnected()
  }

  // One-shot probe at startup: seeds the exact volume (0 dB is omitted from
  // snapshots) and decides whether cliamp is installed at all.
  Process {
    id: installProbe
    running: false
    command: ["sh", "-c", "command -v cliamp >/dev/null 2>&1"]
    onExited: function(code) {
      root.installed = code === 0
      if (root.installed) probe.running = true
      else root.lastError = strings.t("error.notInstalled")
    }
  }

  Process {
    id: probe
    running: false
    command: ["cliamp", "status", "--json"]
    stdout: StdioCollector { id: probeOut }
    stderr: StdioCollector { id: probeErr }
    onExited: function(code) {
      if (code === 0) {
        var parsed = null
        try { parsed = JSON.parse(probeOut.text) } catch (e) {}
        if (parsed && parsed.volume !== undefined) root.volumeDb = Number(parsed.volume)
        root.ensureConnected()
      }
    }
  }

  Component.onCompleted: {
    searchProvider = defaultProvider
    installProbe.running = true
    lyricsOffsetLoadProc.running = true
  }

  onDefaultProviderChanged: {
    if (searchProvider === "" || searchProvider === "ytmusic") searchProvider = defaultProvider
  }

  // --------------------------------------------------------- command helpers

  function toggle() { fire("toggle") }
  function play() { fire("play") }
  function pause() { fire("pause") }
  function stop() { fire("stop") }
  function next() { fire("next") }
  function previous() { fire("prev") }

  function toggleShuffle() {
    fire("shuffle", { name: "toggle" })
    shuffle = !shuffle
  }

  function cycleRepeat() {
    fire("repeat", { name: "cycle" })
    var order = ["Off", "All", "One"]
    var at = order.indexOf(repeat)
    repeat = order[(at + 1) % order.length]
  }

  function toggleMono() {
    fire("mono", { name: "toggle" })
    mono = !mono
  }

  function seekBy(seconds) {
    var delta = Number(seconds) || 0
    if (delta === 0) return
    var target = Math.max(0, position + delta)
    if (duration > 0) target = Math.min(duration, target)
    scrubPreview(target)
    scrubbing = false
    position = target
    _posBase = target
    _posAt = Date.now()
    _seekTarget = target
    _seekPending = true
    seekPendingTimeout.restart()
    fire("seek", { value: delta })
  }

  function seekTo(seconds) {
    var target = Math.max(0, Number(seconds) || 0)
    if (duration > 0) target = Math.min(duration, target)
    scrubbing = false
    position = target
    _posBase = target
    _posAt = Date.now()
    _seekTarget = target
    _seekPending = true
    seekPendingTimeout.restart()
    fire("seek.absolute", { value: target })
  }

  function scrubPreview(seconds) {
    scrubbing = true
    position = Math.max(0, Number(seconds) || 0)
  }

  // Scroll arrives much faster than one process per notch is worth paying
  // for. The value moves at once and one absolute volume write follows.
  property real _volumeTarget: 0
  property bool _volumeDirty: false

  function adjustVolume(delta) {
    _volumeTarget = Model.clamp(volumeDb + Number(delta || 0), volumeMin, volumeMax)
    volumeDb = _volumeTarget
    _volumeDirty = true
    volumeDebounce.restart()
    flashBadge(strings.t("badge.volume").arg(Model.formatDb(volumeDb)))
  }

  function setVolume(value) {
    _volumeTarget = Model.clamp(Number(value) || 0, volumeMin, volumeMax)
    if (_volumeTarget > volumeMin + 0.1) _preMuteVolumeDb = _volumeTarget
    volumeDb = _volumeTarget
    _volumeDirty = true
    volumeDebounce.restart()
  }

  function toggleMute() {
    if (muted) {
      var restore = _preMuteVolumeDb > volumeMin + 0.5 ? _preMuteVolumeDb : 0
      setVolume(restore)
      flushVolume()
    } else {
      _preMuteVolumeDb = volumeDb
      setVolume(volumeMin)
      flushVolume()
    }
  }

  function flushVolume() {
    if (!_volumeDirty) return
    _volumeDirty = false
    fire("volume", { value: Model.clamp(volumeDb, volumeMin, volumeMax) })
  }

  Timer {
    id: volumeDebounce
    interval: 90
    repeat: false
    onTriggered: root.flushVolume()
  }

  function setSpeed(value) {
    var next = Model.clamp(Number(value) || 1, 0.25, 2)
    speed = next
    fire("speed", { value: next })
  }

  function adjustSpeed(delta) {
    setSpeed(Math.round((speed + Number(delta || 0)) * 100) / 100)
  }

  function cycleEq(direction) {
    var at = eqPresets.indexOf(eqPreset)
    if (at < 0) at = 0
    var next = (at + (Number(direction) < 0 ? eqPresets.length - 1 : 1)) % eqPresets.length
    eqPreset = eqPresets[next]
    fire("eq", { name: eqPreset })
  }

  function toggleFavorite() {
    if (!track) return
    favorite = !favorite
    fire("playlist.bookmark", {
      provider: providerKey,
      playlist: playlistName || "",
      track: track
    })
  }

  function saveCurrent() {
    if (!track) return
    fire("save")
    flash(strings.t("toast.saving"))
  }

  function loadUrl(url) {
    var value = String(url || "").trim()
    if (!value) return
    fire("url.load", { path: value, play: true })
    flash(strings.t("toast.loadingUrl"))
  }

  function startDaemon() {
    flash(strings.t("toast.starting"))
    Quickshell.execDetached(["systemctl", "--user", "start", "cliamp.service"])
    eventRetry.restart()
  }

  function stopDaemon() {
    Quickshell.execDetached(["systemctl", "--user", "stop", "cliamp.service"])
  }

  function openTui() {
    Quickshell.execDetached(["omarchy-launch-terminal", "cliamp"])
  }

  function setSleep(minutes) {
    sleepMinutes = Math.max(0, Number(minutes) || 0)
    sleepRemaining = sleepMinutes * 60
  }

  function cycleSleep() {
    if (sleepMinutes === 0) setSleep(15)
    else if (sleepMinutes === 15) setSleep(30)
    else if (sleepMinutes === 30) setSleep(60)
    else if (sleepMinutes === 60) setSleep(90)
    else setSleep(0)
  }

  Timer {
    id: sleepTimer
    interval: 1000
    repeat: true
    running: root.sleepMinutes > 0
    onTriggered: {
      root.sleepRemaining = Math.max(0, root.sleepRemaining - 1)
      if (root.sleepRemaining === 0) {
        root.pause()
        root.setSleep(0)
        root.flash(strings.t("toast.sleepDone"))
      }
    }
  }

  // ------------------------------------------------------------------- queue

  function requestQueue() {
    if (!connected || queueProc.running) return
    queueLoading = true
    queueProc.command = callArgs("queue.list", { offset: 0, limit: 500 })
    queueProc.running = true
  }

  function requestPlayNext() {
    if (!connected || playNextProc.running) return
    playNextLoading = true
    playNextProc.command = callArgs("playnext.list", { offset: 0, limit: 100 })
    playNextProc.running = true
  }

  function setQueueVisible(value) {
    queueVisible = !!value
    if (queueVisible) {
      requestQueue()
      requestPlayNext()
    }
  }

  function playQueueIndex(value) {
    var at = Number(value)
    if (!(at >= 0)) return
    index = at
    fire("queue.play", { index: at })
  }

  function removeQueueIndex(value) {
    var at = Number(value)
    if (!(at >= 0)) return
    fire("queue.remove", { index: at, if_revision: playlistRevision })
    queueRefresh.restart()
  }

  function moveQueueIndex(from, delta) {
    var at = Number(from)
    var to = at + Number(delta || 0)
    if (at < 0 || to < 0 || to >= queue.length) return
    fire("queue.move", { index: at, to: to, if_revision: playlistRevision })
    queueRefresh.restart()
  }

  function clearQueue() {
    fire("queue.clear", { if_revision: playlistRevision })
    queueRefresh.restart()
  }

  function removePlayNext(value) {
    var at = Number(value)
    if (!(at >= 0)) return
    fire("playnext.remove", { index: at })
    queueRefresh.restart()
  }

  function clearPlayNext() {
    fire("playnext.clear")
    queueRefresh.restart()
  }

  function playTrack(value) {
    if (!value) return
    if (Model.isPlaylistItem(value) && value.provider_meta && value.provider_meta.albumID) {
      fire("provider.load", {
        provider: searchProvider,
        playlist: String(value.provider_meta.albumID),
        index: 0
      })
      flash(strings.t("toast.playingAll"))
      return
    }
    fire("track.play", { track: value })
    flash(strings.t("toast.playing"))
  }

  function queueTrack(value) {
    if (!value) return
    fire("track.queue", { track: value })
    flash(strings.t("toast.queued"))
  }

  function playNextItem(idx, value) {
    var at = Number(idx)
    if (at >= 0) {
      fire("playnext.remove", { index: at })
      queueRefresh.restart()
    }
    if (value) playTrack(value)
  }

  function playHistory(entry) {
    if (!entry) return
    var t = entry.track || entry
    if (!t || !t.path) return
    playTrack({
      title: t.title || "",
      artist: t.artist || "",
      album: t.album || "",
      path: String(t.path),
      duration_secs: t.duration_secs || t.duration || 0
    })
  }

  Process {
    id: queueProc
    running: false
    stdout: StdioCollector { id: queueOut }
    stderr: StdioCollector { id: queueErr }
    onExited: function(code) {
      root.queueLoading = false
      var result = root.resultOf(queueOut.text)
      if (result && result.tracks) {
        root.queue = result.tracks
        root.queueTotal = Number(result.total || result.tracks.length)
      } else if (code !== 0) {
        root.lastError = root.errorOf(queueOut.text, queueErr.text)
      }
    }
  }

  Process {
    id: playNextProc
    running: false
    stdout: StdioCollector { id: playNextOut }
    stderr: StdioCollector { id: playNextErr }
    onExited: function(code) {
      root.playNextLoading = false
      var result = root.resultOf(playNextOut.text)
      if (result && result.tracks) {
        root.playNext = result.tracks
        root.playNextLoaded = result.tracks.length
      }
    }
  }

  Timer {
    id: queueRefresh
    interval: 350
    repeat: false
    onTriggered: {
      root.requestQueue()
      root.requestPlayNext()
    }
  }

  // --------------------------------------------------------------- providers

  function requestProviders() {
    if (providersProc.running) return
    providersProc.command = callArgs("provider.list")
    providersProc.running = true
  }

  function selectSearchProvider(key) {
    var value = String(key || "")
    if (!value) return
    searchProvider = value
    if (browseStack.length === 0) browseRoot()
  }

  function searchableProviders() {
    var out = []
    for (var i = 0; i < providers.length; i++) {
      var provider = providers[i]
      if (provider && provider.searchable) out.push(provider)
    }
    return out
  }

  function providerFor(key) {
    for (var i = 0; i < providers.length; i++) {
      if (providers[i] && providers[i].key === key) return providers[i]
    }
    return null
  }

  Process {
    id: providersProc
    running: false
    stdout: StdioCollector { id: providersOut }
    stderr: StdioCollector { id: providersErr }
    onExited: function(code) {
      var result = root.resultOf(providersOut.text)
      if (result && result.providers) {
        root.providers = result.providers
        root.providersLoaded = true
        var found = false
        for (var i = 0; i < result.providers.length; i++) {
          if (result.providers[i].key === root.searchProvider) found = true
        }
        if (!found) {
          var fallback = root.defaultProvider
          for (var j = 0; j < result.providers.length; j++) {
            if (result.providers[j].key === root.defaultProvider) fallback = result.providers[j].key
          }
          if (!root.providerFor(fallback) || !root.providerFor(fallback).searchable) {
            for (var k = 0; k < result.providers.length; k++) {
              if (result.providers[k].searchable) { fallback = result.providers[k].key; break }
            }
          }
          root.searchProvider = fallback
        }
        if (root.browseStack.length === 0) root.browseRoot()
      }
    }
  }

  // ------------------------------------------------------------------ search

  function search(query) {
    var value = String(query || "").trim()
    searchQuery = value
    searchError = ""
    if (!value) {
      searchResults = []
      searchTotal = 0
      return
    }
    if (Model.isUrl(value)) {
      loadUrl(value)
      searchResults = []
      searchTotal = 0
      return
    }
    if (!connected) {
      searchError = strings.t("error.offline")
      return
    }
    if (searchProc.running) {
      _searchPending = value
      searchProc.running = false
      searchRestart.restart()
      return
    }
    startSearch(value)
  }

  function startSearch(query) {
    var value = String(query || "").trim()
    if (!value) return
    _searchAppend = false
    lastSearchAppended = false
    searching = true
    searchError = ""
    searchResults = []
    searchTotal = 0
    searchProc.command = callArgs("provider.search", {
      provider: searchProvider,
      query: value,
      limit: 40
    })
    searchProc.running = true
    searchTimeout.restart()
  }

  function searchMore() {
    if (!connected || searching || !searchQuery) return
    _searchAppend = true
    searching = true
    searchProc.command = callArgs("provider.search", {
      provider: searchProvider,
      query: searchQuery,
      offset: searchResults.length,
      limit: 40
    })
    searchProc.running = true
    searchTimeout.restart()
  }

  Process {
    id: searchProc
    running: false
    stdout: StdioCollector { id: searchOut }
    stderr: StdioCollector { id: searchErr }
    onExited: function(code) {
      root.searching = false
      searchTimeout.stop()
      var result = root.resultOf(searchOut.text)
      if (result && result.tracks) {
        root.lastSearchAppended = root._searchAppend
        root.searchResults = root._searchAppend
          ? root.searchResults.concat(result.tracks)
          : result.tracks
        root.searchTotal = Number(result.total || root.searchResults.length)
        root.searchError = ""
      } else if (code !== 0) {
        var message = root.errorOf(searchOut.text, searchErr.text)
        if (message.indexOf("context deadline") >= 0) message = strings.t("search.timeout")
        root.searchError = message
      }
      root._searchAppend = false
    }
  }

  Timer {
    id: searchRestart
    interval: 60
    repeat: false
    onTriggered: if (root._searchPending) {
      var value = root._searchPending
      root._searchPending = ""
      root.startSearch(value)
    }
  }

  Timer {
    id: searchTimeout
    interval: 45000
    repeat: false
    onTriggered: {
      if (!root.searching) return
      searchProc.running = false
      root.searching = false
      root.searchError = strings.t("search.timeout")
    }
  }

  // ------------------------------------------------------------------ browse

  function browseRoot() {
    _browseToken += 1
    _browsePending = null
    if (browseProc.running) browseProc.running = false
    browseStack = []
    browseContext = null
    browseTitle = Model.providerLabel(searchProvider)
    browseError = ""
    browseLoading = false
    var p = providerFor(searchProvider)
    var items = [
      { kind: "category", action: "playlists", title: strings.t("browse.playlists"), subtitle: strings.t("browse.playlistsHint") }
    ]
    if (p && p.browse_artists) {
      items.push({ kind: "category", action: "artists", title: strings.t("browse.artists"), subtitle: strings.t("browse.artistsHint") })
    }
    if (p && p.browse_albums) {
      items.push({ kind: "category", action: "albums", title: strings.t("browse.albums"), subtitle: strings.t("browse.albumsHint") })
    }
    items.push({ kind: "category", action: "recent", title: strings.t("browse.recent"), subtitle: strings.t("browse.recentHint") })
    browseItems = items
  }

  function pushBrowse() {
    browseStack = browseStack.concat([{ title: browseTitle, items: browseItems, context: browseContext }])
  }

  function browseBack() {
    _browseToken += 1
    _browsePending = null
    if (browseProc.running) browseProc.running = false
    if (browseStack.length === 0) {
      browseRoot()
      return
    }
    var previous = browseStack[browseStack.length - 1]
    browseStack = browseStack.slice(0, browseStack.length - 1)
    browseTitle = previous.title
    browseItems = previous.items
    browseContext = previous.context || null
    browseError = ""
    browseLoading = false
  }

  function browseCategory(action) {
    pushBrowse()
    browseContext = null
    if (action === "recent") {
      browseTitle = strings.t("browse.recent")
      startBrowse("history", "history", { limit: 50 })
    } else if (action === "playlists") {
      browseTitle = strings.t("browse.playlists")
      startBrowse("playlists", "provider.playlists", { provider: searchProvider, limit: 50 })
    } else if (action === "artists") {
      browseTitle = strings.t("browse.artists")
      startBrowse("artists", "provider.artists", { provider: searchProvider, limit: 60 })
    } else if (action === "albums") {
      browseTitle = strings.t("browse.albums")
      startBrowse("albums", "provider.albums", { provider: searchProvider, limit: 60 })
    }
  }

  function startBrowse(request, operation, params) {
    if (!connected) {
      browseLoading = false
      browseItems = []
      browseError = strings.t("error.offline")
      return
    }
    _browseToken += 1
    browseLoading = true
    browseError = ""
    browseItems = []
    _browseRequest = request
    var token = _browseToken
    if (browseProc.running) {
      _browsePending = { token: token, request: request, operation: operation, params: params }
      browseProc.running = false
      browseRestart.restart()
      return
    }
    _browseRunningToken = token
    browseProc.command = callArgs(operation, params)
    browseProc.running = true
  }

  function browseOpen(item) {
    if (!item) return
    if (item.kind === "category") {
      browseCategory(item.action)
    } else if (item.kind === "playlist") {
      pushBrowse()
      browseTitle = item.title || ""
      browseContext = { kind: "playlist", id: item.id, provider: item.provider || searchProvider, title: item.title || "" }
      startBrowse("tracks", "provider.tracks", {
        provider: item.provider || searchProvider,
        playlist: item.id,
        limit: 200
      })
    } else if (item.kind === "artist") {
      pushBrowse()
      browseTitle = item.title || ""
      browseContext = null
      startBrowse("albums", "provider.artist_albums", {
        provider: item.provider || searchProvider,
        artist: item.id,
        limit: 100
      })
    } else if (item.kind === "album") {
      pushBrowse()
      browseTitle = item.title || ""
      browseContext = { kind: "album", id: item.id, provider: item.provider || searchProvider, title: item.title || "" }
      startBrowse("tracks", "provider.album_tracks", {
        provider: item.provider || searchProvider,
        album: item.id,
        limit: 200
      })
    } else if (item.kind === "track") {
      if (browseContext && browseContext.kind === "playlist" && browseContext.id !== undefined) {
        fire("provider.load", {
          provider: browseContext.provider,
          playlist: browseContext.id,
          index: Math.max(0, Number(item.index || 0))
        })
        flash(strings.t("toast.playing"))
      } else {
        playTrack(item.track)
      }
    } else if (item.kind === "history") {
      playHistory(item.entry)
    }
  }

  Process {
    id: browseProc
    running: false
    stdout: StdioCollector { id: browseOut }
    stderr: StdioCollector { id: browseErr }
    onExited: function(code) {
      if (root._browseRunningToken !== root._browseToken) return
      root.browseLoading = false
      var request = root._browseRequest
      var result = root.resultOf(browseOut.text)
      if (!result) {
        root.browseError = root.errorOf(browseOut.text, browseErr.text)
        root.browseItems = []
        return
      }
      root.applyBrowse(request, result)
    }
  }

  Timer {
    id: browseRestart
    interval: 60
    repeat: false
    onTriggered: {
      if (!root._browsePending) return
      var pending = root._browsePending
      root._browsePending = null
      if (pending.token !== root._browseToken) return
      root._browseRequest = pending.request
      root._browseRunningToken = pending.token
      browseProc.command = root.callArgs(pending.operation, pending.params)
      browseProc.running = true
    }
  }

  function browseCanPlayAll() {
    return browseContext !== null && browseContext.id !== undefined
  }

  function playBrowseAll() {
    if (!browseContext) return
    if (browseContext.kind === "playlist") {
      fire("provider.load", {
        provider: browseContext.provider,
        playlist: browseContext.id,
        index: 0
      })
    } else if (browseContext.kind === "album") {
      fire("provider.load_album", {
        provider: browseContext.provider,
        album: browseContext.id
      })
    }
    flash(strings.t("toast.playingAll"))
  }

  function applyBrowse(request, result) {
    var items = []
    if (request === "playlists") {
      var lists = result.playlists || []
      for (var i = 0; i < lists.length; i++) {
        var list = lists[i]
        if (!list) continue
        items.push({
          kind: "playlist",
          id: list.id,
          provider: list.provider || root.searchProvider,
          title: String(list.name || ""),
          subtitle: list.track_count ? strings.tn("browse.trackCount", list.track_count).arg(Commons.I18n.formatNumber(list.track_count)) : ""
        })
      }
    } else if (request === "artists") {
      var artists = result.artists || []
      for (var a = 0; a < artists.length; a++) {
        var artist = artists[a]
        if (!artist) continue
        items.push({
          kind: "artist",
          id: artist.id,
          provider: root.searchProvider,
          title: String(artist.name || ""),
          subtitle: artist.album_count ? strings.tn("browse.albumCount", artist.album_count).arg(Commons.I18n.formatNumber(artist.album_count)) : ""
        })
      }
    } else if (request === "albums") {
      var albums = result.albums || []
      for (var b = 0; b < albums.length; b++) {
        var album = albums[b]
        if (!album) continue
        items.push({
          kind: "album",
          id: album.id,
          provider: root.searchProvider,
          title: String(album.name || ""),
          subtitle: [album.artist, album.year, album.track_count ? strings.tn("browse.trackCount", album.track_count).arg(Commons.I18n.formatNumber(album.track_count)) : ""].filter(function(part) { return !!part }).join(" · ")
        })
      }
    } else if (request === "history") {
      var history = result.history || []
      for (var h = 0; h < history.length; h++) {
        var entry = history[h]
        if (!entry) continue
        var hTrack = entry.track || entry
        items.push({
          kind: "history",
          track: hTrack,
          entry: entry,
          title: String(hTrack.title || Model.basename(hTrack.path)),
          subtitle: [hTrack.artist, Model.formatPlayedAt(entry.played_at)].filter(function(part) { return !!part }).join(" · ")
        })
      }
    } else if (request === "tracks") {
      var tracks = result.tracks || []
      for (var t = 0; t < tracks.length; t++) {
        if (!tracks[t]) continue
        items.push({ kind: "track", track: tracks[t], index: t })
      }
    }
    browseItems = items
    if (items.length === 0) browseError = strings.t("browse.empty")
  }

  // ------------------------------------------------------------------ lyrics

  function setBarLyricsEnabled(value) {
    var next = !!value
    if (barLyricsEnabled === next) return
    barLyricsEnabled = next
    if (barLyricsEnabled && connected && track && !live) {
      var curPath = String(track.path || "")
      if (!lyricsLoading && curPath !== "" && curPath !== _lyricsTrackPath) {
        requestLyrics()
      }
    }
  }

  function _saveLyricsNudge() {
    Quickshell.execDetached([
      "sh", "-c",
      "mkdir -p \"$HOME/.cache/cliamp\" && printf '%s' \"$1\" > \"$HOME/.cache/cliamp/lyrics_offset\"",
      "--", String(trackLyricsNudgeSec)
    ])
  }

  function nudgeLyricsOffset(deltaSec) {
    trackLyricsNudgeSec = Math.round(Model.clamp(trackLyricsNudgeSec + Number(deltaSec || 0), -10, 10) * 10) / 10
    _saveLyricsNudge()
  }

  function resetLyricsOffset() {
    trackLyricsNudgeSec = 0
    _saveLyricsNudge()
  }

  Process {
    id: lyricsOffsetLoadProc
    running: false
    command: ["sh", "-c", "cat \"$HOME/.cache/cliamp/lyrics_offset\" 2>/dev/null || true"]
    stdout: StdioCollector { id: lyricsOffsetOut }
    onExited: function(code) {
      var raw = String(lyricsOffsetOut.text || "").trim()
      if (raw === "") return
      var parsed = Number(raw)
      if (isFinite(parsed)) {
        root.trackLyricsNudgeSec = Math.round(Model.clamp(parsed, -10, 10) * 10) / 10
      }
    }
  }

  function setLyricsVisible(value) {
    lyricsVisible = !!value
    if (lyricsVisible) {
      var curPath = track ? String(track.path || "") : ""
      if (!lyricsLoading && (curPath !== _lyricsTrackPath || (lyrics.length === 0 && lyricsError === ""))) {
        requestLyrics()
      }
    }
  }

  function _cacheLyrics(path, lines, synced, wordSynced, errMsg) {
    if (!path) return
    var cache = _lyricsCache || {}
    cache[path] = { lyrics: lines, synced: synced, wordSynced: !!wordSynced, error: errMsg }
    var order = (_lyricsCacheOrder || []).filter(function(k) { return k !== path })
    order.push(path)
    while (order.length > 24) {
      var evict = order.shift()
      delete cache[evict]
    }
    _lyricsCache = cache
    _lyricsCacheOrder = order
  }

  function reloadLyrics() {
    var curPath = track ? String(track.path || "") : ""
    if (curPath && _lyricsCache && _lyricsCache[curPath]) {
      var copy = Object.assign({}, _lyricsCache)
      delete copy[curPath]
      _lyricsCache = copy
    }
    _lyricsTrackPath = ""
    requestLyrics()
  }

  function requestLyrics() {
    _lyricsToken += 1
    var token = _lyricsToken
    if (!connected || !track || live) {
      _lyricsPending = false
      _lyricsTrackPath = ""
      lyrics = []
      lyricsSynced = false
      lyricsWordSynced = false
      lyricsLoading = false
      lyricsError = connected ? strings.t("lyrics.empty") : strings.t("error.offline")
      return
    }
    var curPath = String(track.path || "")
    _lyricsTrackPath = curPath
    if (curPath && _lyricsCache && _lyricsCache[curPath]) {
      var hit = _lyricsCache[curPath]
      _lyricsPending = false
      lyricsLoading = false
      lyrics = hit.lyrics || []
      lyricsSynced = !!hit.synced
      lyricsWordSynced = !!hit.wordSynced
      lyricsError = String(hit.error || "")
      return
    }
    lyrics = []
    lyricsSynced = false
    lyricsWordSynced = false
    lyricsLoading = true
    lyricsError = ""
    if (lyricsProc.running) {
      _lyricsPending = true
      lyricsProc.running = false
      lyricsRestart.restart()
      return
    }
    _lyricsRunningToken = token
    lyricsProc.command = callArgs("lyrics")
    lyricsProc.running = true
  }

  Process {
    id: lyricsProc
    running: false
    stdout: StdioCollector { id: lyricsOut }
    stderr: StdioCollector { id: lyricsErr }
    onExited: function(code) {
      if (root._lyricsPending || root._lyricsRunningToken !== root._lyricsToken) return
      root.lyricsLoading = false
      var targetPath = root._lyricsTrackPath
      var result = root.resultOf(lyricsOut.text)
      if (result && result.lyrics) {
        var cleaned = Model.normalizeLyrics(result.lyrics)
        var synced = Model.hasTimedLyrics(cleaned)
        var wordSynced = Model.hasWordSyncedLyrics(cleaned)
        var errMsg = cleaned.length > 0 ? "" : strings.t("lyrics.empty")
        root.lyrics = cleaned
        root.lyricsSynced = synced
        root.lyricsWordSynced = wordSynced
        root.lyricsError = errMsg
        root._cacheLyrics(targetPath, cleaned, synced, wordSynced, errMsg)
      } else {
        root.lyrics = []
        root.lyricsSynced = false
        root.lyricsWordSynced = false
        var msg = root.errorOf(lyricsOut.text, lyricsErr.text)
        if (msg.toLowerCase().indexOf("no lyrics") >= 0) {
          msg = strings.t("lyrics.empty")
          root._cacheLyrics(targetPath, [], false, false, msg)
        }
        root.lyricsError = msg
      }
    }
  }

  Timer {
    id: lyricsRestart
    interval: 80
    repeat: false
    onTriggered: {
      if (!root._lyricsPending) return
      root._lyricsPending = false
      if (!root.connected || !root.track) {
        root.lyricsLoading = false
        return
      }
      root._lyricsRunningToken = root._lyricsToken
      lyricsProc.command = root.callArgs("lyrics")
      lyricsProc.running = true
    }
  }

  // ------------------------------------------------------------------- audio

  function deviceLabel(name) {
    return Model.friendlyDeviceName(name || device, sinkMap)
  }

  function deviceTooltip(name) {
    var key = String(name || device || "")
    if (!key) return ""
    var info = sinkMap && sinkMap[key]
    if (info && info.description) return info.description + "\n" + key
    return key
  }

  function requestSinkMetadata() {
    if (sinkMetaProc.running) return
    sinkMetaProc.running = true
  }

  function requestDevices() {
    requestSinkMetadata()
    if (!connected || devicesProc.running) return
    devicesLoading = true
    devicesProc.command = callArgs("device", { name: "list" })
    devicesProc.running = true
  }

  function setDevice(name) {
    if (!name) return
    device = String(name)
    fire("device", { name: name })
    if (devices && devices.length > 0) {
      var updated = []
      for (var i = 0; i < devices.length; i++) {
        var d = devices[i]
        updated.push({ name: d.name, active: d.name === device })
      }
      devices = updated
    }
    var label = deviceLabel(device)
    if (label) flash(strings.t("toast.device").arg(label))
  }

  Process {
    id: sinkMetaProc
    running: false
    command: ["pactl", "--format=json", "list", "sinks"]
    stdout: StdioCollector { id: sinkMetaOut }
    onExited: function(code) {
      if (code !== 0) return
      var parsed = null
      try { parsed = JSON.parse(sinkMetaOut.text) } catch (e) { return }
      if (!parsed || !parsed.length) return
      var map = {}
      for (var i = 0; i < parsed.length; i++) {
        var s = parsed[i]
        if (!s || !s.name) continue
        map[String(s.name)] = {
          description: String(s.description || s.name),
          shortLabel: Model.formatSinkShortLabel(s)
        }
      }
      root.sinkMap = map
    }
  }

  function cycleDevice() {
    if (!connected) return
    if (!devices || devices.length === 0) {
      _cycleDeviceAfterLoad = true
      requestDevices()
      return
    }
    var at = -1
    for (var i = 0; i < devices.length; i++) {
      if (devices[i].active || (device !== "" && devices[i].name === device)) { at = i; break }
    }
    var next = devices[(at + 1) % devices.length]
    if (next) setDevice(next.name)
  }

  Process {
    id: devicesProc
    running: false
    stdout: StdioCollector { id: devicesOut }
    stderr: StdioCollector { id: devicesErr }
    onExited: function(code) {
      root.devicesLoading = false
      var result = root.resultOf(devicesOut.text)
      if (result && result.devices) {
        root.devices = result.devices
        for (var i = 0; i < result.devices.length; i++) {
          if (result.devices[i] && result.devices[i].active && result.devices[i].name) {
            root.device = String(result.devices[i].name)
            break
          }
        }
        if (root._cycleDeviceAfterLoad) {
          root._cycleDeviceAfterLoad = false
          if (root.devices.length > 0) root.cycleDevice()
        }
      } else {
        root._cycleDeviceAfterLoad = false
      }
    }
  }

  // ---------------------------------------------------------------- spectrum

  function setSpectrumVisible(value) {
    spectrumVisible = !!value
    syncSpectrum()
  }

  function syncSpectrum() {
    var wanted = spectrumVisible && playing && connected && !Commons.Style.reduceMotion
    if (spectrum.running === wanted) return
    spectrum.running = wanted
  }

  Process {
    id: spectrum
    running: false
    command: ["cliamp", "visstream", "--fps", "15"]
    stdout: SplitParser {
      onRead: function(line) {
        var frame = null
        try { frame = JSON.parse(line) } catch (e) { return }
        if (!frame || !frame.bands) return
        var raw = frame.bands
        var out = []
        for (var i = 0; i < 10; i++) {
          var target = Model.clamp(Number(raw[i] || 0), 0, 1)
          var previous = Number(root.bands[i] || 0)
          var factor = target > previous ? 0.68 : 0.22
          out.push(previous + (target - previous) * factor)
        }
        root.bands = out
      }
    }
    onExited: function(code) {
      if (root.spectrumVisible && root.playing && root.connected) spectrumRetry.restart()
    }
  }

  Timer {
    id: spectrumRetry
    interval: 1500
    repeat: false
    onTriggered: root.syncSpectrum()
  }

  // ------------------------------------------------------------------ timers

  Timer {
    id: toastTimer
    interval: 2600
    repeat: false
    onTriggered: root.toast = ""
  }

  Timer {
    id: badgeTimer
    interval: 1000
    repeat: false
    onTriggered: root.badge = ""
  }

  Timer {
    id: seekPendingTimeout
    interval: 4000
    repeat: false
    onTriggered: {
      if (root._seekPending) {
        root._seekPending = false
        root._posBase = root.position
        root._posAt = Date.now()
      }
    }
  }

  Timer {
    id: positionClock
    interval: (root.lyricsVisible || (root.barLyricsEnabled && root.lyricsSynced)) ? 50 : 500
    repeat: true
    running: root.playing && !root.scrubbing && !root.audioBuffering
    onTriggered: {
      var next = root._posBase + (Date.now() - root._posAt) / 1000 * root.speed
      if (root.duration > 0) next = Math.min(root.duration, next)
      root.position = Math.max(0, next)
    }
  }

  // -------------------------------------------------------------- public API

  function requestPanelData() {
    requestProviders()
    requestDevices()
    requestQueue()
    requestPlayNext()
    if (browseItems.length === 0) browseRoot()
  }

  function statusJson() {
    return JSON.stringify({
      connected: connected,
      installed: installed,
      state: playbackState,
      buffering: audioBuffering,
      title: title,
      artist: artist,
      album: album,
      position: position,
      duration: duration,
      volume: volumeDb,
      index: index,
      total: total,
      shuffle: shuffle,
      repeat: repeat,
      speed: speed,
      provider: searchProvider
    })
  }
}
