#!/usr/bin/env python3
"""Self-contained stdio JSON-RPC music daemon for the Omarchy plugin.

Zero external pip dependencies. Uses lazy-started mpv for audio playback,
YouTube Music Innertube + OAuth for search/playlists/autoplay, and
LyricsPlus + LRCLIB + SponsorBlock for studio-grade word-synced lyrics.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import signal
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure sibling modules resolve cleanly regardless of cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from audio_focus import AudioFocusMonitor
from lyrics import LyricsEngine
from mpv_client import EQ_PRESETS, MpvClient, legacy_db_to_percent
from mpris import MprisBridge
from net import cache_dir, config_dir, install_ipv4_preference, runtime_dir
from stream_proxy import StreamProxy
from ytmusic import YTMusicClient, extract_video_id

PROVIDERS = [
    {"key": "ytmusic", "name": "YouTube Music", "searchable": True},
    {"key": "youtube", "name": "YouTube", "searchable": True},
    {"key": "yt", "name": "YouTube (All)", "searchable": True},
]


class MusicDaemon:
    def __init__(self) -> None:
        install_ipv4_preference()
        self._io_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._persist_lock = threading.Lock()
        self._state_save_pending = False

        # Dedicated pools so slow downloads/radio never starve playback or lyrics.
        self._fast_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="rpc")
        self._bg_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="bg")

        self._ytm = YTMusicClient()
        self._proxy = StreamProxy()
        self._lyrics = LyricsEngine()
        self._cleanup_stale_sockets()
        self._mpv = MpvClient(
            on_state_change=self._emit_state,
            on_eof=self._on_track_eof,
            on_position_sync=self._emit_position,
            on_stream_error=self._on_stream_error,
        )

        # Playback & queue state
        self._revision = 0
        self._playlist_rev = 0
        self._queue: list[dict[str, Any]] = []
        self._index: int = -1
        self._play_next: list[dict[str, Any]] = []
        self._current_track: dict[str, Any] | None = None
        self._playlist_name: str = ""
        self._shuffle: bool = False
        self._shuffle_history: list[str] = []
        self._shuffle_played: set[str] = set()
        self._repeat: str = "Off"  # Off | All | One
        self._resolving: bool = False
        self._load_gen: int = 0
        self._current_used_cached_url: bool = False
        self._retry_count: int = 0
        self._stream_error: str = ""

        # Persistent user library
        self._favorites: list[dict[str, Any]] = []
        self._fav_paths: set[str] = set()
        self._history: list[dict[str, Any]] = []
        self._lyrics_offsets: dict[str, float] = {}
        self._load_persisted()

        # Android-style audio focus (pause when other media/audio plays)
        self._focus_enabled: bool = True
        self._focus_auto_resume: bool = True
        self._focus_mode: str = "hybrid"
        self._paused_by_focus: bool = False
        self._focus_source: str = ""
        self._focus = AudioFocusMonitor(
            on_focus_lost=self._on_focus_lost,
            on_focus_gained=self._on_focus_gained,
            get_own_pid=self._mpv.process_pid,
        )

        self._mpris = MprisBridge(
            {
                "toggle": self.op_toggle,
                "play": self.op_play,
                "pause": self.op_pause,
                "stop": self.op_stop,
                "next": self.op_next,
                "prev": self.op_prev,
                "seek": self._mpris_seek_rel,
                "seek_abs": self._mpris_seek_abs,
                "get_position": self._mpv.current_position,
                "set_volume": self._mpris_set_volume,
                "set_speed": self._mpris_set_speed,
            },
            on_external_mpris_changed=self._focus.update_mpris,
        )
        self._focus.start()

    def _mpris_seek_rel(self, delta: float) -> None:
        self._mpv.seek_relative(delta)
        self._mpris.emit_seeked(self._mpv.current_position())

    def _mpris_seek_abs(self, target: float) -> None:
        self._mpv.seek_absolute(target)
        self._mpris.emit_seeked(target)

    def _mpris_set_volume(self, pct: float) -> None:
        self._mpv.set_volume(pct)
        self._save_state_async()

    def _mpris_set_speed(self, speed: float) -> None:
        self._mpv.set_speed(speed)
        self._save_state_async()

    def _cleanup_stale_sockets(self) -> None:
        try:
            for sock in runtime_dir().glob("mpv-*.sock"):
                stem = sock.stem
                pid_str = stem.removeprefix("mpv-")
                if pid_str.isdigit():
                    pid = int(pid_str)
                    if pid != os.getpid() and not Path(f"/proc/{pid}").exists():
                        try:
                            sock.unlink()
                        except OSError:
                            pass
        except Exception:
            pass

    # ------------------------------------------------------------ persistence

    def _state_path(self) -> Path:
        return config_dir() / "state.json"

    def _favorites_path(self) -> Path:
        return config_dir() / "favorites.json"

    def _history_path(self) -> Path:
        return config_dir() / "history.json"

    def _lyrics_offsets_path(self) -> Path:
        return cache_dir() / "lyrics_offsets.json"

    def _track_offset_key(self, path: str) -> str:
        p = str(path or "").strip()
        if not p:
            return ""
        vid = extract_video_id(p)
        return f"yt:{vid}" if vid else p

    def _get_track_offset(self, path: str) -> float:
        key = self._track_offset_key(path)
        if not key:
            return 0.0
        with self._state_lock:
            val = self._lyrics_offsets.get(key, 0.0)
        try:
            return round(max(-15.0, min(15.0, float(val))), 2)
        except (TypeError, ValueError):
            return 0.0

    def _set_track_offset(self, path: str, offset_sec: float) -> float:
        key = self._track_offset_key(path)
        if not key:
            return 0.0
        val = round(max(-15.0, min(15.0, float(offset_sec))), 2)
        with self._state_lock:
            self._lyrics_offsets.pop(key, None)
            if abs(val) >= 0.01:
                self._lyrics_offsets[key] = val
            while len(self._lyrics_offsets) > 200:
                oldest = next(iter(self._lyrics_offsets))
                del self._lyrics_offsets[oldest]
            copy = dict(self._lyrics_offsets)
        try:
            self._bg_pool.submit(self._atomic_write_json, self._lyrics_offsets_path(), copy)
        except RuntimeError:
            pass
        return val if abs(val) >= 0.01 else 0.0

    def _atomic_write_json(self, path: Path, data: Any, indent: int | None = None) -> None:
        with self._persist_lock:
            try:
                tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
                tmp.write_text(json.dumps(data, indent=indent), encoding="utf-8")
                tmp.replace(path)
            except Exception:
                pass

    def _load_persisted(self) -> None:
        try:
            if self._favorites_path().exists():
                favs = json.loads(self._favorites_path().read_text("utf-8"))
                if isinstance(favs, list):
                    self._favorites = favs
                    self._fav_paths = {str(t.get("path") or "") for t in favs if isinstance(t, dict)}
        except Exception:
            pass
        try:
            if self._history_path().exists():
                hist = json.loads(self._history_path().read_text("utf-8"))
                if isinstance(hist, list):
                    self._history = hist[:200]
        except Exception:
            pass
        try:
            if self._lyrics_offsets_path().exists():
                offs = json.loads(self._lyrics_offsets_path().read_text("utf-8"))
                if isinstance(offs, dict):
                    cleaned_offs: dict[str, float] = {}
                    for k, v in offs.items():
                        try:
                            fv = round(max(-15.0, min(15.0, float(v))), 2)
                            if abs(fv) >= 0.01:
                                cleaned_offs[str(k)] = fv
                        except (TypeError, ValueError):
                            continue
                    self._lyrics_offsets = cleaned_offs
        except Exception:
            pass
        try:
            if self._state_path().exists():
                st = json.loads(self._state_path().read_text("utf-8"))
                if isinstance(st, dict):
                    if "volume" in st:
                        self._mpv.volume = round(max(0.0, min(100.0, float(st["volume"]))), 1)
                    elif "volume_db" in st:
                        self._mpv.volume = legacy_db_to_percent(float(st["volume_db"]))
                    self._mpv.speed = float(st.get("speed", 1.0))
                    eq = str(st.get("eq_preset") or "Flat")
                    self._mpv.eq_preset = eq if eq in EQ_PRESETS else "Flat"
                    self._mpv.mono = bool(st.get("mono", False))
                    self._shuffle = bool(st.get("shuffle", False))
                    rep = str(st.get("repeat") or "Off")
                    self._repeat = rep if rep in ("Off", "All", "One") else "Off"
                    self._playlist_name = str(st.get("playlist_name") or "")
                    q = st.get("queue")
                    if isinstance(q, list) and q:
                        self._queue = q[:500]
                        idx = int(st.get("index", 0))
                        self._index = max(0, min(len(self._queue) - 1, idx))
                        self._current_track = self._queue[self._index]
        except Exception:
            pass

    def _save_state_async(self) -> None:
        # Coalesce rapid state updates (e.g. volume drag) into a single serialized write.
        with self._state_lock:
            if self._state_save_pending:
                return
            self._state_save_pending = True

        def _write() -> None:
            with self._state_lock:
                self._state_save_pending = False
                payload = {
                    "volume": self._mpv.volume,
                    "speed": self._mpv.speed,
                    "eq_preset": self._mpv.eq_preset,
                    "mono": self._mpv.mono,
                    "shuffle": self._shuffle,
                    "repeat": self._repeat,
                    "playlist_name": self._playlist_name,
                    "index": self._index,
                    "queue": self._queue[:500],
                }
            self._atomic_write_json(self._state_path(), payload)

        try:
            self._bg_pool.submit(_write)
        except RuntimeError:
            pass

    def _save_favorites_async(self) -> None:
        with self._state_lock:
            favs = list(self._favorites)
        try:
            self._bg_pool.submit(self._atomic_write_json, self._favorites_path(), favs, 2)
        except RuntimeError:
            pass

    def _record_history(self, track: dict[str, Any]) -> None:
        entry = {
            "track": dict(track),
            "played_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        with self._state_lock:
            path = str(track.get("path") or "")
            self._history = [h for h in self._history if str((h.get("track") or {}).get("path") or "") != path]
            self._history.insert(0, entry)
            self._history = self._history[:200]
            hist_copy = list(self._history)
        try:
            self._bg_pool.submit(self._atomic_write_json, self._history_path(), hist_copy)
        except RuntimeError:
            pass

    # --------------------------------------------------------------- snapshot

    def _annotate_track(self, track: dict[str, Any] | None, index: int = -1) -> dict[str, Any] | None:
        if not track:
            return None
        out = dict(track)
        out["bookmark"] = str(track.get("path") or "") in self._fav_paths
        if index >= 0:
            out["index"] = index
        return out

    def snapshot(self) -> dict[str, Any]:
        with self._state_lock:
            self._revision += 1
            track = self._annotate_track(self._current_track, self._index)
            dur = self._mpv.duration
            if dur <= 0 and track:
                dur = float(track.get("duration_secs") or track.get("duration") or 0)
            buffering = self._resolving or self._mpv.is_buffering()
            state = self._mpv.state
            if self._resolving and state == "stopped":
                state = "playing"
            err = self._stream_error or self._mpv._stream_error
            pos = self._mpv.current_position()
            snap = {
                "revision": self._revision,
                "playlist_revision": self._playlist_rev,
                "state": state,
                "buffering": buffering,
                "track": track,
                "logical_track": track,
                "position": round(pos, 3),
                "duration": round(dur, 3),
                "epoch": int(self._mpv.epoch),
                "seekable": bool(self._mpv.seekable or (track and dur > 0)),
                "volume": round(self._mpv.volume, 1),
                "playlist": self._playlist_name,
                "index": self._index,
                "total": len(self._queue),
                "play_next_total": len(self._play_next),
                "shuffle": self._shuffle,
                "repeat": self._repeat,
                "mono": self._mpv.mono,
                "speed": self._mpv.speed,
                "eq_preset": self._mpv.eq_preset,
                "eq_bands": EQ_PRESETS.get(self._mpv.eq_preset, EQ_PRESETS["Flat"]),
                "device": self._mpv.device,
                "stream_error": err,
                "oauth_ready": self._ytm.has_oauth(),
                "paused_by_focus": self._paused_by_focus,
                "focus_source": self._focus_source,
            }
        return snap

    def _write_json(self, obj: dict[str, Any]) -> None:
        line = json.dumps(obj, separators=(",", ":")) + "\n"
        with self._io_lock:
            try:
                sys.stdout.write(line)
                sys.stdout.flush()
            except BrokenPipeError:
                os._exit(0)

    def _emit_state(self) -> None:
        snap = self.snapshot()
        self._mpv.mark_state_emitted(float(snap["position"]))
        self._mpris.update(snap)
        self._write_json({"event": "runtime.state", "data": snap})

    def _on_focus_lost(self, source: str) -> None:
        should_pause = False
        with self._state_lock:
            if self._focus_enabled and self._mpv.state == "playing" and not self._resolving:
                self._paused_by_focus = True
                self._focus_source = str(source or "Audio")
                should_pause = True
        if should_pause:
            self._mpv.set_pause(True)
            self._write_json(
                {
                    "event": "runtime.focus",
                    "data": {"action": "paused", "source": str(source or "Audio")},
                }
            )

    def _on_focus_gained(self) -> None:
        should_resume = False
        with self._state_lock:
            if (
                self._focus_enabled
                and self._focus_auto_resume
                and self._paused_by_focus
                and self._mpv.state == "paused"
            ):
                self._paused_by_focus = False
                self._focus_source = ""
                should_resume = True
            else:
                self._paused_by_focus = False
                self._focus_source = ""
        if should_resume:
            self._mpv.set_pause(False)
            self._write_json(
                {
                    "event": "runtime.focus",
                    "data": {"action": "resumed", "source": ""},
                }
            )

    def _clear_focus_pause(self) -> None:
        with self._state_lock:
            self._paused_by_focus = False
            self._focus_source = ""

    def _emit_position(self, pos: float, hard: bool, epoch: int = 0) -> None:
        """Ultra-lightweight clock sync event that bypasses MPRIS and full snapshot rebuilds."""
        self._write_json(
            {
                "event": "runtime.position",
                "data": {"position": round(pos, 3), "hard": bool(hard), "epoch": int(epoch)},
            }
        )

    # --------------------------------------------------------- playback core

    def _reset_shuffle_state_locked(self) -> None:
        self._shuffle_history.clear()
        self._shuffle_played.clear()

    def _prefetch_neighbors(self) -> None:
        with self._state_lock:
            targets: list[dict[str, Any]] = []
            if self._play_next:
                targets.append(dict(self._play_next[0]))
            if self._queue and self._index >= 0:
                nxt = self._index + 1
                if nxt < len(self._queue):
                    targets.append(dict(self._queue[nxt]))
                prv = self._index - 1
                if prv >= 0:
                    targets.append(dict(self._queue[prv]))
        for t in targets[:2]:
            p = str(t.get("path") or "")
            if p:
                self._ytm.prefetch_url(p)
                self._lyrics.prefetch(
                    artist=str(t.get("artist") or ""),
                    title=str(t.get("title") or ""),
                    track_path=p,
                    duration=float(t.get("duration_secs") or 0),
                    album=str(t.get("album") or ""),
                )

    def _play_track_obj(
        self,
        track: dict[str, Any],
        *,
        force_fresh_url: bool = False,
        start_pos: float = 0.0,
        retry_attempt: int = 0,
    ) -> None:
        path = str(track.get("path") or "")
        resume_at = max(0.0, float(start_pos or 0.0))
        with self._state_lock:
            self._load_gen += 1
            gen = self._load_gen
            self._current_track = dict(track)
            self._resolving = True
            self._current_used_cached_url = False
            self._stream_error = ""
            self._retry_count = retry_attempt
            if not force_fresh_url:
                self._paused_by_focus = False
                self._focus_source = ""
            self._mpv.position = resume_at
            if not force_fresh_url or self._mpv.duration <= 0:
                self._mpv.duration = float(track.get("duration_secs") or 0)
            if self._mpv.is_running():
                # Always stop the previous stream immediately on a track switch
                # (including cached/prefetched streams) so no stale time-pos events
                # from the old song can leak into the new track's timeline.
                self._mpv.prepare_load(start_pos=resume_at)

        if not force_fresh_url:
            self._focus.mark_overridden()
            # Start fetching current track lyrics immediately in parallel with yt-dlp resolution
            # whenever duration is already known (or non-YouTube track).
            known_dur = float(track.get("duration_secs") or 0)
            if path and (known_dur > 0 or not extract_video_id(path)):
                self._lyrics.prefetch(
                    artist=str(track.get("artist") or ""),
                    title=str(track.get("title") or ""),
                    track_path=path,
                    duration=known_dur,
                    album=str(track.get("album") or ""),
                )
        self._emit_state()
        self._save_state_async()

        def _refresh_upstream(expected_len: int | None = None) -> tuple[str, dict[str, str]] | None:
            try:
                new_url, _dur, new_hdrs, _cached = self._ytm.resolve_stream_info(
                    path, force_fresh=True, expected_clen=expected_len
                )
                return new_url, new_hdrs
            except Exception:
                return None

        def _worker() -> None:
            try:
                media_url, resolved_dur, http_headers, was_cached = self._ytm.resolve_stream_info(
                    path, force_fresh=force_fresh_url
                )
            except Exception as exc:
                with self._state_lock:
                    if gen != self._load_gen:
                        return
                    self._resolving = False
                    self._stream_error = str(exc)
                self._emit_state()
                return

            with self._state_lock:
                if gen != self._load_gen:
                    return
                self._resolving = False
                self._current_used_cached_url = was_cached
                if resolved_dur > 0 and self._mpv.duration <= 0:
                    self._mpv.duration = resolved_dur
                    if self._current_track is not None:
                        self._current_track["duration_secs"] = int(resolved_dur)
            try:
                play_url = self._proxy.wrap(media_url, http_headers, refresh_fn=_refresh_upstream)
                self._mpv.load_url(play_url, start_pos=resume_at)
            except Exception as exc:
                with self._state_lock:
                    if gen != self._load_gen:
                        return
                    self._stream_error = str(exc)
                self._emit_state()
                return

            if not force_fresh_url:
                self._record_history(track)
                self._prefetch_neighbors()

        self._fast_pool.submit(_worker)

    def _on_stream_error(self, err_text: str) -> None:
        # Auto-retry up to 2 times with a fresh yt-dlp URL, resuming at the
        # interrupted/seeked position so byte-capped or expired URLs never
        # silently cut the song or skip to the next track.
        retry_track: dict[str, Any] | None = None
        resume_pos = 0.0
        next_attempt = 0
        with self._state_lock:
            if self._current_track and self._retry_count < 2 and not self._resolving:
                self._retry_count += 1
                next_attempt = self._retry_count
                retry_track = dict(self._current_track)
                resume_pos = self._mpv.last_error_position()
                dur = self._mpv.duration
                if dur > 0 and resume_pos >= dur - 2.0:
                    resume_pos = max(0.0, dur - 2.0)
        if retry_track is not None:
            self._play_track_obj(
                retry_track,
                force_fresh_url=True,
                start_pos=resume_pos,
                retry_attempt=next_attempt,
            )
            return
        with self._state_lock:
            self._stream_error = err_text
        self._emit_state()

    def _on_track_eof(self) -> None:
        with self._state_lock:
            if self._resolving:
                return
            if self._repeat == "One" and self._current_track:
                track = dict(self._current_track)
                self._play_track_obj(track)
                return
        self.op_next()

    def _seed_autoplay_if_needed(self, seed_track: dict[str, Any]) -> None:
        vid = extract_video_id(str(seed_track.get("path") or ""))
        if not vid:
            return

        def _worker() -> None:
            radio = self._ytm.radio_tracks(vid, limit=25)
            if not radio:
                return
            with self._state_lock:
                existing = {str(t.get("path") or "") for t in self._queue}
                added = [t for t in radio if t["path"] not in existing]
                if added:
                    self._queue.extend(added)
                    self._playlist_rev += 1
            self._emit_state()
            self._prefetch_neighbors()
            self._save_state_async()

        self._bg_pool.submit(_worker)

    # ------------------------------------------------------------ operations

    def op_toggle(self) -> None:
        resuming = False
        with self._state_lock:
            self._paused_by_focus = False
            self._focus_source = ""
            st = self._mpv.state
            cur = self._current_track
            if st == "playing":
                self._mpv.set_pause(True)
            elif st == "paused":
                self._mpv.set_pause(False)
                resuming = True
            elif cur:
                self._play_track_obj(cur)
            elif self._queue:
                self._index = max(0, self._index)
                self._play_track_obj(self._queue[self._index])
        if resuming:
            self._focus.mark_overridden()

    def op_play(self) -> None:
        resuming = False
        with self._state_lock:
            self._paused_by_focus = False
            self._focus_source = ""
            if self._mpv.state == "paused":
                self._mpv.set_pause(False)
                resuming = True
            elif self._mpv.state == "stopped" and self._current_track:
                self._play_track_obj(self._current_track)
            elif self._mpv.state == "stopped" and self._queue:
                self._index = max(0, self._index)
                self._play_track_obj(self._queue[self._index])
        if resuming:
            self._focus.mark_overridden()

    def op_pause(self) -> None:
        self._clear_focus_pause()
        self._mpv.set_pause(True)

    def op_stop(self) -> None:
        with self._state_lock:
            self._paused_by_focus = False
            self._focus_source = ""
            self._load_gen += 1
            self._resolving = False
        self._mpv.stop()

    def op_next(self) -> None:
        with self._state_lock:
            if self._play_next:
                nxt = self._play_next.pop(0)
                self._playlist_rev += 1
                self._play_track_obj(nxt)
                return
            if not self._queue:
                self._mpv.stop()
                return
            if self._shuffle and len(self._queue) > 1:
                cur_path = ""
                if 0 <= self._index < len(self._queue):
                    cur_path = str(self._queue[self._index].get("path") or "")
                elif self._current_track:
                    cur_path = str(self._current_track.get("path") or "")
                if cur_path:
                    self._shuffle_history.append(cur_path)
                    if len(self._shuffle_history) > 100:
                        self._shuffle_history = self._shuffle_history[-100:]
                    self._shuffle_played.add(cur_path)
                choices = [
                    i
                    for i, t in enumerate(self._queue)
                    if i != self._index and str(t.get("path") or "") not in self._shuffle_played
                ]
                if not choices:
                    self._shuffle_played = {cur_path} if cur_path else set()
                    choices = [i for i in range(len(self._queue)) if i != self._index]
                self._index = random.choice(choices)
                chosen_path = str(self._queue[self._index].get("path") or "")
                if chosen_path:
                    self._shuffle_played.add(chosen_path)
            elif self._index + 1 < len(self._queue):
                self._index += 1
            elif self._repeat == "All":
                self._index = 0
            else:
                seed = self._current_track or self._queue[-1]
                self._mpv.stop()
                self._seed_autoplay_and_play(seed)
                return
            track = self._queue[self._index]
        self._play_track_obj(track)

    def _seed_autoplay_and_play(self, seed: dict[str, Any]) -> None:
        vid = extract_video_id(str(seed.get("path") or ""))
        if not vid:
            return

        def _worker() -> None:
            radio = self._ytm.radio_tracks(vid, limit=25)
            if not radio:
                return
            with self._state_lock:
                existing = {str(t.get("path") or "") for t in self._queue}
                added = [t for t in radio if t["path"] not in existing]
                if not added:
                    return
                start_idx = len(self._queue)
                self._queue.extend(added)
                self._index = start_idx
                self._playlist_rev += 1
                track = self._queue[self._index]
            self._play_track_obj(track)

        self._bg_pool.submit(_worker)

    def op_prev(self) -> None:
        with self._state_lock:
            if self._mpv.current_position() > 4.0 and self._mpv.is_running():
                self._mpv.seek_absolute(0.0)
                self._mpris.emit_seeked(0.0)
                return
            if not self._queue:
                return
            if self._shuffle and self._shuffle_history:
                path_to_idx = {str(t.get("path") or ""): i for i, t in enumerate(self._queue)}
                found_idx: int | None = None
                while self._shuffle_history:
                    prev_path = self._shuffle_history.pop()
                    if prev_path in path_to_idx:
                        found_idx = path_to_idx[prev_path]
                        break
                if found_idx is not None:
                    self._index = found_idx
                    track = self._queue[self._index]
                    self._play_track_obj(track)
                    return
            if self._index > 0:
                self._index -= 1
            elif self._repeat == "All":
                self._index = len(self._queue) - 1
            else:
                self._index = 0
            track = self._queue[self._index]
        self._play_track_obj(track)

    def dispatch(self, req_id: Any, op: str, params: dict[str, Any]) -> None:
        if op == "save":
            self._bg_pool.submit(self._run_dispatch, req_id, op, params)
        elif op in (
            "provider.search",
            "provider.playlists",
            "provider.tracks",
            "provider.load",
            "lyrics",
            "url.load",
            "device",
            "deps.check",
        ):
            self._fast_pool.submit(self._run_dispatch, req_id, op, params)
        else:
            self._run_dispatch(req_id, op, params)

    def _reply(self, req_id: Any, ok: bool, result: Any = None, error: str = "") -> None:
        if req_id is None:
            return
        msg: dict[str, Any] = {"id": req_id, "ok": ok}
        if ok:
            msg["result"] = result if result is not None else {"ok": True}
        else:
            msg["error"] = error or "operation failed"
        self._write_json(msg)

    def _run_dispatch(self, req_id: Any, op: str, params: dict[str, Any]) -> None:
        try:
            res = self._handle_op(op, params or {})
            self._reply(req_id, True, res)
        except Exception as exc:
            self._reply(req_id, False, error=str(exc))

    def _handle_op(self, op: str, p: dict[str, Any]) -> dict[str, Any]:
        if op == "state.get":
            return {"snapshot": self.snapshot()}

        if op == "focus.config":
            with self._state_lock:
                if "enabled" in p:
                    self._focus_enabled = bool(p.get("enabled"))
                if "auto_resume" in p:
                    self._focus_auto_resume = bool(p.get("auto_resume"))
                if "mode" in p:
                    m = str(p.get("mode") or "hybrid").strip().lower()
                    if m in ("hybrid", "mpris", "audio"):
                        self._focus_mode = m
                enabled = self._focus_enabled
                mode = self._focus_mode
                auto_resume = self._focus_auto_resume
                if not enabled:
                    self._paused_by_focus = False
                    self._focus_source = ""
            ignore_apps = p.get("ignore_apps")
            self._mpris.set_watch_external(enabled and mode in ("hybrid", "mpris"))
            self._focus.configure(enabled=enabled, mode=mode, ignore_apps=ignore_apps)
            return {
                "ok": True,
                "enabled": enabled,
                "auto_resume": auto_resume,
                "mode": mode,
            }

        if op == "deps.check":
            missing = [b for b in ("mpv", "yt-dlp", "ffmpeg") if not shutil.which(b)]
            return {"missing": missing, "oauth_ready": self._ytm.has_oauth()}

        if op == "toggle":
            self.op_toggle()
            return {"ok": True}
        if op == "play":
            self.op_play()
            return {"ok": True}
        if op == "pause":
            self.op_pause()
            return {"ok": True}
        if op == "stop":
            self.op_stop()
            return {"ok": True}
        if op == "next":
            self.op_next()
            return {"ok": True}
        if op == "prev":
            self.op_prev()
            return {"ok": True}

        if op == "seek":
            self._mpv.seek_relative(float(p.get("value") or 0))
            self._mpris.emit_seeked(self._mpv.current_position())
            return {"ok": True}
        if op == "seek.absolute":
            target = float(p.get("value") or 0)
            self._mpv.seek_absolute(target)
            self._mpris.emit_seeked(target)
            return {"ok": True}
        if op == "volume":
            self._mpv.set_volume(float(p.get("value") if p.get("value") is not None else 75.0))
            self._save_state_async()
            return {"ok": True, "volume": self._mpv.volume}
        if op == "speed":
            self._mpv.set_speed(float(p.get("value") or 1))
            self._save_state_async()
            return {"ok": True, "speed": self._mpv.speed}
        if op == "eq":
            self._mpv.set_eq(str(p.get("name") or "Flat"))
            self._save_state_async()
            return {"ok": True}
        if op == "mono":
            self._mpv.set_mono(not self._mpv.mono)
            self._save_state_async()
            return {"ok": True}

        if op == "shuffle":
            with self._state_lock:
                self._shuffle = not self._shuffle
                if not self._shuffle:
                    self._reset_shuffle_state_locked()
            self._emit_state()
            self._save_state_async()
            return {"ok": True}
        if op == "repeat":
            order = ["Off", "All", "One"]
            with self._state_lock:
                name = str(p.get("name") or "cycle").lower()
                if name == "off":
                    self._repeat = "Off"
                elif name == "all":
                    self._repeat = "All"
                elif name == "one":
                    self._repeat = "One"
                else:
                    self._repeat = order[(order.index(self._repeat) + 1) % len(order)]
            self._emit_state()
            self._save_state_async()
            return {"ok": True}

        if op == "device":
            name = str(p.get("name") or "list")
            if name == "list":
                devs = self._mpv.list_devices()
                self._emit_state()
                return {"ok": True, "devices": devs}
            self._mpv.set_device(name)
            return {"ok": True}

        if op == "playlist.bookmark":
            with self._state_lock:
                track = p.get("track") or self._current_track
                if not isinstance(track, dict) or not track.get("path"):
                    raise ValueError("no track to bookmark")
                path = str(track["path"])
                if path in self._fav_paths:
                    self._fav_paths.discard(path)
                    self._favorites = [t for t in self._favorites if str(t.get("path") or "") != path]
                else:
                    self._fav_paths.add(path)
                    self._favorites.insert(0, dict(track))
            self._save_favorites_async()
            self._emit_state()
            return {"ok": True}

        if op == "save":
            with self._state_lock:
                track = dict(self._current_track) if self._current_track else None
            if not track:
                raise ValueError("no current track")
            dest = self._ytm.download_track(track)
            return {"ok": True, "path": dest}

        if op == "url.load":
            raw = str(p.get("path") or "").strip()
            if not raw:
                raise ValueError("empty URL")
            if "playlist?list=" in raw or "&list=" in raw:
                tracks = self._ytm._ytdlp_playlist(raw)
                if tracks:
                    with self._state_lock:
                        self._queue = tracks
                        self._index = 0
                        self._reset_shuffle_state_locked()
                        self._playlist_name = "url"
                        self._playlist_rev += 1
                    self._play_track_obj(tracks[0])
                    return {"ok": True, "total": len(tracks)}
            meta = self._ytm.resolve_metadata(raw)
            if not meta:
                raise ValueError("could not resolve URL")
            with self._state_lock:
                self._queue = [meta]
                self._index = 0
                self._reset_shuffle_state_locked()
                self._playlist_name = "url"
                self._playlist_rev += 1
            self._play_track_obj(meta)
            self._seed_autoplay_if_needed(meta)
            return {"ok": True}

        if op == "queue.list":
            offset = max(0, int(p.get("offset") or 0))
            limit = max(1, min(500, int(p.get("limit") or 500)))
            with self._state_lock:
                page = [
                    self._annotate_track(t, offset + i)
                    for i, t in enumerate(self._queue[offset : offset + limit])
                ]
                total = len(self._queue)
            return {"tracks": page, "total": total}

        if op == "queue.play":
            idx = int(p.get("index", -1))
            with self._state_lock:
                if idx < 0 or idx >= len(self._queue):
                    raise ValueError("index out of range")
                self._index = idx
                track = self._queue[idx]
            self._play_track_obj(track)
            return {"ok": True}

        if op == "queue.remove":
            idx = int(p.get("index", -1))
            stop_needed = False
            play_replacement: dict[str, Any] | None = None
            with self._state_lock:
                if 0 <= idx < len(self._queue):
                    self._queue.pop(idx)
                    if idx < self._index:
                        self._index -= 1
                    elif idx == self._index:
                        if not self._queue:
                            self._index = -1
                            self._current_track = None
                            stop_needed = True
                        else:
                            self._index = min(self._index, len(self._queue) - 1)
                            replacement = self._queue[self._index]
                            if self._mpv.state in ("playing", "paused") or self._resolving:
                                play_replacement = replacement
                            else:
                                self._current_track = replacement
                    self._playlist_rev += 1
            if stop_needed:
                self.op_stop()
            elif play_replacement is not None:
                self._play_track_obj(play_replacement)
            else:
                self._emit_state()
            self._save_state_async()
            return {"ok": True}

        if op == "queue.move":
            frm = int(p.get("index", -1))
            to = int(p.get("to", -1))
            with self._state_lock:
                if 0 <= frm < len(self._queue) and 0 <= to < len(self._queue) and frm != to:
                    item = self._queue.pop(frm)
                    self._queue.insert(to, item)
                    if self._index == frm:
                        self._index = to
                    elif frm < self._index <= to:
                        self._index -= 1
                    elif to <= self._index < frm:
                        self._index += 1
                    self._playlist_rev += 1
            self._emit_state()
            self._save_state_async()
            return {"ok": True}

        if op == "queue.clear":
            with self._state_lock:
                self._queue = []
                self._index = -1
                self._current_track = None
                self._reset_shuffle_state_locked()
                self._playlist_rev += 1
            self.op_stop()
            self._save_state_async()
            return {"ok": True}

        if op == "playnext.list":
            with self._state_lock:
                items = [self._annotate_track(t, i) for i, t in enumerate(self._play_next)]
            return {"tracks": items, "total": len(items)}

        if op == "playnext.remove":
            idx = int(p.get("index", -1))
            with self._state_lock:
                if 0 <= idx < len(self._play_next):
                    self._play_next.pop(idx)
                    self._playlist_rev += 1
            self._emit_state()
            return {"ok": True}

        if op == "playnext.clear":
            with self._state_lock:
                self._play_next = []
                self._playlist_rev += 1
            self._emit_state()
            return {"ok": True}

        if op == "track.play":
            track = p.get("track")
            if not isinstance(track, dict) or not track.get("path"):
                raise ValueError("invalid track")
            with self._state_lock:
                self._queue = [dict(track)]
                self._index = 0
                self._reset_shuffle_state_locked()
                self._playlist_name = "ytmusic:radio"
                self._playlist_rev += 1
            self._play_track_obj(track)
            self._seed_autoplay_if_needed(track)
            return {"ok": True}

        if op == "track.queue":
            track = p.get("track")
            if not isinstance(track, dict) or not track.get("path"):
                raise ValueError("invalid track")
            with self._state_lock:
                self._play_next.append(dict(track))
                self._playlist_rev += 1
            self._emit_state()
            self._prefetch_neighbors()
            return {"ok": True}

        if op == "provider.list":
            return {"providers": PROVIDERS}

        if op == "provider.search":
            query = str(p.get("query") or "")
            prov = str(p.get("provider") or "ytmusic")
            limit = max(1, min(50, int(p.get("limit") or 20)))
            offset = max(0, int(p.get("offset") or 0))
            tracks = self._ytm.search(query, provider=prov, limit=offset + limit + 1)
            has_more = len(tracks) > offset + limit
            page = [self._annotate_track(t) for t in tracks[offset : offset + limit]]
            return {"tracks": page, "total": len(tracks), "has_more": has_more}

        if op == "provider.playlists":
            pls = list(self._ytm.playlists(force=bool(p.get("force"))))
            with self._state_lock:
                fav_count = len(self._favorites)
            if fav_count > 0:
                pls.insert(0, {"id": "__favorites__", "name": "Favorites", "provider": "ytmusic", "track_count": fav_count})
            return {"playlists": pls}

        if op == "provider.tracks":
            pid = str(p.get("playlist") or "")
            if pid == "__favorites__":
                with self._state_lock:
                    tracks = [self._annotate_track(t, i) for i, t in enumerate(self._favorites)]
                return {"tracks": tracks, "total": len(tracks)}
            tracks = self._ytm.playlist_tracks(pid, force=bool(p.get("force")))
            return {"tracks": [self._annotate_track(t, i) for i, t in enumerate(tracks)], "total": len(tracks)}

        if op == "provider.load":
            pid = str(p.get("playlist") or "")
            idx = max(0, int(p.get("index") or 0))
            if pid == "__favorites__":
                with self._state_lock:
                    tracks = list(self._favorites)
            else:
                tracks = self._ytm.playlist_tracks(pid)
            if not tracks:
                raise ValueError("playlist is empty")
            idx = min(idx, len(tracks) - 1)
            with self._state_lock:
                self._queue = tracks
                self._index = idx
                self._reset_shuffle_state_locked()
                self._playlist_name = f"ytmusic:{pid}"
                self._playlist_rev += 1
            self._play_track_obj(tracks[idx])
            return {"ok": True, "total": len(tracks)}

        if op == "history":
            limit = max(1, min(200, int(p.get("limit") or 80)))
            with self._state_lock:
                return {"history": self._history[:limit]}

        if op == "lyrics.offsets.get":
            with self._state_lock:
                return {"offsets": dict(self._lyrics_offsets)}

        if op == "lyrics.offset.set":
            path = str(p.get("path") or "")
            if not path:
                with self._state_lock:
                    path = str((self._current_track or {}).get("path") or "")
            val = self._set_track_offset(path, float(p.get("offset") or 0.0))
            return {"ok": True, "offset": val}

        if op == "lyrics":
            with self._state_lock:
                track = dict(self._current_track) if self._current_track else None
                dur = self._mpv.duration
            if not track:
                raise ValueError("no lyrics found")
            if dur <= 0:
                dur = float(track.get("duration_secs") or 0)
            track_path = str(track.get("path") or "")
            lines, source = self._lyrics.lookup_with_meta(
                artist=str(track.get("artist") or ""),
                title=str(track.get("title") or ""),
                track_path=track_path,
                duration=dur,
                album=str(track.get("album") or ""),
                force=bool(p.get("force")),
            )
            if not lines:
                raise ValueError("no lyrics found")
            return {"lyrics": lines, "source": source, "offset": self._get_track_offset(track_path)}

        raise ValueError(f"unknown operation: {op}")

    def run(self) -> None:
        self._emit_state()
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            if not isinstance(msg, dict):
                continue
            op = str(msg.get("op") or "")
            if not op:
                continue
            self.dispatch(msg.get("id"), op, msg.get("params") or {})

    def shutdown(self) -> None:
        self._focus.stop()
        self._mpris.stop()
        self._mpv.stop_process()
        self._proxy.shutdown()
        self._ytm.shutdown()
        self._lyrics.shutdown()
        self._fast_pool.shutdown(wait=False, cancel_futures=True)
        self._bg_pool.shutdown(wait=False, cancel_futures=True)


def main() -> None:
    daemon = MusicDaemon()

    def _sig(_signum: int, _frame: Any) -> None:
        daemon.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    try:
        daemon.run()
    finally:
        daemon.shutdown()


if __name__ == "__main__":
    main()
