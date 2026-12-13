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
import threading
import urllib.error
import urllib.request
from collections import OrderedDict
from typing import Any

from net import USER_AGENT, install_ipv4_preference

RANGE_REQ_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$", re.I)

FIRST_CHUNK_BYTES = 512 * 1024  # 512 KiB for snappy initial playback start
NEXT_CHUNK_BYTES = 1024 * 1024  # 1 MiB steady-state finite chunks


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
        self._entries: OrderedDict[str, tuple[str, dict[str, str]]] = OrderedDict()
        self._max_entries = max_entries
        self._server: _QuietThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int = 0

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
                    upstream_url, base_headers = entry

                    req_start, req_end, has_range = _parse_client_range(self.headers.get("Range"))
                    if head_only:
                        first_end = req_start
                    elif req_end is not None:
                        first_end = min(req_end, req_start + FIRST_CHUNK_BYTES - 1)
                    else:
                        first_end = req_start + FIRST_CHUNK_BYTES - 1

                    # Probe / open first finite range chunk (works on YouTube googlevideo AND standard HTTP!)
                    try:
                        resp = self._open_chunk(upstream_url, base_headers, req_start, first_end)
                    except urllib.error.HTTPError as exc:
                        # If upstream rejects Range (416 or non-rangeable radio returning 400/405),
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
                            except Exception:
                                self._send_error_close(exc.code)
                                return
                        else:
                            self._send_error_close(exc.code)
                            return
                    except Exception:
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
                                    self.wfile.write(buf)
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
                                        self.wfile.write(buf)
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
                                self.wfile.write(buf)
                                sent += len(buf)

                        # Stream remaining chunks in 1 MiB finite IPv4 Range requests (with 1 retry)
                        next_pos = req_start + sent
                        while next_pos <= final_end:
                            chunk_end = min(final_end, next_pos + NEXT_CHUNK_BYTES - 1)
                            chunk_got = 0
                            for attempt in range(2):
                                try:
                                    with self._open_chunk(upstream_url, base_headers, next_pos + chunk_got, chunk_end) as cresp:
                                        while True:
                                            buf = cresp.read(65536)
                                            if not buf:
                                                break
                                            remaining = (final_end - next_pos + 1) - chunk_got
                                            if remaining <= 0:
                                                break
                                            if len(buf) > remaining:
                                                buf = buf[:remaining]
                                            self.wfile.write(buf)
                                            chunk_got += len(buf)
                                    break
                                except (BrokenPipeError, ConnectionResetError):
                                    raise
                                except Exception:
                                    if attempt == 1:
                                        raise
                            if chunk_got == 0:
                                break
                            next_pos += chunk_got
                    except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
                        pass
                    except Exception:
                        pass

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

    def _get(self, token: str) -> tuple[str, dict[str, str]] | None:
        with self._lock:
            entry = self._entries.get(token)
            if entry is not None:
                self._entries.move_to_end(token)
            return entry

    def wrap(self, upstream_url: str, headers: dict[str, str] | None = None) -> str:
        """Return a localhost proxy URL for HTTP(S) streams; pass local paths through untouched."""
        url = (upstream_url or "").strip()
        if not url.startswith(("http://", "https://")):
            return url
        port = self.ensure_started()
        token = secrets.token_urlsafe(12)
        with self._lock:
            self._entries[token] = (url, dict(headers or {}))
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
