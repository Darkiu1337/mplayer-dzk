"""Lazy-started mpv audio engine over JSON Unix IPC."""

from __future__ import annotations

import ctypes
import json
import math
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


def db_to_mpv_volume(db: float) -> float:
    """Convert dB (-50..+6) to mpv linear percentage (0..130). 0 dB = 100%."""
    if db <= -49.5:
        return 0.0
    # Soft perceptual curve: 10^(db/20) * 100, clamped to mpv's safe range.
    pct = (10.0 ** (db / 20.0)) * 100.0
    return max(0.0, min(130.0, round(pct, 2)))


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
    """Manages a lazy-spawned mpv process and emits playback/buffering/EOF callbacks."""

    def __init__(
        self,
        on_state_change: Callable[[], None],
        on_eof: Callable[[], None],
    ) -> None:
        self._on_state_change = on_state_change
        self._on_eof = on_eof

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
        self.position: float = 0.0
        self.duration: float = 0.0
        self.seekable: bool = False
        self.paused_for_cache: bool = False
        self.seeking: bool = False
        self.core_idle: bool = True
        self.idle_active: bool = True
        self.volume_db: float = 0.0
        self.speed: float = 1.0
        self.eq_preset: str = "Flat"
        self.mono: bool = False
        self.device: str = ""  # normalized sink name (e.g. alsa_output.pci-...)
        self._mpv_device_map: dict[str, str] = {}  # normalized -> mpv full name
        self._devices_list: list[dict[str, Any]] = []
        self._stream_error: str = ""
        self._expecting_eof_ignore: bool = False
        self._loading: bool = False
        self._sync_next_pos: bool = False

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None and self._sock is not None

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

            args = [
                mpv_bin,
                "--idle=yes",
                "--no-video",
                "--no-terminal",
                "--audio-display=no",
                "--ytdl=no",
                "--cache=yes",
                "--demuxer-max-bytes=32MiB",
                "--demuxer-max-back-bytes=16MiB",
                "--volume-max=130",
                f"--volume={db_to_mpv_volume(self.volume_db)}",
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
        for _ in range(60):
            if self._sock_path.exists():
                break
            time.sleep(0.03)
        if not self._sock_path.exists():
            raise RuntimeError("mpv IPC socket did not appear")

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(str(self._sock_path))

        with self._lock:
            self._sock = sock
            self._running = True
            self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
            self._reader_thread.start()

        # Observe essential properties (event-driven, zero polling!)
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

    def _send_async(self, command: list[Any]) -> None:
        with self._lock:
            if not self._sock:
                return
            self._req_id += 1
            payload = (json.dumps({"command": command, "request_id": self._req_id}) + "\n").encode("utf-8")
            try:
                self._sock.sendall(payload)
            except OSError:
                pass

    def _command(self, command: list[Any], timeout: float = 2.0) -> dict[str, Any]:
        ev = threading.Event()
        holder: dict[str, Any] = {}
        with self._lock:
            if not self._sock:
                return {"error": "not running"}
            self._req_id += 1
            rid = self._req_id
            self._pending[rid] = (ev, holder)
            payload = (json.dumps({"command": command, "request_id": rid}) + "\n").encode("utf-8")
            try:
                self._sock.sendall(payload)
            except OSError as exc:
                self._pending.pop(rid, None)
                return {"error": str(exc)}
        ev.wait(timeout=timeout)
        with self._lock:
            self._pending.pop(rid, None)
        return holder

    def _reader_loop(self) -> None:
        buf = b""
        last_time_pos_emit = 0.0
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
                self._handle_mpv_msg(msg, last_time_pos_emit)
                if msg.get("event") == "property-change" and msg.get("name") == "time-pos":
                    last_time_pos_emit = time.monotonic()

        with self._lock:
            self._running = False
            self._sock = None
            self.state = "stopped"
            self.idle_active = True
            self.core_idle = True
            self.paused_for_cache = False
            self.seeking = False

    def _handle_mpv_msg(self, msg: dict[str, Any], last_time_pos_emit: float) -> None:
        rid = msg.get("request_id")
        if rid is not None and "error" in msg:
            with self._lock:
                pair = self._pending.get(int(rid))
            if pair:
                ev, holder = pair
                holder.update(msg)
                ev.set()
            return

        event = msg.get("event")
        if event == "property-change":
            name = msg.get("name")
            val = msg.get("data")
            notify = False
            with self._lock:
                if name == "time-pos":
                    if val is not None:
                        new_pos = max(0.0, float(val))
                        # Re-anchor immediately on the first frame after load/seek,
                        # or whenever position jumps unexpectedly.
                        if self._sync_next_pos or abs(new_pos - self.position) > 1.2:
                            self._sync_next_pos = False
                            notify = True
                        self.position = new_pos
                elif name == "duration":
                    if val is not None and float(val) > 0:
                        self.duration = float(val)
                        notify = True
                elif name == "seekable":
                    new_s = bool(val)
                    if new_s != self.seekable:
                        self.seekable = new_s
                        notify = True
                elif name == "pause":
                    paused = bool(val)
                    if not self.idle_active:
                        new_state = "paused" if paused else "playing"
                        if new_state != self.state:
                            self.state = new_state
                            notify = True
                elif name == "idle-active":
                    self.idle_active = bool(val)
                    if self.idle_active and not self._loading and self.state != "stopped":
                        self.state = "stopped"
                        notify = True
                elif name == "core-idle":
                    prev = self.core_idle
                    self.core_idle = bool(val)
                    if prev != self.core_idle:
                        notify = True
                elif name == "paused-for-cache":
                    prev = self.paused_for_cache
                    self.paused_for_cache = bool(val)
                    if prev != self.paused_for_cache:
                        notify = True
                elif name == "seeking":
                    prev = self.seeking
                    self.seeking = bool(val)
                    if prev != self.seeking:
                        notify = True
                elif name == "audio-device":
                    norm = normalize_sink_name(str(val or ""))
                    if norm and norm != "auto" and norm != "pipewire" and norm != self.device:
                        self.device = norm
                        notify = True
                elif name == "audio-device-list":
                    self._update_device_list(val)
            if notify:
                self._on_state_change()

        elif event == "playback-restart":
            # Exact moment audio begins/resumes after load or seek!
            # Never call self._command() here — _reader_loop is the only reader thread.
            with self._lock:
                self._loading = False
                self.seeking = False
                self.paused_for_cache = False
                self.core_idle = False
                self._sync_next_pos = True
                self._stream_error = ""
                if self.state != "paused":
                    self.state = "playing"
            self._on_state_change()

        elif event == "end-file":
            reason = str(msg.get("reason") or "")
            with self._lock:
                ignore = self._expecting_eof_ignore
                self._expecting_eof_ignore = False
                if not ignore:
                    self._loading = False
            if reason == "eof" and not ignore:
                self._on_eof()
            elif reason == "error":
                with self._lock:
                    self._stream_error = str(msg.get("file_error") or "playback error")
                self._on_state_change()

    def _update_device_list(self, raw: Any) -> None:
        if not isinstance(raw, list):
            return
        dev_map: dict[str, str] = {}
        ordered: list[dict[str, Any]] = []
        seen: set[str] = set()
        # Prefer pipewire/* sinks over pulse/* duplicates
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            full = str(entry.get("name") or "")
            if not full.startswith("pipewire/"):
                continue
            norm = normalize_sink_name(full)
            if norm and norm not in seen:
                seen.add(norm)
                dev_map[norm] = full
                ordered.append({"name": norm, "active": norm == self.device})
        if not ordered:
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                full = str(entry.get("name") or "")
                if not full.startswith("pulse/"):
                    continue
                norm = normalize_sink_name(full)
                if norm and norm not in seen:
                    seen.add(norm)
                    dev_map[norm] = full
                    ordered.append({"name": norm, "active": norm == self.device})
        self._mpv_device_map = dev_map
        self._devices_list = ordered

    # -------------------------------------------------------------- controls

    def load_url(self, media_url: str) -> None:
        self.ensure_started()
        with self._lock:
            self._expecting_eof_ignore = not self.idle_active
            self._loading = True
            self.position = 0.0
            self.seeking = False
            self.paused_for_cache = False
            self._stream_error = ""
            self.state = "playing"
            self.idle_active = False
        self._send_async(["set_property", "pause", False])
        self._send_async(["loadfile", media_url, "replace"])
        self._on_state_change()

    def set_pause(self, paused: bool) -> None:
        if not self.is_running():
            return
        with self._lock:
            self.state = "paused" if paused else "playing"
        self._send_async(["set_property", "pause", paused])
        self._on_state_change()

    def stop(self) -> None:
        with self._lock:
            self._expecting_eof_ignore = not self.idle_active
            self._loading = False
            self.state = "stopped"
            self.position = 0.0
            self.paused_for_cache = False
            self.seeking = False
            self.idle_active = True
        if self.is_running():
            self._send_async(["stop"])
        self._on_state_change()

    def seek_relative(self, delta: float) -> None:
        if not self.is_running():
            return
        with self._lock:
            target = max(0.0, self.position + delta)
            if self.duration > 0:
                target = min(self.duration, target)
            self.position = target
            self.seeking = True
        self._send_async(["seek", delta, "relative"])
        self._on_state_change()

    def seek_absolute(self, target: float) -> None:
        if not self.is_running():
            return
        with self._lock:
            t = max(0.0, float(target))
            if self.duration > 0:
                t = min(self.duration, t)
            self.position = t
            self.seeking = True
        self._send_async(["seek", t, "absolute"])
        self._on_state_change()

    def set_volume_db(self, db: float) -> None:
        db = max(-50.0, min(6.0, float(db)))
        with self._lock:
            self.volume_db = db
        if self.is_running():
            self._send_async(["set_property", "volume", db_to_mpv_volume(db)])
        self._on_state_change()

    def set_speed(self, speed: float) -> None:
        speed = max(0.25, min(2.0, float(speed)))
        with self._lock:
            self.speed = speed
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
        # Use pactl directly so devices work even before lazy mpv starts!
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
            return self.paused_for_cache or self.seeking or (self.state == "playing" and self.core_idle)
