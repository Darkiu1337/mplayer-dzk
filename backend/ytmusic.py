"""YouTube Music & YouTube provider, OAuth playlists, RDAMVM radio, and fast stream resolver."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from net import cache_dir, config_dir, http_json

YTMUSIC_CLIENT_CTX = {
    "client": {
        "clientName": "WEB_REMIX",
        "clientVersion": "1.20250101.01.00",
        "hl": "en",
        "gl": "US",
    }
}

# Innertube search filter params for YouTube Music.
YTM_PARAMS_SONGS = "EgWKAQIIAWoMEAMQBBAJEAoQBRAV"
YTM_PARAMS_PLAYLISTS = "Eg-KAQwIABAAGAAgACgBMAV6BAgCEAE%3D"
YTM_PARAMS_VIDEOS = "EgWKAQIQAWoMEAMQBBAJEAoQBRAV"

ISO_DUR_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")
YT_VID_RE = re.compile(r"(?i)(?:youtube\.com/watch\?(?:[^#]*&)?v=|youtu\.be/)([A-Za-z0-9_-]{11})(?:[&#?]|$)")
GUSER_SIZE_RE = re.compile(r"=w\d+-h\d+[^&\s]*$")

STREAM_HOSTS = ("youtube.com", "youtu.be", "soundcloud.com", "bandcamp.com", "music.youtube.com")

_ytdlp_import_lock = threading.Lock()
_ytdlp_mod: Any = None
_ytdlp_checked: bool = False


def _get_ytdlp_module() -> Any:
    """Lazily import yt_dlp in-process (works with site-packages or Python zipapp binaries)."""
    global _ytdlp_mod, _ytdlp_checked
    if _ytdlp_checked:
        return _ytdlp_mod
    with _ytdlp_import_lock:
        if _ytdlp_checked:
            return _ytdlp_mod
        try:
            import yt_dlp  # type: ignore[import-not-found]

            _ytdlp_mod = yt_dlp
        except Exception:
            ytdlp_bin = shutil.which("yt-dlp")
            if ytdlp_bin:
                try:
                    # Arch/Linux system /usr/bin/yt-dlp is a Python zipapp archive.
                    if ytdlp_bin not in sys.path:
                        sys.path.append(ytdlp_bin)
                    import yt_dlp  # type: ignore[import-not-found]

                    _ytdlp_mod = yt_dlp
                except Exception:
                    _ytdlp_mod = None
        _ytdlp_checked = True
        return _ytdlp_mod


def parse_clock_duration(text: str) -> int:
    text = (text or "").strip()
    if not text or ":" not in text:
        return 0
    parts = text.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return 0
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    return 0


def parse_iso8601_duration(text: str) -> int:
    m = ISO_DUR_RE.match((text or "").strip())
    if not m:
        return 0
    h = int(m.group(1) or 0)
    mi = int(m.group(2) or 0)
    s = int(m.group(3) or 0)
    return h * 3600 + mi * 60 + s


def extract_video_id(path: str) -> str:
    m = YT_VID_RE.search((path or "").strip())
    return m.group(1) if m else ""


def _best_thumb(thumbnails: list[dict[str, Any]] | None, vid: str = "") -> str:
    if thumbnails:
        # Prefer crisp square YouTube Music album art over cropped video thumbnails.
        for t in reversed(thumbnails):
            u = str((t or {}).get("url") or "")
            if "lh3.googleusercontent.com" in u:
                return GUSER_SIZE_RE.sub("=w360-h360-l90-rj", u)
    if vid:
        return f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"
    if thumbnails:
        return str((thumbnails[-1] or {}).get("url") or "")
    return ""


def _parse_stream_expiry(stream_url: str, default_ttl: float = 10800.0) -> float:
    now = time.time()
    try:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(stream_url).query)
        exp_raw = (qs.get("expire") or [""])[0]
        if exp_raw:
            exp_ts = float(exp_raw)
            if exp_ts > now + 120:
                # Refresh 10 minutes before actual Google CDN expiry.
                return exp_ts - 600.0
    except Exception:
        pass
    return now + default_ttl


class YTMusicClient:
    """Self-contained YouTube Music search, radio, OAuth playlists, and warm stream resolver."""

    def __init__(self) -> None:
        self._oauth_lock = threading.Lock()
        self._access_token: str = ""
        self._access_expires: float = 0.0
        self._client_id: str = ""
        self._client_secret: str = ""
        self._refresh_token: str = ""
        self._load_or_import_oauth()

        # In-memory TTL cache: key -> (stream_url, expires_at, duration_secs, http_headers)
        self._url_lock = threading.Lock()
        self._url_cache: OrderedDict[str, tuple[str, float, float, dict[str, str]]] = OrderedDict()
        self._url_inflight: dict[str, threading.Event] = {}
        self._max_url_cache = 128

        # Thread-local warm YoutubeDL instances so concurrent prefetch & play never serialize.
        self._ydl_local = threading.local()
        self._prefetch_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ytm-prefetch")
        self._search_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ytm-search")

        self._pl_cache_path = cache_dir() / "ytmusic_cache.json"
        self._pl_lock = threading.Lock()

    def shutdown(self) -> None:
        self._prefetch_pool.shutdown(wait=False, cancel_futures=True)
        self._search_pool.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------ OAuth

    def _creds_path(self) -> Path:
        return config_dir() / "ytmusic.json"

    def _load_or_import_oauth(self) -> None:
        p = self._creds_path()
        if p.exists():
            try:
                data = json.loads(p.read_text("utf-8"))
                self._client_id = str(data.get("client_id") or "")
                self._client_secret = str(data.get("client_secret") or "")
                self._refresh_token = str(data.get("refresh_token") or "")
            except Exception:
                pass

    def _save_oauth(self) -> None:
        p = self._creds_path()
        tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(
            json.dumps(
                {
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "refresh_token": self._refresh_token,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        os.chmod(tmp, 0o600)
        tmp.replace(p)

    def has_oauth(self) -> bool:
        return bool(self._client_id and self._client_secret and self._refresh_token)

    def _get_access_token(self) -> str:
        with self._oauth_lock:
            now = time.time()
            if self._access_token and now < self._access_expires - 60:
                return self._access_token
            if not self.has_oauth():
                return ""
            status, payload = http_json(
                "https://oauth2.googleapis.com/token",
                form_body={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "refresh_token": self._refresh_token,
                    "grant_type": "refresh_token",
                },
                timeout=10.0,
            )
            if status != 200 or not isinstance(payload, dict) or not payload.get("access_token"):
                return ""
            self._access_token = str(payload["access_token"])
            self._access_expires = now + float(payload.get("expires_in") or 3600)
            if payload.get("refresh_token") and payload["refresh_token"] != self._refresh_token:
                self._refresh_token = str(payload["refresh_token"])
                try:
                    self._save_oauth()
                except Exception:
                    pass
            return self._access_token

    # --------------------------------------------------------- Innertube search

    def search(self, query: str, provider: str = "ytmusic", limit: int = 20) -> list[dict[str, Any]]:
        query = (query or "").strip()
        if not query:
            return []
        if provider == "youtube":
            return self._innertube_search(query, params=YTM_PARAMS_VIDEOS, limit=limit, provider="youtube")
        if provider == "yt":
            half = max(8, (limit + 1) // 2)
            f_songs = self._search_pool.submit(
                self._innertube_search, query, YTM_PARAMS_SONGS, half, "ytmusic"
            )
            f_vids = self._search_pool.submit(
                self._innertube_search, query, YTM_PARAMS_VIDEOS, half, "youtube"
            )
            songs = f_songs.result()
            vids = f_vids.result()
            seen = {t["path"] for t in songs}
            return (songs + [v for v in vids if v["path"] not in seen])[:limit]
        # Default: ytmusic songs first (studio ATV tracks!), then unfiltered if few results.
        songs = self._innertube_search(query, params=YTM_PARAMS_SONGS, limit=limit, provider="ytmusic")
        if len(songs) < 5:
            extra = self._innertube_search(query, params=None, limit=limit, provider="ytmusic")
            seen = {t["path"] for t in songs}
            songs.extend(t for t in extra if t["path"] not in seen)
        return songs[:limit]

    def _innertube_search(
        self, query: str, params: str | None, limit: int, provider: str
    ) -> list[dict[str, Any]]:
        body: dict[str, Any] = {"context": YTMUSIC_CLIENT_CTX, "query": query}
        if params:
            body["params"] = params
        status, data = http_json(
            "https://music.youtube.com/youtubei/v1/search?prettyPrint=false",
            json_body=body,
            timeout=10.0,
        )
        if status != 200 or not isinstance(data, dict):
            return []

        tracks: list[dict[str, Any]] = []
        seen: set[str] = set()

        def walk(obj: Any) -> None:
            if len(tracks) >= limit:
                return
            if isinstance(obj, dict):
                item = obj.get("musicResponsiveListItemRenderer")
                if isinstance(item, dict):
                    parsed = self._parse_responsive_item(item, provider)
                    if parsed and parsed["path"] not in seen:
                        seen.add(parsed["path"])
                        tracks.append(parsed)
                        return
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)

        walk(data)
        return tracks

    def _parse_responsive_item(self, item: dict[str, Any], provider: str) -> dict[str, Any] | None:
        vid = ((item.get("playlistItemData") or {}).get("videoId")) or ""
        if not vid:
            nav = ((item.get("navigationEndpoint") or {}).get("watchEndpoint")) or {}
            vid = nav.get("videoId") or ""
        if not vid:
            return None

        cols = item.get("flexColumns") or []
        col_texts: list[list[str]] = []
        for c in cols:
            runs = (
                ((c.get("musicResponsiveListItemFlexColumnRenderer") or {}).get("text") or {}).get("runs") or []
            )
            col_texts.append([str(r.get("text") or "") for r in runs])

        title = "".join(col_texts[0]).strip() if col_texts else ""
        if not title:
            return None

        artist = ""
        album = ""
        dur_secs = 0
        if len(col_texts) >= 2:
            segs = [s.strip() for s in "".join(col_texts[1]).split("•") if s.strip()]
            if segs and segs[0].lower() in ("song", "video", "single", "ep"):
                segs = segs[1:]
            for seg in list(segs):
                d = parse_clock_duration(seg)
                if d > 0:
                    dur_secs = d
                    segs.remove(seg)
                    break
            segs = [s for s in segs if not re.search(r"\b(plays|views)\b", s, re.I)]
            if segs:
                artist = segs[0]
            if len(segs) >= 2:
                album = segs[1]

        thumbs = (((item.get("thumbnail") or {}).get("musicThumbnailRenderer") or {}).get("thumbnail") or {}).get(
            "thumbnails"
        )
        return {
            "title": title,
            "artist": artist,
            "album": album,
            "path": f"https://music.youtube.com/watch?v={vid}",
            "album_art_url": _best_thumb(thumbs, vid),
            "duration_secs": dur_secs,
            "stream": True,
            "provider_meta": {"provider": provider},
        }

    # ------------------------------------------------------------ RDAMVM radio

    def radio_tracks(self, video_id: str, limit: int = 25) -> list[dict[str, Any]]:
        if not video_id:
            return []
        body = {
            "context": YTMUSIC_CLIENT_CTX,
            "videoId": video_id,
            "playlistId": f"RDAMVM{video_id}",
            "enablePersistentPlaylistPanel": True,
        }
        status, data = http_json(
            "https://music.youtube.com/youtubei/v1/next?prettyPrint=false",
            json_body=body,
            timeout=10.0,
        )
        if status != 200 or not isinstance(data, dict):
            return []

        out: list[dict[str, Any]] = []
        seen: set[str] = {video_id}

        def walk(obj: Any) -> None:
            if len(out) >= limit:
                return
            if isinstance(obj, dict):
                r = obj.get("playlistPanelVideoRenderer")
                if isinstance(r, dict):
                    vid = str(r.get("videoId") or "")
                    if vid and vid not in seen:
                        seen.add(vid)
                        title = "".join(
                            str(x.get("text") or "") for x in ((r.get("title") or {}).get("runs") or [])
                        ).strip()
                        artist = "".join(
                            str(x.get("text") or "") for x in ((r.get("shortBylineText") or {}).get("runs") or [])
                        ).strip()
                        if " • " in artist:
                            artist = artist.split(" • ", 1)[0].strip()
                        album = ""
                        long_byline = "".join(
                            str(x.get("text") or "") for x in ((r.get("longBylineText") or {}).get("runs") or [])
                        ).strip()
                        if " • " in long_byline:
                            parts = [p.strip() for p in long_byline.split("•") if p.strip()]
                            if len(parts) >= 2:
                                cand_alb = parts[1]
                                if not re.match(r"^(?:19|20)\d{2}$", cand_alb) and not re.search(
                                    r"\b(views|plays)\b", cand_alb, re.I
                                ):
                                    album = cand_alb
                        dur_text = "".join(
                            str(x.get("text") or "") for x in ((r.get("lengthText") or {}).get("runs") or [])
                        ).strip()
                        thumbs = ((r.get("thumbnail") or {}).get("thumbnails")) or None
                        if title:
                            out.append(
                                {
                                    "title": title,
                                    "artist": artist,
                                    "album": album,
                                    "path": f"https://music.youtube.com/watch?v={vid}",
                                    "album_art_url": _best_thumb(thumbs, vid),
                                    "duration_secs": parse_clock_duration(dur_text),
                                    "stream": True,
                                    "provider_meta": {"provider": "ytmusic"},
                                }
                            )
                        return
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)

        walk(data)
        return out

    # -------------------------------------------------------- OAuth playlists

    def _load_pl_cache(self) -> dict[str, Any]:
        with self._pl_lock:
            if self._pl_cache_path.exists():
                try:
                    return json.loads(self._pl_cache_path.read_text("utf-8"))
                except Exception:
                    pass
            return {"playlists": [], "playlists_at": 0, "tracks": {}}

    def _save_pl_cache(self, data: dict[str, Any]) -> None:
        with self._pl_lock:
            try:
                tmp = self._pl_cache_path.with_name(
                    f"{self._pl_cache_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
                )
                tmp.write_text(json.dumps(data), encoding="utf-8")
                tmp.replace(self._pl_cache_path)
            except Exception:
                pass

    def playlists(self, force: bool = False) -> list[dict[str, Any]]:
        cache = self._load_pl_cache()
        if not force and cache.get("playlists") and (time.time() - float(cache.get("playlists_at") or 0)) < 900:
            return cache["playlists"]

        token = self._get_access_token()
        if not token:
            return cache.get("playlists") or []

        hdrs = {"Authorization": f"Bearer {token}"}
        items: list[dict[str, Any]] = [
            {"id": "LL", "name": "Liked Music", "provider": "ytmusic", "track_count": 0}
        ]
        page_token = ""
        for _ in range(5):
            params: dict[str, Any] = {
                "part": "snippet,contentDetails",
                "mine": "true",
                "maxResults": "50",
            }
            if page_token:
                params["pageToken"] = page_token
            status, payload = http_json(
                "https://www.googleapis.com/youtube/v3/playlists",
                params=params,
                headers=hdrs,
                timeout=10.0,
            )
            if status != 200 or not isinstance(payload, dict):
                break
            for it in payload.get("items") or []:
                pid = str(it.get("id") or "")
                snip = it.get("snippet") or {}
                details = it.get("contentDetails") or {}
                if not pid:
                    continue
                items.append(
                    {
                        "id": pid,
                        "name": str(snip.get("title") or pid),
                        "provider": "ytmusic",
                        "track_count": int(details.get("itemCount") or 0),
                    }
                )
            page_token = str(payload.get("nextPageToken") or "")
            if not page_token:
                break

        cache["playlists"] = items
        cache["playlists_at"] = time.time()
        self._save_pl_cache(cache)
        return items

    def playlist_tracks(self, playlist_id: str, force: bool = False) -> list[dict[str, Any]]:
        cache = self._load_pl_cache()
        cached_map = cache.get("tracks") or {}
        if not force and playlist_id in cached_map:
            entry = cached_map[playlist_id]
            if isinstance(entry, dict) and (time.time() - float(entry.get("at") or 0)) < 1800 and entry.get("items"):
                return entry["items"]

        token = self._get_access_token()
        if not token:
            tracks = self._ytdlp_playlist(playlist_id)
            if tracks:
                cached_map[playlist_id] = {"at": time.time(), "items": tracks}
                cache["tracks"] = cached_map
                self._save_pl_cache(cache)
            return tracks

        hdrs = {"Authorization": f"Bearer {token}"}
        raw_items: list[dict[str, Any]] = []
        page_token = ""
        for _ in range(8):
            params: dict[str, Any] = {
                "part": "snippet,contentDetails",
                "playlistId": playlist_id,
                "maxResults": "50",
            }
            if page_token:
                params["pageToken"] = page_token
            status, payload = http_json(
                "https://www.googleapis.com/youtube/v3/playlistItems",
                params=params,
                headers=hdrs,
                timeout=10.0,
            )
            if status != 200 or not isinstance(payload, dict):
                break
            for it in payload.get("items") or []:
                snip = it.get("snippet") or {}
                res = snip.get("resourceId") or {}
                vid = str(res.get("videoId") or (it.get("contentDetails") or {}).get("videoId") or "")
                title = str(snip.get("title") or "")
                if not vid or title in ("Deleted video", "Private video"):
                    continue
                artist = str(snip.get("videoOwnerChannelTitle") or "").removesuffix(" - Topic").strip()
                raw_items.append(
                    {
                        "vid": vid,
                        "title": title,
                        "artist": artist,
                        "album": "",
                        "path": f"https://music.youtube.com/watch?v={vid}",
                        "album_art_url": _best_thumb(None, vid),
                        "duration_secs": 0,
                        "stream": True,
                        "provider_meta": {"provider": "ytmusic"},
                    }
                )
            page_token = str(payload.get("nextPageToken") or "")
            if not page_token:
                break

        # Batch fetch exact durations via videos.list (50 IDs per call).
        durs: dict[str, int] = {}
        for i in range(0, len(raw_items), 50):
            chunk = [x["vid"] for x in raw_items[i : i + 50]]
            status, payload = http_json(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "contentDetails", "id": ",".join(chunk)},
                headers=hdrs,
                timeout=10.0,
            )
            if status == 200 and isinstance(payload, dict):
                for v in payload.get("items") or []:
                    vid = str(v.get("id") or "")
                    iso = str((v.get("contentDetails") or {}).get("duration") or "")
                    if vid and iso:
                        durs[vid] = parse_iso8601_duration(iso)

        tracks = []
        for item in raw_items:
            vid = item.pop("vid")
            item["duration_secs"] = durs.get(vid, 0)
            tracks.append(item)

        if tracks:
            cached_map[playlist_id] = {"at": time.time(), "items": tracks}
            cache["tracks"] = cached_map
            self._save_pl_cache(cache)
        return tracks

    def _ytdlp_playlist(self, playlist_id: str) -> list[dict[str, Any]]:
        if not shutil.which("yt-dlp"):
            return []
        url = (
            playlist_id
            if playlist_id.startswith("http")
            else f"https://music.youtube.com/playlist?list={playlist_id}"
        )
        try:
            out = subprocess.check_output(
                ["yt-dlp", "--force-ipv4", "--flat-playlist", "-J", "--", url],
                stderr=subprocess.DEVNULL,
                timeout=20,
                text=True,
            )
            data = json.loads(out)
        except Exception:
            return []
        entries = data.get("entries") or []
        tracks: list[dict[str, Any]] = []
        for e in entries:
            if not isinstance(e, dict):
                continue
            vid = str(e.get("id") or "")
            title = str(e.get("title") or "")
            if not vid or not title:
                continue
            artist = str(e.get("uploader") or e.get("channel") or "").removesuffix(" - Topic").strip()
            tracks.append(
                {
                    "title": title,
                    "artist": artist,
                    "album": "",
                    "path": f"https://music.youtube.com/watch?v={vid}",
                    "album_art_url": _best_thumb(None, vid),
                    "duration_secs": int(float(e.get("duration") or 0)),
                    "stream": True,
                    "provider_meta": {"provider": "ytmusic"},
                }
            )
        return tracks

    # ----------------------------------------- Warm yt_dlp stream URL resolver

    def _get_thread_ydl(self, *, fresh: bool = False) -> Any:
        if fresh:
            self._ydl_local.ydl = None
        ydl = getattr(self._ydl_local, "ydl", None)
        if ydl is not None:
            return ydl
        mod = _get_ytdlp_module()
        if mod is None:
            return None
        ydl = mod.YoutubeDL(
            {
                "format": "bestaudio[protocol=https]/bestaudio/best",
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "source_address": "0.0.0.0",
                "socket_timeout": 12,
                "extract_flat": False,
            }
        )
        self._ydl_local.ydl = ydl
        return ydl

    def _reset_thread_ydl(self) -> None:
        self._ydl_local.ydl = None

    def _cache_key(self, track_path: str) -> str:
        vid = extract_video_id(track_path)
        if vid:
            return f"yt:{vid}"
        return "url:" + hashlib.sha1(track_path.encode("utf-8")).hexdigest()[:20]

    def _get_cached_url(self, key: str) -> tuple[str, float, dict[str, str]] | None:
        now = time.time()
        with self._url_lock:
            entry = self._url_cache.get(key)
            if not entry:
                return None
            url, exp, dur, hdrs = entry
            if now >= exp:
                self._url_cache.pop(key, None)
                return None
            self._url_cache.move_to_end(key)
            return url, dur, dict(hdrs)

    def _store_cached_url(
        self, key: str, stream_url: str, duration: float = 0.0, headers: dict[str, str] | None = None
    ) -> None:
        exp = _parse_stream_expiry(stream_url)
        with self._url_lock:
            self._url_cache[key] = (stream_url, exp, duration, dict(headers or {}))
            self._url_cache.move_to_end(key)
            while len(self._url_cache) > self._max_url_cache:
                self._url_cache.popitem(last=False)

    def _extract_expected_clen(self, url: str, fmt: dict[str, Any] | None = None) -> int | None:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            raw = (qs.get("clen") or [""])[0]
            if raw.isdigit():
                val = int(raw)
                if val > 0:
                    return val
        except Exception:
            pass
        if isinstance(fmt, dict):
            for k in ("filesize", "filesize_approx"):
                v = fmt.get(k)
                if isinstance(v, (int, float)) and v > 0:
                    return int(v)
        return None

    def _extract_url_client(self, url: str) -> str:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            return str((qs.get("c") or [""])[0])
        except Exception:
            return ""

    def _probe_stream_url(
        self, url: str, headers: dict[str, str], expected_len: int | None = None
    ) -> str:
        """Probe CDN URL for full-range access (detecting YouTube byte-capped URLs).

        When expected_len (clen) is known, probes the tail byte range first (1 request
        on healthy YouTube URLs instead of 2!), falling back to a head probe only when
        the tail fails so we can still distinguish byte-capped ("head_ok") from dead ("fail").

        Returns:
          "ok"       - full range is accessible (or non-rangeable 200 stream)
          "head_ok"  - head returned 206, but tail failed (YouTube byte-capped URL!)
          "fail"     - head failed (403/network error)
        """
        import urllib.error
        import urllib.request

        ua = headers.get("User-Agent") or "Mozilla/5.0"
        base_hdrs = {"User-Agent": ua, "Accept": "*/*", "Accept-Encoding": "identity"}
        if headers.get("Referer"):
            base_hdrs["Referer"] = headers["Referer"]

        total_len = expected_len if (expected_len and expected_len > 0) else None

        # Fast path: when clen is known (>64 KiB), probe the tail directly first.
        # A 206 on the last 1 KiB guarantees the URL is NOT byte-capped in a single RTT!
        if total_len is not None and total_len > 65536:
            tail_start = max(0, total_len - 1024)
            tail_hdrs = dict(base_hdrs)
            tail_hdrs["Range"] = f"bytes={tail_start}-{total_len - 1}"
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=tail_hdrs, method="GET"), timeout=5.0) as resp:
                    if resp.status in (200, 206):
                        return "ok"
            except urllib.error.HTTPError:
                pass
            except Exception:
                pass
            # Tail failed: check head to classify head_ok vs fail.
            head_hdrs = dict(base_hdrs)
            head_hdrs["Range"] = "bytes=0-1023"
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=head_hdrs, method="GET"), timeout=5.0) as resp:
                    if resp.status == 200:
                        return "ok"
                    if resp.status == 206:
                        return "head_ok"
                    return "fail"
            except Exception:
                return "fail"

        head_hdrs = dict(base_hdrs)
        head_hdrs["Range"] = "bytes=0-1023"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=head_hdrs, method="GET"), timeout=5.0) as resp:
                if resp.status == 200:
                    return "ok"
                if resp.status != 206:
                    return "fail"
                cr = resp.headers.get("Content-Range") or ""
                if "/" in cr:
                    tot_raw = cr.rsplit("/", 1)[-1].strip()
                    if tot_raw.isdigit():
                        total_len = int(tot_raw)
        except Exception:
            return "fail"

        if total_len is not None and total_len > 65536:
            tail_start = max(0, total_len - 1024)
            tail_hdrs = dict(base_hdrs)
            tail_hdrs["Range"] = f"bytes={tail_start}-{total_len - 1}"
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=tail_hdrs, method="GET"), timeout=5.0) as resp:
                    if resp.status in (200, 206):
                        return "ok"
                    return "head_ok"
            except urllib.error.HTTPError:
                return "head_ok"
            except Exception:
                return "head_ok"

        return "ok"

    def _pick_working_format(
        self, info: dict[str, Any], *, expected_clen: int | None = None
    ) -> tuple[tuple[str, float, dict[str, str]] | None, tuple[str, float, dict[str, str]] | None]:
        """Return (fully_ok_candidate, head_only_fallback_candidate)."""
        dur = float(info.get("duration") or 0)
        candidates: list[tuple[str, dict[str, str], int | None]] = []
        seen_urls: set[str] = set()

        # 1. Primary selected format from yt_dlp
        primary_url = str(info.get("url") or "")
        if primary_url:
            seen_urls.add(primary_url)
            hdrs = info.get("http_headers") if isinstance(info.get("http_headers"), dict) else {}
            candidates.append(
                (primary_url, {str(k): str(v) for k, v in hdrs.items()}, self._extract_expected_clen(primary_url, info))
            )

        # 2. Fallback audio-only HTTPS formats sorted by preference (matching clen first if refreshing,
        # then non-TVHTML5, then highest abr)
        fmts = info.get("formats") or []
        aud_fmts = [
            f for f in fmts
            if isinstance(f, dict)
            and f.get("url")
            and f.get("protocol") in ("https", "http")
            and f.get("acodec") not in (None, "none")
            and f.get("vcodec") in (None, "none")
        ]
        aud_fmts.sort(
            key=lambda f: (
                1 if (expected_clen and self._extract_expected_clen(str(f.get("url") or ""), f) == expected_clen) else 0,
                0 if "c=TVHTML5" in str(f.get("url") or "") else 1,
                float(f.get("abr") or f.get("tbr") or 0),
            ),
            reverse=True,
        )
        for f in aud_fmts:
            u = str(f.get("url") or "")
            if u and u not in seen_urls:
                seen_urls.add(u)
                hdrs = f.get("http_headers") if isinstance(f.get("http_headers"), dict) else {}
                candidates.append((u, {str(k): str(v) for k, v in hdrs.items()}, self._extract_expected_clen(u, f)))

        if expected_clen:
            # Prefer exact-clen candidate first when refreshing an active stream mid-song.
            candidates.sort(key=lambda c: 1 if c[2] == expected_clen else 0, reverse=True)

        head_fallback: tuple[str, float, dict[str, str]] | None = None
        capped_clients: set[str] = set()
        for u, hdrs, clen in candidates[:5]:
            client_tok = self._extract_url_client(u)
            if client_tok and client_tok in capped_clients:
                continue
            verdict = self._probe_stream_url(u, hdrs, expected_len=clen)
            if verdict == "ok":
                return (u, dur, hdrs), head_fallback
            if verdict == "head_ok":
                if head_fallback is None:
                    head_fallback = (u, dur, hdrs)
                if client_tok:
                    # YouTube byte-caps the entire session token, so skip redundant probes for the same client.
                    capped_clients.add(client_tok)
        return None, head_fallback

    def _extract_stream_info(
        self, track_path: str, *, fresh_session: bool = False, expected_clen: int | None = None
    ) -> tuple[str, float, dict[str, str], bool]:
        """Extract and verify a stream URL -> (url, duration, headers, full_range_ok)."""
        is_yt = bool(extract_video_id(track_path))
        max_attempts = 5 if is_yt else 1
        best_fallback: tuple[str, float, dict[str, str]] | None = None
        last_exc: Exception | None = None

        # Fast path: warm in-process yt_dlp first; if YouTube hands out a byte-capped URL
        # (tail HTTP 403), discard the session and re-extract with a fresh YoutubeDL instance.
        for attempt in range(max_attempts):
            use_fresh = fresh_session or attempt > 0
            ydl = self._get_thread_ydl(fresh=use_fresh)
            if ydl is None:
                break
            try:
                info = ydl.extract_info(track_path, download=False)
                if isinstance(info, dict):
                    if info.get("entries"):
                        info = next((e for e in info["entries"] if e), None) or info
                    picked, head_fb = self._pick_working_format(info, expected_clen=expected_clen)
                    if picked is not None:
                        return picked[0], picked[1], picked[2], True
                    if head_fb is not None and best_fallback is None:
                        best_fallback = head_fb
            except Exception as exc:
                last_exc = exc
                self._reset_thread_ydl()
            if not is_yt:
                break

        # If all retries only yielded byte-capped URLs, still fall back rather than failing
        # outright — marked full_range_ok=False so it is never cached for hours.
        if best_fallback is not None:
            return best_fallback[0], best_fallback[1], best_fallback[2], False

        # Final in-process fallback with explicit visionos/web player clients.
        mod = _get_ytdlp_module()
        if mod is not None and is_yt:
            try:
                retry_ydl = mod.YoutubeDL(
                    {
                        "format": "bestaudio[protocol=https]/bestaudio/best",
                        "quiet": True,
                        "no_warnings": True,
                        "noplaylist": True,
                        "source_address": "0.0.0.0",
                        "socket_timeout": 12,
                        "extractor_args": {"youtube": {"player_client": ["visionos", "web"]}},
                    }
                )
                info2 = retry_ydl.extract_info(track_path, download=False)
                if isinstance(info2, dict):
                    picked2, head_fb2 = self._pick_working_format(info2, expected_clen=expected_clen)
                    if picked2 is not None:
                        return picked2[0], picked2[1], picked2[2], True
                    if head_fb2 is not None:
                        return head_fb2[0], head_fb2[1], head_fb2[2], False
            except Exception as exc:
                last_exc = exc

        # Fallback: subprocess yt-dlp -g (if yt-dlp is a standalone binary)
        ytdlp = shutil.which("yt-dlp")
        if not ytdlp:
            if last_exc is not None:
                raise RuntimeError(str(last_exc))
            raise RuntimeError("yt-dlp is not installed")
        res = subprocess.run(
            [
                ytdlp,
                "--force-ipv4",
                "--no-playlist",
                "--no-warnings",
                "-g",
                "-f",
                "bestaudio[protocol=https]/bestaudio/best",
                "--",
                track_path,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=25,
            text=True,
        )
        if res.returncode != 0:
            err = (res.stderr or "").strip().splitlines()
            raise RuntimeError(err[-1] if err else "yt-dlp resolution failed")
        lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
        if not lines:
            raise RuntimeError("yt-dlp returned no stream URL")
        full_ok = self._probe_stream_url(lines[0], {}, self._extract_expected_clen(lines[0])) == "ok"
        return lines[0], 0.0, {}, full_ok

    def resolve_metadata(self, url: str) -> dict[str, Any] | None:
        """Resolve a single pasted URL (YouTube, SoundCloud, direct stream, local file)."""
        url = (url or "").strip()
        if not url:
            return None
        if url.startswith("/") or url.startswith("file://"):
            p = url.removeprefix("file://")
            return {
                "title": Path(p).stem,
                "artist": "",
                "album": "",
                "path": p,
                "duration_secs": 0,
                "stream": False,
                "provider_meta": {"provider": "local"},
            }

        info: dict[str, Any] | None = None
        ydl = self._get_thread_ydl()
        if ydl is not None:
            try:
                raw = ydl.extract_info(url, download=False)
                if isinstance(raw, dict):
                    info = raw
            except Exception:
                info = None

        if info is None and shutil.which("yt-dlp"):
            try:
                out = subprocess.check_output(
                    ["yt-dlp", "--force-ipv4", "--no-playlist", "-j", "-f", "bestaudio/best", "--", url],
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                    text=True,
                )
                info = json.loads(out.splitlines()[0])
            except Exception:
                info = None

        if not info:
            return {"title": url, "artist": "", "path": url, "duration_secs": 0, "stream": True}

        vid = str(info.get("id") or extract_video_id(url))
        is_yt = bool(vid and ("youtube" in str(info.get("extractor_key") or "").lower() or extract_video_id(url)))
        canonical = f"https://music.youtube.com/watch?v={vid}" if is_yt else url
        dur = float(info.get("duration") or 0)
        # Prime the stream URL cache only if head + tail probes confirm the URL is not byte-capped.
        picked, _head_fb = self._pick_working_format(info)
        if picked is not None:
            self._store_cached_url(self._cache_key(canonical), picked[0], picked[1] or dur, picked[2])
        return {
            "title": str(info.get("track") or info.get("title") or url),
            "artist": str(info.get("artist") or info.get("uploader") or "").removesuffix(" - Topic").strip(),
            "album": str(info.get("album") or ""),
            "path": canonical,
            "album_art_url": _best_thumb(None, vid) if is_yt else str(info.get("thumbnail") or ""),
            "duration_secs": int(dur),
            "stream": True,
            "provider_meta": {"provider": "ytmusic" if is_yt else "radio"},
        }

    def is_cached_stream(self, track_path: str) -> bool:
        track_path = (track_path or "").strip()
        if not track_path or track_path.startswith("/") or track_path.startswith("file://"):
            return True
        if not any(host in track_path for host in STREAM_HOSTS):
            return True
        return self._get_cached_url(self._cache_key(track_path)) is not None

    def resolve_stream_info(
        self, track_path: str, *, force_fresh: bool = False, expected_clen: int | None = None
    ) -> tuple[str, float, dict[str, str], bool]:
        """Resolve track_path -> (media_url, duration_secs, http_headers, was_cached)."""
        track_path = (track_path or "").strip()
        if not track_path:
            raise ValueError("empty track path")
        if track_path.startswith("/") or track_path.startswith("file://"):
            return track_path.removeprefix("file://"), 0.0, {}, True
        if not any(host in track_path for host in STREAM_HOSTS):
            return track_path, 0.0, {}, True

        key = self._cache_key(track_path)
        if force_fresh:
            with self._url_lock:
                self._url_cache.pop(key, None)
        else:
            hit = self._get_cached_url(key)
            if hit is not None:
                return hit[0], hit[1], hit[2], True

        wait_ev: threading.Event | None = None
        with self._url_lock:
            if key in self._url_inflight:
                wait_ev = self._url_inflight[key]
            else:
                self._url_inflight[key] = threading.Event()

        if wait_ev is not None:
            wait_ev.wait(timeout=25.0)
            if not force_fresh:
                hit = self._get_cached_url(key)
                if hit is not None:
                    return hit[0], hit[1], hit[2], True
            # If the in-flight request failed (or caller explicitly needs fresh), claim a new attempt.
            with self._url_lock:
                if key in self._url_inflight:
                    wait_ev = self._url_inflight[key]
                else:
                    wait_ev = None
                    self._url_inflight[key] = threading.Event()
            if wait_ev is not None:
                wait_ev.wait(timeout=25.0)
                hit = self._get_cached_url(key)
                if hit is not None:
                    return hit[0], hit[1], hit[2], True
                raise RuntimeError("concurrent stream resolution failed")

        try:
            url, dur, hdrs, full_ok = self._extract_stream_info(
                track_path, fresh_session=force_fresh, expected_clen=expected_clen
            )
            if full_ok:
                self._store_cached_url(key, url, dur, hdrs)
            return url, dur, hdrs, False
        finally:
            with self._url_lock:
                ev = self._url_inflight.pop(key, None)
                if ev:
                    ev.set()

    def resolve_stream_url(self, track_path: str) -> str:
        url, _dur, _hdrs, _cached = self.resolve_stream_info(track_path)
        return url

    def invalidate_url(self, track_path: str) -> None:
        key = self._cache_key(track_path)
        with self._url_lock:
            self._url_cache.pop(key, None)

    def prefetch_url(self, track_path: str) -> None:
        track_path = (track_path or "").strip()
        if not track_path or track_path.startswith("/") or track_path.startswith("file://"):
            return
        if not any(host in track_path for host in STREAM_HOSTS):
            return
        key = self._cache_key(track_path)
        if self._get_cached_url(key) is not None:
            return
        with self._url_lock:
            if key in self._url_inflight:
                return

        def _worker() -> None:
            try:
                self.resolve_stream_info(track_path)
            except Exception:
                pass

        try:
            self._prefetch_pool.submit(_worker)
        except RuntimeError:
            pass

    def download_track(self, track: dict[str, Any]) -> str:
        ytdlp = shutil.which("yt-dlp")
        if not ytdlp:
            raise RuntimeError("yt-dlp is not installed")
        music_dir = Path.home() / "Music"
        music_dir.mkdir(parents=True, exist_ok=True)
        path = str(track.get("path") or "")
        if not path:
            raise RuntimeError("no track path")
        subprocess.run(
            [
                ytdlp,
                "--force-ipv4",
                "--no-playlist",
                "-x",
                "--audio-format",
                "opus",
                "--embed-metadata",
                "--embed-thumbnail",
                "-o",
                str(music_dir / "%(artist,uploader)s - %(title)s.%(ext)s"),
                "--",
                path,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=120,
        )
        return str(music_dir)
