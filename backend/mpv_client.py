"""Lazy-started mpv audio engine over JSON Unix IPC with monotonic clock sync."""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from net import runtime_dir

PR_SET_PDEATHSIG = 1

# 10-band graphic EQ presets (dB gains at 60, 170, 310, 600, 1k, 3k, 6k, 12k, 14k, 16k Hz).
EQ_FREQS = [60, 170, 310, 600, 1000, 3000, 6000, 12000, 14000, 16000]
EQ_PRESETS: dict[str, list[float]] = {
    "Flat": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "Rock": [4, 3, 1, -1, -1, 1, 3, 4, 4, 4],
    "Pop": [-1, 2, 4, 4, 2, 0, -1, -1, 1, 2],
    "Jazz": [3, 2, 1, 2, -1, -1, 0, 1, 2, 3],
    "Classical": [4, 3, 2, 1, -1, -1, 0, 2, 3, 4],
    "Bass Boost": [6, 5, 4, 2, 0, 0, 0, 0, 0, 0],
    "Treble Boost": [0, 0, 0, 0, 0, 2, 4, 5, 6, 6],
    "Vocal": [-2, -1, 1, 3, 4, 4, 2, 0, -1, -2],
    "Electronic": [5, 4, 1, -1, -2, 1, 2, 4, 5, 5],
    "Acoustic": [3, 2, 1, 1, 2, 2, 3, 3, 2, 1],
    "Hip-Hop": [5, 4, 2, 0, -1, -1, 1, 2, 3, 3],
    "R&B": [4, 5, 3, 0, -1, 1, 2, 2, 3, 3],
    "Loudness": [5, 4, 1, 0, -1, 0, 1, 4, 5, 4],
    "Late Night": [-3, -2, 0, 2, 2, 1, 0, -2, -3, -4],
    "Podcast": [-3, -2, 0, 3, 4, 3, 1, -1, -2, -3],
    "Small Speakers": [-4, -2, 1, 3, 4, 3, 2, 1, 0, -1],
}


def percent_to_mpv_volume(pct: float) -> float:
    """Convert UI volume percentage (0..100) to mpv's volume property (0..100).

    mpv applies a cubic gain curve internally: amplitude = (mpv_vol / 100)^3.
    Mapping mpv_vol = 100 * (pct / 100)^(2/3) yields a balanced quadratic
    perceptual curve (amplitude = (pct / 100)^2):
      100% ->   0.0 dB (unity)
       75% ->  -5.0 dB (normal listening)
       50% -> -12.0 dB (half perceived loudness)
       25% -> -24.1 dB (quiet background)
       10% -> -40.0 dB (whisper quiet, still audible)
        0% ->  muted
    """
    p = max(0.0, min(100.0, float(pct)))
    if p <= 0.1:
        return 0.0
    if p >= 100.0:
        return 100.0
    return round(100.0 * ((p / 100.0) ** (2.0 / 3.0)), 2)


def legacy_db_to_percent(db: float) -> float:
    """Migrate old -50..+6 dB persisted values cleanly into 0..100%."""
    d = float(db)
    if d <= -49.5:
        return 0.0
    if d >= 0.0:
        return 100.0
    # Old db_to_mpv_volume produced (10^(d/20))^3 = 10^(3d/20); map to gentle 0..100%.
    pct = 100.0 * (10.0 ** (d / 20.0))
    return round(max(5.0, min(100.0, pct)), 1)


def _eq_af_string(preset: str, mono: bool) -> str:
    bands = EQ_PRESETS.get(preset) or EQ_PRESETS["Flat"]
    filters: list[str] = []
    if mono:
        filters.append("pan=mono|c0=0.5*c0+0.5*c1")
    for freq, gain in zip(EQ_FREQS, bands):
        if abs(gain) >= 0.1:
            filters.append(f"equalizer=f={freq}:t=q:w=1.2:g={gain:g}")
    if not filters:
        return ""
    return "lavfi=[" + ",".join(filters) + "]"


def _set_pdeathsig() -> None:
    try:
        libc = ctypes.CDLL("libc.so.6")
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
    except Exception:
        pass


def normalize_sink_name(mpv_device: str) -> str:
    """Strip mpv's pipewire/ or pulse/ prefix so pactl friendly names match."""
    dev = (mpv_device or "").strip()
    for prefix in ("pipewire/", "pulse/"):
        if dev.startswith(prefix):
            return dev[len(prefix) :]
    return dev


class MpvClient:
    """Manages a lazy-spawned mpv process with event-driven state & drift-free clock sync."""

    def __init__(
        self,
        on_state_change: Callable[[], None],
        on_eof: Callable[[], None],
        on_position_sync: Callable[[float, bool, int], None] | None = None,
        on_stream_error: Callable[[str], None] | None = None,
    ) -> None:
        self._on_state_change = on_state_change
        self._on_eof = on_eof
        self._on_position_sync = on_position_sync
        self._on_stream_error = on_stream_error

        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._sock: socket.socket | None = None
        self._sock_path: Path = runtime_dir() / f"mpv-{os.getpid()}.sock"
        self._req_id = 0
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._running = False
        self._reader_thread: threading.Thread | None = None

        # Observed playback properties
        self.state: str = "stopped"  # stopped | playing | paused
        self._pos_value: float = 0.0
        self._pos_mono: float = 0.0  # monotonic timestamp when _pos_value was observed
        self._last_emitted_pos: float = 0.0
        self._last_emitted_mono: float = 0.0
        self._sync_next_pos: bool = False
        self._awaiting_audio_advance: bool = False
        self._restart_pos: float = 0.0
        self._seek_landed_pos: float | None = None
        self._active_entry_id: int | None = None
        self._pending_load_req_id: int | None = None
        self._awaiting_entry_id: bool = False
        self.epoch: int = 0  # increments on every track load/stop; tags position events

        self.duration: float = 0.0
        self.seekable: bool = False
        self.paused_for_cache: bool = False
        self.seeking: bool = False
        self.core_idle: bool = True
        self.idle_active: bool = True
        self.volume: float = 75.0  # 0..100% perceptual slider scale
        self.speed: float = 1.0
        self.eq_preset: str = "Flat"
        self.mono: bool = False
        self.device: str = ""  # normalized sink name (e.g. alsa_output.pci-...)
        self._mpv_device_map: dict[str, str] = {}
        self._devices_list: list[dict[str, Any]] = []
        self._stream_error: str = ""
        self._last_error_pos: float = 0.0
        self._loading: bool = False
        self._user_paused: bool = False

    # ------------------------------------------------------------ live clock

    @property
    def position(self) -> float:
        return self.current_position()

    @position.setter
    def position(self, value: float) -> None:
        with self._lock:
            self._pos_value = max(0.0, float(value))
            self._pos_mono = time.monotonic() if self._is_clock_running_locked() else 0.0

    def _is_clock_running_locked(self) -> bool:
        return (
            self.state == "playing"
            and not self._loading
            and not self.paused_for_cache
            and not self.seeking
            and not self.core_idle
            and not self.idle_active
        )

    def current_position(self) -> float:
        with self._lock:
            pos = self._pos_value
            if self._pos_mono > 0.0 and self._is_clock_running_locked():
                elapsed = max(0.0, time.monotonic() - self._pos_mono)
                pos = pos + elapsed * self.speed
                if self.duration > 0.0:
                    pos = min(self.duration, pos)
            return max(0.0, pos)

    def mark_state_emitted(self, pos: float) -> None:
        with self._lock:
            self._last_emitted_pos = pos
            self._last_emitted_mono = time.monotonic()

    # ----------------------------------------------------------- lifecycle

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None and self._sock is not None

    def process_pid(self) -> int | None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return int(self._proc.pid)
            return None

    def _sink_exists(self, norm_name: str) -> bool:
        pactl = shutil.which("pactl")
        if not pactl or not norm_name:
            return False
        try:
            out = subprocess.check_output(
                [pactl, "list", "short", "sinks"], stderr=subprocess.DEVNULL, text=True, timeout=1.5
            )
            for line in out.splitlines():
                parts = line.split("\t")
                if len(parts) >= 2 and parts[1].strip() == norm_name:
                    return True
        except Exception:
            return True
        return False

    def ensure_started(self) -> None:
        with self._lock:
            if self.is_running():
                return
            mpv_bin = shutil.which("mpv")
            if not mpv_bin:
                raise RuntimeError("mpv is not installed")
            if self._sock_path.exists():
                try:
                    self._sock_path.unlink()
                except OSError:
                    pass

            if self.device and not self._sink_exists(self.device):
                self.device = ""

            args = [
                mpv_bin,
                "--no-config",
                "--load-scripts=no",
                "--keep-open=no",
                "--idle=yes",
                "--no-video",
                "--no-terminal",
                "--audio-display=no",
                "--ytdl=no",
                "--audio-client-name=mplayer",
                "--title=mplayer",
                "--cache=yes",
                "--hr-seek=yes",
                "--demuxer-max-bytes=32MiB",
                "--demuxer-max-back-bytes=16MiB",
                "--network-timeout=15",
                "--volume-max=100",
                f"--volume={percent_to_mpv_volume(self.volume)}",
                f"--speed={self.speed}",
                f"--input-ipc-server={self._sock_path}",
            ]
            af = _eq_af_string(self.eq_preset, self.mono)
            if af:
                args.append(f"--af={af}")
            if self.device:
                mpv_dev = self._mpv_device_map.get(self.device) or f"pipewire/{self.device}"
                args.append(f"--audio-device={mpv_dev}")

            self._proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                preexec_fn=_set_pdeathsig,
            )

        # Wait for IPC socket outside lock
        for _ in range(80):
            if self._sock_path.exists():
                break
            time.sleep(0.025)
        if not self._sock_path.exists():
            raise RuntimeError("mpv IPC socket did not appear")

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(str(self._sock_path))

        with self._lock:
            self._sock = sock
            self._running = True
            self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True, name="mpv-ipc")
            self._reader_thread.start()

        # Observe essential properties (event-driven, zero polling)
        for obs_id, prop in enumerate(
            [
                "pause",
                "idle-active",
                "core-idle",
                "paused-for-cache",
                "seeking",
                "duration",
                "seekable",
                "audio-device",
                "audio-device-list",
                "time-pos",
            ],
            start=1,
        ):
            self._send_async(["observe_property", obs_id, prop])

    def stop_process(self) -> None:
        with self._lock:
            self._running = False
            sock = self._sock
            proc = self._proc
            self._sock = None
            self._proc = None
        if sock:
            try:
                sock.close()
            except OSError:
                pass
        if proc:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._sock_path.exists():
            try:
                self._sock_path.unlink()
            except OSError:
                pass

    def _send_async(self, command: list[Any]) -> int:
        with self._lock:
            if not self._sock:
                return 0
            self._req_id += 1
            rid = self._req_id
            payload = (json.dumps({"command": command, "request_id": rid}) + "\n").encode("utf-8")
            try:
                self._sock.sendall(payload)
            except OSError:
                return 0
            return rid

    def _reader_loop(self) -> None:
        buf = b""
        while True:
            with self._lock:
                if not self._running or not self._sock:
                    return
                sock = self._sock
            try:
                chunk = sock.recv(8192)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line.decode("utf-8", errors="replace"))
                except Exception:
                    continue
                self._handle_mpv_msg(msg)

        unexpected = False
        with self._lock:
            unexpected = self._running
            self._running = False
            self._sock = None
            self._loading = False
            self.state = "stopped"
            self.idle_active = True
            self.core_idle = True
            self.paused_for_cache = False
            self.seeking = False
            self._pos_mono = 0.0
        if unexpected:
            self._on_state_change()

    def _handle_mpv_msg(self, msg: dict[str, Any]) -> None:
        rid = msg.get("request_id")
        if rid is not None and "error" in msg:
            rid_int = int(rid)
            with self._lock:
                if self._pending_load_req_id is not None and rid_int == self._pending_load_req_id:
                    self._pending_load_req_id = None
                    data = msg.get("data")
                    if isinstance(data, dict) and data.get("playlist_entry_id") is not None:
                        self._active_entry_id = int(data["playlist_entry_id"])
                        self._awaiting_entry_id = False
                pair = self._pending.get(rid_int)
            if pair:
                ev, holder = pair
                holder.update(msg)
                ev.set()
            return

        event = msg.get("event")
        now = time.monotonic()

        if event == "start-file":
            eid = msg.get("playlist_entry_id")
            if eid is not None:
                with self._lock:
                    if self._awaiting_entry_id or self._active_entry_id is None:
                        self._active_entry_id = int(eid)
                        self._awaiting_entry_id = False
            return

        if event == "property-change":
            name = msg.get("name")
            val = msg.get("data")
            notify_state = False
            pos_sync: tuple[float, bool, int] | None = None

            with self._lock:
                if name == "time-pos":
                    if val is not None and not self._loading:
                        new_pos = max(0.0, float(val))
                        if self.seeking:
                            # Capture mpv's exact landed seek position while seeking=True
                            # so playback-restart (and paused seeks) use the real position.
                            self._seek_landed_pos = new_pos
                        else:
                            prev_pos = self._pos_value
                            self._pos_value = new_pos
                            clock_live = self._is_clock_running_locked()
                            self._pos_mono = now if clock_live else 0.0

                            if clock_live:
                                if self._sync_next_pos:
                                    # Re-anchor immediately on first frame after load/seek/unpause.
                                    # Keep _awaiting_audio_advance if PipeWire hasn't drained yet
                                    # so we lock tightly on the first real advancing frame too.
                                    self._sync_next_pos = False
                                    if abs(new_pos - self._restart_pos) < 0.025:
                                        self._awaiting_audio_advance = True
                                    else:
                                        self._awaiting_audio_advance = False
                                    self._last_emitted_pos = new_pos
                                    self._last_emitted_mono = now
                                    pos_sync = (new_pos, True, self.epoch)
                                elif self._awaiting_audio_advance and new_pos > prev_pos + 0.005:
                                    self._awaiting_audio_advance = False
                                    self._last_emitted_pos = new_pos
                                    self._last_emitted_mono = now
                                    pos_sync = (new_pos, True, self.epoch)
                                else:
                                    # Tight drift detection vs what QML currently interpolates.
                                    age = now - self._last_emitted_mono if self._last_emitted_mono > 0 else 99.0
                                    predicted = self._last_emitted_pos + max(0.0, age) * self.speed
                                    drift = abs(new_pos - predicted)
                                    if drift >= 0.025 or age >= 0.5:
                                        self._last_emitted_pos = new_pos
                                        self._last_emitted_mono = now
                                        pos_sync = (new_pos, drift >= 0.20, self.epoch)
                            elif self._sync_next_pos:
                                # Paused seek landed: push exact position so UI & lyrics match.
                                self._sync_next_pos = False
                                self._last_emitted_pos = new_pos
                                self._last_emitted_mono = now
                                pos_sync = (new_pos, True, self.epoch)

                elif name == "duration":
                    if val is not None and float(val) > 0:
                        new_dur = float(val)
                        if abs(new_dur - self.duration) > 0.25:
                            self.duration = new_dur
                            notify_state = True

                elif name == "seekable":
                    new_s = bool(val)
                    if new_s != self.seekable:
                        self.seekable = new_s
                        notify_state = True

                elif name == "pause":
                    paused = bool(val)
                    if not self.idle_active and not self._loading:
                        new_state = "paused" if paused else "playing"
                        self._user_paused = paused
                        if paused:
                            self._pos_value = self.current_position()
                            self._pos_mono = 0.0
                        else:
                            # Anchor when mpv actually confirms unpause (not before PipeWire uncorks).
                            self._restart_pos = self._pos_value
                            self._pos_mono = now if not self.core_idle else 0.0
                            self._sync_next_pos = True
                            self._awaiting_audio_advance = True
                        if new_state != self.state:
                            self.state = new_state
                            notify_state = True

                elif name == "idle-active":
                    self.idle_active = bool(val)
                    if self.idle_active and not self._loading and self.state != "stopped":
                        self.state = "stopped"
                        self._pos_mono = 0.0
                        notify_state = True

                elif name == "core-idle":
                    prev = self.core_idle
                    self.core_idle = bool(val)
                    if self.core_idle:
                        self._pos_value = self.current_position()
                        self._pos_mono = 0.0
                    elif self._is_clock_running_locked():
                        self._restart_pos = self._pos_value
                        self._pos_mono = now
                        self._sync_next_pos = True
                        self._awaiting_audio_advance = True
                    if prev != self.core_idle and not self._loading:
                        notify_state = True

                elif name == "paused-for-cache":
                    prev = self.paused_for_cache
                    self.paused_for_cache = bool(val)
                    if self.paused_for_cache:
                        self._pos_value = self.current_position()
                        self._pos_mono = 0.0
                    elif self._is_clock_running_locked():
                        self._restart_pos = self._pos_value
                        self._pos_mono = now
                        self._sync_next_pos = True
                        self._awaiting_audio_advance = True
                    if prev != self.paused_for_cache:
                        notify_state = True

                elif name == "seeking":
                    prev = self.seeking
                    self.seeking = bool(val)
                    if self.seeking:
                        self._pos_mono = 0.0
                    elif self._seek_landed_pos is not None:
                        self._pos_value = self._seek_landed_pos
                        self._seek_landed_pos = None
                        if not self._is_clock_running_locked():
                            self._sync_next_pos = False
                            self._last_emitted_pos = self._pos_value
                            self._last_emitted_mono = now
                            pos_sync = (self._pos_value, True, self.epoch)
                    if prev != self.seeking and self.seeking:
                        notify_state = True

                elif name == "audio-device":
                    norm = normalize_sink_name(str(val or ""))
                    if norm and norm not in ("auto", "pipewire", "pulse") and norm != self.device:
                        self.device = norm
                        notify_state = True

                elif name == "audio-device-list":
                    self._update_device_list(val)

            if notify_state:
                self._on_state_change()
            elif pos_sync is not None and self._on_position_sync is not None:
                self._on_position_sync(pos_sync[0], pos_sync[1], pos_sync[2])

        elif event == "playback-restart":
            # Exact moment audio begins/resumes after load or seek!
            with self._lock:
                if self._seek_landed_pos is not None:
                    self._pos_value = self._seek_landed_pos
                    self._seek_landed_pos = None
                self._loading = False
                self.seeking = False
                self.paused_for_cache = False
                self.core_idle = False
                self.idle_active = False
                self._restart_pos = self._pos_value
                self._sync_next_pos = True
                self._awaiting_audio_advance = not self._user_paused
                self._stream_error = ""
                if self._user_paused:
                    self.state = "paused"
                    self._pos_mono = 0.0
                else:
                    self.state = "playing"
                    self._pos_mono = now
                self._last_emitted_pos = self._pos_value
                self._last_emitted_mono = now
            self._on_state_change()

        elif event == "end-file":
            reason = str(msg.get("reason") or "")
            ev_eid = msg.get("playlist_entry_id")
            premature = False
            resume_pos = 0.0
            with self._lock:
                # Ignore stale end-file events from a previous track after prepare_load/load_url!
                if self._awaiting_entry_id:
                    return
                if self._active_entry_id is not None and ev_eid is not None and int(ev_eid) != self._active_entry_id:
                    return
                loading = self._loading
                cur_pos = self.current_position()
                dur = self.duration
                if reason != "stop":
                    self._loading = False
                    self._pos_mono = 0.0
                if reason == "eof" and not loading and dur > 15.0:
                    tol = min(5.0, max(2.0, dur * 0.05))
                    if cur_pos < dur - tol:
                        premature = True
                        resume_pos = max(0.0, cur_pos)
                elif reason == "error":
                    resume_pos = max(0.0, cur_pos)
            if reason == "eof" and not loading and not premature:
                self._on_eof()
            elif premature or reason == "error":
                err_text = "premature eof" if premature else str(msg.get("file_error") or "playback error")
                with self._lock:
                    self._stream_error = err_text
                    self._last_error_pos = resume_pos
                if self._on_stream_error is not None:
                    self._on_stream_error(err_text)
                else:
                    self._on_state_change()

    def _update_device_list(self, raw: Any) -> None:
        if not isinstance(raw, list):
            return
        dev_map: dict[str, str] = {}
        ordered: list[dict[str, Any]] = []
        seen: set[str] = set()
        for prefix in ("pipewire/", "pulse/"):
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                full = str(entry.get("name") or "")
                if not full.startswith(prefix):
                    continue
                norm = normalize_sink_name(full)
                if norm and norm not in seen:
                    seen.add(norm)
                    dev_map[norm] = full
                    ordered.append({"name": norm, "active": norm == self.device})
            if ordered:
                break
        self._mpv_device_map = dev_map
        self._devices_list = ordered

    # -------------------------------------------------------------- controls

    def last_error_position(self) -> float:
        with self._lock:
            return max(0.0, float(self._last_error_pos))

    def prepare_load(self, start_pos: float = 0.0) -> None:
        """Silence previous audio cleanly while resolving the next track without touching pause."""
        start = max(0.0, float(start_pos or 0.0))
        with self._lock:
            self.epoch += 1
            self._loading = True
            self._active_entry_id = None
            self._pending_load_req_id = None
            self._awaiting_entry_id = True
            self._seek_landed_pos = None
            self._user_paused = False
            self.core_idle = True
            self._pos_value = start
            self._restart_pos = start
            self._pos_mono = 0.0
            self._sync_next_pos = True
            self._awaiting_audio_advance = True
            self.seeking = False
            self.paused_for_cache = False
            self._stream_error = ""
            self.state = "playing"
        if self.is_running():
            self._send_async(["stop"])

    def load_url(
        self, media_url: str, http_headers: dict[str, str] | None = None, start_pos: float = 0.0
    ) -> None:
        self.ensure_started()
        start = max(0.0, float(start_pos or 0.0))
        with self._lock:
            self.epoch += 1
            self._loading = True
            self._active_entry_id = None
            self._pending_load_req_id = None
            self._awaiting_entry_id = True
            self._seek_landed_pos = None
            self._user_paused = False
            self.core_idle = True
            self._pos_value = start
            self._restart_pos = start
            self._pos_mono = 0.0
            self._sync_next_pos = True
            self._awaiting_audio_advance = True
            self.seeking = False
            self.paused_for_cache = False
            self._stream_error = ""
            self.state = "playing"
            self.idle_active = False
        self._send_async(["set_property", "pause", False])
        if start > 0.5:
            rid = self._send_async(["loadfile", media_url, "replace", -1, {"start": f"{start:.3f}"}])
        else:
            rid = self._send_async(["loadfile", media_url, "replace"])
        with self._lock:
            if rid:
                self._pending_load_req_id = rid
        self._on_state_change()

    def set_pause(self, paused: bool) -> None:
        if not self.is_running():
            return
        with self._lock:
            self._user_paused = bool(paused)
            self._pos_value = self.current_position()
            self.state = "paused" if paused else "playing"
            # On resume, keep _pos_mono frozen until mpv confirms unpause/core-idle=False
            # so QML does not run ahead during PipeWire uncork and snap backwards.
            self._pos_mono = 0.0
            if not paused:
                self._restart_pos = self._pos_value
                self._sync_next_pos = True
                self._awaiting_audio_advance = True
        self._send_async(["set_property", "pause", paused])
        self._on_state_change()

    def stop(self) -> None:
        with self._lock:
            self.epoch += 1
            self._loading = False
            self._active_entry_id = None
            self._pending_load_req_id = None
            self._awaiting_entry_id = False
            self._seek_landed_pos = None
            self._user_paused = False
            self.state = "stopped"
            self._pos_value = 0.0
            self._restart_pos = 0.0
            self._pos_mono = 0.0
            self._sync_next_pos = False
            self._awaiting_audio_advance = False
            self.paused_for_cache = False
            self.seeking = False
            self.core_idle = True
            self.idle_active = True
        if self.is_running():
            self._send_async(["stop"])
        self._on_state_change()

    def seek_relative(self, delta: float) -> None:
        if not self.is_running():
            return
        with self._lock:
            cur = self.current_position()
            target = max(0.0, cur + float(delta))
            if self.duration > 0:
                target = min(self.duration, target)
            self._pos_value = target
            self._restart_pos = target
            self._seek_landed_pos = None
            self._pos_mono = 0.0
            self.seeking = True
            self._sync_next_pos = True
            self._awaiting_audio_advance = not self._user_paused
        self._send_async(["seek", float(delta), "relative+exact"])
        self._on_state_change()

    def seek_absolute(self, target: float) -> None:
        if not self.is_running():
            return
        with self._lock:
            t = max(0.0, float(target))
            if self.duration > 0:
                t = min(self.duration, t)
            self._pos_value = t
            self._restart_pos = t
            self._seek_landed_pos = None
            self._pos_mono = 0.0
            self.seeking = True
            self._sync_next_pos = True
            self._awaiting_audio_advance = not self._user_paused
        self._send_async(["seek", t, "absolute+exact"])
        self._on_state_change()

    def set_volume(self, pct: float) -> None:
        p = round(max(0.0, min(100.0, float(pct))), 1)
        with self._lock:
            self.volume = p
        if self.is_running():
            self._send_async(["set_property", "volume", percent_to_mpv_volume(p)])
        self._on_state_change()

    def set_speed(self, speed: float) -> None:
        speed = max(0.25, min(2.0, float(speed)))
        now = time.monotonic()
        with self._lock:
            # Snapshot current position under old speed before switching rate.
            self._pos_value = self.current_position()
            self._pos_mono = now if self._is_clock_running_locked() else 0.0
            self.speed = speed
            self._sync_next_pos = True
        if self.is_running():
            self._send_async(["set_property", "speed", speed])
        self._on_state_change()

    def set_eq(self, preset: str) -> None:
        if preset not in EQ_PRESETS:
            preset = "Flat"
        with self._lock:
            self.eq_preset = preset
            af = _eq_af_string(self.eq_preset, self.mono)
        if self.is_running():
            self._send_async(["set_property", "af", af])
        self._on_state_change()

    def set_mono(self, mono: bool) -> None:
        with self._lock:
            self.mono = bool(mono)
            af = _eq_af_string(self.eq_preset, self.mono)
        if self.is_running():
            self._send_async(["set_property", "af", af])
        self._on_state_change()

    def list_devices(self) -> list[dict[str, Any]]:
        pactl = shutil.which("pactl")
        if pactl:
            try:
                default_sink = subprocess.check_output(
                    [pactl, "get-default-sink"], stderr=subprocess.DEVNULL, text=True, timeout=2
                ).strip()
                raw = subprocess.check_output(
                    [pactl, "--format=json", "list", "sinks"], stderr=subprocess.DEVNULL, text=True, timeout=2
                )
                sinks = json.loads(raw)
                active_name = self.device or default_sink
                out = []
                for s in sinks:
                    name = str(s.get("name") or "")
                    if not name:
                        continue
                    out.append({"name": name, "active": name == active_name})
                if out:
                    if not self.device and default_sink:
                        self.device = default_sink
                    return out
            except Exception:
                pass
        with self._lock:
            return [{"name": d["name"], "active": d["name"] == self.device} for d in self._devices_list]

    def set_device(self, sink_name: str) -> None:
        norm = normalize_sink_name(sink_name)
        if not norm:
            return
        with self._lock:
            self.device = norm
            mpv_dev = self._mpv_device_map.get(norm) or f"pipewire/{norm}"
        if self.is_running():
            self._send_async(["set_property", "audio-device", mpv_dev])
        self._on_state_change()

    def is_buffering(self) -> bool:
        with self._lock:
            return (
                self._loading
                or self.paused_for_cache
                or self.seeking
                or (self.state == "playing" and self.core_idle)
            )
