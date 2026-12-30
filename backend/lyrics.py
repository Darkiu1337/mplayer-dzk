"""Studio-grade word/line-synced lyrics fetcher with Official Music Video alignment.

Lookup order:
1. LyricsPlus (Apple Music / Musixmatch word-level syllabus & exact line end).
   - Smart query cleaning preserves real subtitles like "(go to bed with me?)".
   - Multi-artist & music-video duration fallbacks recover Apple word-sync hits.
   - If the playing YouTube video duration differs from the studio master by >= 4s:
     a. Align video intro offset monotonically against LRCLIB's exact-duration match.
     b. Align non-music video intros (fallback) and mid-song skits via SponsorBlock
        `music_offtopic` segments.
     c. If alignment fails and LRCLIB has an exact-duration synced match, prefer LRCLIB
        instead of returning wildly drifted timestamps.
2. LRCLIB duration + version-tag scored search fallback (with [offset:] & enhanced LRC).
3. NetEase Cloud Music fallback.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import threading
import time
import unicodedata
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from net import APP_USER_AGENT, cache_dir, http_json

LYRICSPLUS_BASE = "https://lyricsplus.binimum.org"
LRCLIB_BASE = "https://lrclib.net"
DEEZER_BASE = "https://api.deezer.com"
SPONSORBLOCK_BASE = "https://sponsor.ajay.app"
NETEASE_BASE = "https://music.163.com"
YTM_ANDROID_CTX = {
    "client": {
        "clientName": "ANDROID_MUSIC",
        "clientVersion": "7.29.52",
        "hl": "en",
        "gl": "US",
    }
}
_INSTRUMENTAL_CHAR_RE = re.compile(r"^[\s♪♫🎵🎶.…•\-—–~*]+$")

# Aggressive strip (used for normalized comparisons and fallback queries).
NOISE_RE = re.compile(
    r"(?i)(?:"
    r"\[.*?\]"
    r"|\(.*?\)"
    r"|\s*-\s*(?:official|lyric|audio|video).*"
    r"|\s+official(?:\s+music)?\s+(?:video|audio).*"
    r"|\s+lyrics?\s+video.*"
    r")"
)

# Smart strip: only strips bracketed/parenthesized metadata noise, keeping real subtitles.
NOISE_PAREN_CONTENT = (
    r"(?:official|lyric|lyrics|audio|video|music\s+video|mv|visualizer|visualiser"
    r"|hd|4k|hq|explicit|clean|remaster(?:ed)?|mono|stereo|radio\s+edit"
    r"|feat\.?|ft\.?|featuring|prod\.?|vevo|topic|bonus\s+track)"
)
SMART_NOISE_RE = re.compile(
    rf"(?i)(?:"
    rf"\s*[\[(]\s*with\s+[^)\]]+[\])]"
    rf"|\s*[\[(][^)\]]*\b{NOISE_PAREN_CONTENT}\b[^)\]]*[\])]"
    rf"|\s*-\s*(?:official|lyric|audio|video).*"
    rf"|\s+official(?:\s+music)?\s+(?:video|audio).*"
    rf"|\s+lyrics?\s+video.*"
    rf")"
)

VIDEO_TAG_RE = re.compile(r"(?i)\b(?:official\s+(?:music\s+)?video|music\s+video|official\s+mv|mv)\b")
VERSION_TAG_RE = re.compile(
    r"(?i)\b(live|remix|acoustic|slowed|sped\s*up|nightcore|radio\s*edit|extended|instrumental|karaoke)\b"
)
UNWANTED_VARIANT_TAGS = frozenset(
    {"instrumental", "karaoke", "live", "acoustic", "slowed", "sped up", "nightcore"}
)
FEAT_PAREN_RE = re.compile(
    r"(?i)[\[(]\s*(?:feat\.?|ft\.?|featuring|with)\s+([^)\]]+)[\])]"
)
ARTIST_SPLIT_RE = re.compile(r"(?i)\s*(?:,|&|\band\b|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b|\bx\b|/)\s*")
LRC_TIME_RE = re.compile(r"^\[(\d{2,}):(\d{2})(?:\.(\d{1,3}))?\]")
LRC_OFFSET_RE = re.compile(r"(?i)^\[offset\s*:\s*([+-]?\d+)\]$")
ENHANCED_WORD_RE = re.compile(r"<(\d{2,}):(\d{2})(?:\.(\d{1,3}))?>([^<]+)")
YT_VID_RE = re.compile(r"(?i)(?:youtube\.com/watch\?(?:[^#]*&)?v=|youtu\.be/)([A-Za-z0-9_-]{11})(?:[&#?]|$)")
NETEASE_CREDIT_RE = re.compile(
    r"(?i)^(?:作词|作曲|编曲|制作人|混音|监制|词|曲|演唱|lyricist|composer|arranger|produced\s+by|synced\s+by)\s*[:：]"
)


def _strip_diacritics(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text or "")
        if unicodedata.category(ch) != "Mn"
    )


def _has_latin_letters(text: str) -> bool:
    for ch in _strip_diacritics(text or "").lower():
        if "a" <= ch <= "z":
            return True
    return False


def _format_lp_source(raw_source: str) -> str:
    s = (raw_source or "").strip().lower()
    if "apple" in s:
        return "Apple Music"
    if "musixmatch" in s:
        return "Musixmatch"
    if "spotify" in s:
        return "Spotify"
    return "LyricsPlus"


def smart_clean_query(text: str) -> str:
    return re.sub(r"\s+", " ", SMART_NOISE_RE.sub("", text or "")).strip()


def clean_query(text: str) -> str:
    return re.sub(r"\s+", " ", NOISE_RE.sub("", text or "")).strip()


def primary_artist(artist: str) -> str:
    parts = [p.strip() for p in ARTIST_SPLIT_RE.split(artist or "") if p.strip()]
    return parts[0] if parts else (artist or "").strip()


def normalize_compare(text: str) -> str:
    s = _strip_diacritics(clean_query(text)).lower()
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
    tb = [w for w in nb.split() if len(w) >= 2]
    if not ta or not tb:
        return True
    set_a, set_b = set(ta), set(tb)
    ratio_a = sum(1 for w in ta if w in set_b) / len(ta)
    ratio_b = sum(1 for w in tb if w in set_a) / len(tb)
    return max(ratio_a, ratio_b) >= 0.5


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


def _parse_frac_secs(mins: str, secs: str, frac_s: str | None) -> float:
    frac = int(frac_s) / (10 ** len(frac_s)) if frac_s else 0.0
    return int(mins) * 60.0 + int(secs) + frac


def parse_lrc(raw: str) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    offset_sec = 0.0

    for row in (raw or "").splitlines():
        row = row.strip().lstrip("\ufeff")
        if not row:
            continue
        off_m = LRC_OFFSET_RE.match(row)
        if off_m:
            try:
                # LRC spec: positive [offset:+ms] shifts lyrics earlier -> subtract from timestamp.
                offset_sec = -float(int(off_m.group(1))) / 1000.0
            except ValueError:
                pass
            continue

        times: list[float] = []
        while True:
            m = LRC_TIME_RE.match(row)
            if not m:
                break
            times.append(_parse_frac_secs(m.group(1), m.group(2), m.group(3)))
            row = row[m.end() :].lstrip()
        text = row.strip()
        if not text:
            continue

        # Parse enhanced LRC word tags (<mm:ss.xx>word) if present.
        words: list[dict[str, Any]] = []
        if "<" in text and ENHANCED_WORD_RE.search(text):
            word_matches = list(ENHANCED_WORD_RE.finditer(text))
            plain_parts: list[str] = []
            for idx, wm in enumerate(word_matches):
                ws = max(0.0, _parse_frac_secs(wm.group(1), wm.group(2), wm.group(3)) + offset_sec)
                wtxt = wm.group(4)
                plain_parts.append(wtxt)
                we = ws
                if idx + 1 < len(word_matches):
                    nm = word_matches[idx + 1]
                    we = max(ws, _parse_frac_secs(nm.group(1), nm.group(2), nm.group(3)) + offset_sec)
                w_obj: dict[str, Any] = {"start": round(ws, 3), "text": wtxt}
                if we > ws:
                    w_obj["end"] = round(we, 3)
                words.append(w_obj)
            text = "".join(plain_parts).strip()
            if not text:
                continue

        if times:
            for t in times:
                adj = max(0.0, t + offset_sec)
                item: dict[str, Any] = {"start": round(adj, 3), "text": text}
                if words and len(times) == 1:
                    item["words"] = words
                lines.append(item)
        else:
            if not (text.startswith("[") and text.endswith("]")):
                lines.append({"start": 0.0, "text": text})

    lines.sort(key=lambda item: item["start"])
    return lines


def _is_valid_lyrics(lines: list[dict[str, Any]]) -> bool:
    """Reject empty, instrumental-only, or 1-line placeholder hits (e.g. LRCLIB '.')."""
    if not lines:
        return False
    real = 0
    for l in lines:
        txt = str(l.get("text") or "").strip()
        if not txt or _INSTRUMENTAL_CHAR_RE.match(txt):
            continue
        if any(ch.isalnum() for ch in txt):
            real += 1
            if real >= 2:
                return True
    return False


def _has_synced_timestamps(lines: list[dict[str, Any]]) -> bool:
    if not _is_valid_lyrics(lines):
        return False
    return any(float(l.get("start") or 0) > 0 for l in lines)


def _has_word_timestamps(lines: list[dict[str, Any]]) -> bool:
    return any(bool(l.get("words")) for l in lines)


def _strip_synthetic_touching_ends(lines: list[dict[str, Any]], *, min_ratio: float = 0.60) -> None:
    """Strip synthetic end == next_start timestamps while preserving real vocal ends."""
    if len(lines) < 2:
        return
    with_end = 0
    touching = 0
    for i in range(len(lines) - 1):
        end = float(lines[i].get("end") or 0)
        if end > 0:
            with_end += 1
            nxt = float(lines[i + 1].get("start") or 0)
            if abs(end - nxt) <= 0.08:
                touching += 1
    if with_end >= 2 and (touching / with_end) >= min_ratio:
        for i in range(len(lines)):
            end = float(lines[i].get("end") or 0)
            if end <= 0:
                continue
            if i + 1 < len(lines):
                nxt = float(lines[i + 1].get("start") or 0)
                if abs(end - nxt) <= 0.08:
                    lines[i].pop("end", None)
            else:
                st = float(lines[i].get("start") or 0)
                txt_len = len(str(lines[i].get("text") or ""))
                if (end - st) > max(6.0, txt_len * 0.16):
                    lines[i].pop("end", None)


def _version_tags_conflict(
    raw_title: str,
    candidate_title: str,
    *,
    allow_remix_when_feat_matches: bool = False,
) -> bool:
    """Reject remix/live/acoustic/slowed/etc. mismatches between track and lyrics candidate."""
    want = extract_version_tags(raw_title) - {"video", "radio edit"}
    got = extract_version_tags(candidate_title) - {"video", "radio edit"}
    if allow_remix_when_feat_matches:
        want = want - {"remix"}
        got = got - {"remix"}
    return want != got


def _lookup_deezer_isrc(
    raw_title: str,
    clean_artist: str,
    clean_title: str,
    duration: float,
    featured_artists: list[str] | None = None,
) -> str:
    """Resolve the exact recording ISRC via Deezer's free public search API."""
    feat_list = list(featured_artists or [])
    parts = [p for p in (clean_artist, clean_title, " ".join(feat_list)) if p]
    q = " ".join(parts).strip()
    if not q:
        return ""
    try:
        status, data = http_json(
            f"{DEEZER_BASE}/search",
            params={"q": q, "limit": "8"},
            headers={"User-Agent": APP_USER_AGENT},
            timeout=4.5,
        )
    except Exception:
        return ""
    if status != 200 or not isinstance(data, dict):
        return ""
    items = data.get("data") or []
    if not isinstance(items, list) or not items:
        return ""

    best_id = None
    best_score = -1e9
    for it in items:
        if not isinstance(it, dict):
            continue
        tid = it.get("id")
        if not tid:
            continue
        t_title = str(it.get("title") or "")
        t_artist = str((it.get("artist") or {}).get("name") or "")
        t_album = str((it.get("album") or {}).get("title") or "")
        t_dur = float(it.get("duration") or 0)
        hay = f"{t_title} {t_artist} {t_album}"

        if not tokens_overlap(clean_title, t_title):
            continue
        if _has_unwanted_variant_tag(raw_title, t_title):
            continue

        score = 0.0
        if feat_list:
            matches = sum(1 for fa in feat_list if _text_mentions_artist(hay, fa))
            if matches < len(feat_list):
                continue
            score += 60.0

        if duration > 0 and t_dur > 0:
            diff = abs(t_dur - duration)
            if diff <= 1.5:
                score += 80.0
            elif diff <= 3.0:
                score += 60.0
            elif diff <= 5.0:
                score += 30.0
            else:
                continue

        if clean_artist and tokens_overlap(clean_artist, t_artist):
            score += 20.0
        if score > best_score:
            best_score = score
            best_id = tid

    if not best_id:
        return ""
    try:
        st2, detail = http_json(
            f"{DEEZER_BASE}/track/{best_id}",
            headers={"User-Agent": APP_USER_AGENT},
            timeout=4.5,
        )
    except Exception:
        return ""
    if st2 != 200 or not isinstance(detail, dict):
        return ""
    return str(detail.get("isrc") or "").strip()


def _normalize_plain(text: str) -> str:
    """Lowercase alphanumeric-token normalization WITHOUT stripping parenthetical text."""
    out: list[str] = []
    last_space = True
    for ch in _strip_diacritics(text).lower():
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N"):
            out.append(ch)
            last_space = False
        elif not last_space:
            out.append(" ")
            last_space = True
    return "".join(out).strip()


def extract_featured_artists(raw_title: str) -> list[str]:
    """Extract normalized featured artist names from '(feat. X)' / '(with X)' in a track title."""
    found: list[str] = []
    seen: set[str] = set()
    for m in FEAT_PAREN_RE.finditer(raw_title or ""):
        for part in ARTIST_SPLIT_RE.split(m.group(1)):
            norm = _normalize_plain(part)
            if len(norm) >= 2 and norm not in seen:
                seen.add(norm)
                found.append(norm)
    return found


def _text_mentions_artist(haystack: str, artist_norm: str) -> bool:
    if not artist_norm:
        return True
    nh = f" {_normalize_plain(haystack)} "
    return f" {artist_norm} " in nh


def _has_unwanted_variant_tag(raw_title: str, candidate_title: str) -> bool:
    want = extract_version_tags(raw_title)
    got = extract_version_tags(candidate_title)
    return bool((got & UNWANTED_VARIANT_TAGS) - want)


def _line_text_matches(na: str, nb: str) -> bool:
    if not na or not nb:
        return False
    if na == nb:
        return True
    if len(na) >= 6 and len(nb) >= 6 and (na.startswith(nb) or nb.startswith(na)):
        return True
    ta = set(w for w in na.split() if len(w) >= 2)
    tb = set(w for w in nb.split() if len(w) >= 2)
    if len(ta) >= 3 and len(tb) >= 3:
        inter = len(ta & tb)
        union = len(ta | tb)
        if union > 0 and (inter / union) >= 0.72:
            return True
    return False


def _lines_similarity_ratio(lines_a: list[dict[str, Any]], lines_b: list[dict[str, Any]]) -> float:
    """Fraction of sampled lines from lines_a that appear monotonically in lines_b."""
    if not lines_a or not lines_b:
        return 0.0
    # Sample evenly across the whole song (up to 24 lines) rather than only the intro.
    n = len(lines_a)
    if n <= 24:
        indices = list(range(n))
    else:
        step = (n - 1) / 23.0
        indices = sorted({int(round(k * step)) for k in range(24)})
    checked = 0
    matched = 0
    cursor = 0
    for idx in indices:
        na = normalize_compare(str(lines_a[idx].get("text") or ""))
        if len(na) < 5:
            continue
        checked += 1
        window_end = min(len(lines_b), cursor + 16)
        for j in range(cursor, window_end):
            nb = normalize_compare(str(lines_b[j].get("text") or ""))
            if len(nb) < 5:
                continue
            if _line_text_matches(na, nb):
                matched += 1
                cursor = j + 1
                break
    return (matched / checked) if checked > 0 else 0.0


def _fetch_lyricsplus(
    raw_title: str,
    clean_artist: str,
    clean_title: str,
    duration: float,
    *,
    album: str = "",
    isrc: str = "",
    featured_artists: list[str] | None = None,
) -> tuple[list[dict[str, Any]], float, dict[str, Any]]:
    if not clean_title:
        return [], 0.0, {}
    params: dict[str, Any] = {
        "title": clean_title,
        "source": "apple,lyricsplus,musixmatch-word,musixmatch,spotify",
    }
    if clean_artist:
        params["artist"] = clean_artist
    if album:
        params["album"] = album
    if duration > 0:
        params["duration"] = str(int(round(duration)))
    if isrc:
        params["isrc"] = isrc
    try:
        status, payload = http_json(f"{LYRICSPLUS_BASE}/v2/lyrics/get", params=params, timeout=6.5)
    except Exception:
        return [], 0.0, {}
    if status != 200 or not isinstance(payload, dict):
        return [], 0.0, {}

    raw_lyrics = payload.get("lyrics") or []
    if not raw_lyrics:
        return [], 0.0, {}

    meta = dict(payload.get("metadata") or {})
    meta_title = str(meta.get("title") or "")
    meta_artist = str(meta.get("artist") or "")
    meta_hay = f"{meta_title} {meta_artist}"
    isrc_matched = bool(isrc and isrc.lower() in str(meta.get("sourceUrl") or "").lower())
    feat_list = list(featured_artists or [])
    feat_ok = bool(feat_list) and all(_text_mentions_artist(meta_hay, fa) for fa in feat_list)
    if meta_title:
        if _has_latin_letters(meta_title) or not isrc:
            if not tokens_overlap(clean_title, meta_title):
                return [], 0.0, {}
        if _version_tags_conflict(
            raw_title,
            meta_title,
            allow_remix_when_feat_matches=feat_ok,
        ):
            return [], 0.0, {}
    if clean_artist and meta_artist and not tokens_overlap(clean_artist, meta_artist):
        localized_isrc_ok = isrc_matched or (
            bool(isrc)
            and not _has_latin_letters(meta_artist)
            and (not meta_title or tokens_overlap(clean_title, meta_title))
        )
        if not localized_isrc_ok:
            return [], 0.0, {}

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
                if s.get("isBackground"):
                    w_obj["bg"] = True
                words.append(w_obj)
            if words:
                # Apple Music TTML often joins a leading background vocal directly onto the
                # next lead word without a space, e.g. "(Do I wanna know?)If ". Normalize both
                # the word token and line text so display and pixel-sweep widths match cleanly.
                for wi in range(len(words) - 1):
                    cur_t = words[wi]["text"]
                    nxt_t = words[wi + 1]["text"]
                    if cur_t.endswith(")") and nxt_t and not nxt_t[0].isspace() and nxt_t[0].isalnum():
                        words[wi]["text"] = cur_t + " "
                if ")" in text:
                    text = re.sub(r"\)(?=[A-Za-z0-9\u00C0-\u024F])", ") ", text)
                    item["text"] = text
                item["words"] = words
        lines.append(item)

    lines.sort(key=lambda item: item["start"])
    meta["_source_label"] = _format_lp_source(str(meta.get("source") or ""))

    if not _is_valid_lyrics(lines):
        return [], 0.0, {}

    if lp_type in ("none", "static") or not _has_synced_timestamps(lines):
        return lines, -1.0, meta

    master_dur = parse_total_duration(str(meta.get("totalDuration") or ""))
    last_lyric_end = max((float(l.get("end") or l.get("start") or 0) for l in lines), default=0.0)
    if master_dur > 0 and last_lyric_end > 0 and abs(master_dur - last_lyric_end) <= 0.5:
        meta["_total_dur_is_lyric_end"] = True

    has_element_key = any(
        bool(str(((e.get("element") or {}).get("key")) or "").strip())
        for e in raw_lyrics
        if isinstance(e, dict)
    )
    if not _has_word_timestamps(lines) and len(lines) >= 2:
        _strip_synthetic_touching_ends(lines, min_ratio=0.60 if has_element_key else 0.45)
    return lines, master_dur, meta


def _get_lrclib_exact(
    artist: str,
    title: str,
    album: str,
    duration: float,
) -> dict[str, Any] | None:
    if not artist or not title or duration <= 0:
        return None
    params: dict[str, Any] = {
        "artist_name": artist,
        "track_name": title,
        "duration": str(int(round(duration))),
    }
    if album:
        params["album_name"] = album
    try:
        status, data = http_json(
            f"{LRCLIB_BASE}/api/get",
            params=params,
            headers={"User-Agent": APP_USER_AGENT},
            timeout=4.5,
        )
    except Exception:
        return None
    if status != 200 or not isinstance(data, dict):
        return None
    return data


def _search_lrclib(query: str) -> list[dict[str, Any]]:
    if not query:
        return []
    try:
        status, data = http_json(
            f"{LRCLIB_BASE}/api/search",
            params={"q": query},
            headers={"User-Agent": APP_USER_AGENT},
            timeout=4.5,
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
    featured_artists: list[str] | None = None,
) -> tuple[list[dict[str, Any]], float]:
    want_tags = extract_version_tags(raw_title)
    want_video = "video" in want_tags
    feat_list = list(featured_artists or [])
    raw_title_l = raw_title.lower().strip()
    clean_title_l = clean_title.lower().strip()
    clean_artist_l = clean_artist.lower().strip()

    synced: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    min_dur = math.inf
    prim_artist_l = primary_artist(clean_artist)
    for r in results:
        if not isinstance(r, dict):
            continue
        r_track = str(r.get("trackName") or "")
        r_artist = str(r.get("artistName") or "")
        dur = float(r.get("duration") or 0)
        if clean_title and not tokens_overlap(clean_title, r_track):
            continue
        if clean_artist and not (
            tokens_overlap(clean_artist, f"{r_artist} {r_track}")
            or (prim_artist_l and tokens_overlap(prim_artist_l, r_artist))
        ):
            continue
        if _has_unwanted_variant_tag(raw_title, r_track):
            continue
        if target_dur > 0 and dur > 0:
            if not want_video and abs(dur - target_dur) > max(25.0, target_dur * 0.25):
                continue
            if want_video and dur > target_dur + 20.0:
                continue
        raw_synced = str(r.get("syncedLyrics") or "").strip()
        if not raw_synced:
            continue
        parsed = parse_lrc(raw_synced)
        if not _has_synced_timestamps(parsed):
            continue
        if 0 < dur < min_dur:
            min_dur = dur
        synced.append((r, parsed))

    if synced:
        likely_intro = force_intro_hint or (
            want_video and target_dur > 0 and min_dur < math.inf and (target_dur - min_dur) >= 8.0
        )
        best_lines: list[dict[str, Any]] = []
        best_dur = 0.0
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
            r_album = str(r.get("albumName") or "")
            cand_meta = f"{r_track} {r_artist} {r_album}"
            cand_tags = extract_version_tags(r_track)

            feat_matches = 0
            if feat_list:
                feat_matches = sum(1 for fa in feat_list if _text_mentions_artist(cand_meta, fa))
                if feat_matches == len(feat_list):
                    score += 65
                elif feat_matches > 0:
                    score += 35 * (feat_matches / len(feat_list))
                else:
                    score -= 40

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
                    if tag in UNWANTED_VARIANT_TAGS:
                        # Strongly reject instrumental/karaoke/live/slowed/etc. when not requested.
                        score -= 120
                    elif tag == "remix" and feat_matches > 0:
                        # YT Music often names official feature versions "Song (feat. X)"
                        # while LRCLIB names the same track "Song (Remix) (feat. X)".
                        continue
                    else:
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
            if _has_word_timestamps(lines):
                score += 12

            if score > best_score:
                best_score = score
                best_lines = lines
                best_dur = dur
        if best_score >= -15.0 and best_lines:
            return best_lines, best_dur

    for r in results:
        if not isinstance(r, dict):
            continue
        r_track = str(r.get("trackName") or "")
        r_artist = str(r.get("artistName") or "")
        if clean_title and not tokens_overlap(clean_title, r_track):
            continue
        if clean_artist and not (
            tokens_overlap(clean_artist, f"{r_artist} {r_track}")
            or (prim_artist_l and tokens_overlap(prim_artist_l, r_artist))
        ):
            continue
        if _has_unwanted_variant_tag(raw_title, r_track):
            continue
        plain = str(r.get("plainLyrics") or "").strip()
        if plain:
            plain_lines = [{"start": 0.0, "text": row.strip()} for row in plain.splitlines() if row.strip()]
            if _is_valid_lyrics(plain_lines):
                return plain_lines, 0.0
    return [], 0.0


def analyze_alignment(
    source_lines: list[dict[str, Any]], ref_lines: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Whole-song monotonic alignment analysis between source_lines and ref_lines.

    Returns a dict with:
      - median: float (ref_start - source_start)
      - mad: float (median absolute deviation of deltas)
      - tight_ratio: float (fraction within +/-0.45s of median)
      - loose_ratio: float (fraction within +/-1.20s of median)
      - drift_slope: float (late-song median delta minus early-song median delta)
      - matches: int
      - pairs: list[tuple[float, float, float]]  # (src_start, ref_start, delta)
    or None if too few reliable line matches were found.
    """
    if not source_lines or not ref_lines:
        return None

    norm_src = [normalize_compare(str(l.get("text") or "")) for l in source_lines]
    norm_ref = [normalize_compare(str(l.get("text") or "")) for l in ref_lines]

    # Count occurrences so we prefer distinctive (non-chorus-spam) lines first.
    src_freq: dict[str, int] = {}
    for t in norm_src:
        if len(t) >= 5:
            src_freq[t] = src_freq.get(t, 0) + 1
    ref_freq: dict[str, int] = {}
    for t in norm_ref:
        if len(t) >= 5:
            ref_freq[t] = ref_freq.get(t, 0) + 1

    def _collect_pairs(distinctive_only: bool) -> list[tuple[float, float, float]]:
        pairs: list[tuple[float, float, float]] = []
        ref_cursor = 0
        for i, na in enumerate(norm_src):
            if len(na) < (10 if distinctive_only else 5):
                continue
            if distinctive_only and src_freq.get(na, 0) > 2:
                continue
            if ref_cursor >= len(norm_ref):
                break
            # Allow larger search window at the very first match (e.g. intro vocal chops / skits)
            # and a tighter local window once locked into the song.
            window = 18 if not pairs else 12
            window_end = min(len(norm_ref), ref_cursor + window)
            for j in range(ref_cursor, window_end):
                nb = norm_ref[j]
                if len(nb) < 5:
                    continue
                if distinctive_only and ref_freq.get(nb, 0) > 2:
                    continue
                if _line_text_matches(na, nb):
                    st = float(source_lines[i]["start"])
                    rt = float(ref_lines[j]["start"])
                    pairs.append((st, rt, rt - st))
                    ref_cursor = j + 1
                    break
        return pairs

    pairs = _collect_pairs(distinctive_only=True)
    if len(pairs) < 5:
        all_pairs = _collect_pairs(distinctive_only=False)
        if len(all_pairs) > len(pairs):
            pairs = all_pairs

    min_matches = 3 if len(source_lines) >= 6 else (2 if len(source_lines) >= 2 else 1)
    if len(pairs) < min_matches:
        return None

    deltas = sorted(p[2] for p in pairs)
    mid = len(deltas) // 2
    median = deltas[mid] if len(deltas) % 2 == 1 else (deltas[mid - 1] + deltas[mid]) * 0.5
    abs_devs = sorted(abs(d - median) for d in deltas)
    mad_mid = len(abs_devs) // 2
    mad = abs_devs[mad_mid] if len(abs_devs) % 2 == 1 else (abs_devs[mad_mid - 1] + abs_devs[mad_mid]) * 0.5

    tight_ratio = sum(1 for d in deltas if abs(d - median) <= 0.45) / len(deltas)
    loose_ratio = sum(1 for d in deltas if abs(d - median) <= 1.20) / len(deltas)

    # Measure early-vs-late drift across the timeline to catch tempo/cut mismatches.
    drift_slope = 0.0
    if len(pairs) >= 6:
        k = max(2, len(pairs) // 3)
        early = sorted(p[2] for p in pairs[:k])
        late = sorted(p[2] for p in pairs[-k:])
        early_med = early[len(early) // 2]
        late_med = late[len(late) // 2]
        drift_slope = late_med - early_med

    return {
        "median": median,
        "mad": mad,
        "tight_ratio": tight_ratio,
        "loose_ratio": loose_ratio,
        "drift_slope": drift_slope,
        "matches": len(pairs),
        "pairs": pairs,
    }


def compute_alignment_offset(apple_lines: list[dict[str, Any]], ref_lines: list[dict[str, Any]]) -> float | None:
    """Return a clean constant offset (ref - apple) only when deltas are tightly clustered."""
    stats = analyze_alignment(apple_lines, ref_lines)
    if stats is None:
        return None
    if stats["loose_ratio"] < 0.60:
        return None
    if stats["mad"] > 0.65 and stats["tight_ratio"] < 0.55:
        return None
    return float(stats["median"])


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


def _fetch_ytmusic_timed(video_id: str) -> tuple[list[dict[str, Any]], str]:
    """Fetch exact videoId-locked synced lyrics via YouTube Music ANDROID_MUSIC Innertube."""
    if not video_id:
        return [], ""
    try:
        st_n, dn = http_json(
            "https://music.youtube.com/youtubei/v1/next?prettyPrint=false",
            json_body={"context": YTM_ANDROID_CTX, "videoId": video_id},
            timeout=5.0,
        )
    except Exception:
        return [], ""
    if st_n != 200 or not isinstance(dn, dict):
        return [], ""

    browse_id = ""

    def _find_browse_id(obj: Any) -> None:
        nonlocal browse_id
        if browse_id:
            return
        if isinstance(obj, dict):
            be = obj.get("browseEndpoint")
            if isinstance(be, dict):
                bid = str(be.get("browseId") or "")
                if bid.startswith("MPLYt_"):
                    browse_id = bid
                    return
            for v in obj.values():
                _find_browse_id(v)
        elif isinstance(obj, list):
            for v in obj:
                _find_browse_id(v)

    _find_browse_id(dn)
    if not browse_id:
        return [], ""

    try:
        st_b, db = http_json(
            "https://music.youtube.com/youtubei/v1/browse?prettyPrint=false",
            json_body={"context": YTM_ANDROID_CTX, "browseId": browse_id},
            timeout=5.5,
        )
    except Exception:
        return [], ""
    if st_b != 200 or not isinstance(db, dict):
        return [], ""

    timed_data: list[dict[str, Any]] = []
    source_msg = ""

    def _find_timed(obj: Any) -> None:
        nonlocal source_msg
        if isinstance(obj, dict):
            td = obj.get("timedLyricsData")
            if isinstance(td, list):
                timed_data.extend(x for x in td if isinstance(x, dict))
            sm = obj.get("sourceMessage")
            if isinstance(sm, str) and not source_msg:
                source_msg = sm
            for v in obj.values():
                _find_timed(v)
        elif isinstance(obj, list):
            for v in obj:
                _find_timed(v)

    _find_timed(db)
    if not timed_data:
        return [], ""

    clean_src = re.sub(r"(?i)^\s*source\s*:\s*", "", source_msg or "").strip()
    source_label = f"YouTube Music · {clean_src}" if clean_src else "YouTube Music"

    raw_entries: list[tuple[float, float, str, bool]] = []
    for entry in timed_data:
        text = str(entry.get("lyricLine") or "").strip()
        cr = entry.get("cueRange") or {}
        if not isinstance(cr, dict):
            continue
        start = max(0.0, float(cr.get("startTimeMilliseconds") or 0) / 1000.0)
        end = max(0.0, float(cr.get("endTimeMilliseconds") or 0) / 1000.0)
        is_marker = (not text) or bool(_INSTRUMENTAL_CHAR_RE.match(text))
        raw_entries.append((start, end, text, is_marker))

    raw_entries.sort(key=lambda r: r[0])

    # Precompute the start of the next real vocal line for each raw index.
    next_real_starts: list[float] = [0.0] * len(raw_entries)
    last_seen_real = 0.0
    for idx in range(len(raw_entries) - 1, -1, -1):
        next_real_starts[idx] = last_seen_real
        if not raw_entries[idx][3]:
            last_seen_real = raw_entries[idx][0]

    lines: list[dict[str, Any]] = []
    for idx, (start, end, text, is_marker) in enumerate(raw_entries):
        if is_marker:
            continue
        next_real_start = next_real_starts[idx]
        next_is_marker = (idx + 1 < len(raw_entries)) and raw_entries[idx + 1][3]
        item: dict[str, Any] = {"start": round(start, 3), "text": text}
        if end > start:
            # Keep real vocal end times (e.g. LyricFind gaps or lines right before a '♪' break);
            # synthetic touching ends (Musixmatch end == next_start) are stripped below.
            if next_is_marker:
                marker_start = raw_entries[idx + 1][0]
                eff_end = min(end, marker_start) if marker_start > start else end
                if (eff_end - start) > max(6.0, len(text) * 0.16):
                    eff_end = min(eff_end, start + max(3.0, len(text) * 0.12))
                item["end"] = round(eff_end, 3)
            elif (idx + 1 >= len(raw_entries)) or (next_real_start > 0 and (next_real_start - end) > 0.12):
                eff_end = end
                if (eff_end - start) > max(6.0, len(text) * 0.16):
                    eff_end = min(eff_end, start + max(3.0, len(text) * 0.12))
                item["end"] = round(eff_end, 3)
            else:
                item["end"] = round(end, 3)
        lines.append(item)

    lines.sort(key=lambda item: item["start"])
    _strip_synthetic_touching_ends(lines, min_ratio=0.55)
    if not _has_synced_timestamps(lines):
        return [], ""
    return lines, source_label


def _fetch_netease(
    query: str,
    raw_title: str = "",
    clean_artist: str = "",
    clean_title: str = "",
    duration: float = 0.0,
) -> list[dict[str, Any]]:
    if not query:
        return []
    try:
        status, data = http_json(
            f"{NETEASE_BASE}/api/search/get/web",
            params={"s": query, "type": "1", "limit": "5"},
            timeout=5.5,
        )
        if status != 200 or not isinstance(data, dict):
            return []
        res = data.get("result")
        songs = res.get("songs") if isinstance(res, dict) else []
        if not isinstance(songs, list) or not songs:
            return []

        prim_artist = primary_artist(clean_artist)
        song_id = None
        for s in songs:
            if not isinstance(s, dict):
                continue
            sid = s.get("id")
            if not sid:
                continue
            s_name = str(s.get("name") or "")
            s_artists = " ".join(
                str(a.get("name") or "")
                for a in (s.get("artists") or [])
                if isinstance(a, dict)
            )
            s_dur_s = float(s.get("duration") or 0) / 1000.0
            if clean_title and not tokens_overlap(clean_title, s_name):
                continue
            if raw_title and (
                _version_tags_conflict(raw_title, s_name)
                or _has_unwanted_variant_tag(raw_title, s_name)
            ):
                continue
            if clean_artist and not (
                tokens_overlap(clean_artist, s_artists)
                or (prim_artist and tokens_overlap(prim_artist, s_artists))
            ):
                continue
            if duration > 0 and s_dur_s > 0 and abs(s_dur_s - duration) > 12.0:
                continue
            song_id = sid
            break

        if not song_id:
            return []
        status2, data2 = http_json(
            f"{NETEASE_BASE}/api/song/lyric",
            params={"id": str(song_id), "lv": "1"},
            timeout=5.5,
        )
        if status2 != 200 or not isinstance(data2, dict):
            return []
        lrc = ((data2.get("lrc") or {}).get("lyric")) or ""
        parsed = parse_lrc(lrc)
        while parsed and NETEASE_CREDIT_RE.match(str(parsed[0].get("text") or "").strip()):
            parsed.pop(0)
        return parsed if _is_valid_lyrics(parsed) else []
    except Exception:
        return []


class LyricsEngine:
    def __init__(self, max_cache: int = 64, max_disk_cache: int = 200) -> None:
        self._lock = threading.Lock()
        # key -> (lines, source_label, cached_at_monotonic)
        self._cache: OrderedDict[str, tuple[list[dict[str, Any]], str, float]] = OrderedDict()
        self._inflight: dict[str, threading.Event] = {}
        self._max_cache = max_cache
        self._max_disk_cache = max_disk_cache
        self._neg_ttl = 60.0
        base_cache = cache_dir()
        for old_name in ("lyrics", "lyrics_v2", "lyrics_v3", "lyrics_v4", "lyrics_v5", "lyrics_v6", "lyrics_v7"):
            old_dir = base_cache / old_name
            if old_dir.exists():
                try:
                    shutil.rmtree(old_dir, ignore_errors=True)
                except Exception:
                    pass
        self._disk_dir = base_cache / "lyrics_v8"
        self._disk_dir.mkdir(parents=True, exist_ok=True)
        self._pool = ThreadPoolExecutor(max_workers=10, thread_name_prefix="lyrics")

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _disk_path(self, cache_key: str) -> Path:
        h = hashlib.sha1(cache_key.encode("utf-8")).hexdigest()[:20]
        return self._disk_dir / f"{h}.json"

    def _read_disk_cache(self, cache_key: str) -> tuple[list[dict[str, Any]], str] | None:
        p = self._disk_path(cache_key)
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text("utf-8"))
            if isinstance(data, dict):
                lines = data.get("lines")
                src = str(data.get("source") or "")
                if isinstance(lines, list) and lines:
                    os.utime(p, None)
                    return lines, src
            elif isinstance(data, list) and data:
                os.utime(p, None)
                return data, ""
        except Exception:
            pass
        return None

    def _write_disk_cache(self, cache_key: str, lines: list[dict[str, Any]], source: str = "") -> None:
        if not lines:
            return
        try:
            p = self._disk_path(cache_key)
            tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            payload = {"source": source, "lines": lines}
            tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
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

    def _get_mem_cache(self, cache_key: str) -> tuple[list[dict[str, Any]], str] | None:
        now = time.monotonic()
        with self._lock:
            entry = self._cache.get(cache_key)
            if entry is None:
                return None
            lines, source, at = entry
            if not lines and (now - at) > self._neg_ttl:
                self._cache.pop(cache_key, None)
                return None
            self._cache.move_to_end(cache_key)
            return lines, source

    def prefetch(
        self,
        artist: str,
        title: str,
        track_path: str = "",
        duration: float = 0.0,
        album: str = "",
    ) -> None:
        cache_key = track_path or f"{artist}|{title}|{int(duration)}"
        if self._get_mem_cache(cache_key) is not None:
            return
        if self._disk_path(cache_key).exists():
            return
        with self._lock:
            if cache_key in self._inflight:
                return

        def _worker() -> None:
            try:
                self.lookup_with_meta(artist, title, track_path, duration, album=album, force=False)
            except Exception:
                pass

        try:
            self._pool.submit(_worker)
        except RuntimeError:
            pass

    def lookup(
        self,
        artist: str,
        title: str,
        track_path: str = "",
        duration: float = 0.0,
        force: bool = False,
        album: str = "",
    ) -> list[dict[str, Any]]:
        lines, _source = self.lookup_with_meta(
            artist=artist,
            title=title,
            track_path=track_path,
            duration=duration,
            album=album,
            force=force,
        )
        return lines

    def lookup_with_meta(
        self,
        artist: str,
        title: str,
        track_path: str = "",
        duration: float = 0.0,
        album: str = "",
        force: bool = False,
    ) -> tuple[list[dict[str, Any]], str]:
        cache_key = track_path or f"{artist}|{title}|{int(duration)}"
        if not force:
            mem_hit = self._get_mem_cache(cache_key)
            if mem_hit is not None:
                return mem_hit
            disk_hit = self._read_disk_cache(cache_key)
            if disk_hit is not None:
                with self._lock:
                    self._cache[cache_key] = (disk_hit[0], disk_hit[1], time.monotonic())
                    self._cache.move_to_end(cache_key)
                return disk_hit

        wait_ev: threading.Event | None = None
        if not force:
            with self._lock:
                if cache_key in self._inflight:
                    wait_ev = self._inflight[cache_key]
                else:
                    self._inflight[cache_key] = threading.Event()
        else:
            with self._lock:
                self._inflight[cache_key] = threading.Event()

        if wait_ev is not None:
            wait_ev.wait(timeout=10.0)
            mem_hit = self._get_mem_cache(cache_key)
            if mem_hit is not None:
                return mem_hit
            with self._lock:
                self._inflight[cache_key] = threading.Event()

        try:
            lines, source = self._fetch(artist, title, track_path, duration, album=album)
            # Only cache in RAM and on disk when we have a real duration (or non-YouTube track)
            # so a premature duration=0 lookup doesn't lock in unaligned timestamps.
            can_cache = duration > 0 or not extract_youtube_video_id(track_path)
            if can_cache:
                with self._lock:
                    self._cache[cache_key] = (lines, source, time.monotonic())
                    self._cache.move_to_end(cache_key)
                    while len(self._cache) > self._max_cache:
                        self._cache.popitem(last=False)
                if lines:
                    self._write_disk_cache(cache_key, lines, source)
            return lines, source
        finally:
            with self._lock:
                ev = self._inflight.pop(cache_key, None)
                if ev:
                    ev.set()

    def _fetch(
        self,
        artist: str,
        title: str,
        track_path: str,
        duration: float,
        album: str = "",
    ) -> tuple[list[dict[str, Any]], str]:
        raw_title = (title or "").strip()
        raw_artist = (artist or "").strip()
        if not raw_artist and not raw_title:
            return [], ""

        if " - " in title:
            a, t = title.split(" - ", 1)
            ca, ct = smart_clean_query(a), smart_clean_query(t)
            if ca and ct:
                artist, title = ca, ct

        smart_artist = smart_clean_query(artist)
        smart_title = smart_clean_query(title)
        aggr_artist = clean_query(artist)
        aggr_title = clean_query(title)
        clean_album = smart_clean_query(album)
        prim_artist = primary_artist(smart_artist or aggr_artist)

        query = f"{aggr_artist} {aggr_title}".strip() or f"{raw_artist} {raw_title}".strip()
        want_tags = extract_version_tags(raw_title)
        featured_artists = extract_featured_artists(raw_title)
        feat_query = (
            f"{aggr_artist} {aggr_title} {' '.join(featured_artists)}".strip()
            if featured_artists
            else ""
        )
        tempo_altered = bool(want_tags & {"slowed", "sped up", "nightcore"})
        vid = extract_youtube_video_id(track_path)

        # Fire YouTube Music exact timedLyrics, LyricsPlus, LRCLIB exact + search (+ feat query when applicable), and SponsorBlock in parallel!
        ytm_fut = self._pool.submit(_fetch_ytmusic_timed, vid) if vid else None
        lp_fut = self._pool.submit(
            _fetch_lyricsplus, raw_title, smart_artist, smart_title, duration, album=clean_album
        )
        lrc_exact_fut = (
            self._pool.submit(_get_lrclib_exact, smart_artist or aggr_artist, smart_title or aggr_title, clean_album, duration)
            if duration > 0 and (smart_artist or aggr_artist) and (smart_title or aggr_title)
            else None
        )
        lrc_fut = self._pool.submit(_search_lrclib, query)
        lrc_feat_fut = (
            self._pool.submit(_search_lrclib, feat_query)
            if feat_query and feat_query != query
            else None
        )
        sb_fut = self._pool.submit(_fetch_sponsorblock_offtopic, vid) if vid else None

        ytm_cached: tuple[list[dict[str, Any]], str] | None = None

        def _get_ytm_timed() -> tuple[list[dict[str, Any]], str]:
            nonlocal ytm_cached
            if ytm_cached is None:
                ytm_cached = ytm_fut.result() if ytm_fut is not None else ([], "")
            return ytm_cached

        plain_fallback: list[dict[str, Any]] = []
        plain_source = ""

        # 1. LyricsPlus (Apple Music / Musixmatch word-synced)
        lp_lines, master_dur, lp_meta = lp_fut.result()
        if lp_lines and master_dur < 0:
            plain_fallback = lp_lines
            plain_source = str(lp_meta.get("_source_label") or "LyricsPlus")
            lp_lines = []

        # Retry 1a: If smart_title had extra parentheticals or multi-artist caused a miss/mismatch
        # (e.g., "piri & Tommy Villiers - beachin" returning a remix), try primary artist / clean title.
        if not lp_lines:
            alt_title = aggr_title if (aggr_title and aggr_title != smart_title) else smart_title
            alt_artist = prim_artist if (prim_artist and prim_artist != smart_artist) else smart_artist
            if (alt_title != smart_title) or (alt_artist != smart_artist):
                retry_lines, retry_dur, retry_meta = _fetch_lyricsplus(
                    raw_title, alt_artist, alt_title, duration, album=clean_album
                )
                if retry_lines and retry_dur >= 0:
                    lp_lines, master_dur, lp_meta = retry_lines, retry_dur, retry_meta
                elif retry_lines and not plain_fallback:
                    plain_fallback = retry_lines
                    plain_source = str(retry_meta.get("_source_label") or "LyricsPlus")

        # Retry 1b: Music video word-sync recovery!
        # Only await SponsorBlock if we need word-sync recovery or duration alignment
        # (avoids stalling fast 180ms LyricsPlus studio hits behind slower APIs).
        sb_segs: list[tuple[float, float]] | None = None

        def _get_sb_segs() -> list[tuple[float, float]]:
            nonlocal sb_segs
            if sb_segs is None:
                sb_segs = sb_fut.result() if sb_fut is not None else []
            return sb_segs

        if (not lp_lines or not _has_word_timestamps(lp_lines)) and sb_fut is not None and duration > 0 and not tempo_altered:
            segs = _get_sb_segs()
            offtopic_total = sum(max(0.0, e - s) for s, e in segs)
            if 4.0 <= offtopic_total < duration * 0.6:
                est_studio_dur = max(30.0, duration - offtopic_total)
                mv_lines, mv_dur, mv_meta = _fetch_lyricsplus(
                    raw_title, prim_artist or smart_artist, aggr_title or smart_title, est_studio_dur, album=clean_album
                )
                if mv_lines and mv_dur >= 0 and (_has_word_timestamps(mv_lines) or not lp_lines):
                    lp_lines, master_dur, lp_meta = mv_lines, mv_dur, mv_meta

        # Retry 1c: Deezer ISRC recovery/upgrade when LyricsPlus missed, returned static lyrics,
        # returned a rejected variant, OR only returned line-level lyrics (an exact ISRC frequently
        # unlocks studio Apple Music word-by-word lyrics).
        if (not lp_lines or not _has_word_timestamps(lp_lines)) and not tempo_altered:
            isrc = _lookup_deezer_isrc(
                raw_title,
                smart_artist or aggr_artist,
                smart_title or aggr_title,
                duration,
                featured_artists,
            )
            if not isrc and prim_artist and prim_artist != (smart_artist or aggr_artist):
                isrc = _lookup_deezer_isrc(
                    raw_title,
                    prim_artist,
                    aggr_title or smart_title,
                    duration,
                    featured_artists,
                )
            if isrc:
                isrc_lines, isrc_dur, isrc_meta = _fetch_lyricsplus(
                    raw_title,
                    smart_artist or aggr_artist,
                    smart_title or aggr_title,
                    duration,
                    album=clean_album,
                    isrc=isrc,
                    featured_artists=featured_artists,
                )
                if isrc_lines and isrc_dur >= 0:
                    if not lp_lines or _has_word_timestamps(isrc_lines) or (
                        str(isrc_meta.get("_source_label") or "") == "Apple Music"
                        and str(lp_meta.get("_source_label") or "") != "Apple Music"
                    ):
                        lp_lines, master_dur, lp_meta = isrc_lines, isrc_dur, isrc_meta
                elif isrc_lines and not plain_fallback:
                    plain_fallback = isrc_lines
                    plain_source = str(isrc_meta.get("_source_label") or "LyricsPlus")

        lrc_results: list[dict[str, Any]] | None = None

        def _get_lrc_results() -> list[dict[str, Any]]:
            nonlocal lrc_results
            if lrc_results is None:
                merged: list[dict[str, Any]] = []
                seen_ids: set[Any] = set()
                if lrc_exact_fut is not None:
                    exact_hit = lrc_exact_fut.result()
                    if isinstance(exact_hit, dict):
                        rid = exact_hit.get("id") or (
                            exact_hit.get("trackName"),
                            exact_hit.get("artistName"),
                            exact_hit.get("duration"),
                        )
                        seen_ids.add(rid)
                        merged.append(exact_hit)
                for fut in (lrc_feat_fut, lrc_fut):
                    if fut is None:
                        continue
                    for r in fut.result() or []:
                        if not isinstance(r, dict):
                            continue
                        rid = r.get("id") or (r.get("trackName"), r.get("artistName"), r.get("duration"))
                        if rid in seen_ids:
                            continue
                        seen_ids.add(rid)
                        merged.append(r)
                lrc_results = merged
            return lrc_results

        if lp_lines:
            lp_source = str(lp_meta.get("_source_label") or "LyricsPlus")
            dur_diff = abs(duration - master_dur) if (duration > 0 and master_dur > 0) else 0.0
            master_dur_reliable = (master_dur > 0) and not bool(lp_meta.get("_total_dur_is_lyric_end"))
            lyrics_overflow = duration > 0 and master_dur > duration + 4.0

            # Variant guard: if the track title explicitly lists featured artist(s) (e.g.
            # "Dracula (feat. JENNIE)") and LyricsPlus returned a solo version missing them:
            # 1. Try Deezer ISRC -> LyricsPlus (?isrc=...) to recover official Apple Music
            #    word-by-word lyrics for the exact variant.
            # 2. Otherwise fall back to a matching featured-artist synced LRCLIB track when
            #    duration or lyric content diverges.
            if featured_artists:
                lp_meta_hay = f"{lp_meta.get('title') or ''} {lp_meta.get('artist') or ''}"
                missing_feat = [fa for fa in featured_artists if not _text_mentions_artist(lp_meta_hay, fa)]
                if missing_feat:
                    isrc = _lookup_deezer_isrc(raw_title, smart_artist, smart_title, duration, featured_artists)
                    if isrc:
                        isrc_lines, isrc_dur, isrc_meta = _fetch_lyricsplus(
                            raw_title,
                            smart_artist,
                            smart_title,
                            duration,
                            album=clean_album,
                            isrc=isrc,
                            featured_artists=featured_artists,
                        )
                        isrc_hay = f"{isrc_meta.get('title') or ''} {isrc_meta.get('artist') or ''}"
                        if (
                            isrc_lines
                            and isrc_dur >= 0
                            and all(_text_mentions_artist(isrc_hay, fa) for fa in featured_artists)
                        ):
                            lp_lines, master_dur, lp_meta = isrc_lines, isrc_dur, isrc_meta
                            lp_source = str(isrc_meta.get("_source_label") or "LyricsPlus")
                            dur_diff = abs(duration - master_dur) if (duration > 0 and master_dur > 0) else 0.0
                            master_dur_reliable = (master_dur > 0) and not bool(lp_meta.get("_total_dur_is_lyric_end"))
                            lyrics_overflow = duration > 0 and master_dur > duration + 4.0
                            missing_feat = []

                    if missing_feat:
                        feat_cands = [
                            r for r in _get_lrc_results()
                            if r.get("syncedLyrics")
                            and not _has_unwanted_variant_tag(raw_title, str(r.get("trackName") or ""))
                            and all(
                                _text_mentions_artist(
                                    f"{r.get('trackName') or ''} {r.get('artistName') or ''} {r.get('albumName') or ''}",
                                    fa,
                                )
                                for fa in featured_artists
                            )
                            and (duration <= 0 or (float(r.get("duration") or 0) > 0 and abs(float(r["duration"]) - duration) <= 4.0))
                        ]
                        if feat_cands:
                            feat_lines, _feat_dur = _select_best_lrclib(
                                feat_cands,
                                raw_title,
                                aggr_artist,
                                aggr_title,
                                duration,
                                featured_artists=featured_artists,
                            )
                            if feat_lines and _has_synced_timestamps(feat_lines):
                                if (master_dur_reliable and dur_diff >= 3.0) or _lines_similarity_ratio(lp_lines, feat_lines) < 0.65:
                                    return feat_lines, "LRCLIB"

            def _get_exact_lrc_lines() -> list[dict[str, Any]]:
                if duration <= 0:
                    return []
                exact_cands = [
                    r for r in _get_lrc_results()
                    if float(r.get("duration") or 0) > 0 and abs(float(r["duration"]) - duration) <= 3.5
                ]
                if not exact_cands:
                    return []
                ref_lines, _ref_dur = _select_best_lrclib(
                    exact_cands,
                    raw_title,
                    aggr_artist,
                    aggr_title,
                    duration,
                    featured_artists=featured_artists,
                )
                return ref_lines if _has_synced_timestamps(ref_lines) else []

            # Priority 1: Word-synced LyricsPlus verified & aligned against exact
            # YouTube Music videoId timedLyrics (+ exact-duration LRCLIB consensus).
            if _has_word_timestamps(lp_lines):
                ytm_lines, ytm_src = _get_ytm_timed()
                if ytm_lines and tempo_altered:
                    return ytm_lines, ytm_src
                if ytm_lines and not tempo_altered:
                    sim = _lines_similarity_ratio(lp_lines, ytm_lines)
                    if len(ytm_lines) >= 6 and sim < 0.35:
                        return ytm_lines, ytm_src
                    stats = analyze_alignment(lp_lines, ytm_lines)
                    if stats is not None:
                        med = float(stats["median"])
                        mad = float(stats["mad"])
                        tight = float(stats["tight_ratio"])
                        slope = float(stats["drift_slope"])
                        same_master_dur = (duration > 0 and master_dur > 0 and abs(duration - master_dur) <= 2.5)

                        # Cross-check with exact-duration LRCLIB whenever YTM suggests a
                        # potential offset (>= 0.45s): dual-reference consensus catches real
                        # 0.50-1.20s cross-master offsets (e.g. album vs single master) with
                        # zero false positives from LyricFind/Musixmatch early line cues.
                        lrc_stats: dict[str, Any] | None = None
                        if abs(med) >= 0.45 and abs(slope) <= 1.5:
                            exact_lrc = _get_exact_lrc_lines()
                            if exact_lrc:
                                lrc_stats = analyze_alignment(lp_lines, exact_lrc)

                        applied_shift = False
                        if lrc_stats is not None:
                            lmed = float(lrc_stats["median"])
                            lmad = float(lrc_stats["mad"])
                            ltight = float(lrc_stats["tight_ratio"])
                            lslope = float(lrc_stats["drift_slope"])
                            ytm_ok = (tight >= 0.60 or mad <= 0.35) and abs(slope) <= 1.25
                            lrc_ok = (ltight >= 0.65 or lmad <= 0.30) and abs(lslope) <= 1.25
                            one_ultra_tight = (ltight >= 0.80 and lmad <= 0.25) or (tight >= 0.80 and mad <= 0.25)
                            if (
                                ytm_ok
                                and lrc_ok
                                and one_ultra_tight
                                and (med * lmed) > 0
                                and abs(med) >= 0.50
                                and abs(lmed) >= 0.50
                                and abs(med - lmed) <= 1.50
                                and abs(lmed) <= 90.0
                            ):
                                # Pick the tighter, less-pre-cued offset estimate (avoids
                                # stacking Musixmatch/LyricFind early pre-cue on top of a real offset).
                                if lmad < mad and abs(lmed) <= abs(med) + 0.15:
                                    chosen = lmed
                                elif mad < lmad and abs(med) <= abs(lmed) + 0.15:
                                    chosen = med
                                else:
                                    chosen = lmed if abs(lmed) <= abs(med) else med
                                lp_lines = shift_lines(lp_lines, chosen)
                                applied_shift = True

                        if not applied_shift:
                            # Single-reference large constant shift (e.g. Official Music Video
                            # intro where LRCLIB has no matching MV cut). Skip if exact-duration
                            # LRCLIB tightly confirms Apple Music is already at ~0.0s.
                            lrc_confirms_zero = (
                                lrc_stats is not None
                                and same_master_dur
                                and abs(float(lrc_stats["median"])) < 0.30
                                and float(lrc_stats["tight_ratio"]) >= 0.75
                            )
                            shift_thresh = 1.25 if same_master_dur else 0.75
                            is_clean_shift = (
                                not lrc_confirms_zero
                                and abs(med) >= shift_thresh
                                and abs(med) <= 90.0
                                and (tight >= 0.65 or mad <= 0.35)
                                and abs(slope) <= 1.25
                            )
                            if is_clean_shift:
                                lp_lines = shift_lines(lp_lines, med)
                                applied_shift = True

                        # Apply SponsorBlock mid-song skits when video is longer than master,
                        # then re-verify alignment against YTMusic.
                        if (master_dur_reliable and duration > master_dur + 3.0) or abs(slope) > 1.6:
                            segs = _get_sb_segs()
                            mid_breaks = [
                                (s, e)
                                for s, e in segs
                                if s >= 8.0 and e <= duration - 6.0 and (e - s) >= 2.0
                            ]
                            if mid_breaks:
                                candidate = apply_mid_song_breaks(lp_lines, mid_breaks)
                                post = analyze_alignment(candidate, ytm_lines)
                                if post is not None and abs(float(post["drift_slope"])) < abs(slope) - 0.5:
                                    lp_lines = candidate
                                    stats = post
                                    med = float(post["median"])
                                    mad = float(post["mad"])
                                    tight = float(post["tight_ratio"])
                                    slope = float(post["drift_slope"])
                                    if abs(med) >= 0.75 and abs(med) <= 90.0 and (tight >= 0.65 or mad <= 0.35) and abs(slope) <= 1.25:
                                        lp_lines = shift_lines(lp_lines, med)
                                        applied_shift = True

                        # Case D: Irreconcilable cut / tempo drift / wildly different version —
                        # prefer exact videoId-locked YTMusic over drifted word-sync.
                        if abs(slope) > 2.2 or (abs(med) >= 2.0 and not applied_shift and mad > 0.85):
                            return ytm_lines, ytm_src
                        return lp_lines, lp_source
                elif not ytm_lines and not tempo_altered:
                    # No YTMusic timedLyrics for this video: check exact-duration LRCLIB
                    # for a tightly clustered constant cross-master offset.
                    exact_lrc = _get_exact_lrc_lines()
                    if exact_lrc:
                        lrc_stats = analyze_alignment(lp_lines, exact_lrc)
                        if lrc_stats is not None:
                            lmed = float(lrc_stats["median"])
                            lmad = float(lrc_stats["mad"])
                            ltight = float(lrc_stats["tight_ratio"])
                            lslope = float(lrc_stats["drift_slope"])
                            thresh = 0.65 if dur_diff >= 1.2 else 1.50
                            if (
                                abs(lmed) >= thresh
                                and abs(lmed) <= 90.0
                                and ltight >= 0.85
                                and lmad <= 0.20
                                and abs(lslope) <= 0.60
                            ):
                                lp_lines = shift_lines(lp_lines, lmed)
                                return lp_lines, lp_source
            else:
                # Priority 2: For line-only LyricsPlus hits, keep Apple Music when it has real
                # vocal end timestamps and agrees closely with videoId-locked YTMusic; otherwise
                # prefer exact videoId-locked YTMusic timedLyrics.
                ytm_lines, ytm_src = _get_ytm_timed()
                if ytm_lines:
                    has_real_ends = sum(1 for l in lp_lines if float(l.get("end") or 0) > float(l.get("start") or 0)) >= max(2, len(lp_lines) // 2)
                    if lp_source == "Apple Music" and has_real_ends and not tempo_altered:
                        sim = _lines_similarity_ratio(lp_lines, ytm_lines)
                        stats = analyze_alignment(lp_lines, ytm_lines)
                        if (
                            sim >= 0.55
                            and stats is not None
                            and abs(float(stats["median"])) < 0.85
                            and abs(float(stats["drift_slope"])) <= 1.2
                            and (not master_dur_reliable or dur_diff <= 3.0)
                        ):
                            return lp_lines, lp_source
                    return ytm_lines, ytm_src

            need_mv_check = False
            if not tempo_altered:
                if (master_dur_reliable and dur_diff >= 4.0) or lyrics_overflow:
                    need_mv_check = True
                elif not master_dur_reliable and duration > 0:
                    if "video" in want_tags:
                        need_mv_check = True
                    elif sb_fut is not None:
                        need_mv_check = any(
                            (s <= 2.5 and (e - s) >= 3.0)
                            or (s >= 8.0 and e <= duration - 6.0 and (e - s) >= 2.0)
                            for s, e in _get_sb_segs()
                        )

            if tempo_altered and master_dur_reliable and dur_diff >= 4.0:
                lp_lines = []
            elif need_mv_check:
                intro_applied = False
                exact = [
                    r for r in _get_lrc_results()
                    if float(r.get("duration") or 0) > 0 and abs(float(r["duration"]) - duration) <= 4.0
                ]
                exact_ref_lines: list[dict[str, Any]] = []
                if exact:
                    exact_ref_lines, _ref_dur = _select_best_lrclib(
                        exact,
                        raw_title,
                        aggr_artist,
                        aggr_title,
                        duration,
                        force_intro_hint=True,
                        featured_artists=featured_artists,
                    )
                    if exact_ref_lines and _has_synced_timestamps(exact_ref_lines):
                        offset = compute_alignment_offset(lp_lines, exact_ref_lines)
                        max_offset = (dur_diff + 8.0) if master_dur_reliable else max(dur_diff, 30.0)
                        if offset is not None and 1.5 <= abs(offset) <= max_offset:
                            lp_lines = shift_lines(lp_lines, offset)
                            intro_applied = True

                mid_applied = False
                segs = _get_sb_segs()
                if segs and duration > master_dur + 3.0:
                    mid_breaks: list[tuple[float, float]] = []
                    for s, e in segs:
                        seg_dur = e - s
                        if not intro_applied and s <= 2.5 and 3.0 <= seg_dur <= max(dur_diff + 8.0, 30.0):
                            lp_lines = shift_lines(lp_lines, seg_dur)
                            intro_applied = True
                            continue
                        if s >= 8.0 and e <= duration - 6.0 and seg_dur >= 2.0:
                            mid_breaks.append((s, e))
                    if mid_breaks:
                        lp_lines = apply_mid_song_breaks(lp_lines, mid_breaks)
                        mid_applied = True

                # If duration differs hugely (>= 8s) and we could NOT align LyricsPlus at all,
                # check if LRCLIB has an exact-duration synced match (e.g. radio edit vs extended).
                # Only allow replacing LyricsPlus when master_dur is a real track duration or lyrics overflow,
                # never merely because of an instrumental outro where totalDuration == last_lyric_end.
                if master_dur_reliable or lyrics_overflow:
                    outro_covered = sum(
                        (e - s) for s, e in segs if e >= duration - 6.0
                    )
                    unexplained_diff = max(0.0, dur_diff - outro_covered)
                    if (
                        not intro_applied
                        and not mid_applied
                        and unexplained_diff >= 8.0
                        and exact_ref_lines
                        and _has_synced_timestamps(exact_ref_lines)
                    ):
                        return exact_ref_lines, "LRCLIB"

            if lp_lines:
                return lp_lines, lp_source

        # Priority 2 (when LyricsPlus missed entirely): exact videoId-locked YouTube Music timedLyrics.
        ytm_lines, ytm_src = _get_ytm_timed()
        if ytm_lines:
            return ytm_lines, ytm_src

        # 4. LRCLIB fallback (already fetched in parallel!)
        lrc_list = _get_lrc_results()
        if lrc_list:
            picked, _picked_dur = _select_best_lrclib(
                lrc_list,
                raw_title,
                aggr_artist,
                aggr_title,
                duration,
                featured_artists=featured_artists,
            )
            if picked:
                if _has_synced_timestamps(picked):
                    return picked, "LRCLIB"
                if not plain_fallback:
                    plain_fallback = picked
                    plain_source = "LRCLIB"

        # 3. NetEase fallback
        ncm = _fetch_netease(query, raw_title, aggr_artist, aggr_title, duration)
        if ncm and _has_synced_timestamps(ncm):
            return ncm, "NetEase"
        if ncm:
            return ncm, "NetEase"
        return plain_fallback, (plain_source if plain_fallback else "")
