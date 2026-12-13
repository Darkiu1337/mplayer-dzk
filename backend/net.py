"""Networking and XDG directory helpers for the standalone Omarchy music backend."""

from __future__ import annotations

import gzip
import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from typing import Any

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
APP_USER_AGENT = "mplayer-dzk/1.1 (+https://github.com/Darkiu1337/mplayer-dzk)"

_ipv4_patched = False


def install_ipv4_preference() -> None:
    """Prefer IPv4 when resolving hostnames so broken IPv6 networks never stall requests."""
    global _ipv4_patched
    if _ipv4_patched:
        return
    _ipv4_patched = True
    orig_getaddrinfo = socket.getaddrinfo

    def _ipv4_first(host, port, family=0, type=0, proto=0, flags=0):
        if family in (0, socket.AF_UNSPEC):
            try:
                res = orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)
                if res:
                    return res
            except OSError:
                pass
        return orig_getaddrinfo(host, port, family, type, proto, flags)

    socket.getaddrinfo = _ipv4_first  # type: ignore[assignment]


def config_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    d = base / "omarchy-music"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    d = base / "omarchy-music"
    d.mkdir(parents=True, exist_ok=True)
    return d


def runtime_dir() -> Path:
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
    d = base / "omarchy-music"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _decode_body(raw: bytes, encoding: str) -> bytes:
    enc = (encoding or "").lower().strip()
    if not raw:
        return raw
    if enc == "gzip":
        return gzip.decompress(raw)
    if enc == "deflate":
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return zlib.decompress(raw, -zlib.MAX_WBITS)
    return raw


def http_json(
    url: str,
    *,
    method: str = "GET",
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    form_body: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, Any]:
    """Perform an HTTP request (with gzip support) and decode JSON -> (status, payload)."""
    if params:
        qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None and v != ""})
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{qs}"

    data: bytes | None = None
    hdrs: dict[str, str] = {
        "User-Agent": USER_AGENT,
        "Accept-Encoding": "gzip, deflate",
    }
    if headers:
        hdrs.update(headers)

    if json_body is not None:
        data = json.dumps(json_body, separators=(",", ":")).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
        if method == "GET":
            method = "POST"
    elif form_body is not None:
        data = urllib.parse.urlencode(form_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        if method == "GET":
            method = "POST"

    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(3 * 1024 * 1024)
            if not raw:
                return resp.status, None
            raw = _decode_body(raw, resp.headers.get("Content-Encoding", ""))
            return resp.status, json.loads(raw.decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        body = None
        try:
            raw = exc.read(256 * 1024)
            if raw:
                raw = _decode_body(raw, exc.headers.get("Content-Encoding", ""))
                body = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            pass
        return exc.code, body
