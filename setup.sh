#!/usr/bin/env bash
# Self-contained dependency resolver and YouTube Music OAuth setup for the
# standalone Omarchy music plugin (mplayer-dzk).
set -euo pipefail

CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/omarchy-music"
CREDS_FILE="$CONFIG_DIR/ytmusic.json"
MODE="full"

usage() {
  cat <<'EOF'
Usage: ./setup.sh [options]

Check/install runtime dependencies for mplayer-dzk and optionally configure
YouTube Music Google OAuth for private playlists.

Options:
  --check      Verify dependencies only; exit 1 if any required package is missing
  --deps-only  Install missing dependencies without running OAuth or shell reload
  -h, --help   Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check) MODE="check"; shift ;;
    --deps-only) MODE="deps-only"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
info() { printf '  • %s\n' "$*"; }

bold "mplayer-dzk — Setup"
echo ""

# 1. Check runtime commands and Python MPRIS/audio-focus dependencies
MISSING=()
for bin in mpv yt-dlp ffmpeg python3 pactl; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    case "$bin" in
      python3) MISSING+=(python) ;;
      pactl) MISSING+=(libpulse) ;;
      *) MISSING+=("$bin") ;;
    esac
  fi
done

if command -v python3 >/dev/null 2>&1; then
  python3 -c "import dbus" >/dev/null 2>&1 || MISSING+=(python-dbus)
  python3 -c "import gi" >/dev/null 2>&1 || MISSING+=(python-gobject)
fi

if [[ "${#MISSING[@]}" -gt 0 ]]; then
  bold "Missing runtime packages: ${MISSING[*]}"
  if [[ "$MODE" == "check" ]]; then
    exit 1
  fi
  if command -v pacman >/dev/null 2>&1; then
    echo "Installing via pacman..."
    sudo pacman -S --needed --noconfirm "${MISSING[@]}"
  else
    echo "Please install: ${MISSING[*]}"
    exit 1
  fi
else
  info "All runtime dependencies installed (mpv, yt-dlp, ffmpeg, python3, pactl, python-dbus, python-gobject)."
fi

if [[ "$MODE" == "check" || "$MODE" == "deps-only" ]]; then
  exit 0
fi

# 2. Optional YouTube Music OAuth setup for personal playlists
mkdir -p "$CONFIG_DIR"
echo ""
if [[ -f "$CREDS_FILE" ]]; then
  info "YouTube Music credentials found at $CREDS_FILE"
  read -r -p "Re-authenticate YouTube Music OAuth? [y/N] " ans || ans="n"
else
  echo "YouTube Music search & playback already work without signing in."
  read -r -p "Sign in with Google OAuth to sync your private YouTube Music playlists? [y/N] " ans || ans="n"
fi

if [[ "${ans:-n}" =~ ^[Yy]$ ]]; then
  python3 - <<'PY'
import http.server, json, os, secrets, socket, urllib.parse, urllib.request, webbrowser
from pathlib import Path

# Prefer IPv4
_orig = socket.getaddrinfo
def _v4(h, p, f=0, t=0, pr=0, fl=0):
    if f in (0, socket.AF_UNSPEC):
        try:
            r = _orig(h, p, socket.AF_INET, t, pr, fl)
            if r: return r
        except OSError: pass
    return _orig(h, p, f, t, pr, fl)
socket.getaddrinfo = _v4

cfg_dir = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "omarchy-music"
creds_file = cfg_dir / "ytmusic.json"
existing = {}
if creds_file.exists():
    try: existing = json.loads(creds_file.read_text("utf-8"))
    except Exception: pass

cid = input(f"Google OAuth Client ID [{existing.get('client_id', '')}]: ").strip() or existing.get("client_id", "")
csec = input("Google OAuth Client Secret (leave blank to keep existing): ").strip() or existing.get("client_secret", "")
if not cid or not csec:
    print("Client ID and Client Secret are required for YouTube Data API v3.")
    raise SystemExit(1)

port = 19873
state = secrets.token_urlsafe(24)
redirect_uri = f"http://127.0.0.1:{port}/callback"
auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
    "client_id": cid,
    "redirect_uri": redirect_uri,
    "response_type": "code",
    "scope": "https://www.googleapis.com/auth/youtube.readonly",
    "access_type": "offline",
    "prompt": "consent",
    "state": state,
})

result = {"code": "", "error": "", "done": False}

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if parsed.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        qs = urllib.parse.parse_qs(parsed.query)
        got_state = (qs.get("state") or [""])[0]
        if not secrets.compare_digest(got_state, state):
            result["error"] = "OAuth state mismatch."
            result["done"] = True
            self.send_response(400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<h2>Invalid OAuth state. Please retry setup.</h2>")
            return
        result["code"] = (qs.get("code") or [""])[0]
        result["error"] = (qs.get("error") or [""])[0]
        result["done"] = True
        self.send_response(200 if result["code"] else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        msg = b"<h2>Signed in! You can close this tab.</h2>" if result["code"] else b"<h2>Sign-in failed. Check terminal.</h2>"
        self.wfile.write(msg)
    def log_message(self, *args): pass

srv = http.server.HTTPServer(("127.0.0.1", port), Handler)
srv.timeout = 180
print("\nOpening browser for Google sign-in...")
print(auth_url)
try: webbrowser.open(auth_url)
except Exception: pass
while not result["done"]:
    srv.handle_request()
srv.server_close()

if result["error"]:
    print(f"OAuth error: {result['error']}")
    raise SystemExit(1)
if not result["code"]:
    print("No authorization code received.")
    raise SystemExit(1)

data = urllib.parse.urlencode({
    "client_id": cid,
    "client_secret": csec,
    "code": result["code"],
    "redirect_uri": redirect_uri,
    "grant_type": "authorization_code",
}).encode()
req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data)
with urllib.request.urlopen(req, timeout=15) as r:
    tok = json.loads(r.read())
rt = tok.get("refresh_token") or existing.get("refresh_token", "")
if not rt:
    print("No refresh_token returned.")
    raise SystemExit(1)

tmp = creds_file.with_suffix(".tmp")
tmp.write_text(json.dumps({"client_id": cid, "client_secret": csec, "refresh_token": rt}, indent=2))
os.chmod(tmp, 0o600)
tmp.replace(creds_file)
cache = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")) / "omarchy-music" / "ytmusic_cache.json"
if cache.exists(): cache.unlink()
print("Saved YouTube Music credentials cleanly!")
PY
fi

echo ""
bold "Done! Reloading Omarchy shell..."
if command -v omarchy-restart-shell >/dev/null 2>&1; then
  omarchy-restart-shell >/dev/null 2>&1 &
fi
echo "Press Enter to close."
read -r _ || true
