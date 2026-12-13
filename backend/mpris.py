"""Optional lightweight MPRIS2 D-Bus exporter so media keys & lockscreen work."""

from __future__ import annotations

import math
import threading
from typing import Any, Callable

try:
    import dbus
    import dbus.mainloop.glib
    import dbus.service
    from gi.repository import GLib

    _HAS_DBUS = True
except Exception:
    _HAS_DBUS = False

MPRIS_BUS_NAME = "org.mpris.MediaPlayer2.omarchymusic"
MPRIS_PATH = "/org/mpris/MediaPlayer2"
IFACE_ROOT = "org.mpris.MediaPlayer2"
IFACE_PLAYER = "org.mpris.MediaPlayer2.Player"
IFACE_PROPS = "org.freedesktop.DBus.Properties"


def _db_to_mpris_vol(db: float) -> float:
    if db <= -49.5:
        return 0.0
    return max(0.0, min(2.0, round(10.0 ** (db / 20.0), 4)))


def _mpris_vol_to_db(vol: float) -> float:
    v = float(vol)
    if v <= 0.0035:
        return -50.0
    return max(-50.0, min(6.0, round(20.0 * math.log10(v), 2)))


class MprisBridge:
    """Publishes playback state on D-Bus MPRIS2 when python-dbus + PyGObject are available."""

    def __init__(self, callbacks: dict[str, Callable[..., Any]]) -> None:
        self._callbacks = callbacks
        self._obj: Any = None
        self._loop: Any = None
        self._thread: threading.Thread | None = None
        self._snapshot: dict[str, Any] = {}
        self._last_emitted: dict[str, Any] = {}
        if _HAS_DBUS:
            self._start()

    def _start(self) -> None:
        def _run() -> None:
            try:
                dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
                bus = dbus.SessionBus()
                bus_name = dbus.service.BusName(MPRIS_BUS_NAME, bus=bus)
                self._obj = _MprisObject(bus_name, self)
                self._loop = GLib.MainLoop()
                self._loop.run()
            except Exception:
                self._obj = None
                self._loop = None

        self._thread = threading.Thread(target=_run, daemon=True, name="mpris")
        self._thread.start()

    def update(self, snapshot: dict[str, Any]) -> None:
        self._snapshot = snapshot
        if self._obj and self._loop:
            try:
                GLib.idle_add(self._obj.emit_changed)
            except Exception:
                pass

    def emit_seeked(self, pos_sec: float) -> None:
        if self._obj and self._loop:
            pos_us = max(0, int(float(pos_sec) * 1_000_000))
            try:
                GLib.idle_add(self._obj.emit_seeked, pos_us)
            except Exception:
                pass

    def stop(self) -> None:
        if self._loop:
            try:
                GLib.idle_add(self._loop.quit)
            except Exception:
                pass


if _HAS_DBUS:

    class _MprisObject(dbus.service.Object):  # type: ignore[misc]
        def __init__(self, bus_name: Any, bridge: MprisBridge) -> None:
            super().__init__(bus_name, MPRIS_PATH)
            self._bridge = bridge

        def _live_position_us(self) -> int:
            getter = self._bridge._callbacks.get("get_position")
            if getter:
                try:
                    return max(0, int(float(getter()) * 1_000_000))
                except Exception:
                    pass
            return max(0, int(float(self._bridge._snapshot.get("position") or 0) * 1_000_000))

        def _player_props(self) -> dict[str, Any]:
            snap = self._bridge._snapshot
            st = str(snap.get("state") or "stopped")
            status = "Playing" if st == "playing" else ("Paused" if st == "paused" else "Stopped")
            track = snap.get("track") or {}
            dur_us = int(float(snap.get("duration") or 0) * 1_000_000)
            pos_us = self._live_position_us()
            meta: dict[str, Any] = {
                "mpris:trackid": dbus.ObjectPath("/org/mpris/MediaPlayer2/track/0"),
                "mpris:length": dbus.Int64(max(0, dur_us)),
                "xesam:title": dbus.String(str(track.get("title") or "")),
                "xesam:artist": dbus.Array([dbus.String(str(track.get("artist") or ""))], signature="s"),
                "xesam:album": dbus.String(str(track.get("album") or "")),
            }
            if track.get("album_art_url"):
                meta["mpris:artUrl"] = dbus.String(str(track["album_art_url"]))
            return {
                "PlaybackStatus": dbus.String(status),
                "LoopStatus": dbus.String(
                    "Track" if snap.get("repeat") == "One" else ("Playlist" if snap.get("repeat") == "All" else "None")
                ),
                "Rate": dbus.Double(float(snap.get("speed") or 1.0)),
                "Shuffle": dbus.Boolean(bool(snap.get("shuffle"))),
                "Metadata": dbus.Dictionary(meta, signature="sv"),
                "Volume": dbus.Double(_db_to_mpris_vol(float(snap.get("volume") or 0.0))),
                "Position": dbus.Int64(pos_us),
                "MinimumRate": dbus.Double(0.25),
                "MaximumRate": dbus.Double(2.0),
                "CanGoNext": dbus.Boolean(True),
                "CanGoPrevious": dbus.Boolean(True),
                "CanPlay": dbus.Boolean(True),
                "CanPause": dbus.Boolean(True),
                "CanSeek": dbus.Boolean(bool(snap.get("seekable"))),
                "CanControl": dbus.Boolean(True),
            }

        def _root_props(self) -> dict[str, Any]:
            return {
                "CanQuit": dbus.Boolean(False),
                "CanRaise": dbus.Boolean(False),
                "HasTrackList": dbus.Boolean(False),
                "Identity": dbus.String("Omarchy Music"),
                "DesktopEntry": dbus.String("omarchy-music"),
                "SupportedUriSchemes": dbus.Array([dbus.String("https"), dbus.String("http")], signature="s"),
                "SupportedMimeTypes": dbus.Array([dbus.String("audio/mpeg"), dbus.String("audio/ogg")], signature="s"),
            }

        def emit_changed(self) -> bool:
            try:
                props = self._player_props()
                snap = self._bridge._snapshot
                track = snap.get("track") or {}
                sig = {
                    "PlaybackStatus": str(props["PlaybackStatus"]),
                    "Metadata": (
                        str(track.get("path") or ""),
                        str(track.get("title") or ""),
                        str(track.get("artist") or ""),
                        int(float(snap.get("duration") or 0)),
                    ),
                    "Shuffle": bool(snap.get("shuffle")),
                    "LoopStatus": str(props["LoopStatus"]),
                    "Rate": float(snap.get("speed") or 1.0),
                    "Volume": round(_db_to_mpris_vol(float(snap.get("volume") or 0.0)), 3),
                }
                changed: dict[str, Any] = {}
                for k, v in sig.items():
                    if self._bridge._last_emitted.get(k) != v:
                        changed[k] = props[k]
                if changed:
                    self._bridge._last_emitted = sig
                    self.PropertiesChanged(
                        IFACE_PLAYER,
                        dbus.Dictionary(changed, signature="sv"),
                        dbus.Array([], signature="s"),
                    )
            except Exception:
                pass
            return False

        def emit_seeked(self, pos_us: int) -> bool:
            try:
                self.Seeked(dbus.Int64(pos_us))
            except Exception:
                pass
            return False

        @dbus.service.signal(IFACE_PROPS, signature="sa{sv}as")
        def PropertiesChanged(self, interface_name: str, changed: Any, invalidated: Any) -> None:
            pass

        @dbus.service.signal(IFACE_PLAYER, signature="x")
        def Seeked(self, position: int) -> None:
            pass

        @dbus.service.method(IFACE_PROPS, in_signature="ss", out_signature="v")
        def Get(self, iface: str, prop: str) -> Any:
            if iface == IFACE_ROOT:
                return self._root_props()[prop]
            return self._player_props()[prop]

        @dbus.service.method(IFACE_PROPS, in_signature="s", out_signature="a{sv}")
        def GetAll(self, iface: str) -> Any:
            if iface == IFACE_ROOT:
                return dbus.Dictionary(self._root_props(), signature="sv")
            return dbus.Dictionary(self._player_props(), signature="sv")

        @dbus.service.method(IFACE_PROPS, in_signature="ssv")
        def Set(self, iface: str, prop: str, value: Any) -> None:
            if iface != IFACE_PLAYER:
                return
            if prop == "Volume" and "set_volume_db" in self._bridge._callbacks:
                self._bridge._callbacks["set_volume_db"](_mpris_vol_to_db(float(value)))
            elif prop == "Rate" and "set_speed" in self._bridge._callbacks:
                self._bridge._callbacks["set_speed"](float(value))

        @dbus.service.method(IFACE_PLAYER)
        def PlayPause(self) -> None:
            self._bridge._callbacks["toggle"]()

        @dbus.service.method(IFACE_PLAYER)
        def Play(self) -> None:
            self._bridge._callbacks["play"]()

        @dbus.service.method(IFACE_PLAYER)
        def Pause(self) -> None:
            self._bridge._callbacks["pause"]()

        @dbus.service.method(IFACE_PLAYER)
        def Stop(self) -> None:
            self._bridge._callbacks["stop"]()

        @dbus.service.method(IFACE_PLAYER)
        def Next(self) -> None:
            self._bridge._callbacks["next"]()

        @dbus.service.method(IFACE_PLAYER)
        def Previous(self) -> None:
            self._bridge._callbacks["prev"]()

        @dbus.service.method(IFACE_PLAYER, in_signature="x")
        def Seek(self, offset_us: int) -> None:
            self._bridge._callbacks["seek"](float(offset_us) / 1_000_000.0)

        @dbus.service.method(IFACE_PLAYER, in_signature="ox")
        def SetPosition(self, _track_id: Any, position_us: int) -> None:
            cb = self._bridge._callbacks.get("seek_abs")
            if cb:
                cb(max(0.0, float(position_us) / 1_000_000.0))
