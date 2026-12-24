<div align="center">

# mplayer-dzk

**Self-contained Omarchy bar & panel music player for YouTube Music — live word-synced lyrics, `mpv`, and `yt-dlp`.**

[![License: MIT](https://img.shields.io/badge/license-MIT-6e7681?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/plugin-Omarchy%20Shell-c8323c?style=flat-square)](#install)
[![Backend](https://img.shields.io/badge/backend-Python%203%20%C2%B7%20mpv%20%C2%B7%20yt--dlp-5eead4?style=flat-square)](#install)

[Features](#features) · [Install](#install) · [Controls](#controls) · [IPC](#ipc)

</div>

<p align="center">
  <img src="docs/bar.png" alt="mplayer-dzk bar widget with live synced lyrics" />
</p>

## Features

| Area | Highlights |
|---|---|
| **Zero-daemon Backend** | Lightweight Python 3 JSON-RPC worker managed directly by `omarchy-shell`, paired with lazy-started `mpv` and TTL-cached stream resolution. |
| **Bar Widget** | Auto-hiding transport controls on left-edge hover, marquee title/artist, animated equalizer, progress underline, and word-by-word synced lyrics. |
| **Synced Lyrics** | Word/syllable timestamps via LyricsPlus with LRCLIB and SponsorBlock intro/break alignment, click-to-seek, and persistent `− / +` sync offset. |
| **Panel & Queue** | Cached tabs for **Now Playing**, **Queue** (reorder & up next), **Search** (YouTube Music / YouTube), and **Browse** (optional private playlists via OAuth). |
| **System Integration** | MPRIS2 media keys & lockscreen controls, audio-focus auto-pause/resume, output device switcher, EQ presets, speed control, and live light/dark theming. |

## Install

```sh
omarchy plugin add https://github.com/Darkiu1337/mplayer-dzk.git --enable --section left --after omarchy.workspaces
~/.config/omarchy/plugins/mplayer-dzk/setup.sh
```

Setup flags:

- `./setup.sh --check` — audit runtime packages (`mpv`, `yt-dlp`, `ffmpeg`, `python3`, `pactl`, `python-dbus`, `python-gobject`)
- `./setup.sh --deps-only` — install missing packages without OAuth or shell reload

## Controls

<details>
<summary><b>Bar & panel controls</b></summary>

| Where | Input | Action |
|---|---|---|
| Bar (left edge) | Hover | Reveal Previous / Play-Pause / Next |
| Bar (title / lyrics) | Left click | Open player panel / Lyrics view |
| Bar | Middle click / Wheel | Next track · Volume (`Shift`: seek ±10s, `Ctrl`: prev/next) |
| Panel | `Space` / `Enter` | Play / pause |
| Panel | `←` / `→` · `↑` / `↓` | Seek ±10s · Volume / list cursor |
| Panel | `Tab` / `Shift+Tab` / `Esc` | Switch tabs / close |
| Queue | `x` / `Delete` · `Ctrl+↑` / `↓` | Remove / reorder track |

</details>

## IPC

```sh
omarchy-shell mplayer-dzk toggle       # playPause | next | previous | search | volumeUp | volumeDown | status
```

## License

MIT — see [LICENSE](LICENSE).
