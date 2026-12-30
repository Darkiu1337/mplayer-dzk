import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons as Commons
import "Model.js" as Model

// Standalone music service backed by the bundled Python + lazy-mpv daemon.
// Communicates over a single persistent stdio JSON-RPC pipe (zero subprocess
// spawning on clicks/scrolls, zero external daemon or systemd dependency).
Item {
  id: root

  visible: false
  width: 0
  height: 0

  property var shell: null
  property string defaultProvider: "ytmusic"
  property bool autoPauseOnOtherMedia: true
  property bool autoResumeAfterMedia: true
  property string focusMode: "hybrid"
  property string focusIgnoreApps: ""

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  readonly property string pluginDir: {
    var raw = Qt.resolvedUrl(".").toString().replace(/^file:\/\//, "")
    return raw.endsWith("/") ? raw.slice(0, -1) : raw
  }
  readonly property string daemonPath: pluginDir + "/backend/daemon.py"
  readonly property string setupScriptPath: pluginDir + "/setup.sh"

  // ---------------------------------------------------------------- presence

  property bool installed: true
  property bool connected: false
  property var missingDeps: []
  property bool oauthReady: false
  property string lastError: ""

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
  property real volume: 75
  property real volumeMin: 0
  property real volumeMax: 100
  property int index: -1
  property int total: 0
  property bool shuffle: false
  property string repeat: "Off"
  property bool mono: false
  property real speed: 1
  property string eqPreset: "Flat"
  property var eqBands: []
  property string device: ""
  property string playlistName: ""
  property int playNextTotal: 0
  property int playlistRevision: 0
  property bool favorite: false
  property string streamError: ""

  readonly property bool playing: playbackState === "playing"
  readonly property bool audioBuffering: buffering || _seekPending
  readonly property bool muted: volume <= volumeMin + 0.1
  readonly property string title: Model.trackTitle(track)
  readonly property string artist: Model.trackArtist(track)
  readonly property string album: Model.trackAlbum(track)
  readonly property string displayLine: Model.trackLine(track)
  readonly property string sourceLabel: Model.sourceLabel(track)
  readonly property string trackPositionLabel: (total > 1 && index >= 0) ? ((index + 1) + " / " + total) : ""
  readonly property bool live: Model.isLive(track)
  readonly property string artUrl: Model.artUrl(track)
  readonly property string providerKey: Model.guessProvider(track)

  property real _posBase: 0
  property double _posAt: 0
  property real _slewRate: 1.0
  property double _slewEndAt: 0
  property bool scrubbing: false
  property real _preScrubPos: 0
  property bool _hasPreScrubPos: false
  property int _playbackEpoch: -1
  property bool _trackSwitchPending: false

  function resetTimeline() {
    _hasPreScrubPos = false
    _posBase = 0
    _posAt = Date.now()
    _slewRate = 1.0
    _slewEndAt = 0
    position = 0
  }

  function beginTrackSwitch() {
    _trackSwitchPending = true
    trackSwitchTimeout.restart()
    resetTimeline()
  }

  function exactPosition(nowMs) {
    if (!playing || scrubbing || audioBuffering) return position
    var t = nowMs !== undefined ? nowMs : Date.now()
    var pos = _posBase
    if (_slewEndAt > _posAt) {
      var tSlew = Math.max(0, Math.min(t, _slewEndAt) - _posAt) / 1000.0
      var tNorm = Math.max(0, t - _slewEndAt) / 1000.0
      pos = _posBase + (tSlew * _slewRate + tNorm) * speed
    } else {
      pos = _posBase + Math.max(0, (t - _posAt) / 1000.0) * speed
    }
    if (duration > 0) pos = Math.min(duration, pos)
    return Math.max(0, pos)
  }

  function syncPosition(serverPos, hard) {
    var now = Date.now()
    var target = Math.max(0, Number(serverPos) || 0)
    if (duration > 0) target = Math.min(duration, target)
    var cur = exactPosition(now)

    if (hard || !playing || audioBuffering || Math.abs(target - cur) > 0.20) {
      _posBase = target
      _posAt = now
      _slewRate = 1.0
      _slewEndAt = 0
      position = target
      return
    }

    var drift = target - cur
    if (Math.abs(drift) < 0.015) return

    // Proportional rate-based PLL slew: eliminates 15..200ms drift completely
    // within ~350ms while staying strictly monotonic (never jumping backwards).
    var effSpeed = Math.max(0.25, speed)
    var rateDelta = Model.clamp(drift / (0.35 * effSpeed), -0.35, 0.45)
    var slewSec = Math.min(0.6, Math.abs(drift) / (Math.abs(rateDelta) * effSpeed))
    _posBase = cur
    _posAt = now
    _slewRate = 1.0 + rateDelta
    _slewEndAt = now + slewSec * 1000.0
  }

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
  property bool searchHasMore: false
  property bool searching: false
  property string searchQuery: ""
  property string searchError: ""
  property bool lastSearchAppended: false
  property int _searchToken: 0

  // ------------------------------------------------------------------- browse

  property string browseTitle: ""
  property var browseItems: []
  property var browseStack: []
  property var browseContext: null
  property bool browseLoading: false
  property string browseError: ""
  property int _browseToken: 0
  property string _browseRequest: ""
  property string _browseOp: ""
  property var _browseParams: null

  // ------------------------------------------------------------------- lyrics

  property var lyrics: []
  property bool lyricsSynced: false
  property bool lyricsWordSynced: false
  property string lyricsSource: ""
  property bool lyricsLoading: false
  property string lyricsError: ""
  property bool lyricsVisible: false
  property bool panelVisible: false
  property bool barLyricsEnabled: true
  property bool barFrameClockActive: false
  property int baseLyricsOffsetMs: 0
  property real trackLyricsNudgeSec: 0
  property var _trackOffsets: ({})
  property int _lyricsToken: 0
  property string _lyricsTrackPath: ""
  property bool _lyricsFetchedZeroDur: false
  property var _lyricsCache: ({})
  property var _lyricsCacheOrder: []

  readonly property real effectiveLyricsOffsetSec: (baseLyricsOffsetMs / 1000.0) + trackLyricsNudgeSec

  readonly property int activeLyricIndex: {
    if (!lyricsSynced || !lyrics || lyrics.length === 0) return -1
    return Model.findActiveLyricIndex(lyrics, position + effectiveLyricsOffsetSec)
  }

  readonly property string currentLyric: {
    if (!playing || !lyricsSynced || activeLyricIndex < 0 || activeLyricIndex >= lyrics.length) return ""
    var line = lyrics[activeLyricIndex]
    if (!line || !line.text) return ""
    var nextStart = (activeLyricIndex + 1 < lyrics.length)
      ? Number(lyrics[activeLyricIndex + 1].start || 0)
      : 0
    var clearAt = Model.lineClearAt(line, nextStart)
    if (clearAt > 0 && (position + effectiveLyricsOffsetSec) > clearAt) return ""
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
  property real _preMuteVolume: 75
  property var eqPresets: [
    "Flat", "Rock", "Pop", "Jazz", "Classical", "Bass Boost",
    "Treble Boost", "Vocal", "Electronic", "Acoustic", "Hip-Hop",
    "R&B", "Loudness", "Late Night", "Podcast", "Small Speakers"
  ]

  // -------------------------------------------------------------------- sleep

  property int sleepMinutes: 0
  property int sleepRemaining: 0

  // ------------------------------------------------------------ stdio JSON-RPC

  property int _rpcSeq: 0
  property var _rpcPending: ({})
  property int _retryDelayMs: 2000

  function sendRpc(operation, params, callback) {
    if (!backendProc.running) {
      if (callback) callback(false, null, strings.t("error.offline"))
      return
    }
    _rpcSeq += 1
    var id = _rpcSeq
    if (callback) {
      _rpcPending[id] = callback
    }
    var payload = { id: id, op: operation, params: params || {} }
    backendProc.write(JSON.stringify(payload) + "\n")
  }

  function fire(operation, params) {
    if (!backendProc.running) return
    var payload = { op: operation, params: params || {} }
    backendProc.write(JSON.stringify(payload) + "\n")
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

  function ensureConnected() {
    if (backendProc.running) return
    backendProc.running = true
  }

  function reconnect() {
    connected = false
    _retryDelayMs = 2000
    if (backendProc.running) {
      backendProc.running = false
      backendRetry.interval = 500
      backendRetry.restart()
    } else {
      ensureConnected()
    }
  }

  function checkDependencies() {
    sendRpc("deps.check", {}, function(ok, result) {
      if (!ok || !result) return
      var missing = result.missing || []
      root.missingDeps = missing
      root.installed = missing.length === 0
      root.oauthReady = !!result.oauth_ready
      if (!root.installed) {
        root.lastError = strings.t("offline.missingDeps").arg(missing.join(", "))
      }
    })
  }

  function handleBackendLine(line) {
    if (!line) return
    var msg = null
    try { msg = JSON.parse(line) } catch (e) { return }
    if (!msg) return

    if (msg.event === "runtime.position" && msg.data) {
      if (_trackSwitchPending) return
      if (msg.data.epoch !== undefined && msg.data.epoch !== null) {
        var eventEpoch = Number(msg.data.epoch)
        if (_playbackEpoch >= 0 && eventEpoch !== _playbackEpoch) return
      }
      if (!scrubbing && !_seekPending && msg.data.position !== undefined && msg.data.position !== null) {
        syncPosition(Number(msg.data.position), !!msg.data.hard)
      }
      return
    }

    if (msg.event === "runtime.state" && msg.data) {
      var wasConnected = connected
      connected = true
      _retryDelayMs = 2000
      backendRetry.interval = 2000
      lastError = ""
      applySnapshot(msg.data)
      if (!wasConnected) {
        checkDependencies()
        requestProviders()
        requestDevices()
        requestLyricsOffsets()
        syncFocusConfig()
      }
      return
    }

    if (msg.event === "runtime.focus" && msg.data) {
      var act = String(msg.data.action || "")
      if (act === "paused") {
        var src = String(msg.data.source || "").trim()
        flash(src !== "" ? strings.t("toast.focusPaused").arg(src) : strings.t("toast.focusPausedGeneric"))
      } else if (act === "resumed") {
        flash(strings.t("toast.focusResumed"))
      }
      return
    }

    if (msg.id !== undefined && msg.id !== null) {
      var cb = _rpcPending[msg.id]
      if (cb) {
        delete _rpcPending[msg.id]
        cb(!!msg.ok, msg.result || null, String(msg.error || ""))
      }
    }
  }

  function applySnapshot(data) {
    var wasRevision = playlistRevision
    var oldPath = track ? String(track.path || "") : ""
    var oldState = playbackState
    var wasBuffering = buffering
    var oldEpoch = _playbackEpoch

    var oldDuration = duration
    var oldSpeed = speed
    snapshot = data
    playbackState = String(data.state || "stopped")
    buffering = !!data.buffering
    track = data.track || null
    logicalTrack = data.logical_track || data.track || null
    duration = Number(data.duration || (data.track && (data.track.duration_secs || data.track.duration)) || 0)
    seekable = !!data.seekable
    oauthReady = data.oauth_ready !== undefined ? !!data.oauth_ready : oauthReady
    var nextSpeed = Number(data.speed || 1)
    var speedChanged = Math.abs(nextSpeed - oldSpeed) > 0.001
    if (speedChanged && !scrubbing) {
      // Snapshot current interpolated position under the old speed before switching rate.
      var snapCur = exactPosition()
      _posBase = snapCur
      _posAt = Date.now()
      _slewRate = 1.0
      _slewEndAt = 0
    }
    speed = nextSpeed
    var newPath = track ? String(track.path || "") : ""
    var trackChanged = newPath !== oldPath
    var epochChanged = false
    if (data.epoch !== undefined && data.epoch !== null) {
      var newEpoch = Number(data.epoch)
      epochChanged = oldEpoch >= 0 && newEpoch !== oldEpoch
      _playbackEpoch = newEpoch
    }
    if (_trackSwitchPending) {
      _trackSwitchPending = false
      trackSwitchTimeout.stop()
    }
    var timelineReset = trackChanged || epochChanged

    if (_seekPending) {
      var posArrived = data.position !== undefined && data.position !== null
      var nearTarget = posArrived && Math.abs(Number(data.position) - _seekTarget) <= 3.0
      if (timelineReset || playbackState !== "playing" || (wasBuffering && !buffering) || (!buffering && nearTarget)) {
        _seekPending = false
        seekPendingTimeout.stop()
      }
    }

    if (!scrubbing) {
      var hardSync = timelineReset || speedChanged || oldState !== playbackState || (wasBuffering && !buffering) || playbackState === "stopped"
      if (trackChanged) {
        // New track: always restart the timeline at 0 so a delayed
        // snapshot/position from the previous song can never leak in.
        resetTimeline()
      } else if (epochChanged) {
        // Same-track retry/reload: keep resume position if backend supplied one.
        if (data.position !== undefined && data.position !== null && Number(data.position) > 0) {
          syncPosition(Number(data.position), true)
        } else {
          resetTimeline()
        }
      } else if (data.position !== undefined && data.position !== null) {
        if (!_seekPending) {
          syncPosition(Number(data.position), hardSync)
        }
      } else if (playbackState === "stopped") {
        syncPosition(0, true)
      } else if (oldState !== playbackState || wasBuffering !== buffering) {
        syncPosition(exactPosition(), true)
      }
    }

    index = data.index !== undefined ? Number(data.index) : (data.track ? 0 : -1)
    total = Number(data.total || 0)
    if (!_volumeDirty) volume = data.volume !== undefined ? Model.clamp(Number(data.volume), volumeMin, volumeMax) : 75
    shuffle = !!data.shuffle
    repeat = String(data.repeat || "Off")
    mono = !!data.mono
    eqPreset = String(data.eq_preset || "Flat")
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
      _lyricsTrackPath = ""
      _lyricsFetchedZeroDur = false
      lyrics = []
      lyricsSynced = false
      lyricsWordSynced = false
      lyricsSource = ""
      lyricsError = ""
      lyricsLoading = false
      _applyTrackOffsetForCurrent()
      if (newPath !== "" && !live && (lyricsVisible || barLyricsEnabled)) {
        requestLyrics()
      }
    } else if (_lyricsFetchedZeroDur && oldDuration <= 0 && duration > 0 && newPath !== "" && !live && (lyricsVisible || barLyricsEnabled)) {
      // Initial lookup ran before real duration was known; re-run so music-video alignment works!
      _lyricsFetchedZeroDur = false
      requestLyrics(true)
    }
  }

  Process {
    id: backendProc
    running: false
    stdinEnabled: true
    command: ["python3", root.daemonPath]
    stdout: SplitParser {
      onRead: function(line) { root.handleBackendLine(line) }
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
      // Fail any pending RPC callbacks cleanly
      var pending = root._rpcPending
      root._rpcPending = {}
      for (var key in pending) {
        if (pending[key]) pending[key](false, null, strings.t("error.offline"))
      }
      backendRetry.interval = root._retryDelayMs
      root._retryDelayMs = Math.min(30000, root._retryDelayMs * 2)
      backendRetry.restart()
    }
  }

  Timer {
    id: backendRetry
    interval: 2000
    repeat: false
    onTriggered: root.ensureConnected()
  }

  Component.onCompleted: {
    searchProvider = defaultProvider
    ensureConnected()
  }

  Component.onDestruction: {
    if (backendProc.running) backendProc.running = false
  }

  onDefaultProviderChanged: {
    if (searchProvider === "" || searchProvider === "ytmusic") searchProvider = defaultProvider
  }

  // --------------------------------------------------------- command helpers

  function toggle() { fire("toggle") }
  function play() { fire("play") }
  function pause() { fire("pause") }
  function stop() { fire("stop") }
  function next() { beginTrackSwitch(); fire("next") }
  function previous() { beginTrackSwitch(); fire("prev") }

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
    var base = _seekPending ? _seekTarget : exactPosition()
    var target = Math.max(0, base + delta)
    if (duration > 0) target = Math.min(duration, target)
    // Always dispatch cumulative absolute seeks so rapid +/- taps while
    // buffering land at the exact cumulative position instead of racing.
    seekTo(target)
  }

  function seekTo(seconds) {
    var target = Math.max(0, Number(seconds) || 0)
    if (duration > 0) target = Math.min(duration, target)
    scrubbing = false
    _hasPreScrubPos = false
    syncPosition(target, true)
    _seekTarget = target
    _seekPending = true
    seekPendingTimeout.restart()
    fire("seek.absolute", { value: target })
  }

  function scrubPreview(seconds) {
    if (!scrubbing) {
      _preScrubPos = exactPosition()
      _hasPreScrubPos = true
    }
    scrubbing = true
    position = Math.max(0, Number(seconds) || 0)
  }

  function cancelScrub() {
    if (!scrubbing) return
    scrubbing = false
    if (_hasPreScrubPos) {
      _hasPreScrubPos = false
      syncPosition(_preScrubPos, true)
    }
  }

  property real _volumeTarget: 75
  property bool _volumeDirty: false

  function adjustVolume(delta) {
    _volumeTarget = Math.round(Model.clamp(volume + Number(delta || 0), volumeMin, volumeMax))
    if (_volumeTarget > volumeMin + 0.1) _preMuteVolume = _volumeTarget
    volume = _volumeTarget
    _volumeDirty = true
    volumeDebounce.restart()
    flashBadge(strings.t("badge.volume").arg(Model.formatVolume(volume)))
  }

  function setVolume(value) {
    _volumeTarget = Math.round(Model.clamp(Number(value) || 0, volumeMin, volumeMax))
    if (_volumeTarget > volumeMin + 0.1) _preMuteVolume = _volumeTarget
    volume = _volumeTarget
    _volumeDirty = true
    volumeDebounce.restart()
  }

  function toggleMute() {
    if (muted) {
      var restore = _preMuteVolume > volumeMin + 0.5 ? _preMuteVolume : 75
      setVolume(restore)
      flushVolume()
    } else {
      _preMuteVolume = volume
      setVolume(volumeMin)
      flushVolume()
    }
  }

  function flushVolume() {
    if (!_volumeDirty) return
    _volumeDirty = false
    fire("volume", { value: Model.clamp(volume, volumeMin, volumeMax) })
  }

  Timer {
    id: volumeDebounce
    interval: 25
    repeat: false
    onTriggered: root.flushVolume()
  }

  function setSpeed(value) {
    var next = Model.clamp(Number(value) || 1, 0.25, 2)
    if (Math.abs(next - speed) > 0.001 && !scrubbing) {
      var cur = exactPosition()
      _posBase = cur
      _posAt = Date.now()
      _slewRate = 1.0
      _slewEndAt = 0
      position = cur
    }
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
    flash(strings.t("toast.saving"))
    sendRpc("save", {}, function(ok, result, err) {
      if (ok) flash(strings.t("toast.saved"))
      else if (err) flash(err)
    })
  }

  function loadUrl(url) {
    var value = String(url || "").trim()
    if (!value) return
    beginTrackSwitch()
    fire("url.load", { path: value, play: true })
    flash(strings.t("toast.loadingUrl"))
  }

  function startDaemon() {
    _retryDelayMs = 2000
    flash(strings.t("toast.starting"))
    ensureConnected()
  }

  function runSetup() {
    Quickshell.execDetached(["omarchy-launch-terminal", "bash", setupScriptPath])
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
    if (!connected) return
    queueLoading = true
    sendRpc("queue.list", { offset: 0, limit: 500 }, function(ok, result, err) {
      root.queueLoading = false
      if (ok && result && result.tracks) {
        root.queue = result.tracks
        root.queueTotal = Number(result.total || result.tracks.length)
      } else if (!ok && err) {
        root.lastError = err
      }
    })
  }

  function requestPlayNext() {
    if (!connected) return
    playNextLoading = true
    sendRpc("playnext.list", { offset: 0, limit: 100 }, function(ok, result) {
      root.playNextLoading = false
      if (ok && result && result.tracks) {
        root.playNext = result.tracks
        root.playNextLoaded = result.tracks.length
      }
    })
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
    beginTrackSwitch()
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
    beginTrackSwitch()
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
      album_art_url: t.album_art_url || "",
      duration_secs: t.duration_secs || t.duration || 0,
      stream: t.stream !== undefined ? !!t.stream : true,
      provider_meta: t.provider_meta || null
    })
  }

  Timer {
    id: queueRefresh
    interval: 120
    repeat: false
    onTriggered: {
      root.requestQueue()
      root.requestPlayNext()
    }
  }

  // --------------------------------------------------------------- providers

  function requestProviders() {
    sendRpc("provider.list", {}, function(ok, result) {
      if (!ok || !result || !result.providers) return
      root.providers = result.providers
      root.providersLoaded = true
      var found = false
      for (var i = 0; i < result.providers.length; i++) {
        if (result.providers[i].key === root.searchProvider) found = true
      }
      if (!found && result.providers.length > 0) {
        root.searchProvider = result.providers[0].key
      }
      if (root.browseStack.length === 0) root.browseRoot()
    })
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

  // ------------------------------------------------------------------ search

  function search(query) {
    var value = String(query || "").trim()
    searchQuery = value
    searchError = ""
    if (!value) {
      searchResults = []
      searchTotal = 0
      searchHasMore = false
      return
    }
    if (Model.isUrl(value)) {
      loadUrl(value)
      searchResults = []
      searchTotal = 0
      searchHasMore = false
      return
    }
    if (!connected) {
      searchError = strings.t("error.offline")
      searchHasMore = false
      return
    }
    _searchToken += 1
    var token = _searchToken
    lastSearchAppended = false
    searching = true
    searchResults = []
    searchTotal = 0
    searchHasMore = false
    sendRpc("provider.search", { provider: searchProvider, query: value, limit: 30 }, function(ok, result, err) {
      if (token !== root._searchToken) return
      root.searching = false
      if (ok && result && result.tracks) {
        root.lastSearchAppended = false
        root.searchResults = result.tracks
        root.searchTotal = Number(result.total || result.tracks.length)
        root.searchHasMore = result.has_more !== undefined
          ? !!result.has_more
          : (root.searchResults.length < root.searchTotal)
        root.searchError = ""
      } else {
        root.searchHasMore = false
        root.searchError = err || strings.t("error.generic")
      }
    })
  }

  function searchMore() {
    if (!connected || searching || !searchQuery) return
    _searchToken += 1
    var token = _searchToken
    searching = true
    sendRpc("provider.search", {
      provider: searchProvider,
      query: searchQuery,
      offset: searchResults.length,
      limit: 30
    }, function(ok, result, err) {
      if (token !== root._searchToken) return
      root.searching = false
      if (ok && result && result.tracks) {
        root.lastSearchAppended = true
        root.searchResults = root.searchResults.concat(result.tracks)
        root.searchTotal = Number(result.total || root.searchResults.length)
        root.searchHasMore = result.has_more !== undefined
          ? !!result.has_more
          : (root.searchResults.length < root.searchTotal)
      } else if (err) {
        root.searchError = err
      }
    })
  }

  // ------------------------------------------------------------------ browse

  function browseRoot() {
    _browseToken += 1
    browseStack = []
    browseContext = null
    _browseRequest = ""
    _browseOp = ""
    _browseParams = null
    browseTitle = Model.providerLabel(searchProvider)
    browseError = ""
    browseLoading = false
    var items = [
      { kind: "category", action: "playlists", title: strings.t("browse.playlists"), subtitle: strings.t("browse.playlistsHint") },
      { kind: "category", action: "recent", title: strings.t("browse.recent"), subtitle: strings.t("browse.recentHint") }
    ]
    browseItems = items
  }

  function pushBrowse() {
    browseStack = browseStack.concat([{
      title: browseTitle,
      items: browseItems,
      context: browseContext,
      request: _browseRequest,
      op: _browseOp,
      params: _browseParams
    }])
  }

  function browseBack() {
    _browseToken += 1
    if (browseStack.length === 0) {
      browseRoot()
      return
    }
    var previous = browseStack[browseStack.length - 1]
    browseStack = browseStack.slice(0, browseStack.length - 1)
    browseTitle = previous.title
    browseItems = previous.items
    browseContext = previous.context || null
    _browseRequest = previous.request || ""
    _browseOp = previous.op || ""
    _browseParams = previous.params || null
    browseError = ""
    browseLoading = false
  }

  function refreshBrowse() {
    if (!_browseOp || browseLoading) return
    var params = {}
    if (_browseParams) {
      for (var k in _browseParams) params[k] = _browseParams[k]
    }
    if (_browseOp === "provider.playlists" || _browseOp === "provider.tracks") {
      params.force = true
    }
    startBrowse(_browseRequest, _browseOp, params)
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
    }
  }

  function startBrowse(request, operation, params) {
    _browseRequest = String(request || "")
    _browseOp = String(operation || "")
    _browseParams = params ? Object.assign({}, params) : {}
    if (!connected) {
      browseLoading = false
      browseItems = []
      browseError = strings.t("error.offline")
      return
    }
    _browseToken += 1
    var token = _browseToken
    browseLoading = true
    browseError = ""
    browseItems = []
    sendRpc(operation, params, function(ok, result, err) {
      if (token !== root._browseToken) return
      root.browseLoading = false
      if (!ok || !result) {
        root.browseError = err || strings.t("error.generic")
        root.browseItems = []
        return
      }
      root.applyBrowse(request, result)
    })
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
    } else if (item.kind === "track") {
      if (browseContext && browseContext.kind === "playlist" && browseContext.id !== undefined) {
        beginTrackSwitch()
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

  function browseCanPlayAll() {
    return browseContext !== null && browseContext.id !== undefined
  }

  function playBrowseAll() {
    if (!browseContext) return
    if (browseContext.kind === "playlist") {
      beginTrackSwitch()
      fire("provider.load", {
        provider: browseContext.provider,
        playlist: browseContext.id,
        index: 0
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
    browseError = ""
  }

  // ------------------------------------------------------------------ lyrics

  function syncFocusConfig() {
    if (!connected) return
    fire("focus.config", {
      enabled: root.autoPauseOnOtherMedia,
      auto_resume: root.autoResumeAfterMedia,
      mode: root.focusMode,
      ignore_apps: root.focusIgnoreApps
    })
  }

  function setFocusConfig(enabled, autoResume, mode, ignoreApps) {
    var nextEnabled = !!enabled
    var nextResume = !!autoResume
    var nextMode = String(mode || "hybrid")
    var nextIgnore = String(ignoreApps || "")
    var changed = (
      autoPauseOnOtherMedia !== nextEnabled
      || autoResumeAfterMedia !== nextResume
      || focusMode !== nextMode
      || focusIgnoreApps !== nextIgnore
    )
    autoPauseOnOtherMedia = nextEnabled
    autoResumeAfterMedia = nextResume
    focusMode = nextMode
    focusIgnoreApps = nextIgnore
    if (changed) syncFocusConfig()
  }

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

  function _trackOffsetKey(path) {
    var p = String(path || "").trim()
    if (!p) return ""
    var m = p.match(/(?:youtube\.com\/watch\?(?:[^#]*&)?v=|youtu\.be\/)([A-Za-z0-9_-]{11})(?:[&#?]|$)/i)
    if (m && m[1]) return "yt:" + m[1]
    return p
  }

  function _applyTrackOffsetForCurrent() {
    var k = _trackOffsetKey(track ? track.path : "")
    if (k && _trackOffsets && _trackOffsets[k] !== undefined) {
      var val = Number(_trackOffsets[k])
      trackLyricsNudgeSec = isFinite(val) ? Math.round(Model.clamp(val, -15, 15) * 100) / 100 : 0
    } else {
      trackLyricsNudgeSec = 0
    }
  }

  function requestLyricsOffsets() {
    if (!connected) return
    sendRpc("lyrics.offsets.get", {}, function(ok, result) {
      if (!ok || !result || !result.offsets) return
      root._trackOffsets = result.offsets
      root._applyTrackOffsetForCurrent()
    })
  }

  function _saveLyricsNudge() {
    var curPath = track ? String(track.path || "") : ""
    var k = _trackOffsetKey(curPath)
    if (!k) return
    var copy = Object.assign({}, _trackOffsets || {})
    delete copy[k]
    if (Math.abs(trackLyricsNudgeSec) >= 0.01) {
      copy[k] = trackLyricsNudgeSec
    }
    var keys = Object.keys(copy)
    while (keys.length > 200) {
      var oldest = keys.shift()
      delete copy[oldest]
    }
    _trackOffsets = copy
    fire("lyrics.offset.set", { path: curPath, offset: trackLyricsNudgeSec })
  }

  function nudgeLyricsOffset(deltaSec) {
    trackLyricsNudgeSec = Math.round(Model.clamp(trackLyricsNudgeSec + Number(deltaSec || 0), -15, 15) * 100) / 100
    _saveLyricsNudge()
  }

  function resetLyricsOffset() {
    trackLyricsNudgeSec = 0
    _saveLyricsNudge()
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

  function _cacheLyrics(path, lines, synced, wordSynced, errMsg, source) {
    if (!path) return
    var cache = _lyricsCache || {}
    cache[path] = { lyrics: lines, synced: synced, wordSynced: !!wordSynced, error: errMsg, source: String(source || "") }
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
    requestLyrics(true)
  }

  function requestLyrics(forceRefresh) {
    _lyricsToken += 1
    var token = _lyricsToken
    if (!connected || !track || live) {
      _lyricsTrackPath = ""
      lyrics = []
      lyricsSynced = false
      lyricsWordSynced = false
      lyricsSource = ""
      lyricsLoading = false
      lyricsError = connected ? strings.t("lyrics.empty") : strings.t("error.offline")
      return
    }
    var curPath = String(track.path || "")
    _lyricsTrackPath = curPath
    if (!forceRefresh && curPath && _lyricsCache && _lyricsCache[curPath]) {
      var hit = _lyricsCache[curPath]
      lyricsLoading = false
      lyrics = hit.lyrics || []
      lyricsSynced = !!hit.synced
      lyricsWordSynced = !!hit.wordSynced
      lyricsSource = String(hit.source || "")
      lyricsError = String(hit.error || "")
      return
    }
    lyrics = []
    lyricsSynced = false
    lyricsWordSynced = false
    lyricsSource = ""
    lyricsLoading = true
    lyricsError = ""
    var fetchedZeroDur = (duration <= 0)
    _lyricsFetchedZeroDur = fetchedZeroDur
    var isYt = /(?:youtube\.com\/watch|youtu\.be\/)/i.test(curPath)
    sendRpc("lyrics", { force: !!forceRefresh }, function(ok, result, err) {
      if (token !== root._lyricsToken) return
      root.lyricsLoading = false
      if (ok && result && result.lyrics) {
        var cleaned = Model.normalizeLyrics(result.lyrics)
        var synced = Model.hasTimedLyrics(cleaned)
        var wordSynced = Model.hasWordSyncedLyrics(cleaned)
        var src = String(result.source || "")
        var errMsg = cleaned.length > 0 ? "" : strings.t("lyrics.empty")
        if (result.offset !== undefined && result.offset !== null) {
          var srvOff = Number(result.offset)
          if (isFinite(srvOff)) {
            root.trackLyricsNudgeSec = Math.round(Model.clamp(srvOff, -15, 15) * 100) / 100
          }
        }
        // Snap position to exact clock right before publishing lyrics so the
        // initial active lyric line is never stale by up to 500ms.
        if (root.playing && !root.scrubbing && !root.audioBuffering) {
          root.position = root.exactPosition()
        }
        root.lyrics = cleaned
        root.lyricsSynced = synced
        root.lyricsWordSynced = wordSynced
        root.lyricsSource = src
        root.lyricsError = errMsg
        if (!fetchedZeroDur || !isYt) {
          root._cacheLyrics(curPath, cleaned, synced, wordSynced, errMsg, src)
        }
      } else {
        root.lyrics = []
        root.lyricsSynced = false
        root.lyricsWordSynced = false
        root.lyricsSource = ""
        var msg = String(err || strings.t("lyrics.empty"))
        if (msg.toLowerCase().indexOf("no lyrics") >= 0) {
          msg = strings.t("lyrics.empty")
          if (!fetchedZeroDur || !isYt) {
            root._cacheLyrics(curPath, [], false, false, msg, "")
          }
        }
        root.lyricsError = msg
      }
    })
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
    if (!connected) return
    devicesLoading = true
    sendRpc("device", { name: "list" }, function(ok, result) {
      root.devicesLoading = false
      if (ok && result && result.devices) {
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
    })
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
    id: trackSwitchTimeout
    interval: 1500
    repeat: false
    onTriggered: root._trackSwitchPending = false
  }

  Timer {
    id: seekPendingTimeout
    interval: 4000
    repeat: false
    onTriggered: {
      if (root._seekPending) {
        root._seekPending = false
        root.syncPosition(root.position, true)
      }
    }
  }

  Timer {
    id: positionClock
    interval: (root.panelVisible && root.lyricsVisible && root.lyricsSynced && !Commons.Style.reduceMotion)
      ? 33
      : ((root.barLyricsEnabled && root.lyricsSynced) ? 50 : 500)
    repeat: true
    running: root.playing && !root.scrubbing && !root.audioBuffering && !root.barFrameClockActive
    onTriggered: {
      root.position = root.exactPosition()
    }
  }

  // -------------------------------------------------------------- public API

  function requestPanelData() {
    if (!providersLoaded) requestProviders()
    requestDevices()
    requestQueue()
    requestPlayNext()
    if (browseItems.length === 0) browseRoot()
  }

  function statusJson() {
    return JSON.stringify({
      connected: connected,
      installed: installed,
      missingDeps: missingDeps,
      state: playbackState,
      buffering: audioBuffering,
      title: title,
      artist: artist,
      album: album,
      position: position,
      duration: duration,
      volume: volume,
      index: index,
      total: total,
      shuffle: shuffle,
      repeat: repeat,
      speed: speed,
      provider: searchProvider
    })
  }
}
