# xbox: Claude Code Linux plugin for Xbox controllers

A Claude Code plugin for Linux. A small daemon reads your Xbox controller (USB via
`xpad`, Bluetooth via `hid_microsoft`/`xpadneo`) and turns buttons into keystrokes
on a virtual keyboard (`/dev/uinput`), so they go to the focused terminal. It
works on Wayland and X11. Hooks make the controller rumble when Claude finishes a
turn or needs your attention.

## Default mapping

| Button | Key | What it does in Claude Code |
|---|---|---|
| A | Enter | Submit / confirm the selected option |
| B | Esc | Interrupt Claude / cancel / close menu (twice: rewind) |
| X | types `continue` + Enter | Quick "keep going" |
| Y | Shift+Tab | Cycle permission mode (default / accept edits / plan) |
| D-pad, left stick | Arrow keys | Move through menus, permission options, prompt history |
| Right stick ↑/↓ | PageUp / PageDown | Scroll |
| Right stick ←/→ | Home / End | |
| LB | Ctrl+O | Toggle transcript / verbose view |
| RB | Tab | Autocomplete |
| LT (hold) | Backspace | Delete (auto-repeats while held) |
| RT (hold) | Space | Space; push-to-talk when voice dictation is on |
| View | Ctrl+C | Clear input; press twice to exit |
| Menu | `/` | Open the slash-command menu (then use the D-pad and A) |
| Xbox button | — | Pause/resume the controller (short rumble = paused) |
| L3 | Ctrl+T | Task list |
| R3 (click right stick) | Space, latched | **Voice:** click to start talking, click again to stop (short rumble = listening, soft pulse = stopped) |

Voice: R3 works with Claude Code's voice mode in `hold` mode (`/voice`, hold Space to
talk). The controller holds Space down for you between clicks, so you don't have to keep
the stick pressed. Pausing the controller or disconnecting it releases the latch.

Rumble: one soft pulse when Claude finishes (`Stop` hook), two strong pulses when it
needs you (`Notification` hook: permission prompts, idle input).

Keystrokes go to **whichever window has focus**. Press the Xbox button to pause the
controller before you use it for anything else.

## Install

```sh
claude plugin marketplace add varun-r-mallya/xbox-claude-plugin   # private repo: needs GitHub access (gh auth / SSH)
claude plugin install xbox@xbox-claude
```

Then in Claude Code run `/xbox:setup`. It installs `python-evdev` into
`~/.local/share/claude-xbox/venv` and starts the daemon. After that, a `SessionStart`
hook starts the daemon automatically. The daemon picks up the controller when you
connect it or reconnect it.

Commands: `/xbox:status`, `/xbox:start`, `/xbox:stop`,
`/xbox:mapping [change you want]`.

CLI (outside Claude): `bin/xboxctl {start|stop|status|monitor|devices|rumble|pause|resume|reload|print-config}`.

### Requirements

- Linux and Python 3.9+.
- Write access to `/dev/uinput`. Being in the `input` group is usually enough. Otherwise add
  `/etc/udev/rules.d/60-claude-xbox.rules` containing
  `KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"`.
- Bluetooth: pair with `bluetoothctl` (hold the pair button on the controller, then `scan on`,
  `pair <MAC>`, `trust <MAC>`, `connect <MAC>`).

### If you use keyd (or another key remapper)

keyd's `[ids] *` also grabs this plugin's virtual keyboard, so your remaps apply to
controller keys too. For example, `esc = capslock` would make B send CapsLock. There are two fixes:

**Option A: cancel it out in this plugin's config.** No sudo needed. In
`~/.config/claude-xbox/config.json`, set `output_remap` to the reverse of your keyd swap:

```json
{ "output_remap": { "esc": "capslock", "capslock": "esc" } }
```

`output_remap` changes the key the plugin actually sends, after the button mapping is applied.
keyd then swaps it back, so B arrives as Esc.

**Option B: exclude the plugin's keyboard in keyd.** Add `-1209:0b0c` under `[ids]` in
`/etc/keyd/default.conf`, then run `sudo keyd reload`. If you choose this option, remove
`output_remap`.

## Customizing

Put overrides in `~/.config/claude-xbox/config.json`. Only the entries you change are needed:

```json
{ "mapping": { "X": "text:yes, do it\\n", "SHARE": "ctrl+r" }, "rumble": true }
```

Value formats:
- A key combo, held while the button is held: `enter`, `ctrl+o`, `shift+tab`, `f5`.
- `text:...` types text (US-layout ASCII; `\n` = Enter).
- `latch:KEY` presses KEY on the first click and holds it until the next click (used for hands-free voice).
- `pause` toggles the controller on and off.
- `none` unbinds the button.

Run `xboxctl reload` (or `/xbox:mapping`) to apply changes. If a button does the wrong thing,
run `xboxctl monitor` to see the raw codes your controller sends.

Other options:
- `output_remap`: change the key that is finally sent (see the keyd section).
- `device_name`: prefer a controller whose name contains this text.
- `grab`: grab the controller exclusively so games and other apps don't see its input.
- `stick_threshold`, `trigger_threshold`.
- `rumble`.

Logs: `~/.local/state/claude-xbox/daemon.log`.
