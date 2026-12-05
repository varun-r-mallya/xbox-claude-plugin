#!/usr/bin/env python3
"""
xbox-claude: drive Claude Code with an Xbox controller.

A small daemon that reads an Xbox (or any evdev gamepad) controller and turns
button presses into keystrokes. Keystrokes go, in order of preference, to:

  1. a Claude Code session started with `claude-xbox` (a pty wrapper), or one
     running in tmux: keys go only to that session, no special permissions;
  2. a virtual uinput keyboard (needs /dev/uinput access): keys go to whatever
     window is focused, works on Wayland and X11.

It also listens on a Unix socket so Claude Code hooks can make the controller
rumble. Pure Python standard library; no dependencies.

Subcommands:
  run [-- CMD...]   run Claude Code (or CMD) with the controller wired into it
  daemon            run in the foreground
  start             start in the background (no-op if already running)
  stop              stop the background daemon
  status            show daemon/controller status
  rumble PATTERN    rumble the controller (done | attention | short | long)
  pause | resume | toggle
  reload            reload the config file
  monitor           print raw controller events (for debugging mappings)
  devices           list detected gamepads
  print-config      print the active mapping
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linux_input as evdev  # noqa: E402  (stdlib-only evdev/uinput)
from linux_input import InputDevice, UInput, ecodes as e  # noqa: E402

APP = "claude-xbox"
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/{APP}-{os.getuid()}")
SOCK_PATH = RUNTIME_DIR / f"{APP}.sock"
PID_PATH = RUNTIME_DIR / f"{APP}.pid"
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / APP
LOG_PATH = STATE_DIR / "daemon.log"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / APP
CONFIG_PATH = CONFIG_DIR / "config.json"
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "default.json"

# Identity of our virtual keyboard (pid.codes open-source VID). Lets tools like
# keyd exclude it with `-1209:0b0c`.
VKBD_VENDOR, VKBD_PRODUCT, VKBD_NAME = 0x1209, 0x0B0C, "Claude Xbox Virtual Keyboard"


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


# --------------------------------------------------------------------------- #
# Config / actions
# --------------------------------------------------------------------------- #

def load_config() -> dict:
    with open(DEFAULT_CONFIG_PATH) as f:
        cfg = json.load(f)
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH) as f:
            user = json.load(f)
        cfg["mapping"].update(user.get("mapping", {}))
        for k, v in user.items():
            if k != "mapping":
                cfg[k] = v
    return cfg


MODIFIERS = {
    "ctrl": "KEY_LEFTCTRL", "control": "KEY_LEFTCTRL",
    "shift": "KEY_LEFTSHIFT", "alt": "KEY_LEFTALT", "meta": "KEY_LEFTMETA",
    "super": "KEY_LEFTMETA",
}
KEY_ALIASES = {
    "enter": "KEY_ENTER", "return": "KEY_ENTER", "esc": "KEY_ESC", "escape": "KEY_ESC",
    "tab": "KEY_TAB", "space": "KEY_SPACE", "backspace": "KEY_BACKSPACE",
    "delete": "KEY_DELETE", "del": "KEY_DELETE",
    "up": "KEY_UP", "down": "KEY_DOWN", "left": "KEY_LEFT", "right": "KEY_RIGHT",
    "pageup": "KEY_PAGEUP", "pagedown": "KEY_PAGEDOWN", "home": "KEY_HOME", "end": "KEY_END",
    "slash": "KEY_SLASH", "/": "KEY_SLASH", "minus": "KEY_MINUS", "-": "KEY_MINUS",
    "equal": "KEY_EQUAL", "=": "KEY_EQUAL", "comma": "KEY_COMMA", ",": "KEY_COMMA",
    "dot": "KEY_DOT", ".": "KEY_DOT", "semicolon": "KEY_SEMICOLON", ";": "KEY_SEMICOLON",
    "apostrophe": "KEY_APOSTROPHE", "'": "KEY_APOSTROPHE", "grave": "KEY_GRAVE", "`": "KEY_GRAVE",
    "backslash": "KEY_BACKSLASH", "\\": "KEY_BACKSLASH",
    "leftbrace": "KEY_LEFTBRACE", "[": "KEY_LEFTBRACE", "rightbrace": "KEY_RIGHTBRACE", "]": "KEY_RIGHTBRACE",
}


def key_code(name: str) -> int:
    n = name.strip().lower()
    sym = MODIFIERS.get(n) or KEY_ALIASES.get(n)
    if not sym:
        if len(n) == 1 and (n.isalnum()):
            sym = f"KEY_{n.upper()}"
        elif n.startswith("f") and n[1:].isdigit():
            sym = f"KEY_{n.upper()}"
        else:
            sym = f"KEY_{n.upper()}"
    code = getattr(e, sym, None)
    if code is None:
        raise ValueError(f"unknown key: {name!r}")
    return code


def parse_combo(spec: str) -> list[int]:
    # "ctrl+o" -> [KEY_LEFTCTRL, KEY_O]; a lone "+" is the plus key.
    if spec.strip() == "+":
        return [e.KEY_LEFTSHIFT, e.KEY_EQUAL]
    return [key_code(p) for p in spec.split("+")]


# US-layout ASCII -> (keycode, needs_shift)
def _build_char_table() -> dict[str, tuple[int, bool]]:
    t: dict[str, tuple[int, bool]] = {}
    for c in "abcdefghijklmnopqrstuvwxyz":
        t[c] = (getattr(e, f"KEY_{c.upper()}"), False)
        t[c.upper()] = (getattr(e, f"KEY_{c.upper()}"), True)
    for c in "0123456789":
        t[c] = (getattr(e, f"KEY_{c}"), False)
    plain = {" ": "SPACE", "\n": "ENTER", "\t": "TAB", "-": "MINUS", "=": "EQUAL", "[": "LEFTBRACE",
             "]": "RIGHTBRACE", "\\": "BACKSLASH", ";": "SEMICOLON", "'": "APOSTROPHE", "`": "GRAVE",
             ",": "COMMA", ".": "DOT", "/": "SLASH"}
    shifted = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9",
               ")": "0", "_": "MINUS", "+": "EQUAL", "{": "LEFTBRACE", "}": "RIGHTBRACE", "|": "BACKSLASH",
               ":": "SEMICOLON", '"': "APOSTROPHE", "~": "GRAVE", "<": "COMMA", ">": "DOT", "?": "SLASH"}
    for c, s in plain.items():
        t[c] = (getattr(e, f"KEY_{s}"), False)
    for c, s in shifted.items():
        t[c] = (getattr(e, f"KEY_{s}"), True)
    return t


class Action:
    """One mapping entry.

    String forms accepted in config:
      "enter", "ctrl+o", "shift+tab"   -> key combo, held while the button is held
      "text:hello world\\n"            -> types text once on press (\\n = Enter)
      "latch:space"                    -> click to press-and-hold the key, click again to
                                          release it (e.g. voice push-to-talk hands-free)
      "pause"                          -> toggle controller pause
      "none" / ""                      -> unbound
    """

    def __init__(self, spec: str):
        self.spec = spec
        self.kind = "none"
        self.keys: list[int] = []
        self.text = ""
        if not spec or spec == "none":
            return
        if spec.startswith("text:"):
            self.kind, self.text = "text", spec[5:].encode().decode("unicode_escape")
        elif spec.startswith("latch:"):
            self.kind, self.keys = "latch", parse_combo(spec[6:])
        elif spec in ("pause", "toggle_pause"):
            self.kind = "pause"
        else:
            self.kind, self.keys = "combo", parse_combo(spec)


# --------------------------------------------------------------------------- #
# Output: virtual keyboard
# --------------------------------------------------------------------------- #

class Keyboard:
    """Virtual uinput keyboard: keys go to the focused window."""

    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.char_table = _build_char_table()
        self.held: dict[int, int] = {}  # keycode -> refcount
        self.ui = None
        if not dry_run:
            self.ui = UInput(sorted(e.KEY), name=VKBD_NAME, vendor=VKBD_VENDOR,
                             product=VKBD_PRODUCT, version=1)
            log(f"virtual keyboard created: {self.ui.path or '?'}")
        self.remap: dict[int, int] = {}

    def set_remap(self, spec: dict):
        """output_remap: {"esc": "capslock", ...} — the key actually sent for each key.
        Use it to undo a system remapper (e.g. keyd swapping esc/capslock)."""
        remap = {}
        for src, dst in (spec or {}).items():
            if src.startswith("_"):
                continue
            try:
                remap[key_code(src)] = key_code(dst)
            except ValueError as ex:
                log(f"output_remap: {ex}; ignored")
        self.release_all()
        self.remap = remap
        if remap:
            log("output remap: " + ", ".join(f"{e.KEY.get(a)}->{e.KEY.get(b)}" for a, b in remap.items()))

    def _emit(self, code: int, value: int):
        code = self.remap.get(code, code)
        if self.dry_run:
            log(f"[dry-run] {e.KEY.get(code, code)} {'down' if value else 'up'}")
            return
        self.ui.write(e.EV_KEY, code, value)
        self.ui.syn()

    def down(self, codes: list[int]):
        for c in codes:
            self.held[c] = self.held.get(c, 0) + 1
            if self.held[c] == 1:
                self._emit(c, 1)

    def up(self, codes: list[int]):
        for c in reversed(codes):
            if c in self.held:
                self.held[c] -= 1
                if self.held[c] <= 0:
                    del self.held[c]
                    self._emit(c, 0)

    def tap(self, codes: list[int]):
        self.down(codes)
        self.up(codes)

    def type_text(self, text: str):
        for ch in text:
            entry = self.char_table.get(ch)
            if not entry:
                log(f"cannot type {ch!r} (US-layout ASCII only); skipped")
                continue
            code, shift = entry
            self.tap([e.KEY_LEFTSHIFT, code] if shift else [code])

    def release_all(self):
        for c in list(self.held):
            self.held[c] = 1
            self.up([c])

    def close(self):
        self.release_all()
        if self.ui:
            self.ui.close()


# --------------------------------------------------------------------------- #
# Output: terminal sessions (claude-xbox pty wrapper, tmux panes)
# --------------------------------------------------------------------------- #

MOD_CODES = {e.KEY_LEFTCTRL: "ctrl", e.KEY_RIGHTCTRL: "ctrl", e.KEY_LEFTSHIFT: "shift",
             e.KEY_RIGHTSHIFT: "shift", e.KEY_LEFTALT: "alt", e.KEY_RIGHTALT: "alt",
             e.KEY_LEFTMETA: "meta", e.KEY_RIGHTMETA: "meta"}
# keys whose escape sequence takes an xterm modifier parameter: (prefix-number, final)
CSI_KEYS = {e.KEY_UP: ("1", "A"), e.KEY_DOWN: ("1", "B"), e.KEY_RIGHT: ("1", "C"),
            e.KEY_LEFT: ("1", "D"), e.KEY_HOME: ("1", "H"), e.KEY_END: ("1", "F"),
            e.KEY_INSERT: ("2", "~"), e.KEY_DELETE: ("3", "~"), e.KEY_PAGEUP: ("5", "~"),
            e.KEY_PAGEDOWN: ("6", "~"), e.KEY_F5: ("15", "~"), e.KEY_F6: ("17", "~"),
            e.KEY_F7: ("18", "~"), e.KEY_F8: ("19", "~"), e.KEY_F9: ("20", "~"),
            e.KEY_F10: ("21", "~"), e.KEY_F11: ("23", "~"), e.KEY_F12: ("24", "~")}
SS3_KEYS = {e.KEY_F1: "P", e.KEY_F2: "Q", e.KEY_F3: "R", e.KEY_F4: "S"}
# keys that auto-repeat while held (like a real keyboard); also makes "hold space"
# voice push-to-talk work through a terminal
REPEAT_KEYS = {e.KEY_UP, e.KEY_DOWN, e.KEY_LEFT, e.KEY_RIGHT, e.KEY_BACKSPACE, e.KEY_DELETE,
               e.KEY_SPACE, e.KEY_PAGEUP, e.KEY_PAGEDOWN}
REPEAT_DELAY, REPEAT_INTERVAL = 0.5, 0.033


def encode_key(code: int, mods: set[str], chars: dict[int, tuple[str, str]]) -> bytes:
    """Translate a key + modifiers into what a terminal would send."""
    ctrl, shift, alt = "ctrl" in mods, "shift" in mods, "alt" in mods
    if code in CSI_KEYS:
        num, final = CSI_KEYS[code]
        m = 1 + shift + 2 * alt + 4 * ctrl
        if m == 1:
            seq = f"\x1b[{final}" if final != "~" else f"\x1b[{num}~"
        else:
            seq = f"\x1b[1;{m}{final}" if final != "~" else f"\x1b[{num};{m}~"
        return seq.encode()
    if code in SS3_KEYS:
        return f"\x1bO{SS3_KEYS[code]}".encode()
    special = {e.KEY_ENTER: "\r", e.KEY_ESC: "\x1b", e.KEY_BACKSPACE: "\x08" if ctrl else "\x7f",
               e.KEY_TAB: "\x1b[Z" if shift else "\t", e.KEY_SPACE: "\x00" if ctrl else " "}
    if code in special:
        s = special[code]
    elif code in chars:
        plain, shifted = chars[code]
        s = shifted if shift else plain
        if ctrl:
            c = plain
            if c.isalpha():
                s = chr(ord(c) - ord("a") + 1)
            elif c in "[\\]":
                s = chr(ord(c) - ord("[") + 0x1B)
            elif c == "/":
                s = "\x1f"
    else:
        return b""
    return (("\x1b" if alt else "") + s).encode()


class Sink:
    label = "?"

    async def send(self, data: bytes) -> bool:
        raise NotImplementedError


class PtySink(Sink):
    """A `claude-xbox` session connected over the control socket."""

    def __init__(self, writer, label):
        self.writer, self.label = writer, f"claude-xbox ({label})"

    async def send(self, data):
        try:
            self.writer.write(data)
            await self.writer.drain()
            return True
        except (ConnectionError, OSError):
            return False


class TmuxSink(Sink):
    def __init__(self, pane, socket_path):
        self.pane, self.socket_path = pane, socket_path
        self.label = f"tmux pane {pane}"

    async def send(self, data):
        cmd = ["tmux"] + (["-S", self.socket_path] if self.socket_path else []) + \
            ["send-keys", "-t", self.pane, "-H"] + [f"{b:02x}" for b in data]
        try:
            p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL,
                                                     stderr=asyncio.subprocess.DEVNULL)
            return await p.wait() == 0
        except OSError:
            return False


class TermOutput:
    """Sends keystrokes as terminal bytes to the most recently attached session."""

    def __init__(self):
        self.sinks: list[Sink] = []
        self.held: dict[int, int] = {}
        self.repeaters: dict[int, asyncio.Task] = {}
        self.queue: asyncio.Queue = asyncio.Queue()
        self.chars: dict[int, tuple[str, str]] = {}
        for ch, (code, shift) in _build_char_table().items():
            if ch in "\n\t ":
                continue
            plain, shifted = self.chars.get(code, ("", ""))
            self.chars[code] = (plain, ch) if shift else (ch, shifted)
        self.writer_task = asyncio.ensure_future(self._writer())

    @property
    def active(self) -> Sink | None:
        return self.sinks[-1] if self.sinks else None

    def attach(self, sink: Sink):
        self.release_all()
        self.sinks = [s for s in self.sinks if s.label != sink.label] + [sink]
        log(f"output attached: {sink.label}")

    def detach(self, sink_or_label):
        label = sink_or_label if isinstance(sink_or_label, str) else sink_or_label.label
        before = len(self.sinks)
        self.sinks = [s for s in self.sinks if s.label != label]
        if len(self.sinks) != before:
            self.release_all()
            log(f"output detached: {label}")

    async def _writer(self):
        while True:
            data, pause = await self.queue.get()
            sink = self.active
            if sink and data and not await sink.send(data):
                self.detach(sink)
            if pause:
                await asyncio.sleep(pause)

    def _send(self, data: bytes, pause: float = 0.0):
        self.queue.put_nowait((data, pause))

    def _mods(self) -> set[str]:
        return {MOD_CODES[c] for c in self.held if c in MOD_CODES}

    async def _repeat(self, data: bytes):
        await asyncio.sleep(REPEAT_DELAY)
        while True:
            if self.queue.empty():
                self._send(data)
            await asyncio.sleep(REPEAT_INTERVAL)

    def down(self, codes: list[int]):
        for c in codes:
            self.held[c] = self.held.get(c, 0) + 1
            if self.held[c] == 1 and c not in MOD_CODES:
                data = encode_key(c, self._mods(), self.chars)
                self._send(data)
                if c in REPEAT_KEYS and data:
                    self.repeaters[c] = asyncio.ensure_future(self._repeat(data))

    def up(self, codes: list[int]):
        for c in reversed(codes):
            if c in self.held:
                self.held[c] -= 1
                if self.held[c] <= 0:
                    del self.held[c]
                    t = self.repeaters.pop(c, None)
                    if t:
                        t.cancel()

    def type_text(self, text: str):
        # Send Enter separately so Claude Code doesn't treat it as part of a paste.
        for i, chunk in enumerate(text.split("\n")):
            if i:
                self._send(b"\r", 0.03)
            if chunk:
                self._send(chunk.encode(), 0.05)

    def release_all(self):
        for t in self.repeaters.values():
            t.cancel()
        self.repeaters.clear()
        self.held.clear()


class Output:
    """Routes key events to an attached terminal session, else the virtual keyboard."""

    def __init__(self, mode: str, dry_run: bool):
        self.mode = mode  # auto | terminal | uinput
        self.dry_run = dry_run
        self.term = TermOutput()
        self.kbd: Keyboard | None = None
        self.kbd_error = ""
        if mode != "terminal":
            try:
                self.kbd = Keyboard(dry_run=dry_run)
            except OSError as ex:
                self.kbd_error = f"{ex.strerror or ex}"
                log(f"virtual keyboard unavailable ({self.kbd_error}); "
                    "use `claude-xbox` or tmux to drive Claude Code")
        self._target = None
        self._warned = False

    def _pick(self):
        if self.mode != "uinput" and self.term.active:
            t = self.term
        elif self.mode != "terminal" and self.kbd:
            t = self.kbd
        else:
            t = None
        if t is not self._target:
            for x in (self.term, self.kbd):
                if x:
                    x.release_all()
            self._target = t
        if t is None and not self._warned:
            log("button pressed but there is nowhere to send it: start Claude Code with "
                "`claude-xbox` (or inside tmux), or grant /dev/uinput access")
            self._warned = True
        return t

    def describe(self) -> str:
        if self.mode != "uinput" and self.term.active:
            return f"{self.term.active.label}  (keys go only to that session)"
        if self.mode != "terminal" and self.kbd:
            return "virtual keyboard  (keys go to the focused window)"
        why = f": {self.kbd_error}" if self.kbd_error else ""
        return f"none yet{why}  -> start Claude Code with `claude-xbox` or inside tmux"

    def down(self, codes):
        t = self._pick()
        if t:
            t.down(codes)

    def up(self, codes):
        for x in (self.term, self.kbd):
            if x:
                x.up(codes)

    def type_text(self, text):
        t = self._pick()
        if t:
            t.type_text(text)

    def release_all(self):
        for x in (self.term, self.kbd):
            if x:
                x.release_all()

    def set_remap(self, spec):
        if self.kbd:
            self.kbd.set_remap(spec)

    def close(self):
        self.release_all()
        if self.kbd:
            self.kbd.close()


# --------------------------------------------------------------------------- #
# Input: controller
# --------------------------------------------------------------------------- #

BUTTON_NAMES = {
    "BTN_SOUTH": "A", "BTN_A": "A",
    "BTN_EAST": "B", "BTN_B": "B",
    "BTN_NORTH": "X", "BTN_X": "X",
    "BTN_WEST": "Y", "BTN_Y": "Y",
    "BTN_TL": "LB", "BTN_TR": "RB",
    "BTN_TL2": "LT", "BTN_TR2": "RT",
    "BTN_SELECT": "VIEW", "KEY_BACK": "VIEW",
    "BTN_START": "MENU", "KEY_MENU": "MENU",
    "BTN_MODE": "GUIDE", "KEY_HOMEPAGE": "GUIDE",
    "BTN_THUMBL": "L3", "BTN_THUMBR": "R3",
    "KEY_RECORD": "SHARE",
    "BTN_DPAD_UP": "DPAD_UP", "BTN_DPAD_DOWN": "DPAD_DOWN",
    "BTN_DPAD_LEFT": "DPAD_LEFT", "BTN_DPAD_RIGHT": "DPAD_RIGHT",
}


def _code_names(code: int, table) -> list[str]:
    n = table.get(code)
    if n is None:
        return []
    return list(n) if isinstance(n, (list, tuple)) else [n]


def button_name(code: int) -> str | None:
    names = _code_names(code, e.BTN) + _code_names(code, e.KEY)
    for n in names:
        if n in BUTTON_NAMES:
            return BUTTON_NAMES[n]
    return None


def is_gamepad(dev) -> bool:
    caps = dev.capabilities()
    keys = set(caps.get(e.EV_KEY, []))
    abs_codes = {a[0] if isinstance(a, tuple) else a for a in caps.get(e.EV_ABS, [])}
    return e.BTN_SOUTH in keys and e.ABS_X in abs_codes


def find_controllers(preferred: str = "") -> list:
    found = []
    for path in evdev.list_devices():
        try:
            dev = InputDevice(path)
        except OSError:
            continue
        if dev.info.vendor == VKBD_VENDOR and dev.info.product == VKBD_PRODUCT:
            dev.close()
            continue
        if is_gamepad(dev):
            found.append(dev)
        else:
            dev.close()

    def score(d):
        n = d.name.lower()
        s = 0
        if preferred and preferred.lower() in n:
            s += 100
        if any(k in n for k in ("xbox", "x-box", "microsoft")) or d.info.vendor == 0x045E:
            s += 10
        return -s

    found.sort(key=score)
    return found


class AxisMap:
    """Turns analog axes into virtual digital buttons with hysteresis."""

    def __init__(self, dev, cfg):
        caps = dev.capabilities()
        absinfo = {code: info for code, info in caps.get(e.EV_ABS, [])}
        self.info = absinfo
        self.stick_on = cfg.get("stick_threshold", 0.6)
        self.stick_off = self.stick_on * 0.6
        self.trig_on = cfg.get("trigger_threshold", 0.5)
        self.trig_off = self.trig_on * 0.6
        bt_layout = e.ABS_GAS in absinfo or e.ABS_BRAKE in absinfo
        # code -> (kind, neg_name, pos_name)
        self.axes: dict[int, tuple[str, str | None, str | None]] = {
            e.ABS_X: ("stick", "LS_LEFT", "LS_RIGHT"),
            e.ABS_Y: ("stick", "LS_UP", "LS_DOWN"),
            e.ABS_HAT0X: ("hat", "DPAD_LEFT", "DPAD_RIGHT"),
            e.ABS_HAT0Y: ("hat", "DPAD_UP", "DPAD_DOWN"),
        }
        if bt_layout:  # hid-microsoft over Bluetooth
            self.axes.update({
                e.ABS_Z: ("stick", "RS_LEFT", "RS_RIGHT"),
                e.ABS_RZ: ("stick", "RS_UP", "RS_DOWN"),
                e.ABS_BRAKE: ("trigger", None, "LT"),
                e.ABS_GAS: ("trigger", None, "RT"),
            })
        else:  # xpad over USB
            self.axes.update({
                e.ABS_RX: ("stick", "RS_LEFT", "RS_RIGHT"),
                e.ABS_RY: ("stick", "RS_UP", "RS_DOWN"),
                e.ABS_Z: ("trigger", None, "LT"),
                e.ABS_RZ: ("trigger", None, "RT"),
            })
        self.active: set[str] = set()

    def _norm(self, code, value, kind) -> float:
        info = self.info.get(code)
        if not info or info.max == info.min:
            return float(value)
        if kind == "trigger":
            return (value - info.min) / (info.max - info.min)
        if kind == "hat":
            return float(value)
        mid = (info.max + info.min) / 2
        return (value - mid) / ((info.max - info.min) / 2)

    def update(self, code, value) -> list[tuple[str, bool]]:
        """Returns list of (virtual_button, pressed) transitions."""
        if code not in self.axes:
            return []
        kind, neg, pos = self.axes[code]
        v = self._norm(code, value, kind)
        on, off = (self.trig_on, self.trig_off) if kind == "trigger" else (self.stick_on, self.stick_off)
        if kind == "hat":
            on, off = 0.5, 0.5
        out = []
        for name, val in ((neg, -v), (pos, v)):
            if not name:
                continue
            if name not in self.active and val >= on:
                self.active.add(name)
                out.append((name, True))
            elif name in self.active and val < off:
                self.active.discard(name)
                out.append((name, False))
        return out


class Rumbler:
    def __init__(self, dev, enabled=True):
        self.dev = dev
        self.ok = enabled and dev.has_rumble()

    async def pulse(self, ms=180, strong=0xC000, weak=0xC000):
        if not self.ok:
            return
        try:
            eid = self.dev.rumble_start(ms, strong, weak)
            await asyncio.sleep(ms / 1000 + 0.05)
            self.dev.rumble_erase(eid)
        except OSError as ex:
            log(f"rumble failed: {ex}")

    async def pattern(self, name: str):
        if name == "done":
            await self.pulse(220, 0x8000, 0x8000)
        elif name == "attention":
            for _ in range(2):
                await self.pulse(140, 0xFFFF, 0xFFFF)
                await asyncio.sleep(0.12)
        elif name == "long":
            await self.pulse(600)
        else:
            await self.pulse(120, 0x6000, 0x6000)


# --------------------------------------------------------------------------- #
# Daemon
# --------------------------------------------------------------------------- #

class Daemon:
    def __init__(self, dry_run=False):
        self.cfg = load_config()
        self.actions = {k: Action(v) for k, v in self.cfg["mapping"].items()}
        self.kbd = Output(self.cfg.get("output", "auto"), dry_run)
        self.kbd.set_remap(self.cfg.get("output_remap", {}))
        self.dev = None
        self.rumbler: Rumbler | None = None
        self.paused = False
        self.pressed: dict[str, Action] = {}
        self.latched: dict[str, Action] = {}
        self.stop_event = asyncio.Event()

    def reload(self):
        self.cfg = load_config()
        self.actions = {k: Action(v) for k, v in self.cfg["mapping"].items()}
        self.pressed.clear()
        self.latched.clear()
        self.kbd.set_remap(self.cfg.get("output_remap", {}))
        log("config reloaded")

    # -- button handling --
    def on_button(self, name: str, pressed: bool):
        if pressed:
            action = self.actions.get(name)
            if not action or action.kind == "none":
                return
            if action.kind == "pause":
                self.set_paused(not self.paused)
                return
            if self.paused:
                return
            if action.kind == "latch":
                if name in self.latched:
                    self.kbd.up(self.latched.pop(name).keys)
                    log(f"{name}: latch released")
                    self._rumble("done")
                else:
                    self.latched[name] = action
                    self.kbd.down(action.keys)
                    log(f"{name}: latch held")
                    self._rumble("short")
            elif action.kind == "combo":
                self.pressed[name] = action
                self.kbd.down(action.keys)
            elif action.kind == "text":
                self.kbd.type_text(action.text)
        else:
            action = self.pressed.pop(name, None)
            if action:
                self.kbd.up(action.keys)

    def _rumble(self, pattern: str):
        if self.rumbler:
            asyncio.ensure_future(self.rumbler.pattern(pattern))

    def release_everything(self):
        for name in list(self.pressed):
            self.on_button(name, False)
        self.latched.clear()
        self.kbd.release_all()

    def set_paused(self, paused: bool):
        self.paused = paused
        self.release_everything()
        log("paused" if paused else "resumed")
        if self.rumbler:
            asyncio.ensure_future(self.rumbler.pattern("short" if paused else "done"))

    # -- controller loop --
    async def controller_loop(self):
        waiting_logged = False
        while not self.stop_event.is_set():
            devs = find_controllers(self.cfg.get("device_name", ""))
            if not devs:
                if not waiting_logged:
                    log("waiting for a controller...")
                    waiting_logged = True
                await asyncio.sleep(2)
                continue
            waiting_logged = False
            dev = devs[0]
            for other in devs[1:]:
                other.close()
            self.dev = dev
            self.rumbler = Rumbler(dev, self.cfg.get("rumble", True))
            axes = AxisMap(dev, self.cfg)
            log(f"controller connected: {dev.name} ({dev.path}) rumble={'yes' if self.rumbler.ok else 'no'}")
            if self.cfg.get("grab", False):
                try:
                    dev.grab()
                except OSError as ex:
                    log(f"could not grab controller: {ex}")
            asyncio.ensure_future(self.rumbler.pattern("short"))
            try:
                async for ev in dev.async_read_loop():
                    if ev.type == e.EV_KEY:
                        name = button_name(ev.code)
                        if name and ev.value in (0, 1):
                            self.on_button(name, ev.value == 1)
                    elif ev.type == e.EV_ABS:
                        for name, pressed in axes.update(ev.code, ev.value):
                            self.on_button(name, pressed)
            except OSError as ex:
                log(f"controller disconnected ({ex.strerror or ex})")
            finally:
                self.release_everything()
                self.dev = None
                self.rumbler = None
                try:
                    dev.close()
                except Exception:
                    pass

    # -- control socket --
    async def handle_client(self, reader, writer):
        try:
            line = (await reader.readline()).decode().strip()
            parts = line.split()
            cmd = parts[0] if parts else ""
            reply = "ok"
            if cmd == "attach-pty":
                # Long-lived: keystrokes are streamed back on this connection until it closes.
                sink = PtySink(writer, parts[1] if len(parts) > 1 else "?")
                self.kbd.term.attach(sink)
                self._rumble("short")
                try:
                    while await reader.read(1024):
                        pass
                finally:
                    self.kbd.term.detach(sink)
                return
            if cmd == "attach-tmux" and len(parts) >= 2:
                self.kbd.term.attach(TmuxSink(parts[1], parts[2] if len(parts) > 2 else ""))
            elif cmd == "detach-tmux" and len(parts) >= 2:
                self.kbd.term.detach(f"tmux pane {parts[1]}")
            elif cmd == "status":
                reply = json.dumps({
                    "pid": os.getpid(),
                    "controller": self.dev.name if self.dev else None,
                    "path": self.dev.path if self.dev else None,
                    "rumble": bool(self.rumbler and self.rumbler.ok),
                    "paused": self.paused,
                    "dry_run": self.kbd.dry_run,
                    "output": self.kbd.describe(),
                    "config": str(CONFIG_PATH if CONFIG_PATH.exists() else DEFAULT_CONFIG_PATH),
                })
            elif cmd == "rumble":
                pattern = parts[1] if len(parts) > 1 else "short"
                if self.rumbler and self.cfg.get("rumble", True):
                    asyncio.ensure_future(self.rumbler.pattern(pattern))
                else:
                    reply = "no-controller"
            elif cmd == "pause":
                self.set_paused(True)
            elif cmd == "resume":
                self.set_paused(False)
            elif cmd == "toggle":
                self.set_paused(not self.paused)
            elif cmd == "reload":
                self.reload()
            elif cmd == "stop":
                self.stop_event.set()
            else:
                reply = f"error: unknown command {cmd!r}"
            writer.write((reply + "\n").encode())
            await writer.drain()
        finally:
            writer.close()

    async def _watch_own_files(self):
        """Exit when the plugin is uninstalled out from under us."""
        me = Path(__file__).resolve()
        while True:
            await asyncio.sleep(10)
            if not me.exists() or not DEFAULT_CONFIG_PATH.exists():
                log("plugin files are gone (uninstalled?); exiting")
                self.stop_event.set()
                return

    async def run(self):
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        if SOCK_PATH.exists():
            SOCK_PATH.unlink()
        server = await asyncio.start_unix_server(self.handle_client, path=str(SOCK_PATH))
        os.chmod(SOCK_PATH, 0o600)
        PID_PATH.write_text(str(os.getpid()))
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.stop_event.set)
        task = asyncio.ensure_future(self.controller_loop())
        watchdog = asyncio.ensure_future(self._watch_own_files())
        log(f"daemon running (pid {os.getpid()}), socket {SOCK_PATH}")
        try:
            await self.stop_event.wait()
        finally:
            task.cancel()
            watchdog.cancel()
            server.close()
            self.kbd.close()
            for p in (SOCK_PATH, PID_PATH):
                try:
                    p.unlink()
                except FileNotFoundError:
                    pass
            log("daemon stopped")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def send(cmd: str, timeout=2.0) -> str | None:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(SOCK_PATH))
            s.sendall((cmd + "\n").encode())
            data = b""
            while not data.endswith(b"\n"):
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
            return data.decode().strip()
    except (FileNotFoundError, ConnectionRefusedError, socket.timeout, OSError):
        return None


def cmd_start(args):
    if send("status"):
        print("already running")
        return
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    logf = open(LOG_PATH, "a")
    cmd = [sys.executable, os.path.abspath(__file__), "daemon"] + (["--dry-run"] if args.dry_run else [])
    subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)
    for _ in range(30):
        time.sleep(0.1)
        if send("status"):
            if not getattr(args, "quiet", False):
                print(f"started (log: {LOG_PATH})")
            return
    sys.exit(f"daemon did not come up; see {LOG_PATH}")


def cmd_stop(_):
    if send("stop") is None:
        print("not running")
        return
    for _ in range(30):
        time.sleep(0.1)
        if not SOCK_PATH.exists():
            break
    print("stopped")


def cmd_status(_):
    r = send("status")
    if r is None:
        print("daemon: not running")
        return 1
    st = json.loads(r)
    print(f"daemon:     running (pid {st['pid']}){' [DRY RUN]' if st['dry_run'] else ''}")
    print(f"controller: {st['controller'] or 'none connected (waiting)'}"
          + (f"  [{st['path']}]" if st['path'] else ""))
    print(f"keys go to: {st.get('output', '?')}")
    print(f"rumble:     {'available' if st['rumble'] else 'unavailable'}")
    print(f"paused:     {'yes (press Guide/Xbox button to resume)' if st['paused'] else 'no'}")
    print(f"config:     {st['config']}")
    print(f"log:        {LOG_PATH}")
    return 0


def cmd_simple(name):
    def f(args):
        extra = f" {args.pattern}" if getattr(args, "pattern", None) else ""
        r = send(name + extra)
        if r is None:
            if not getattr(args, "quiet", False):
                print("daemon: not running")
            return 0 if getattr(args, "quiet", False) else 1
        if not getattr(args, "quiet", False):
            print(r)
        return 0
    return f


def cmd_monitor(_):
    devs = find_controllers()
    if not devs:
        sys.exit("no controller found")
    dev = devs[0]
    print(f"monitoring {dev.name} ({dev.path}); Ctrl+C to quit")
    try:
        for ev in dev.read_loop():
            if ev.type in (e.EV_KEY, e.EV_ABS):
                names = _code_names(ev.code, e.BTN if ev.type == e.EV_KEY else e.ABS) or \
                    _code_names(ev.code, e.KEY)
                virt = button_name(ev.code) if ev.type == e.EV_KEY else ""
                print(f"{'KEY' if ev.type == e.EV_KEY else 'ABS'} {ev.code:4d} {'/'.join(names):30s} "
                      f"value={ev.value:6d} {('-> ' + virt) if virt else ''}")
    except KeyboardInterrupt:
        pass


def cmd_devices(_):
    devs = find_controllers()
    if not devs:
        print("no gamepads found")
    for d in devs:
        print(f"{d.path}  {d.name}  (vendor {d.info.vendor:04x}, product {d.info.product:04x})")


def cmd_print_config(_):
    cfg = load_config()
    src = CONFIG_PATH if CONFIG_PATH.exists() else DEFAULT_CONFIG_PATH
    print(f"# config: {src}")
    width = max(len(k) for k in cfg["mapping"])
    for k, v in cfg["mapping"].items():
        if k.startswith("_"):
            continue
        print(f"{k:<{width}}  {v}")


def cmd_run(argv: list[str]):
    """Run Claude Code inside a pseudo-terminal and feed controller keys into it.

    `xboxctl run [claude args...]` runs claude; `xboxctl run -- CMD [args...]` runs CMD."""
    import errno as _errno
    import fcntl
    import pty
    import select
    import struct
    import termios
    import tty

    if argv and argv[0] == "--":
        cmd = argv[1:] or ["claude"]
    else:
        cmd = ["claude"] + argv
    if send("status") is None:
        cmd_start(argparse.Namespace(dry_run=False, quiet=True))

    pid, master = pty.fork()
    if pid == 0:
        os.environ["XBOX_CLAUDE_PTY"] = "1"
        try:
            os.execvp(cmd[0], cmd)
        except OSError as ex:
            print(f"claude-xbox: cannot run {cmd[0]}: {ex.strerror}", file=sys.stderr)
            os._exit(127)

    stdin = sys.stdin.fileno()
    stdout = sys.stdout.fileno()
    is_tty = os.isatty(stdin)

    def sync_size(*_):
        if is_tty:
            try:
                size = fcntl.ioctl(stdin, termios.TIOCGWINSZ, b"\0" * 8)
                fcntl.ioctl(master, termios.TIOCSWINSZ, size)
            except OSError:
                pass
            try:
                os.kill(pid, signal.SIGWINCH)
            except ProcessLookupError:
                pass

    sync_size()
    signal.signal(signal.SIGWINCH, sync_size)
    old = termios.tcgetattr(stdin) if is_tty else None
    if is_tty:
        tty.setraw(stdin)

    sock, next_try = None, 0.0
    stdin_open = True

    def connect():
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(str(SOCK_PATH))
            s.sendall(f"attach-pty {pid}\n".encode())
            return s
        except OSError:
            return None

    try:
        while True:
            if sock is None and time.monotonic() >= next_try:
                sock = connect()
                next_try = time.monotonic() + 3
            fds = [master] + ([stdin] if stdin_open else []) + ([sock] if sock else [])
            try:
                ready, _, _ = select.select(fds, [], [], 1.0)
            except InterruptedError:
                continue
            if master in ready:
                try:
                    data = os.read(master, 65536)
                except OSError as ex:
                    if ex.errno == _errno.EIO:
                        break
                    raise
                if not data:
                    break
                os.write(stdout, data)
            if stdin_open and stdin in ready:
                data = os.read(stdin, 65536)
                if data:
                    os.write(master, data)
                else:
                    stdin_open = False
            if sock and sock in ready:
                try:
                    data = sock.recv(65536)
                except OSError:
                    data = b""
                if data:
                    os.write(master, data)
                else:
                    sock.close()
                    sock = None
    finally:
        if old is not None:
            termios.tcsetattr(stdin, termios.TCSAFLUSH, old)
        if sock:
            sock.close()
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else status >> 8


def cmd_tmux(attach: bool):
    def f(args):
        pane = os.environ.get("TMUX_PANE")
        tmux = os.environ.get("TMUX", "")
        if not pane or not tmux or os.environ.get("XBOX_CLAUDE_PTY"):
            return 0
        sock_path = tmux.split(",")[0]
        send(f"attach-tmux {pane} {sock_path}" if attach else f"detach-tmux {pane}")
        return 0
    return f


def main():
    p = argparse.ArgumentParser(prog="xboxctl", description="Control Claude Code with an Xbox controller")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="run Claude Code with the controller wired in (args go to claude)")
    d = sub.add_parser("daemon"); d.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("start"); s.add_argument("--dry-run", action="store_true")
    s.add_argument("-q", "--quiet", action="store_true")
    sub.add_parser("stop")
    sub.add_parser("status")
    r = sub.add_parser("rumble"); r.add_argument("pattern", nargs="?", default="short")
    r.add_argument("-q", "--quiet", action="store_true")
    for n in ("pause", "resume", "toggle", "reload", "attach-tmux", "detach-tmux"):
        sub.add_parser(n)
    sub.add_parser("monitor")
    sub.add_parser("devices")
    sub.add_parser("print-config")
    if len(sys.argv) > 1 and sys.argv[1] == "run":
        return cmd_run(sys.argv[2:])
    args = p.parse_args()

    if args.cmd == "daemon":
        if send("status"):
            sys.exit("already running")

        async def _main():
            await Daemon(dry_run=args.dry_run).run()
        asyncio.run(_main())
        return 0
    handlers = {
        "start": cmd_start, "stop": cmd_stop, "status": cmd_status,
        "rumble": cmd_simple("rumble"), "pause": cmd_simple("pause"), "resume": cmd_simple("resume"),
        "toggle": cmd_simple("toggle"), "reload": cmd_simple("reload"),
        "attach-tmux": cmd_tmux(True), "detach-tmux": cmd_tmux(False),
        "monitor": cmd_monitor, "devices": cmd_devices, "print-config": cmd_print_config,
    }
    return handlers[args.cmd](args) or 0


if __name__ == "__main__":
    sys.exit(main())
