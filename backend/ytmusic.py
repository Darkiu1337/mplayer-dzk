"""YouTube Music & YouTube provider, OAuth playlists, RDAMVM radio, and yt-dlp URL cache."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import tomllib
from collections import OrderedDict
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
    if vid:
        return f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"
    if thumbnails:
        return str(thumbnails[-1].get("url") or "")
    return ""


class YTMusicClient:
    """Self-contained YouTube Music search, radio, OAuth playlists, and stream URL cache."""

    def __init__(self) -> None:
        self._oauth_lock = threading.Lock()
        self._access_token: str = ""
        self._access_expires: float = 0.0
        self._client_id: str = ""
        self._client_secret: str = ""
        self._refresh_token: str = ""
        self._load_or_import_oauth()

        self._url_lock = threading.Lock()
        self._url_inflight: dict[str, threading.Event] = {}
        self._audio_cache_dir = cache_dir() / "audio"
        self._audio_cache_dir.mkdir(parents=True, exist_ok=True)
        self._max_audio_files = 24
        self._max_audio_bytes = 160 * 1024 * 1024

        self._pl_cache_path = cache_dir() / "ytmusic_cache.json"
        self._pl_lock = threading.Lock()
        self._maybe_import_cliamp_cache()

    def _maybe_import_cliamp_cache(self) -> None:
        if self._pl_cache_path.exists():
            return
        src = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "cliamp" / "ytmusic_cache.json"
        if not src.exists():
            return
        try:
            raw = json.loads(src.read_text("utf-8"))
            playlists = []
            for p in raw.get("playlists") or []:
                pid = str(p.get("id") or "")
                if not pid:
                    continue
                playlists.append(
                    {
                        "id": pid,
                        "name": str(p.get("name") or pid),
                        "provider": "ytmusic",
                        "track_count": int(p.get("track_count") or 0),
                    }
                )
            tracks_out: dict[str, Any] = {}
            for pid, entry in (raw.get("tracks") or {}).items():
                items = []
                for it in (entry.get("items") if isinstance(entry, dict) else []) or []:
                    path = str(it.get("Path") or it.get("path") or "")
                    title = str(it.get("Title") or it.get("title") or "")
                    if not path or not title:
                        continue
                    vid = extract_video_id(path)
                    items.append(
                        {
                            "title": title,
                            "artist": str(it.get("Artist") or it.get("artist") or ""),
                            "album": str(it.get("Album") or it.get("album") or ""),
                            "path": path,
                            "album_art_url": str(it.get("AlbumArtURL") or it.get("album_art_url") or "")
                            or _best_thumb(None, vid),
                            "duration_secs": int(it.get("DurationSecs") or it.get("duration_secs") or 0),
                            "stream": True,
                            "provider_meta": {"provider": "ytmusic"},
                        }
                    )
                if items:
                    tracks_out[str(pid)] = {"at": time.time(), "items": items}
            if playlists or tracks_out:
                self._save_pl_cache(
                    {"playlists": playlists, "playlists_at": time.time(), "tracks": tracks_out}
                )
        except Exception:
            pass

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
                if self._client_id and self._client_secret and self._refresh_token:
                    return
            except Exception:
                pass

        # One-time seamless migration if the user previously authenticated cliamp.
        cliamp_dir = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "cliamp"
        cfg_p = cliamp_dir / "config.toml"
        cred_p = cliamp_dir / "ytmusic_credentials.json"
        if cfg_p.exists() and cred_p.exists():
            try:
                cfg = tomllib.loads(cfg_p.read_text("utf-8"))
                ytm = cfg.get("ytmusic") or {}
                cred = json.loads(cred_p.read_text("utf-8"))
                cid = str(ytm.get("client_id") or "")
                csec = str(ytm.get("client_secret") or "")
                rtok = str(cred.get("refresh_token") or "")
                if cid and csec and rtok:
                    self._client_id = cid
                    self._client_secret = csec
                    self._refresh_token = rtok
                    self._save_oauth()
            except Exception:
                pass

    def _save_oauth(self) -> None:
        p = self._creds_path()
        tmp = p.with_suffix(".tmp")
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
            songs = self._innertube_search(query, params=YTM_PARAMS_SONGS, limit=max(8, limit // 2), provider="ytmusic")
            vids = self._innertube_search(query, params=YTM_PARAMS_VIDEOS, limit=max(8, limit // 2), provider="youtube")
            seen = {t["path"] for t in songs}
            return (songs + [v for v in vids if v["path"] not in seen])[:limit]
        # Default: ytmusic songs first (studio ATV tracks!), then videos if few results.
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
            # Segments separated by " • "
            segs = [s.strip() for s in "".join(col_texts[1]).split("•") if s.strip()]
            # Drop leading type labels like "Song", "Video"
            if segs and segs[0].lower() in ("song", "video", "single", "ep"):
                segs = segs[1:]
            # Extract trailing duration mm:ss
            for seg in list(segs):
                d = parse_clock_duration(seg)
                if d > 0:
                    dur_secs = d
                    segs.remove(seg)
                    break
            # Drop view/play counts like "13M plays", "54K views"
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
                        # Strip trailing " • 2:20" if present
                        if " • " in artist:
                            artist = artist.split(" • ", 1)[0].strip()
                        dur_text = "".join(
                            str(x.get("text") or "") for x in ((r.get("lengthText") or {}).get("runs") or [])
                        ).strip()
                        if title:
                            out.append(
                                {
                                    "title": title,
                                    "artist": artist,
                                    "album": "",
                                    "path": f"https://music.youtube.com/watch?v={vid}",
                                    "album_art_url": _best_thumb(None, vid),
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
                tmp = self._pl_cache_path.with_suffix(".tmp")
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
            # Fallback to yt-dlp flat-playlist for public playlists!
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
                [
                    "yt-dlp",
                    "--force-ipv4",
                    "--flat-playlist",
                    "-J",
                    url,
                ],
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

    # ----------------------------------------- Direct URL resolution + cache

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
        if not shutil.which("yt-dlp"):
            return {"title": url, "artist": "", "path": url, "duration_secs": 0, "stream": True}
        try:
            out = subprocess.check_output(
                ["yt-dlp", "--force-ipv4", "--no-playlist", "-j", "-f", "bestaudio/best", url],
                stderr=subprocess.DEVNULL,
                timeout=15,
                text=True,
            )
            info = json.loads(out.splitlines()[0])
            vid = str(info.get("id") or extract_video_id(url))
            canonical = f"https://music.youtube.com/watch?v={vid}" if vid else url
            return {
                "title": str(info.get("track") or info.get("title") or url),
                "artist": str(info.get("artist") or info.get("uploader") or "").removesuffix(" - Topic").strip(),
                "album": str(info.get("album") or ""),
                "path": canonical,
                "album_art_url": _best_thumb(None, vid) if vid else str(info.get("thumbnail") or ""),
                "duration_secs": int(float(info.get("duration") or 0)),
                "stream": True,
                "provider_meta": {"provider": "ytmusic" if vid else "radio"},
            }
        except Exception:
            return {"title": url, "artist": "", "path": url, "duration_secs": 0, "stream": True}

    def _cache_stem(self, track_path: str) -> str:
        vid = extract_video_id(track_path)
        if vid:
            return f"yt_{vid}"
        import hashlib

        return "url_" + hashlib.sha1(track_path.encode("utf-8")).hexdigest()[:16]

    def _find_cached_audio(self, stem: str) -> Path | None:
        for p in self._audio_cache_dir.glob(f"{stem}.*"):
            if p.suffix in (".part", ".tmp", ".ytdl"):
                continue
            if p.is_file() and p.stat().st_size > 1024:
                try:
                    os.utime(p, None)
                except OSError:
                    pass
                return p
        return None

    def _evict_audio_cache(self) -> None:
        files = [
            p
            for p in self._audio_cache_dir.iterdir()
            if p.is_file() and p.suffix not in (".part", ".tmp", ".ytdl")
        ]
        files.sort(key=lambda p: p.stat().st_mtime)
        total_bytes = sum(p.stat().st_size for p in files)
        while files and (len(files) > self._max_audio_files or total_bytes > self._max_audio_bytes):
            victim = files.pop(0)
            try:
                sz = victim.stat().st_size
                victim.unlink()
                total_bytes -= sz
            except OSError:
                pass

    def resolve_stream_url(self, track_path: str) -> str:
        """Resolve track_path to a local cached audio file (for yt-dlp sources) or direct URL."""
        track_path = (track_path or "").strip()
        if not track_path:
            raise ValueError("empty track path")
        if track_path.startswith("/") or track_path.startswith("file://"):
            return track_path.removeprefix("file://")
        if not any(host in track_path for host in ("youtube.com", "youtu.be", "soundcloud.com", "bandcamp.com")):
            return track_path

        stem = self._cache_stem(track_path)
        hit = self._find_cached_audio(stem)
        if hit is not None:
            return str(hit)

        wait_ev: threading.Event | None = None
        with self._url_lock:
            if stem in self._url_inflight:
                wait_ev = self._url_inflight[stem]
            else:
                self._url_inflight[stem] = threading.Event()

        if wait_ev is not None:
            wait_ev.wait(timeout=35.0)
            hit = self._find_cached_audio(stem)
            if hit is not None:
                return str(hit)

        try:
            ytdlp = shutil.which("yt-dlp")
            if not ytdlp:
                raise RuntimeError("yt-dlp is not installed")
            out_tmpl = str(self._audio_cache_dir / f"{stem}.%(ext)s")
            res = subprocess.run(
                [
                    ytdlp,
                    "--force-ipv4",
                    "--no-playlist",
                    "--no-warnings",
                    "-q",
                    "-f",
                    "bestaudio[protocol=https]/bestaudio/best",
                    "-o",
                    out_tmpl,
                    "--",
                    track_path,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=35,
                text=True,
            )
            if res.returncode != 0:
                err = (res.stderr or "").strip().splitlines()
                raise RuntimeError(err[-1] if err else "yt-dlp download failed")
            hit = self._find_cached_audio(stem)
            if hit is None:
                raise RuntimeError("audio file not found after download")
            self._evict_audio_cache()
            return str(hit)
        finally:
            with self._url_lock:
                ev = self._url_inflight.pop(stem, None)
                if ev:
                    ev.set()

    def invalidate_url(self, track_path: str) -> None:
        stem = self._cache_stem(track_path)
        for p in self._audio_cache_dir.glob(f"{stem}.*"):
            try:
                p.unlink()
            except OSError:
                pass

    def prefetch_url(self, track_path: str) -> None:
        if not track_path or track_path.startswith("/"):
            return
        stem = self._cache_stem(track_path)
        if self._find_cached_audio(stem) is not None:
            return
        with self._url_lock:
            if stem in self._url_inflight:
                return

        def _worker() -> None:
            try:
                self.resolve_stream_url(track_path)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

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
                path,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=120,
        )
        return str(music_dir)
