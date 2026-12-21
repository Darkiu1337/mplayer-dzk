"""Localhost IPv4-only finite-chunk HTTP Range streaming proxy for mpv.

Solves two critical issues when mpv streams YouTube/CDN audio directly:
1. mpv's libcurl has no IPv4-only flag and stalls/403s on broken IPv6 routes
   when yt-dlp signs URLs for the host's IPv4 address.
2. Modern YouTube googlevideo CDN URLs reject HEAD, un-ranged GET, and
   open-ended `Range: bytes=0-` with HTTP 403, requiring finite byte ranges
   (e.g. `Range: bytes=0-524287`).

This tiny 127.0.0.1 ThreadingHTTPServer translates mpv's GET/HEAD/Range
requests into finite IPv4 byte-range chunks, streaming from byte 0 in ~50ms
with instant seeking and full live-radio fallback.
"""

from __future__ import annotations

import http.server
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable

from net import USER_AGENT, install_ipv4_preference

RANGE_REQ_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$", re.I)

FIRST_CHUNK_BYTES = 512 * 1024  # 512 KiB for snappy initial playback start
NEXT_CHUNK_BYTES = 1024 * 1024  # 1 MiB steady-state finite chunks
REFRESH_COOLDOWN_SECS = 2.0
TRANSIENT_HTTP_CODES = (429, 500, 502, 503, 504)
REFRESH_HTTP_CODES = (401, 403, 410)


class _ClientDisconnected(Exception):
    """Raised when mpv closes the local proxy socket."""


@dataclass
class _ProxyEntry:
    url: str
    headers: dict[str, str]
    refresh_fn: Callable[[], tuple[str, dict[str, str]] | None] | None = None
    refresh_lock: threading.Lock = field(default_factory=threading.Lock)
    last_refresh_mono: float = 0.0
    version: int = 0


class _QuietThreadingHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _parse_client_range(header_val: str | None) -> tuple[int, int | None, bool]:
    """Parse HTTP Range header -> (start, end_inclusive_or_None, has_range)."""
    if not header_val:
        return 0, None, False
    m = RANGE_REQ_RE.match(header_val.strip())
    if not m:
        return 0, None, False
    s_raw, e_raw = m.group(1), m.group(2)
    if not s_raw:
        return 0, None, False
    start = max(0, int(s_raw))
    end = int(e_raw) if e_raw else None
    if end is not None and end < start:
        end = start
    return start, end, True


def _parse_content_range(header_val: str | None) -> tuple[int, int, int | None]:
    if not header_val:
        return 0, 0, None
    m = CONTENT_RANGE_RE.match(header_val.strip())
    if not m:
        return 0, 0, None
    s = int(m.group(1))
    e = int(m.group(2))
    tot = int(m.group(3)) if m.group(3).isdigit() else None
    return s, e, tot


class StreamProxy:
    """Ephemeral 127.0.0.1 HTTP Range proxy backed by IPv4-forced urllib."""

    def __init__(self, max_entries: int = 64) -> None:
        install_ipv4_preference()
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _ProxyEntry] = OrderedDict()
        self._max_entries = max_entries
        self._server: _QuietThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int = 0

    def _log(self, msg: str) -> None:
        try:
            sys.stderr.write(f"[stream-proxy] {msg}\n")
            sys.stderr.flush()
        except Exception:
            pass

    def _refresh_entry(
        self, entry: _ProxyEntry, seen_version: int
    ) -> tuple[str, dict[str, str], int] | None:
        """Refresh an entry's upstream URL outside global lock with cooldown."""
        if entry.refresh_fn is None:
            return None
        with entry.refresh_lock:
            with self._lock:
                if entry.version != seen_version:
                    return entry.url, dict(entry.headers), entry.version
                if (time.monotonic() - entry.last_refresh_mono) < REFRESH_COOLDOWN_SECS:
                    return None
                entry.last_refresh_mono = time.monotonic()
            try:
                refreshed = entry.refresh_fn()
            except Exception as exc:
                self._log(f"upstream refresh failed: {exc}")
                return None
            if not refreshed:
                return None
            new_url, new_headers = refreshed
            if not new_url:
                return None
            with self._lock:
                entry.url = new_url
                entry.headers = dict(new_headers or {})
                entry.version += 1
                entry.last_refresh_mono = time.monotonic()
                return entry.url, dict(entry.headers), entry.version

    def ensure_started(self) -> int:
        with self._lock:
            if self._server is not None and self._port > 0:
                return self._port
            proxy_ref = self

            class Handler(http.server.BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def log_message(self, _fmt: str, *_args: Any) -> None:
                    return

                def _open_chunk(
                    self,
                    upstream_url: str,
                    base_headers: dict[str, str],
                    start: int,
                    end: int,
                ) -> Any:
                    req_headers: dict[str, str] = {
                        "User-Agent": base_headers.get("User-Agent") or USER_AGENT,
                        "Accept": base_headers.get("Accept") or "*/*",
                        "Accept-Encoding": "identity",
                        "Range": f"bytes={start}-{end}",
                    }
                    if base_headers.get("Referer"):
                        req_headers["Referer"] = base_headers["Referer"]
                    req = urllib.request.Request(upstream_url, headers=req_headers, method="GET")
                    return urllib.request.urlopen(req, timeout=15.0)

                def _write_all(self, data: bytes) -> None:
                    try:
                        self.wfile.write(data)
                    except OSError as exc:
                        raise _ClientDisconnected() from exc

                def _send_error_close(self, code: int) -> None:
                    try:
                        self.send_response(code)
                        self.send_header("Content-Length", "0")
                        self.send_header("Connection", "close")
                        self.end_headers()
                    except OSError:
                        pass

                def _serve(self, head_only: bool) -> None:
                    path = self.path.split("?", 1)[0]
                    if not path.startswith("/s/"):
                        self._send_error_close(404)
                        return
                    token = path[3:]
                    entry = proxy_ref._get(token)
                    if entry is None:
                        self._send_error_close(404)
                        return
                    with proxy_ref._lock:
                        upstream_url = entry.url
                        base_headers = dict(entry.headers)
                        entry_ver = entry.version

                    req_start, req_end, has_range = _parse_client_range(self.headers.get("Range"))
                    if head_only:
                        first_end = req_start
                    elif req_end is not None:
                        first_end = min(req_end, req_start + FIRST_CHUNK_BYTES - 1)
                    else:
                        first_end = req_start + FIRST_CHUNK_BYTES - 1

                    # Probe / open first finite range chunk (works on YouTube googlevideo AND standard HTTP).
                    # If upstream rejects with 401/403/410, try refreshing the URL once before failing.
                    resp = None
                    for first_attempt in range(2):
                        try:
                            resp = self._open_chunk(upstream_url, base_headers, req_start, first_end)
                            break
                        except urllib.error.HTTPError as exc:
                            if exc.code in REFRESH_HTTP_CODES and first_attempt == 0:
                                refreshed = proxy_ref._refresh_entry(entry, entry_ver)
                                if refreshed is not None:
                                    upstream_url, base_headers, entry_ver = refreshed
                                    continue
                            # If upstream rejects Range (non-rangeable radio returning 400/405/501),
                            # retry plain GET only for non-403 errors.
                            if exc.code in (400, 405, 501) and not head_only and req_start == 0:
                                try:
                                    plain_hdrs = {
                                        "User-Agent": base_headers.get("User-Agent") or USER_AGENT,
                                        "Accept": "*/*",
                                        "Accept-Encoding": "identity",
                                    }
                                    resp = urllib.request.urlopen(
                                        urllib.request.Request(upstream_url, headers=plain_hdrs, method="GET"),
                                        timeout=15.0,
                                    )
                                    break
                                except Exception:
                                    self._send_error_close(exc.code)
                                    return
                            else:
                                proxy_ref._log(f"initial range {req_start}-{first_end} HTTP {exc.code}")
                                self._send_error_close(exc.code)
                                return
                        except Exception as exc:
                            if first_attempt == 0:
                                time.sleep(0.15)
                                continue
                            proxy_ref._log(f"initial range {req_start}-{first_end} failed: {exc}")
                            self._send_error_close(502)
                            return

                    if resp is None:
                        self._send_error_close(502)
                        return

                    try:
                        with resp:
                            status = resp.status
                            ctype = resp.headers.get("Content-Type") or "application/octet-stream"

                            # Non-rangeable stream (e.g. live Icecast/Shoutcast radio returning 200 OK)
                            if status == 200:
                                self.send_response(200)
                                self.send_header("Content-Type", ctype)
                                cl = resp.headers.get("Content-Length")
                                if cl:
                                    self.send_header("Content-Length", cl)
                                self.send_header("Connection", "close")
                                self.end_headers()
                                if head_only:
                                    return
                                while True:
                                    buf = resp.read(65536)
                                    if not buf:
                                        break
                                    self._write_all(buf)
                                return

                            # 206 Partial Content: parse total length and stream seamlessly in finite chunks
                            cr_start, cr_end, total_len = _parse_content_range(resp.headers.get("Content-Range"))
                            if total_len is None or total_len <= 0:
                                # Fallback: forward this single chunk cleanly
                                self.send_response(status)
                                self.send_header("Content-Type", ctype)
                                for h in ("Content-Length", "Content-Range"):
                                    v = resp.headers.get(h)
                                    if v:
                                        self.send_header(h, v)
                                self.send_header("Accept-Ranges", "bytes")
                                self.send_header("Connection", "close")
                                self.end_headers()
                                if not head_only:
                                    while True:
                                        buf = resp.read(65536)
                                        if not buf:
                                            break
                                        self._write_all(buf)
                                return

                            if req_start >= total_len:
                                self._send_error_close(416)
                                return

                            final_end = min(total_len - 1, req_end) if req_end is not None else (total_len - 1)
                            out_len = final_end - req_start + 1

                            if has_range:
                                self.send_response(206)
                                self.send_header("Content-Range", f"bytes {req_start}-{final_end}/{total_len}")
                            else:
                                self.send_response(200)
                            self.send_header("Content-Type", ctype)
                            self.send_header("Content-Length", str(out_len))
                            self.send_header("Accept-Ranges", "bytes")
                            self.send_header("Connection", "close")
                            self.end_headers()

                            if head_only:
                                return

                            # Stream first chunk already opened
                            sent = 0
                            while True:
                                buf = resp.read(65536)
                                if not buf:
                                    break
                                remaining = out_len - sent
                                if remaining <= 0:
                                    break
                                if len(buf) > remaining:
                                    buf = buf[:remaining]
                                self._write_all(buf)
                                sent += len(buf)

                        # Stream remaining chunks in 1 MiB finite IPv4 Range requests.
                        # On 401/403/410, refresh the upstream URL inline (only splicing if
                        # total length matches to avoid mixing containers). On transient
                        # network/5xx errors, retry with short backoff.
                        next_pos = req_start + sent
                        refreshes_used = 0
                        while next_pos <= final_end:
                            chunk_end = min(final_end, next_pos + NEXT_CHUNK_BYTES - 1)
                            chunk_got = 0
                            chunk_refreshed = False
                            attempt = 0
                            while True:
                                req_pos = next_pos + chunk_got
                                try:
                                    with self._open_chunk(upstream_url, base_headers, req_pos, chunk_end) as cresp:
                                        if cresp.status != 206:
                                            raise RuntimeError(f"unexpected upstream status {cresp.status}")
                                        c_start, _c_end, c_total = _parse_content_range(cresp.headers.get("Content-Range"))
                                        if c_start != req_pos or (c_total is not None and c_total != total_len):
                                            raise RuntimeError(
                                                f"upstream range mismatch: got {c_start}/{c_total}, expected {req_pos}/{total_len}"
                                            )
                                        while True:
                                            buf = cresp.read(65536)
                                            if not buf:
                                                break
                                            remaining = (final_end - next_pos + 1) - chunk_got
                                            if remaining <= 0:
                                                break
                                            if len(buf) > remaining:
                                                buf = buf[:remaining]
                                            self._write_all(buf)
                                            chunk_got += len(buf)
                                    break
                                except _ClientDisconnected:
                                    raise
                                except urllib.error.HTTPError as exc:
                                    if exc.code in REFRESH_HTTP_CODES and not chunk_refreshed and refreshes_used < 2:
                                        refreshed = proxy_ref._refresh_entry(entry, entry_ver)
                                        if refreshed is not None:
                                            upstream_url, base_headers, entry_ver = refreshed
                                            chunk_refreshed = True
                                            refreshes_used += 1
                                            continue
                                    if exc.code in TRANSIENT_HTTP_CODES and attempt < 2:
                                        time.sleep(0.15 * (attempt + 1))
                                        attempt += 1
                                        continue
                                    raise
                                except Exception:
                                    if attempt < 2:
                                        time.sleep(0.15 * (attempt + 1))
                                        attempt += 1
                                        continue
                                    raise
                            if chunk_got == 0:
                                proxy_ref._log(f"empty chunk at {next_pos}-{chunk_end}/{total_len}")
                                break
                            next_pos += chunk_got
                    except _ClientDisconnected:
                        pass
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    except Exception as exc:
                        proxy_ref._log(f"stream aborted at {req_start}-{req_end}: {exc}")

                def do_GET(self) -> None:
                    self._serve(head_only=False)

                def do_HEAD(self) -> None:
                    self._serve(head_only=True)

            srv = _QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
            self._server = srv
            self._port = int(srv.server_address[1])
            self._thread = threading.Thread(target=srv.serve_forever, daemon=True, name="stream-proxy")
            self._thread.start()
            return self._port

    def _get(self, token: str) -> _ProxyEntry | None:
        with self._lock:
            entry = self._entries.get(token)
            if entry is not None:
                self._entries.move_to_end(token)
            return entry

    def wrap(
        self,
        upstream_url: str,
        headers: dict[str, str] | None = None,
        refresh_fn: Callable[[], tuple[str, dict[str, str]] | None] | None = None,
    ) -> str:
        """Return a localhost proxy URL for HTTP(S) streams; pass local paths through untouched."""
        url = (upstream_url or "").strip()
        if not url.startswith(("http://", "https://")):
            return url
        port = self.ensure_started()
        token = secrets.token_urlsafe(12)
        with self._lock:
            self._entries[token] = _ProxyEntry(
                url=url,
                headers=dict(headers or {}),
                refresh_fn=refresh_fn,
            )
            self._entries.move_to_end(token)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return f"http://127.0.0.1:{port}/s/{token}"

    def shutdown(self) -> None:
        with self._lock:
            srv = self._server
            self._server = None
            self._port = 0
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
