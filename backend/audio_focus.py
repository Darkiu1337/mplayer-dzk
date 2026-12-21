"""Android-style audio focus monitor for mplayer-dzk.

Watches external media/audio streams using two complementary sources:
  1. MPRIS2 D-Bus events (pushed from MprisBridge on the shared GLib loop)
  2. PipeWire / PulseAudio sink-inputs via `pactl subscribe` + `pactl list sink-inputs`

Zero external Python dependencies. Zero polling when idle: pactl events and
D-Bus signals wake the coordinator only when external streams change.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from typing import Callable

DEFAULT_IGNORE_APPS: tuple[str, ...] = (
    "canberra",
    "libcanberra",
    "speech-dispatcher",
    "omarchy-shell",
    "quickshell",
    "superwhisper",
    "voxtype",
    "gsd-media-keys",
)

IGNORED_MEDIA_ROLES: frozenset[str] = frozenset(
    {"event", "notification", "test", "feedback", "alert"}
)

_SINK_INPUT_RE = re.compile(r"^Sink Input #(\d+)")
_PROP_RE = re.compile(r'^\s*([a-zA-Z0-9_.\-]+)\s*=\s*"(.*)"\s*$')


def normalize_ignore_apps(raw: object) -> frozenset[str]:
    """Normalize a comma-separated string or iterable of app tokens."""
    tokens = {t.lower() for t in DEFAULT_IGNORE_APPS}
    items: list[str] = []
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, (list, tuple, set, frozenset)):
        items = [str(part).strip() for part in raw]
    for item in items:
        tok = item.lower()
        if tok:
            tokens.add(tok)
    return frozenset(tokens)


def _matches_ignore(candidates: list[str], ignore_apps: frozenset[str]) -> bool:
    if not ignore_apps:
        return False
    for raw in candidates:
        low = raw.lower()
        if not low:
            continue
        for tok in ignore_apps:
            if tok in low:
                return True
    return False


def parse_sink_inputs(
    text: str,
    *,
    own_pid: int | None = None,
    ignore_apps: frozenset[str] = frozenset(),
) -> list[str]:
    """Return friendly names of active, unmuted foreign sink-inputs."""
    blocks: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    in_props = False

    for line in text.splitlines():
        if _SINK_INPUT_RE.match(line):
            current = {"corked": False, "mute": False, "props": {}}
            blocks.append(current)
            in_props = False
            continue
        if current is None:
            continue
        stripped = line.strip()
        if stripped == "Properties:":
            in_props = True
            continue
        if in_props:
            m = _PROP_RE.match(line)
            if m:
                props = current["props"]
                assert isinstance(props, dict)
                props[m.group(1)] = m.group(2)
            elif stripped and not line.startswith("\t\t") and not line.startswith("        "):
                in_props = False
        if not in_props:
            low = stripped.lower()
            if low.startswith("corked:"):
                current["corked"] = low.endswith("yes")
            elif low.startswith("mute:"):
                current["mute"] = low.endswith("yes")

    own_pid_str = str(own_pid) if own_pid is not None and own_pid > 0 else ""
    active: list[str] = []
    seen: set[str] = set()

    for block in blocks:
        if block["corked"] or block["mute"]:
            continue
        props = block["props"]
        assert isinstance(props, dict)

        role = str(props.get("media.role") or "").strip().lower()
        if role in IGNORED_MEDIA_ROLES:
            continue

        app_name = str(props.get("application.name") or "").strip()
        app_id = str(props.get("application.id") or "").strip()
        node_name = str(props.get("node.name") or "").strip()
        binary = str(props.get("application.process.binary") or "").strip()
        media_name = str(props.get("media.name") or "").strip()
        proc_pid = str(props.get("application.process.id") or "").strip()

        # Skip our own mpv stream.
        if own_pid_str and proc_pid == own_pid_str:
            continue
        if (
            app_name.lower() == "mplayer"
            or app_id.lower() == "mplayer"
            or node_name.lower() == "mplayer"
        ):
            continue

        if _matches_ignore([app_name, app_id, node_name, binary, media_name], ignore_apps):
            continue

        label = app_name or binary or node_name or media_name or "Audio"
        key = label.lower()
        if key not in seen:
            seen.add(key)
            active.append(label)

    return active


class AudioFocusMonitor:
    """Debounced coordinator for external media/audio focus events."""

    def __init__(
        self,
        *,
        on_focus_lost: Callable[[str], None],
        on_focus_gained: Callable[[], None],
        get_own_pid: Callable[[], int | None],
        mpris_pause_delay: float = 0.2,
        audio_pause_delay: float = 0.45,
        resume_delay: float = 0.25,
    ) -> None:
        self._on_focus_lost = on_focus_lost
        self._on_focus_gained = on_focus_gained
        self._get_own_pid = get_own_pid
        self._mpris_pause_delay = max(0.05, float(mpris_pause_delay))
        self._audio_pause_delay = max(0.1, float(audio_pause_delay))
        self._resume_delay = max(0.2, float(resume_delay))

        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = False

        self._enabled = True
        self._mode = "hybrid"  # hybrid | mpris | audio
        self._ignore_apps = normalize_ignore_apps(())

        self._mpris_active: dict[str, str] = {}
        self._audio_active: list[str] = []
        self._audio_dirty = False
        self._audio_dirty_at = 0.0

        self._focus_lost = False
        self._overridden = False
        self._pending_lost_at: float | None = None
        self._pending_gained_at: float | None = None
        self._current_source = ""

        self._pactl_path = shutil.which("pactl") or ""
        self._sub_proc: subprocess.Popen[str] | None = None
        self._sub_thread: threading.Thread | None = None
        self._coord_thread: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._coord_thread is not None:
                return
            self._stop = False
            self._coord_thread = threading.Thread(
                target=self._coord_loop, daemon=True, name="focus-coord"
            )
            self._coord_thread.start()
            self._sync_audio_watcher_locked()

    def stop(self) -> None:
        with self._lock:
            self._stop = True
            proc = self._sub_proc
            self._sub_proc = None
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        self._wake.set()

    def configure(
        self,
        *,
        enabled: bool | None = None,
        mode: str | None = None,
        ignore_apps: object = None,
    ) -> None:
        with self._lock:
            if enabled is not None:
                self._enabled = bool(enabled)
            if mode is not None:
                m = str(mode).strip().lower()
                if m in ("hybrid", "mpris", "audio"):
                    self._mode = m
            if ignore_apps is not None:
                self._ignore_apps = normalize_ignore_apps(ignore_apps)

            if not self._enabled:
                self._focus_lost = False
                self._overridden = False
                self._pending_lost_at = None
                self._pending_gained_at = None
                self._current_source = ""
                self._audio_active = []
                self._audio_dirty = False
            elif self._use_audio_locked():
                self._audio_dirty = True
                self._audio_dirty_at = time.monotonic()

            self._sync_audio_watcher_locked()
        self._wake.set()

    def update_mpris(self, players: dict[str, str]) -> None:
        """Called by MprisBridge with {bus_name: friendly_name} of playing external players."""
        with self._lock:
            self._mpris_active = dict(players)
        self._wake.set()

    def mark_overridden(self) -> None:
        """Suppress re-pausing during the current foreign media session."""
        with self._lock:
            if self._effective_sources_locked()[0]:
                self._overridden = True
                self._pending_lost_at = None
                self._focus_lost = False
                self._pending_gained_at = None

    def has_active_media(self) -> bool:
        with self._lock:
            if not self._enabled:
                return False
            sources, _ = self._effective_sources_locked()
            return bool(sources)

    def _use_mpris_locked(self) -> bool:
        return self._enabled and self._mode in ("hybrid", "mpris")

    def _use_audio_locked(self) -> bool:
        return self._enabled and self._mode in ("hybrid", "audio") and bool(self._pactl_path)

    def _effective_sources_locked(self) -> tuple[list[str], bool]:
        sources: list[str] = []
        seen: set[str] = set()
        from_mpris = False

        if self._use_mpris_locked():
            for bus_name, friendly in self._mpris_active.items():
                if _matches_ignore([bus_name, friendly], self._ignore_apps):
                    continue
                label = friendly or bus_name.removeprefix("org.mpris.MediaPlayer2.").split(".instance")[0]
                key = label.lower()
                if key and key not in seen:
                    seen.add(key)
                    sources.append(label)
                    from_mpris = True

        if self._use_audio_locked():
            for label in self._audio_active:
                key = label.lower()
                if key and key not in seen:
                    seen.add(key)
                    sources.append(label)

        return sources, from_mpris

    def _sync_audio_watcher_locked(self) -> None:
        want = not self._stop and self._use_audio_locked()
        if want:
            if self._sub_thread is None or not self._sub_thread.is_alive():
                self._audio_dirty = True
                self._audio_dirty_at = time.monotonic()
                self._sub_thread = threading.Thread(
                    target=self._audio_sub_loop, daemon=True, name="focus-pactl"
                )
                self._sub_thread.start()
        else:
            proc = self._sub_proc
            self._sub_proc = None
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass

    def _pactl_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["LC_ALL"] = "C"
        return env

    def _audio_sub_loop(self) -> None:
        backoff = 1.0
        while True:
            with self._lock:
                if self._stop or not self._use_audio_locked():
                    self._sub_thread = None
                    return
                pactl = self._pactl_path

            proc: subprocess.Popen[str] | None = None
            try:
                proc = subprocess.Popen(
                    [pactl, "subscribe"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                    env=self._pactl_env(),
                )
                with self._lock:
                    if self._stop or not self._use_audio_locked():
                        proc.terminate()
                        self._sub_thread = None
                        return
                    self._sub_proc = proc
                    self._audio_dirty = True
                    self._audio_dirty_at = time.monotonic()
                self._wake.set()
                backoff = 1.0

                assert proc.stdout is not None
                for line in proc.stdout:
                    if "sink-input" in line:
                        with self._lock:
                            self._audio_dirty = True
                            self._audio_dirty_at = time.monotonic()
                        self._wake.set()
            except Exception:
                pass
            finally:
                with self._lock:
                    if self._sub_proc is proc:
                        self._sub_proc = None
                if proc is not None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass

            with self._lock:
                if self._stop or not self._use_audio_locked():
                    self._sub_thread = None
                    return
            time.sleep(backoff)
            backoff = min(8.0, backoff * 1.5)

    def _query_audio_active(self) -> list[str]:
        with self._lock:
            pactl = self._pactl_path
            ignore_apps = self._ignore_apps
        if not pactl:
            return []
        try:
            proc = subprocess.run(
                [pactl, "list", "sink-inputs"],
                capture_output=True,
                text=True,
                timeout=2.0,
                env=self._pactl_env(),
            )
            if proc.returncode != 0:
                return []
            return parse_sink_inputs(
                proc.stdout,
                own_pid=self._get_own_pid(),
                ignore_apps=ignore_apps,
            )
        except Exception:
            return []

    def _coord_loop(self) -> None:
        while True:
            should_query_audio = False
            emit_lost: str | None = None
            emit_gained = False
            wait_sec: float | None = None

            with self._lock:
                if self._stop:
                    return
                now = time.monotonic()

                if self._audio_dirty and self._use_audio_locked():
                    # Coalesce rapid bursts of PipeWire sink-input events into one query.
                    elapsed = now - self._audio_dirty_at
                    if elapsed >= 0.03:
                        self._audio_dirty = False
                        should_query_audio = True
                    else:
                        wait_sec = max(0.01, 0.03 - elapsed)

            if should_query_audio:
                active_audio = self._query_audio_active()
                with self._lock:
                    if self._stop:
                        return
                    self._audio_active = active_audio

            with self._lock:
                if self._stop:
                    return
                now = time.monotonic()

                if self._enabled:
                    sources, from_mpris = self._effective_sources_locked()
                    if sources:
                        self._pending_gained_at = None
                        self._current_source = sources[0]
                        if not self._focus_lost and not self._overridden:
                            delay = self._mpris_pause_delay if from_mpris else self._audio_pause_delay
                            if self._pending_lost_at is None:
                                self._pending_lost_at = now + delay
                            if now >= self._pending_lost_at:
                                self._focus_lost = True
                                self._pending_lost_at = None
                                emit_lost = self._current_source
                            else:
                                rem = max(0.01, self._pending_lost_at - now)
                                wait_sec = rem if wait_sec is None else min(wait_sec, rem)
                    else:
                        self._pending_lost_at = None
                        self._overridden = False
                        if self._focus_lost:
                            if self._pending_gained_at is None:
                                self._pending_gained_at = now + self._resume_delay
                            if now >= self._pending_gained_at:
                                self._focus_lost = False
                                self._pending_gained_at = None
                                self._current_source = ""
                                emit_gained = True
                            else:
                                rem = max(0.01, self._pending_gained_at - now)
                                wait_sec = rem if wait_sec is None else min(wait_sec, rem)
                        else:
                            self._current_source = ""

                self._wake.clear()

            if emit_lost is not None:
                try:
                    self._on_focus_lost(emit_lost)
                except Exception:
                    pass
            elif emit_gained:
                try:
                    self._on_focus_gained()
                except Exception:
                    pass

            if emit_lost is not None or emit_gained:
                continue

            self._wake.wait(timeout=wait_sec)
