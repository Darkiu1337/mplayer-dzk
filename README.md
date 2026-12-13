# Omarchy Music (`standalone` branch)

A **completely self-contained** Omarchy bar & panel music player for YouTube Music — **no `cliamp` and no `systemd` service required**.

![The player panel](panel.png)

## What it does

- **Self-contained backend (`backend/`).** Pure Python 3 stdlib stdio JSON-RPC daemon spawned and managed directly by `omarchy-shell`, paired with lazy-started **`mpv`** (spawns only when you play, exits cleanly with the shell).
- **Bar widget, right after the workspaces.** Dynamic leading/trailing separators, auto-hiding transport buttons (260 ms hover dwell at the left edge), scrolling title and artist, animated equalizer, live word-by-word synced lyrics, and a thin progress line / dynamic active underline.
- **Fast YouTube Music search & RDAMVM autoplay.** Direct YouTube Music Innertube search (~300 ms, no API key required, returns studio audio tracks) plus automatic similar-song radio queueing.
- **Bounded disk audio cache & prefetching.** Downloads played and upcoming tracks to `~/.cache/omarchy-music/audio/` (24 tracks / 160 MiB LRU) so Next/Prev and seeking anywhere in a track are instant with zero buffering.
- **Studio-grade synced lyrics.** Fetches word/syllable-level timestamps from LyricsPlus (Apple Music / Musixmatch), aligns Official Music Video intros against LRCLIB, and aligns mid-song video breaks via SponsorBlock `music_offtopic`. Includes click-to-seek and persistent `− / +` sync nudge.
- **MPRIS2 D-Bus support.** Media keys and lockscreen controls work out of the box (`org.mpris.MediaPlayer2.omarchymusic`).
- **One-click dependency & OAuth setup.** Missing runtime packages (`mpv`, `yt-dlp`, `ffmpeg`) are detected automatically and can be installed via the in-panel **Setup / Install deps** button (`setup.sh`).

## Requirements

- `mpv`, `yt-dlp`, `ffmpeg`, `python3` (standard Arch repos — resolved automatically by `./setup.sh`).

## Install

```bash
omarchy plugin add https://github.com/Darkiu1337/omarchy-cliamp.git --enable
cd ~/.config/omarchy/plugins/dzk.cliamp
git checkout standalone
./setup.sh
```

> Want to switch back to the `cliamp`-backed version? Run `git checkout main && omarchy-restart-shell`.

## Controls

| Where | Input | Action |
|---|---|---|
| Bar (left `│` edge) | Hover (260 ms) | Reveal Previous / Play-Pause / Next |
| Bar (title) | Left click | Open / close player panel |
| Bar | Middle click | Next track |
| Bar | Right click | Open / close player panel |
| Bar | Wheel | Volume (Shift+wheel: seek ±10 s, Ctrl+wheel: prev/next) |
| Bar (lyrics) | Left click | Open Lyrics card |
| Panel | `Space` / `Enter` | Play / pause |
| Panel | `←` / `→` | Seek ±10 s (Now Playing) |
| Panel | `↑` / `↓` | Volume (Now Playing) or list cursor |
| Panel | `Tab` / `Shift+Tab` | Switch between Now, Queue, Search and Browse |
| Panel | `Esc` | Close |
| Search | `↓` | Move from the field to the results |
| Search | `Enter` | Play selected result (or load pasted URL) |
| Search | `Shift+Enter` | Send selected result to up next |
| Queue | `x` / `Delete` | Remove selected track |
| Queue | `Ctrl+↑` / `Ctrl+↓` | Reorder selected track |

## IPC and keybindings

```bash
omarchy-shell dzk.cliamp toggle
omarchy-shell dzk.cliamp search
omarchy-shell dzk.cliamp playPause
omarchy-shell dzk.cliamp next
omarchy-shell dzk.cliamp previous
omarchy-shell dzk.cliamp volumeUp
omarchy-shell dzk.cliamp volumeDown
omarchy-shell dzk.cliamp status
```
