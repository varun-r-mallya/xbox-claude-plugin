# 🎮 xbox-claude

**Drive Claude Code from your couch with an Xbox controller.**
Approve edits with A, interrupt with B, talk to Claude by clicking the right stick. The controller buzzes when Claude finishes or needs you.

[![release](https://img.shields.io/github/v/release/varun-r-mallya/xbox-claude-plugin)](https://github.com/varun-r-mallya/xbox-claude-plugin/releases)
![platform](https://img.shields.io/badge/platform-Linux-informational)
[![license](https://img.shields.io/github/license/varun-r-mallya/xbox-claude-plugin)](LICENSE)

<!-- DEMO: drop the recorded clip here (drag the .mp4 into a GitHub issue/PR editor to get a URL, then paste it on its own line) -->

- **Works with any Xbox controller.** USB (`xpad`) or Bluetooth (`hid_microsoft` / `xpadneo`). Other evdev gamepads usually work too.
- **Voice.** Click R3 to start dictating and click it again to stop. Uses Claude Code's built-in voice mode.
- **Rumble notifications.** One pulse when Claude is done, two when it's waiting on a permission prompt.
- **Remappable.** Plain JSON, or just ask: `/xbox:mapping make X type "ship it"`.
- **No root.** Uses `/dev/uinput`, so it works on Wayland and X11.

## Quick start

```sh
claude plugin marketplace add varun-r-mallya/xbox-claude-plugin
claude plugin install xbox@xbox-claude
```

Then, inside Claude Code:

```
/xbox:setup
```

Setup installs `python-evdev` into a private venv and starts the daemon. After that, the daemon starts automatically with every Claude Code session, and it picks up your controller whenever it connects.

**Requirements:** Linux, Python 3.9+, and write access to `/dev/uinput`. Being in the `input` group (or logged in at the local seat) is usually enough; `/xbox:setup` tells you if it isn't.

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
controller ──evdev──▶ xbox daemon ──uinput──▶ virtual keyboard ──▶ focused window
                          ▲
Claude Code hooks ─unix socket─┘  (Stop → rumble once, Notification → rumble twice)
```

A small Python daemon (`scripts/xbox_claude.py`, ~770 lines, one dependency) reads the controller. It translates button presses into key presses on a virtual keyboard, and listens on a Unix socket so Claude Code's hooks can trigger rumble. The plugin itself is just slash commands and hooks that start and talk to the daemon.

## Things you should know

- **Keystrokes go to whichever window is focused.** The virtual keyboard is a real keyboard as far as Linux is concerned. Press the **Xbox button** to pause the controller before you switch to another app.
- **Close it before gaming.** A game reads the controller too, so it gets both the button press and the fake keystroke (B → Esc opens most pause menus). Run `/xbox:stop` first. It starts again with your next Claude Code session.
- **The daemon outlives Claude Code.** It keeps running after you quit, until `/xbox:stop`, logout, or reboot.
- **`input` group = keyboard access.** Any program you run in that group can read and inject keystrokes. That's true without this plugin too, but now you know.
- **Linux only.** `text:` macros assume a US keyboard layout.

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

Button names: `A B X Y LB RB LT RT VIEW MENU GUIDE SHARE L3 R3`, `DPAD_*`, `LS_*`, `RS_*` (`UP DOWN LEFT RIGHT`).
Other options: `rumble`, `grab` (exclusive access to the controller), `device_name`, `stick_threshold`, `trigger_threshold`, `output_remap`.

Apply changes with `xboxctl reload`, or use `/xbox:mapping`, which edits the file and reloads for you.

## Commands

| In Claude Code | Shell (`bin/xboxctl`) |
|---|---|
| `/xbox:setup` | `setup` |
| `/xbox:start`, `/xbox:stop`, `/xbox:status` | `start`, `stop`, `status` |
| `/xbox:mapping [change]` | `print-config`, `reload` |
| `/xbox:demo`: scripted demo for screen recordings ([shot list](docs/DEMO.md)) | `rumble`, `pause`, `resume`, `monitor`, `devices` |

## Troubleshooting

| Problem | Fix |
|---|---|
| Nothing happens | Run `/xbox:status`. Make sure the terminal is focused and the controller isn't paused (press the Xbox button). |
| Wrong button does the wrong thing | `xboxctl monitor` prints the raw codes your controller sends. Remap in the config. |
| B sends CapsLock (or other remaps leak in) | A remapper like keyd is grabbing the virtual keyboard. Exclude `1209:0b0c` in keyd's `[ids]`, or cancel the remap with `"output_remap": {"esc": "capslock", "capslock": "esc"}`. |
| `/dev/uinput` not writable | `sudo usermod -aG input $USER`, then log out and back in. |
| Controller asleep | Press the Xbox button. The daemon reconnects within about 2 seconds and you'll feel a short rumble. |

Logs: `~/.local/state/claude-xbox/daemon.log`

## License

MIT
