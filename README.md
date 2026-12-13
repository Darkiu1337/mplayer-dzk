# cliamp for Omarchy

A native control surface for [cliamp](https://github.com/Darkiu1337/cliamp), the
retro terminal music player, in your Omarchy bar. It is not a shortcut to the
TUI: the player runs as a headless daemon and this plugin is its interface.

![The player panel](panel.png)

## What it does

- **Bar widget, right after the workspaces.** Dynamic leading/trailing
  separators, auto-hiding transport buttons (revealed on hover at the left
  edge), scrolling title and artist, animated equalizer, live word-by-word
  synced lyrics, and a thin progress line / dynamic active underline.
- **Transport from the bar.** Hover the left edge for Previous / Play-Pause /
  Next, click the song title to open the player panel, middle click skips,
  scroll changes volume (Shift+scroll seeks, Ctrl+scroll switches track), and
  click the live lyric to open the Lyrics card.
- **Now playing.** Cover art, seek bar, transport, shuffle/repeat, favorite,
  download, live synced lyrics (with word-level highlighting, click-to-seek,
  and persistent `− / +` sync offset), sleep timer, volume card, friendly
  output device picker, EQ preset and playback speed.
- **Queue.** The live playlist with quick play, remove, reorder (`Ctrl+↑/↓`)
  and clear, plus the "up next" list.
- **Search.** Searches the selected provider (YouTube Music by default), plays
  a result or sends it to up next. A URL pasted in the field plays directly.
- **Browse.** Provider playlists, artists, albums and recently played, with a
  **Play all** action for playlists and albums.
- **Real spectrum.** The panel draws cliamp's actual audio bands while the
  Now Playing view is visible and music is playing.
- **Event driven.** State comes from cliamp's V2 IPC event stream; there is no
  2-second polling loop. MPRIS is used only as a cheap presence signal.
- **Offline state.** If cliamp is not running, the panel offers to start the
  systemd service or open the TUI in a terminal.

## Requirements

- cliamp on `PATH`.
- For YouTube Music: `yt-dlp` and a configured ytmusic provider
  (`cliamp setup ytmusic`).

## Install

The plugin lives in `~/.config/omarchy/plugins/dzk.cliamp`. To install it from
a git checkout instead:

```bash
omarchy plugin add https://github.com/Darkiu1337/omarchy-cliamp.git --enable --section left --after omarchy.workspaces
```

Or place the folder by hand and reload:

```bash
omarchy-shell shell rescanPlugins
omarchy plugin enable dzk.cliamp --section left --after omarchy.workspaces
```

## Run the player at login

The recommended setup is the headless daemon, so no terminal has to stay open:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/cliamp.service ~/.config/systemd/user/cliamp.service
systemctl --user daemon-reload
systemctl --user enable --now cliamp.service
```

Without the daemon, the plugin still controls a TUI that is already running.
It cannot attach to a running daemon: a second TUI would be a second player,
so use one or the other.

## Controls

| Where | Input | Action |
|---|---|---|
| Bar | Left click | Play / pause |
| Bar | Middle click | Next track |
| Bar | Right click | Open the player panel |
| Bar | Wheel | Volume (configurable: seek or track) |
| Bar | Shift + wheel | Seek ±10 s |
| Bar | Ctrl + wheel | Previous / next |
| Panel | `Space` / `Enter` | Play / pause |
| Panel | `←` / `→` | Seek ±10 s (Now Playing) |
| Panel | `↑` / `↓` | Volume (Now Playing) or list cursor |
| Panel | `Tab` / `Shift+Tab` | Switch between Now, Queue, Search and Browse |
| Panel | `Esc` | Close |
| Search | `↓` | Move from the field to the results |
| Search | `Enter` | Play the selected result |
| Search | `Shift+Enter` | Send the selected result to up next |
| Queue | `x` / `Delete` | Remove the selected track |
| Queue | `Ctrl+↑` / `Ctrl+↓` | Move the selected track |
| Browse | `b` | Back |
| Browse | `p` | Play all of the open playlist or album |

## Widget settings

Everything is under the widget's settings in the Omarchy bar editor:

- label mode and maximum label width;
- progress line and animated bars;
- hide when cliamp is not running;
- primary click (play/pause or panel);
- scroll action and volume step;
- default search provider;
- panel width and album art.

## IPC and keybindings

The plugin registers the `dzk.cliamp` target:

```bash
omarchy-shell dzk.cliamp toggle      # open / close the panel
omarchy-shell dzk.cliamp search      # open the panel on search
omarchy-shell dzk.cliamp playPause
omarchy-shell dzk.cliamp next
omarchy-shell dzk.cliamp previous
omarchy-shell dzk.cliamp volumeUp
omarchy-shell dzk.cliamp volumeDown
omarchy-shell dzk.cliamp status      # JSON snapshot
```

Example Hyprland binding:

```ini
bindd = SUPER SHIFT, M, Open cliamp, exec, omarchy-shell dzk.cliamp toggle
```

## Notes

- Track titles, radio ICY metadata and lyrics are untrusted text: every widget
  renders them as plain text, and tooltips are escaped before reaching the
  shared bar tooltip.
- Search and playback of YouTube go through cliamp's ytmusic provider and
  `yt-dlp`. If `cliamp remote call provider.search ...` times out, the provider
  needs attention (update `yt-dlp`, re-run `cliamp setup ytmusic`, or check
  YouTube's current bot protection); the panel only shows the provider error.
- The plugin follows the Omarchy theme, language (`en`, `pt-BR`), animation
  settings and the bar's vertical layout.
