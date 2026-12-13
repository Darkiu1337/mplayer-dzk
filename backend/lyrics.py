"""Studio-grade word/line-synced lyrics fetcher with Official Music Video alignment.

Lookup order:
1. LyricsPlus (Apple Music / Musixmatch word-level syllabus & exact line end).
   - If the playing YouTube video duration differs from the studio master by >= 4s:
     a. Align video intro offset monotonically against LRCLIB's exact-duration match.
     b. Align non-music video intros (fallback) and mid-song skits via SponsorBlock
        `music_offtopic` segments.
2. LRCLIB duration + version-tag scored search fallback.
3. NetEase Cloud Music fallback.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import unicodedata
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from net import APP_USER_AGENT, cache_dir, http_json

LYRICSPLUS_BASE = "https://lyricsplus.binimum.org"
LRCLIB_BASE = "https://lrclib.net"
SPONSORBLOCK_BASE = "https://sponsor.ajay.app"
NETEASE_BASE = "https://music.163.com"

NOISE_RE = re.compile(
    r"(?i)(?:"
    r"\[.*?\]"
    r"|\(.*?\)"
    r"|\s*-\s*(?:official|lyric|audio|video).*"
    r"|\s+official(?:\s+music)?\s+(?:video|audio).*"
    r"|\s+lyrics?\s+video.*"
    r")"
)
VIDEO_TAG_RE = re.compile(r"(?i)\b(?:official\s+(?:music\s+)?video|music\s+video|official\s+mv|mv)\b")
VERSION_TAG_RE = re.compile(
    r"(?i)\b(live|remix|acoustic|slowed|sped\s*up|nightcore|radio\s*edit|extended|instrumental|karaoke)\b"
)
LRC_TIME_RE = re.compile(r"^\[(\d{2,}):(\d{2})(?:\.(\d{1,3}))?\]")
YT_VID_RE = re.compile(r"(?i)(?:youtube\.com/watch\?(?:[^#]*&)?v=|youtu\.be/)([A-Za-z0-9_-]{11})(?:[&#?]|$)")


def clean_query(text: str) -> str:
    return NOISE_RE.sub("", text or "").strip()


def normalize_compare(text: str) -> str:
    s = clean_query(text).lower()
    out: list[str] = []
    last_space = True
    for ch in s:
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N"):
            out.append(ch)
            last_space = False
        elif not last_space:
            out.append(" ")
            last_space = True
    return "".join(out).strip()


def tokens_overlap(a: str, b: str) -> bool:
    na = normalize_compare(a)
    nb = normalize_compare(b)
    if not na or not nb:
        return True
    if na in nb or nb in na:
        return True
    ta = [w for w in na.split() if len(w) >= 2]
    tb = {w for w in nb.split() if len(w) >= 2}
    if not ta:
        return True
    matched = sum(1 for w in ta if w in tb)
    return (matched / len(ta)) >= 0.5


def extract_version_tags(text: str) -> set[str]:
    tags: set[str] = set()
    if VIDEO_TAG_RE.search(text or ""):
        tags.add("video")
    for m in VERSION_TAG_RE.finditer(text or ""):
        tags.add(" ".join(m.group(1).lower().split()))
    return tags


def extract_youtube_video_id(path: str) -> str:
    m = YT_VID_RE.search((path or "").strip())
    return m.group(1) if m else ""


def parse_total_duration(raw: str) -> float:
    raw = (raw or "").strip()
    if not raw:
        return 0.0
    parts = raw.split(":")
    try:
        if len(parts) == 1:
            v = float(parts[0])
            return v if v > 0 else 0.0
        if len(parts) == 2:
            m, s = int(parts[0]), float(parts[1])
            return m * 60.0 + s if m >= 0 and s >= 0 else 0.0
        if len(parts) == 3:
            h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
            return h * 3600.0 + m * 60.0 + s if h >= 0 and m >= 0 and s >= 0 else 0.0
    except ValueError:
        return 0.0
    return 0.0


def parse_lrc(raw: str) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for row in (raw or "").splitlines():
        row = row.strip().lstrip("\ufeff")
        if not row:
            continue
        times: list[float] = []
        while True:
            m = LRC_TIME_RE.match(row)
            if not m:
                break
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac_s = m.group(3) or ""
            frac = 0.0
            if frac_s:
                frac = int(frac_s) / (10 ** len(frac_s))
            times.append(mins * 60.0 + secs + frac)
            row = row[m.end() :].lstrip()
        text = row.strip()
        if not text:
            continue
        if times:
            for t in times:
                lines.append({"start": round(t, 3), "text": text})
        else:
            if not (text.startswith("[") and text.endswith("]")):
                lines.append({"start": 0.0, "text": text})
    lines.sort(key=lambda item: item["start"])
    return lines


def _has_synced_timestamps(lines: list[dict[str, Any]]) -> bool:
    return any(float(l.get("start") or 0) > 0 for l in lines)


def _version_tags_conflict(raw_title: str, candidate_title: str) -> bool:
    """Reject remix/live/acoustic/slowed/etc. mismatches between track and lyrics candidate."""
    want = extract_version_tags(raw_title) - {"video", "radio edit"}
    got = extract_version_tags(candidate_title) - {"video", "radio edit"}
    return want != got


def _fetch_lyricsplus(
    raw_title: str, clean_artist: str, clean_title: str, duration: float
) -> tuple[list[dict[str, Any]], float]:
    if not clean_title:
        return [], 0.0
    params: dict[str, Any] = {
        "title": clean_title,
        "source": "apple,lyricsplus,musixmatch-word,musixmatch,spotify",
    }
    if clean_artist:
        params["artist"] = clean_artist
    if duration > 0:
        params["duration"] = str(int(round(duration)))
    try:
        status, payload = http_json(f"{LYRICSPLUS_BASE}/v2/lyrics/get", params=params, timeout=7.0)
    except Exception:
        return [], 0.0
    if status != 200 or not isinstance(payload, dict):
        return [], 0.0

    raw_lyrics = payload.get("lyrics") or []
    if not raw_lyrics:
        return [], 0.0

    meta = payload.get("metadata") or {}
    meta_title = str(meta.get("title") or "")
    if meta_title:
        if not tokens_overlap(clean_title, meta_title):
            return [], 0.0
        if _version_tags_conflict(raw_title, meta_title):
            return [], 0.0
    if clean_artist and meta.get("artist") and not tokens_overlap(clean_artist, str(meta["artist"])):
        return [], 0.0

    lp_type = str(payload.get("type") or "").lower()
    lines: list[dict[str, Any]] = []
    for entry in raw_lyrics:
        text = str(entry.get("text") or "").strip()
        if not text:
            continue
        start = max(0.0, float(entry.get("time") or 0) / 1000.0)
        dur_ms = float(entry.get("duration") or 0)
        end = start + (dur_ms / 1000.0) if dur_ms > 0 else 0.0
        item: dict[str, Any] = {"start": round(start, 3), "text": text}
        if end > start:
            item["end"] = round(end, 3)
        syllabus = entry.get("syllabus") or []
        if syllabus:
            words: list[dict[str, Any]] = []
            for s in syllabus:
                wtext = str(s.get("text") or "")
                if not wtext:
                    continue
                ws = max(0.0, float(s.get("time") or 0) / 1000.0)
                wd = float(s.get("duration") or 0)
                we = ws + (wd / 1000.0) if wd > 0 else ws
                w_obj: dict[str, Any] = {"start": round(ws, 3), "text": wtext}
                if we > ws:
                    w_obj["end"] = round(we, 3)
                words.append(w_obj)
            if words:
                item["words"] = words
        lines.append(item)

    if lp_type in ("none", "static") or not _has_synced_timestamps(lines):
        # Return unsynced lines with master_dur = -1 sentinel so caller only uses
        # them if LRCLIB and NetEase have no synced lyrics either.
        return lines, -1.0

    master_dur = parse_total_duration(str(meta.get("totalDuration") or ""))
    return lines, master_dur


def _search_lrclib(query: str) -> list[dict[str, Any]]:
    try:
        status, data = http_json(
            f"{LRCLIB_BASE}/api/search",
            params={"q": query},
            headers={"User-Agent": APP_USER_AGENT},
            timeout=7.0,
        )
    except Exception:
        return []
    if status != 200 or not isinstance(data, list):
        return []
    return data


def _select_best_lrclib(
    results: list[dict[str, Any]],
    raw_title: str,
    clean_artist: str,
    clean_title: str,
    target_dur: float,
    force_intro_hint: bool = False,
) -> list[dict[str, Any]]:
    want_tags = extract_version_tags(raw_title)
    want_video = "video" in want_tags
    raw_title_l = raw_title.lower().strip()
    clean_title_l = clean_title.lower().strip()
    clean_artist_l = clean_artist.lower().strip()

    synced: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    min_dur = math.inf
    for r in results:
        raw_synced = str(r.get("syncedLyrics") or "").strip()
        if not raw_synced:
            continue
        parsed = parse_lrc(raw_synced)
        if not parsed:
            continue
        dur = float(r.get("duration") or 0)
        if 0 < dur < min_dur:
            min_dur = dur
        synced.append((r, parsed))

    if synced:
        likely_intro = force_intro_hint or (
            want_video and target_dur > 0 and min_dur < math.inf and (target_dur - min_dur) >= 8.0
        )
        best_lines = synced[0][1]
        best_score = -1e9
        for r, lines in synced:
            score = 0.0
            dur = float(r.get("duration") or 0)
            if target_dur > 0 and dur > 0:
                diff = abs(dur - target_dur)
                if diff <= 1.5:
                    score += 100
                elif diff <= 3.0:
                    score += 75
                elif diff <= 6.0:
                    score += 40
                elif diff <= 12.0:
                    score += 10
                else:
                    score -= min(80.0, diff * 2.0)

            r_track = str(r.get("trackName") or "")
            r_artist = str(r.get("artistName") or "")
            cand_tags = extract_version_tags(r_track)
            if want_video:
                if "video" in cand_tags:
                    score += 45
            elif "video" in cand_tags and target_dur > 0 and dur > 0 and abs(dur - target_dur) > 4.0:
                score -= 25

            for tag in want_tags:
                if tag == "video":
                    continue
                score += 35 if tag in cand_tags else -20
            for tag in cand_tags:
                if tag == "video":
                    continue
                if tag not in want_tags:
                    score -= 25

            if likely_intro:
                first_start = lines[0]["start"]
                if first_start >= 4.0:
                    score += 25
                elif first_start < 1.5:
                    score -= 30

            r_track_l = r_track.lower().strip()
            r_clean_t = clean_query(r_track).lower()
            r_clean_a = clean_query(r_artist).lower()
            if raw_title_l and r_track_l == raw_title_l:
                score += 20
            if clean_title_l and (r_clean_t == clean_title_l or clean_title_l in r_clean_t):
                score += 15
            if clean_artist_l and (
                r_clean_a == clean_artist_l or clean_artist_l in r_clean_a or r_clean_a in clean_artist_l
            ):
                score += 15

            if score > best_score:
                best_score = score
                best_lines = lines
        return best_lines

    for r in results:
        plain = str(r.get("plainLyrics") or "").strip()
        if plain:
            return [{"start": 0.0, "text": row.strip()} for row in plain.splitlines() if row.strip()]
    return []


def compute_alignment_offset(apple_lines: list[dict[str, Any]], ref_lines: list[dict[str, Any]]) -> float | None:
    if not apple_lines or not ref_lines:
        return None
    deltas: list[float] = []
    max_check = min(14, len(apple_lines))
    ref_cursor = 0
    for i in range(max_check):
        if ref_cursor >= len(ref_lines):
            break
        na = normalize_compare(apple_lines[i]["text"])
        if len(na) < 6:
            continue
        window_end = min(len(ref_lines), ref_cursor + 6)
        for j in range(ref_cursor, window_end):
            nr = normalize_compare(ref_lines[j]["text"])
            if len(nr) < 6:
                continue
            if na == nr or na.startswith(nr) or nr.startswith(na):
                deltas.append(float(ref_lines[j]["start"]) - float(apple_lines[i]["start"]))
                ref_cursor = j + 1
                break

    if not deltas or (len(apple_lines) >= 2 and len(deltas) < 2):
        return None
    deltas.sort()
    median = deltas[len(deltas) // 2]
    consistent = sum(1 for d in deltas if abs(d - median) <= 2.0)
    if consistent * 2 < len(deltas):
        return None
    return median


def shift_lines(lines: list[dict[str, Any]], offset: float) -> list[dict[str, Any]]:
    if abs(offset) < 1e-4:
        return lines
    out: list[dict[str, Any]] = []
    for l in lines:
        nl = dict(l)
        ns = max(0.0, float(l["start"]) + offset)
        nl["start"] = round(ns, 3)
        if l.get("end"):
            nl["end"] = round(max(ns, float(l["end"]) + offset), 3)
        if l.get("words"):
            nw_list = []
            for w in l["words"]:
                nw = dict(w)
                ws = max(0.0, float(w["start"]) + offset)
                nw["start"] = round(ws, 3)
                if w.get("end"):
                    nw["end"] = round(max(ws, float(w["end"]) + offset), 3)
                nw_list.append(nw)
            nl["words"] = nw_list
        out.append(nl)
    return out


def _fetch_sponsorblock_offtopic(video_id: str) -> list[tuple[float, float]]:
    if not video_id:
        return []
    try:
        status, items = http_json(
            f"{SPONSORBLOCK_BASE}/api/skipSegments",
            params={"videoID": video_id, "categories": '["music_offtopic"]'},
            headers={"User-Agent": APP_USER_AGENT},
            timeout=3.0,
        )
    except Exception:
        return []
    if status != 200 or not isinstance(items, list):
        return []
    segs: list[tuple[float, float]] = []
    for it in items:
        seg = it.get("segment")
        if isinstance(seg, list) and len(seg) >= 2 and float(seg[1]) > float(seg[0]):
            segs.append((float(seg[0]), float(seg[1])))
    if len(segs) <= 1:
        return segs
    segs.sort()
    merged: list[tuple[float, float]] = [segs[0]]
    for s, e in segs[1:]:
        ls, le = merged[-1]
        if s <= le:
            merged[-1] = (ls, max(le, e))
        else:
            merged.append((s, e))
    return merged


def apply_mid_song_breaks(lines: list[dict[str, Any]], segments: list[tuple[float, float]]) -> list[dict[str, Any]]:
    if not lines or not segments:
        return lines
    out = []
    for l in lines:
        nl = dict(l)
        if l.get("words"):
            nl["words"] = [dict(w) for w in l["words"]]
        out.append(nl)

    for seg_start, seg_end in segments:
        dur = seg_end - seg_start
        if dur <= 0:
            continue
        for l in out:
            ls = float(l["start"])
            le = float(l.get("end") or 0)
            if ls >= seg_start:
                l["start"] = round(ls + dur, 3)
                if le > 0:
                    l["end"] = round(le + dur, 3)
                for w in l.get("words") or []:
                    w["start"] = round(float(w["start"]) + dur, 3)
                    if w.get("end"):
                        w["end"] = round(float(w["end"]) + dur, 3)
            elif le > seg_start:
                l["end"] = round(le + dur, 3)
                for w in l.get("words") or []:
                    ws = float(w["start"])
                    we = float(w.get("end") or 0)
                    if ws >= seg_start:
                        w["start"] = round(ws + dur, 3)
                        if we > 0:
                            w["end"] = round(we + dur, 3)
                    elif we > seg_start:
                        w["end"] = round(we + dur, 3)
    return out


def _fetch_netease(query: str) -> list[dict[str, Any]]:
    try:
        status, data = http_json(
            f"{NETEASE_BASE}/api/search/get/web",
            params={"s": query, "type": "1", "limit": "1"},
            timeout=6.0,
        )
        if status != 200 or not isinstance(data, dict):
            return []
        songs = ((data.get("result") or {}).get("songs")) or []
        if not songs:
            return []
        song_id = songs[0].get("id")
        if not song_id:
            return []
        status2, data2 = http_json(
            f"{NETEASE_BASE}/api/song/lyric",
            params={"id": str(song_id), "lv": "1"},
            timeout=6.0,
        )
        if status2 != 200 or not isinstance(data2, dict):
            return []
        lrc = ((data2.get("lrc") or {}).get("lyric")) or ""
        return parse_lrc(lrc)
    except Exception:
        return []


class LyricsEngine:
    def __init__(self, max_cache: int = 64, max_disk_cache: int = 200) -> None:
        self._lock = threading.Lock()
        self._cache: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self._max_cache = max_cache
        self._max_disk_cache = max_disk_cache
        self._disk_dir = cache_dir() / "lyrics"
        self._disk_dir.mkdir(parents=True, exist_ok=True)
        self._pool = ThreadPoolExecutor(max_workers=6)

    def _disk_path(self, cache_key: str) -> Path:
        h = hashlib.sha1(cache_key.encode("utf-8")).hexdigest()[:20]
        return self._disk_dir / f"{h}.json"

    def _read_disk_cache(self, cache_key: str) -> list[dict[str, Any]] | None:
        p = self._disk_path(cache_key)
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text("utf-8"))
            if isinstance(data, list) and data:
                os.utime(p, None)
                return data
        except Exception:
            pass
        return None

    def _write_disk_cache(self, cache_key: str, lines: list[dict[str, Any]]) -> None:
        if not lines:
            return
        try:
            p = self._disk_path(cache_key)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(lines, separators=(",", ":")), encoding="utf-8")
            tmp.replace(p)
            files = [f for f in self._disk_dir.iterdir() if f.is_file() and f.suffix == ".json"]
            if len(files) > self._max_disk_cache:
                files.sort(key=lambda f: f.stat().st_mtime)
                for victim in files[: len(files) - self._max_disk_cache]:
                    try:
                        victim.unlink()
                    except OSError:
                        pass
        except Exception:
            pass

    def prefetch(self, artist: str, title: str, track_path: str = "", duration: float = 0.0) -> None:
        cache_key = track_path or f"{artist}|{title}|{int(duration)}"
        with self._lock:
            if cache_key in self._cache:
                return
        if self._disk_path(cache_key).exists():
            return

        def _worker() -> None:
            try:
                self.lookup(artist, title, track_path, duration, force=False)
            except Exception:
                pass

        self._pool.submit(_worker)

    def lookup(
        self,
        artist: str,
        title: str,
        track_path: str = "",
        duration: float = 0.0,
        force: bool = False,
    ) -> list[dict[str, Any]]:
        cache_key = track_path or f"{artist}|{title}|{int(duration)}"
        if not force:
            with self._lock:
                if cache_key in self._cache:
                    self._cache.move_to_end(cache_key)
                    return self._cache[cache_key]
            disk_hit = self._read_disk_cache(cache_key)
            if disk_hit is not None:
                with self._lock:
                    self._cache[cache_key] = disk_hit
                    self._cache.move_to_end(cache_key)
                return disk_hit

        lines = self._fetch(artist, title, track_path, duration)
        with self._lock:
            self._cache[cache_key] = lines
            self._cache.move_to_end(cache_key)
            while len(self._cache) > self._max_cache:
                self._cache.popitem(last=False)
        if lines:
            self._write_disk_cache(cache_key, lines)
        return lines

    def _fetch(self, artist: str, title: str, track_path: str, duration: float) -> list[dict[str, Any]]:
        raw_title = (title or "").strip()
        raw_artist = (artist or "").strip()
        if not raw_artist and not raw_title:
            return []

        if " - " in title:
            a, t = title.split(" - ", 1)
            ca, ct = clean_query(a), clean_query(t)
            if ca and ct:
                artist, title = ca, ct

        clean_artist = clean_query(artist)
        clean_title = clean_query(title)
        query = f"{clean_artist} {clean_title}".strip() or f"{raw_artist} {raw_title}".strip()
        want_tags = extract_version_tags(raw_title)
        tempo_altered = bool(want_tags & {"slowed", "sped up", "nightcore"})
        vid = extract_youtube_video_id(track_path)

        # Fire LyricsPlus, LRCLIB, and SponsorBlock in parallel so uncached
        # tracks resolve in max(t) instead of sum(t).
        lp_fut = self._pool.submit(_fetch_lyricsplus, raw_title, clean_artist, clean_title, duration)
        lrc_fut = self._pool.submit(_search_lrclib, query)
        sb_fut = self._pool.submit(_fetch_sponsorblock_offtopic, vid) if vid else None

        plain_fallback: list[dict[str, Any]] = []

        # 1. LyricsPlus (Apple Music / Musixmatch word-synced)
        lp_lines, master_dur = lp_fut.result()
        if lp_lines and master_dur < 0:
            plain_fallback = lp_lines
            lp_lines = []
        if lp_lines:
            dur_diff = abs(duration - master_dur) if (duration > 0 and master_dur > 0) else 0.0
            if tempo_altered and dur_diff >= 4.0:
                lp_lines = []
            elif dur_diff >= 4.0:
                intro_applied = False
                lrc_results = lrc_fut.result()
                exact = [
                    r for r in lrc_results
                    if float(r.get("duration") or 0) > 0 and abs(float(r["duration"]) - duration) <= 4.0
                ]
                if exact:
                    ref_lines = _select_best_lrclib(
                        exact, raw_title, clean_artist, clean_title, duration, force_intro_hint=True
                    )
                    if ref_lines:
                        offset = compute_alignment_offset(lp_lines, ref_lines)
                        if offset is not None and 1.5 <= abs(offset) <= dur_diff + 8.0:
                            lp_lines = shift_lines(lp_lines, offset)
                            intro_applied = True

                if sb_fut is not None and duration > master_dur + 3.0:
                    segs = sb_fut.result()
                    mid_breaks: list[tuple[float, float]] = []
                    for s, e in segs:
                        seg_dur = e - s
                        if not intro_applied and s <= 2.5 and 4.0 <= seg_dur <= dur_diff + 8.0:
                            lp_lines = shift_lines(lp_lines, seg_dur)
                            intro_applied = True
                            continue
                        if s >= 8.0 and e <= duration - 6.0 and seg_dur >= 2.0:
                            mid_breaks.append((s, e))
                    if mid_breaks:
                        lp_lines = apply_mid_song_breaks(lp_lines, mid_breaks)

            if lp_lines:
                return lp_lines

        # 2. LRCLIB fallback (already fetched in parallel!)
        lrc_results = lrc_fut.result()
        if lrc_results:
            picked = _select_best_lrclib(lrc_results, raw_title, clean_artist, clean_title, duration)
            if picked:
                if _has_synced_timestamps(picked):
                    return picked
                if not plain_fallback:
                    plain_fallback = picked

        # 3. NetEase fallback
        ncm = _fetch_netease(query)
        if ncm and _has_synced_timestamps(ncm):
            return ncm
        return ncm or plain_fallback
