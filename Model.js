.pragma library

// Formatting and small safety helpers shared by the service, the bar widget
// and the panel. Everything here treats track metadata as untrusted text.

function clamp(value, minimum, maximum) {
  var n = Number(value)
  if (!isFinite(n)) n = minimum
  return Math.max(minimum, Math.min(maximum, n))
}

function pad2(value) {
  var n = Math.floor(Number(value) || 0)
  return n < 10 ? "0" + n : String(n)
}

function formatTime(value) {
  var total = Math.max(0, Math.floor(Number(value) || 0))
  var hours = Math.floor(total / 3600)
  var minutes = Math.floor((total % 3600) / 60)
  var seconds = total % 60
  if (hours > 0) return hours + ":" + pad2(minutes) + ":" + pad2(seconds)
  return minutes + ":" + pad2(seconds)
}

function formatVolume(value) {
  var pct = Math.round(clamp(Number(value), 0, 100))
  return pct + "%"
}

function formatDb(value) {
  return formatVolume(value)
}

function basename(path) {
  var text = String(path || "")
  if (!text) return ""
  var cut = text.replace(/[?#].*$/, "")
  var slash = cut.lastIndexOf("/")
  if (slash >= 0) cut = cut.slice(slash + 1)
  try { cut = decodeURIComponent(cut) } catch (e) {}
  return cut
}

function trackTitle(track) {
  if (!track) return ""
  return String(track.title || basename(track.path) || "")
}

function trackArtist(track) {
  if (!track) return ""
  return String(track.artist || "")
}

function trackAlbum(track) {
  if (!track) return ""
  return String(track.album || "")
}

function trackStation(track) {
  if (!track) return ""
  return String(track.station || "")
}

function isLive(track) {
  return !!(track && (track.station || track.realtime))
}

function isPlaylistItem(track) {
  return !!(track && track.provider_meta && track.provider_meta.kind === "playlist")
}

function titleIncludesArtist(title, artist) {
  var t = String(title || "").toLowerCase().trim()
  var a = String(artist || "").toLowerCase().trim()
  if (!t || !a) return false
  return t.indexOf(a) >= 0
}

function barLabel(title, artist, mode) {
  var t = String(title || "").trim()
  var a = String(artist || "").trim()
  if (!t && !a) return ""
  if (mode === "icon") return ""
  if (mode === "title") return t || a
  if (t && a && titleIncludesArtist(t, a)) return t
  if (mode === "artistTitle") return a && t ? a + " — " + t : (t || a)
  return t && a ? t + " · " + a : (t || a)
}

function trackLine(track) {
  if (!track) return ""
  var title = trackTitle(track)
  var artist = trackArtist(track)
  if (title && artist && !titleIncludesArtist(title, artist)) return artist + " — " + title
  return title || artist
}

function trackSubtitle(track) {
  if (!track) return ""
  var pieces = []
  var album = trackAlbum(track)
  var station = trackStation(track)
  if (album) pieces.push(album)
  if (station && station !== trackTitle(track)) pieces.push(station)
  return pieces.join(" · ")
}

function providerLabel(key) {
  var labels = {
    radio: "Radio",
    local: "Local",
    podcast: "Podcasts",
    ytmusic: "YouTube Music",
    youtube: "YouTube",
    yt: "YouTube (All)",
    navidrome: "Navidrome",
    spotify: "Spotify",
    tidal: "Tidal",
    qobuz: "Qobuz",
    soundcloud: "SoundCloud",
    mixcloud: "Mixcloud",
    bandcamp: "Bandcamp",
    telegram: "Telegram",
    plex: "Plex",
    jellyfin: "Jellyfin",
    emby: "Emby",
    audiobookshelf: "Audiobookshelf",
    lyrion: "Lyrion"
  }
  return labels[String(key || "")] || String(key || "")
}

function guessProvider(track) {
  if (!track) return "ytmusic"
  var meta = track.provider_meta
  if (meta && meta.provider) return String(meta.provider)
  var path = String(track.path || "")
  if (track.station) return "radio"
  if (path.indexOf("music.youtube.com") >= 0) return "ytmusic"
  if (path.indexOf("youtube.com") >= 0 || path.indexOf("youtu.be") >= 0) return "youtube"
  if (path.indexOf("soundcloud.com") >= 0) return "soundcloud"
  if (path.indexOf("/") === 0 || path.indexOf("file://") === 0) return "local"
  if (track.stream) return "radio"
  return "ytmusic"
}

function sourceLabel(track) {
  if (!track) return ""
  return providerLabel(guessProvider(track))
}

function artUrl(track) {
  if (!track) return ""
  var url = String(track.album_art_url || "")
  if (url) {
    if (/^(file|https?):\/\//i.test(url)) return url
    if (/^data:image\//i.test(url)) return url
  }
  var path = String(track.path || "")
  var match = path.match(/(?:youtube\.com\/watch\?(?:[^#]*&)?v=|youtu\.be\/)([A-Za-z0-9_-]{11})(?:[&#?]|$)/i)
  // mqdefault.jpg is pure 16:9 without the black letterbox bars baked into hqdefault.jpg.
  if (match && match[1]) return "https://i.ytimg.com/vi/" + match[1] + "/mqdefault.jpg"
  return ""
}

function friendlyDeviceName(sinkName, sinkMap) {
  var name = String(sinkName || "").trim()
  if (!name) return ""
  if (sinkMap && sinkMap[name] && sinkMap[name].shortLabel) {
    return String(sinkMap[name].shortLabel)
  }
  var lower = name.toLowerCase()
  if (lower.indexOf("bluez") >= 0) return "Bluetooth"
  if (lower.indexOf("hdmi") >= 0) return "HDMI"
  if (lower.indexOf("usb") >= 0) return "USB Audio"
  if (lower.indexOf("analog") >= 0) return "Analog"
  if (lower.indexOf("iec958") >= 0 || lower.indexOf("spdif") >= 0) return "Digital"
  return truncate(name, 20)
}

function formatSinkShortLabel(sink) {
  if (!sink) return ""
  var desc = String(sink.description || "")
  var activePort = String(sink.active_port || "")
  var ports = sink.ports || []
  var portDesc = ""
  for (var i = 0; i < ports.length; i++) {
    if (ports[i] && ports[i].name === activePort) {
      portDesc = String(ports[i].description || "")
      break
    }
  }
  // Extract monitor/device name in brackets like "[LG FHD]" when present
  var bracket = desc.match(/\[([^\]]+)\]/)
  var lower = String(sink.name || "").toLowerCase()
  if (lower.indexOf("hdmi") >= 0) {
    return bracket && bracket[1] ? "HDMI · " + bracket[1] : "HDMI"
  }
  if (lower.indexOf("bluez") >= 0) {
    return desc ? truncate(desc, 22) : "Bluetooth"
  }
  if (portDesc && portDesc !== "Analog Output") {
    return truncate(portDesc, 22)
  }
  if (desc) {
    var cleaned = desc
      .replace(/\s+Analog Stereo$/i, "")
      .replace(/\s+Digital Stereo.*$/i, "")
      .replace(/^Built-in Audio\s*/i, "")
    return truncate(cleaned || desc, 22)
  }
  return friendlyDeviceName(sink.name, null)
}

function normalizeLyrics(rawLines) {
  if (!rawLines || !rawLines.length) return []
  var out = []
  for (var i = 0; i < rawLines.length; i++) {
    var item = rawLines[i]
    if (!item) continue
    var text = String(item.text || "").trim()
    var start = Number(item.start || 0)
    if (!isFinite(start) || start < 0) start = 0
    var end = Number(item.end || 0)
    if (!isFinite(end) || end < start) end = 0
    if (text === "") continue

    var words = []
    if (item.words && item.words.length > 0) {
      var anySpace = false
      for (var k = 0; k < item.words.length; k++) {
        var rw = item.words[k]
        if (!rw) continue
        var wt = String(rw.text || "")
        if (wt === "") continue
        if (/\s/.test(wt)) anySpace = true
        var ws = Number(rw.start || 0)
        if (!isFinite(ws) || ws < 0) ws = start
        var we = Number(rw.end || 0)
        if (!isFinite(we) || we < ws) we = ws
        words.push({ start: ws, end: we, text: wt, bg: !!rw.bg })
      }
      // Musixmatch word-sync omits trailing spaces between words, whereas
      // Apple Music syllabus embeds them ("Why "). Normalize so concatenating
      // word texts matches line.text character-for-character.
      if (words.length > 1 && !anySpace && /\s/.test(text)) {
        for (var m = 0; m < words.length - 1; m++) {
          words[m].text = words[m].text + " "
        }
      }
      if (end <= 0 && words.length > 0) {
        var lastEnd = words[words.length - 1].end
        if (lastEnd > start) end = lastEnd
      }
    }

    var groupedWords = words.length > 0 ? groupSyllables(words) : []
    var fallback = groupedWords.length === 0 ? splitFallbackWords(text) : { words: [], totalChars: 1 }

    out.push({
      start: start,
      end: end,
      text: text,
      words: words,
      groupedWords: groupedWords,
      fallbackWords: fallback.words,
      totalChars: fallback.totalChars
    })
  }
  return out
}

// Precompute fallback word tokens and cumulative character offsets once per
// lyric line so QML lyric delegates never run O(N^2) loops at 60-144Hz.
function splitFallbackWords(text) {
  var raw = String(text || "").split(/\s+/)
  var words = []
  var offset = 0
  for (var i = 0; i < raw.length; i++) {
    var token = raw[i]
    if (!token) continue
    words.push({ text: token, charOffset: offset })
    offset += token.length + 1
  }
  return { words: words, totalChars: Math.max(1, offset) }
}

function hasTimedLyrics(lines) {
  if (!lines || !lines.length) return false
  for (var i = 0; i < lines.length; i++) {
    if (Number(lines[i].start || 0) > 0) return true
  }
  return false
}

function hasWordSyncedLyrics(lines) {
  if (!lines || !lines.length) return false
  for (var i = 0; i < lines.length; i++) {
    if (lines[i] && lines[i].words && lines[i].words.length > 0) return true
  }
  return false
}

// Group contiguous non-space syllables (e.g. "a" + "wake, ") into display words
// with their real start/end timestamps so Flow layouts never split words apart.
function groupSyllables(words) {
  if (!words || !words.length) return []
  var groups = []
  var curText = ""
  var curStart = -1
  var curEnd = 0
  var curBg = false
  for (var i = 0; i < words.length; i++) {
    var w = words[i]
    if (!w || !w.text) continue
    var wBg = !!w.bg
    if (curText !== "" && wBg !== curBg) {
      var prevTrimmed = curText.trim()
      if (prevTrimmed !== "") {
        groups.push({ text: prevTrimmed, start: curStart >= 0 ? curStart : 0, end: curEnd, bg: curBg })
      }
      curText = ""
      curStart = -1
      curEnd = 0
    }
    if (curStart < 0) {
      curStart = Number(w.start || 0)
      curBg = wBg
    }
    curText += String(w.text)
    var we = Number(w.end || w.start || 0)
    if (we > curEnd) curEnd = we
    if (/\s$/.test(w.text)) {
      var trimmed = curText.trim()
      if (trimmed !== "") {
        groups.push({ text: trimmed, start: curStart, end: curEnd, bg: curBg })
      }
      curText = ""
      curStart = -1
      curEnd = 0
    }
  }
  var tail = curText.trim()
  if (tail !== "") {
    groups.push({ text: tail, start: curStart >= 0 ? curStart : 0, end: curEnd, bg: curBg })
  }
  return groups
}

// Binary search for the last synced lyric line with start <= posSec.
function findActiveLyricIndex(lines, posSec) {
  if (!lines || lines.length === 0) return -1
  var lo = 0
  var hi = lines.length - 1
  var at = -1
  while (lo <= hi) {
    var mid = (lo + hi) >> 1
    if (Number(lines[mid].start || 0) <= posSec) {
      at = mid
      lo = mid + 1
    } else {
      hi = mid - 1
    }
  }
  return at
}

// Compute the exact timestamp after which a lyric line should clear from the
// bar during long instrumental breaks (works for both explicit `end` times and
// Musixmatch/LRCLIB lines where `end` is omitted).
function lineClearAt(line, nextStart) {
  if (!line || !line.text) return 0
  var start = Number(line.start || 0)
  var end = Number(line.end || 0)
  var ns = Number(nextStart || 0)
  if (end > start) {
    var longGap = (ns <= start) || (ns - end > 3.5)
    return longGap ? (end + 1.2) : 0
  }
  var textLen = String(line.text).length
  var estEnd = start + Math.max(3.2, Math.min(7.5, textLen * 0.13))
  if (ns <= start) {
    return estEnd + 1.2
  }
  if (ns - estEnd > 4.0) {
    return estEnd + 1.2
  }
  return 0
}

// Compute the exact pixel sweep width for a lyric line using pre-measured
// per-word pixel bounds [{start, end, xStart, xEnd}] when available.
function linePixelSweep(line, wordPixelSegs, rawTextWidth, posSec, nextStart, trackDuration) {
  if (!line || !line.text || rawTextWidth <= 0) return 0
  var ns = Number(nextStart || 0)
  if (wordPixelSegs && wordPixelSegs.length > 0) {
    var lastX = 0
    var prevWs = 0
    for (var i = 0; i < wordPixelSegs.length; i++) {
      var seg = wordPixelSegs[i]
      var ws = Number(seg.start || 0)
      var we = Number(seg.end || ws)
      if (seg.bg && ws < prevWs) {
        ws = prevWs
        we = Math.max(ws, we)
      }
      if (ws > prevWs) prevWs = ws
      var segLen = Number(seg.textLen || 0)
      if (i + 1 < wordPixelSegs.length) {
        var nextWs = Number(wordPixelSegs[i + 1].start || 0)
        if (we <= ws && nextWs > ws) {
          we = Math.min(nextWs, ws + Math.max(0.22, Math.min(0.9, segLen * 0.09)))
        } else if (nextWs > ws && we > nextWs) {
          we = nextWs
        }
      } else {
        if (segLen >= 2 && (we - ws) < 0.14) {
          var smoothSegDur = Math.max(0.35, Math.min(1.4, segLen * 0.095))
          we = ws + smoothSegDur
        }
      }
      if (ns > ws && we > ns) we = ns
      else if (ns <= ws && Number(trackDuration || 0) > ws && we > Number(trackDuration)) we = Number(trackDuration)
      if (posSec <= ws) {
        return clamp(lastX, 0, rawTextWidth)
      }
      if (we > ws && posSec < we) {
        var frac = (posSec - ws) / (we - ws)
        return clamp(seg.xStart + (seg.xEnd - seg.xStart) * frac, 0, rawTextWidth)
      }
      lastX = seg.xEnd
    }
    return rawTextWidth
  }
  var prog = lineWordProgress(line, posSec, nextStart, trackDuration)
  return clamp(rawTextWidth * prog, 0, rawTextWidth)
}

// Compute the exact 0..1 visual sweep fraction for a lyric line at posSec.
// Uses real per-word/syllable timestamps when available, falls back to exact
// Apple Music line end duration (clamped to nextStart to prevent reverb-tail
// overlap lag), and finally to a balanced vocal pace estimate.
function lineWordProgress(line, posSec, nextStart, trackDuration) {
  if (!line || !line.text) return 0
  var start = Number(line.start || 0)
  var end = Number(line.end || 0)
  var ns = Number(nextStart || 0)
  var words = line.words

  if (words && words.length > 0) {
    var totalLen = 0
    var lens = []
    for (var i = 0; i < words.length; i++) {
      var t = String(words[i].text || "")
      if (i === words.length - 1) t = t.replace(/\s+$/, "")
      var len = t.length
      lens.push(len)
      totalLen += len
    }
    if (totalLen > 0) {
      var acc = 0
      var prevWs = 0
      for (var k = 0; k < words.length; k++) {
        var ws = Number(words[k].start || start)
        var we = Number(words[k].end || ws)
        if (words[k].bg && ws < prevWs) {
          ws = prevWs
          we = Math.max(ws, we)
        }
        if (ws > prevWs) prevWs = ws
        var wlen = lens[k]
        if (k + 1 < words.length) {
          var nextWs = Number(words[k + 1].start || start)
          if (we <= ws && nextWs > ws) {
            we = Math.min(nextWs, ws + Math.max(0.22, Math.min(0.9, wlen * 0.09)))
          } else if (nextWs > ws && we > nextWs) {
            we = nextWs
          }
        } else {
          if (wlen >= 2 && (we - ws) < 0.14) {
            var smoothWordDur = Math.max(0.35, Math.min(1.4, wlen * 0.095))
            we = ws + smoothWordDur
          }
        }
        if (ns > ws && we > ns) we = ns
        else if (ns <= ws && Number(trackDuration || 0) > ws && we > Number(trackDuration)) we = Number(trackDuration)
        if (posSec <= ws) {
          return clamp(acc / totalLen, 0, 1)
        }
        if (we > ws && posSec < we) {
          var frac = (posSec - ws) / (we - ws)
          return clamp((acc + wlen * frac) / totalLen, 0, 1)
        }
        acc += wlen
      }
      return 1.0
    }
  }

  if (end > start) {
    var effEnd = (ns > start && end > ns) ? ns : end
    var exactDur = Math.max(0.35, effEnd - start)
    var textLen0 = String(line.text).length
    var syntheticTouch = (ns > start && Math.abs(end - ns) <= 0.08 && exactDur > Math.max(4.5, textLen0 * 0.14))
    if (!syntheticTouch) {
      return clamp((posSec - start) / exactDur, 0, 1)
    }
  }

  var textLen = String(line.text).length
  var estimated = Math.max(1.6, textLen * 0.088)
  var singDur = estimated
  if (ns <= start && Number(trackDuration || 0) > start) ns = Number(trackDuration)
  if (ns > start) {
    var gap = ns - start
    var maxDur = gap <= 4.6 ? Math.max(estimated * 1.35, gap * 0.68) : (estimated * 1.35)
    singDur = Math.max(0.45, Math.min(gap * 0.84, maxDur))
  }
  return clamp((posSec - start) / singDur, 0, 1)
}

function formatPlayedAt(value) {
  if (!value) return ""
  var d = new Date(String(value))
  if (isNaN(d.getTime())) return String(value)
  var now = new Date()
  var sameDay = d.getFullYear() === now.getFullYear()
    && d.getMonth() === now.getMonth()
    && d.getDate() === now.getDate()
  var hh = pad2(d.getHours())
  var mm = pad2(d.getMinutes())
  if (sameDay) return hh + ":" + mm
  return pad2(d.getDate()) + "/" + pad2(d.getMonth() + 1) + " " + hh + ":" + mm
}

function isUrl(text) {
  var value = String(text || "").trim()
  return /^https?:\/\//i.test(value)
}

function totalDuration(tracks) {
  var total = 0
  if (!tracks) return 0
  for (var i = 0; i < tracks.length; i++) {
    var t = tracks[i]
    if (!t) continue
    total += Number(t.duration_secs || t.duration || 0)
  }
  return total
}

function repeatLabel(mode) {
  var value = String(mode || "").toLowerCase()
  if (value === "all") return "all"
  if (value === "one") return "one"
  return "off"
}

// Tooltips and notifications owned by Omarchy can interpret rich text. Track
// titles, radio ICY metadata and provider results are untrusted, so escape
// them before handing any of it to a shared sink.
function clean(text) {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;")
}

function truncate(text, length) {
  var value = String(text || "")
  var limit = Math.max(1, Number(length) || 1)
  if (value.length <= limit) return value
  return value.slice(0, Math.max(0, limit - 1)) + "…"
}

function jobError(stdout, stderr, fallback) {
  var out = String(stdout || "").trim()
  var err = String(stderr || "").trim()
  var parsed = null
  try { parsed = JSON.parse(out) } catch (e) {}
  if (parsed) {
    if (parsed.job && parsed.job.error && parsed.job.error.message)
      return String(parsed.job.error.message)
    if (parsed.error && parsed.error.message) return String(parsed.error.message)
    if (parsed.job && parsed.job.state) return String(parsed.job.state)
  }
  if (out && out.charAt(0) !== "{") {
    out = out.replace(/^job failed \([^)]*\):\s*/, "")
    return out
  }
  if (err) return err
  return fallback || ""
}
