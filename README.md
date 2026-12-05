# 🎮 xbox-claude

**Drive Claude Code from your couch with an Xbox controller.**
Approve edits with A, interrupt with B, talk to Claude by clicking the right stick. The controller buzzes when Claude finishes or needs you.

[![release](https://img.shields.io/github/v/release/varun-r-mallya/xbox-claude-plugin)](https://github.com/varun-r-mallya/xbox-claude-plugin/releases)
![platform](https://img.shields.io/badge/platform-Linux-informational)
[![license](https://img.shields.io/github/license/varun-r-mallya/xbox-claude-plugin)](LICENSE)

<!-- DEMO: drop the recorded clip here (drag the .mp4 into a GitHub issue/PR editor to get a URL, then paste it on its own line) -->

- **Zero dependencies.** Only needs `python3`. No pip, no compiler, no sudo, no group changes.
- **Any Xbox controller.** USB or Bluetooth. Other gamepads usually work too.
- **Voice.** Click R3 to start dictating and click again to stop, using Claude Code's built-in voice mode.
- **Rumble notifications.** One pulse when Claude is done, two when it's waiting on you.
- **Remappable.** Plain JSON, or just ask: `/xbox:mapping make X type "ship it"`.

> **Platforms:** Linux today. Windows and macOS support depends on traction. Star the repo or upvote [the tracking issue](https://github.com/varun-r-mallya/xbox-claude-plugin/issues/1) if you want it.

## Install

```sh
claude plugin marketplace add varun-r-mallya/xbox-claude-plugin
claude plugin install xbox@xbox-claude
```

Inside Claude Code, run:

```
/xbox:setup
```

Setup checks your system and installs a `claude-xbox` command. From then on, start Claude Code with:

```sh
claude-xbox          # instead of `claude`; every claude flag works
```

That's it. Connect your controller over USB or Bluetooth, before or after starting.

<details>
<summary>Other ways to run it (tmux, any terminal)</summary>

There are three ways buttons reach Claude Code. The plugin picks the best one available automatically:

| | Keys go to | Needs |
|---|---|---|
| **`claude-xbox`** (recommended) | Only that Claude Code session | Nothing |
| **Plain `claude` inside tmux** | Only that tmux pane | tmux |
| **Plain `claude` anywhere** | The focused window, like a real keyboard | Write access to `/dev/uinput` (`input` group or a udev rule) |

`/xbox:setup` tells you which of these work on your machine.

</details>

## Uninstall

Inside Claude Code:

```
/xbox:uninstall
```

This removes everything: the background daemon, the `claude-xbox` launcher, your config, the logs, the plugin and its cached files. Add `--keep-config` to keep `~/.config/claude-xbox`. The same command works from a shell: `xboxctl uninstall`.

<details>
<summary>Already ran <code>claude plugin uninstall</code>?</summary>

You're mostly fine. The daemon exits on its own once Claude Code clears the plugin's cached files, and `claude-xbox` falls back to plain `claude`. To clean up the rest right away:

```sh
rm -rf ~/.local/bin/claude-xbox ~/.config/claude-xbox ~/.local/state/claude-xbox \
       ~/.local/share/claude-xbox ~/.claude/plugins/cache/xbox-claude
pkill -f 'xbox_claude.py daemon'
```

</details>

## Controls

| Button | Sends | In Claude Code |
|---|---|---|
| **A** | Enter | Submit, approve the highlighted option |
| **B** | Esc | Interrupt, cancel. Press twice to rewind |
| **X** | `continue⏎` | "Keep going" |
| **Y** | Shift+Tab | Cycle permission mode |
| **D-pad / left stick** | Arrows | Menus, permission options, prompt history |
| **Right stick** | PgUp/PgDn, Home/End | Scroll |
| **R3** (click right stick) | Space, latched | **Voice**: click to talk, click to stop |
| **LB** | Ctrl+O | Expand transcript |
| **RB** | Tab | Autocomplete |
| **LT / RT** (hold) | Backspace / Space | |
| **Menu** | `/` | Slash-command menu |
| **View** | Ctrl+C | Clear input. Press twice to quit |
| **L3** | Ctrl+T | Task list |
| **Xbox button** | — | Pause/resume the controller |

**Voice** needs Claude Code's voice mode turned on (`/voice`) in `hold` mode. R3 holds Space down for you between clicks.

## How it works

```
                         ┌──▶ claude-xbox session  (pty)
controller ──▶ daemon ───┼──▶ tmux pane            (tmux send-keys)
                 ▲       └──▶ focused window       (/dev/uinput, if allowed)
Claude Code hooks ┘  Stop → rumble once · Notification → rumble twice
```

A small Python daemon (standard library only) reads the controller from `/dev/input`. Linux already gives the logged-in user access to gamepads, so no setup is needed for that. Button presses become keystrokes and go to whichever Claude Code session attached most recently. Hooks start the daemon with each session and trigger rumble over a Unix socket.

## Things you should know

- **With `claude-xbox` or tmux, keys only go to Claude Code.** Without them, the `/dev/uinput` mode types into whatever window is focused. Press the **Xbox button** to pause the controller.
- **Gaming:** with `claude-xbox`, games won't receive stray keystrokes, but the controller can still rumble when Claude finishes. Run `/xbox:stop` to silence it.
- **The daemon outlives Claude Code.** It idles in the background (about 25 MB of memory) until `/xbox:stop`, logout, or reboot.
- **`text:` macros** in uinput mode assume a US keyboard layout. Terminal modes send the text as-is.

## Configure

Overrides go in `~/.config/claude-xbox/config.json`. You only need the keys you change:

```json
{
  "mapping": {
    "X": "text:looks good, ship it\\n",
    "Y": "latch:space",
    "RB": "ctrl+r"
  }
}
```

| Value | Meaning |
|---|---|
| `enter`, `ctrl+o`, `shift+tab`, `f5` | Key combo, held while the button is held |
| `text:...` | Types text on press (`\n` = Enter) |
| `latch:KEY` | First click holds KEY, next click releases it |
| `pause` / `none` | Toggle the controller / unbind |

**Button names:** `A B X Y LB RB LT RT VIEW MENU GUIDE SHARE L3 R3`, plus `DPAD_*`, `LS_*`, `RS_*` (`UP DOWN LEFT RIGHT`).

**Other options:**
- `output`: `auto`, `terminal` (launcher/tmux only, never the global keyboard) or `uinput`.
- `rumble`
- `grab`: exclusive access to the controller.
- `device_name`
- `stick_threshold`, `trigger_threshold`
- `output_remap`: for uinput mode.

Apply changes with `xboxctl reload`, or use `/xbox:mapping`, which edits the file and reloads for you.

## Commands

| In Claude Code | Shell (`bin/xboxctl …`) |
|---|---|
| `/xbox:setup`: check the system and install `claude-xbox` | `doctor` |
| `/xbox:uninstall [--keep-config]`: remove everything | `uninstall` |
| `/xbox:start`, `/xbox:stop`, `/xbox:status` | `start`, `stop`, `status` |
| `/xbox:mapping [change]` | `print-config`, `reload` |
| `/xbox:demo`: scripted demo for screen recordings ([shot list](docs/DEMO.md)) | `rumble`, `pause`, `resume`, `monitor`, `devices` |

## Troubleshooting

| Problem | Fix |
|---|---|
| Buttons do nothing | Run `/xbox:status`. "Keys go to: none" means you started plain `claude` without uinput access: use `claude-xbox`. |
| `claude-xbox: command not found` | `~/.local/bin` isn't on your `PATH`. Add it, or run `~/.local/bin/claude-xbox`. |
| Controller not found | Run `xboxctl devices`. On Bluetooth, pair with `bluetoothctl` (`scan on`, `pair`, `trust`, `connect`). |
| A button does the wrong thing | `xboxctl monitor` prints the raw codes your controller sends. Remap in the config. |
| B sends CapsLock (uinput mode with keyd) | keyd remaps the virtual keyboard too. Use `claude-xbox`, or exclude `1209:0b0c` in keyd's `[ids]`. |
| Controller asleep | Press the Xbox button. The daemon reconnects within about 2 seconds, with a short rumble. |

Logs: `~/.local/state/claude-xbox/daemon.log`

## License

MIT
