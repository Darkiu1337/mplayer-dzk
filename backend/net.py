"""Networking and XDG directory helpers for the standalone Omarchy music backend."""

from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
APP_USER_AGENT = "omarchy-music/1.0 (+https://github.com/Darkiu1337/omarchy-cliamp)"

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
    """Perform an HTTP request and decode a JSON response, returning (status, payload)."""
    if params:
        qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None and v != ""})
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{qs}"

    data: bytes | None = None
    hdrs: dict[str, str] = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)

    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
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
            raw = resp.read(2 * 1024 * 1024)
            if not raw:
                return resp.status, None
            return resp.status, json.loads(raw.decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        body = None
        try:
            raw = exc.read(256 * 1024)
            if raw:
                body = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            pass
        return exc.code, body
