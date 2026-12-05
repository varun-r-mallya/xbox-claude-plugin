#!/usr/bin/env python3
"""
xbox-claude: drive Claude Code with an Xbox controller.

A small daemon that reads an Xbox (or any evdev gamepad) controller and turns
button presses into keystrokes on a virtual uinput keyboard, so they land in
whatever terminal window is focused (works on Wayland and X11). It also listens
on a Unix socket so Claude Code hooks can make the controller rumble.

Subcommands:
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

try:
    import evdev
    from evdev import AbsInfo, InputDevice, UInput, ecodes as e, ff
except ImportError:  # handled at runtime with a friendly message
    evdev = None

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
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.char_table = _build_char_table()
        self.held: dict[int, int] = {}  # keycode -> refcount
        self.ui = None
        if not dry_run:
            keys = [c for c in e.keys if isinstance(c, int) and 0 < c < 256]
            self.ui = UInput({e.EV_KEY: keys}, name=VKBD_NAME, vendor=VKBD_VENDOR,
                             product=VKBD_PRODUCT, version=1, bustype=e.BUS_VIRTUAL)
            log(f"virtual keyboard created: {self.ui.device.path if self.ui.device else '?'}")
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
        absinfo: dict[int, AbsInfo] = {code: info for code, info in caps.get(e.EV_ABS, [])}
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
        self.ok = enabled and e.EV_FF in dev.capabilities() and e.FF_RUMBLE in dev.capabilities().get(e.EV_FF, [])

    async def pulse(self, ms=180, strong=0xC000, weak=0xC000):
        if not self.ok:
            return
        try:
            rumble = ff.Rumble(strong_magnitude=strong, weak_magnitude=weak)
            effect = ff.Effect(e.FF_RUMBLE, -1, 0, ff.Trigger(0, 0), ff.Replay(ms, 0),
                               ff.EffectType(ff_rumble_effect=rumble))
            eid = self.dev.upload_effect(effect)
            self.dev.write(e.EV_FF, eid, 1)
            await asyncio.sleep(ms / 1000 + 0.05)
            self.dev.erase_effect(eid)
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
        self.kbd = Keyboard(dry_run=dry_run)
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
            if cmd == "status":
                reply = json.dumps({
                    "pid": os.getpid(),
                    "controller": self.dev.name if self.dev else None,
                    "path": self.dev.path if self.dev else None,
                    "rumble": bool(self.rumbler and self.rumbler.ok),
                    "paused": self.paused,
                    "dry_run": self.kbd.dry_run,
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
        log(f"daemon running (pid {os.getpid()}), socket {SOCK_PATH}")
        try:
            await self.stop_event.wait()
        finally:
            task.cancel()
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


def require_evdev():
    if evdev is None:
        sys.exit("python-evdev is not installed. Run: xboxctl setup")


def preflight() -> list[str]:
    problems = []
    if not os.access("/dev/uinput", os.R_OK | os.W_OK):
        problems.append("/dev/uinput is not writable: add yourself to the 'input' group "
                        "(sudo usermod -aG input $USER, then log out/in) or add a udev rule "
                        "(see README).")
    return problems


def cmd_start(args):
    require_evdev()
    if send("status"):
        print("already running")
        return
    probs = preflight()
    if probs:
        sys.exit("\n".join(probs))
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    logf = open(LOG_PATH, "a")
    cmd = [sys.executable, os.path.abspath(__file__), "daemon"] + (["--dry-run"] if args.dry_run else [])
    subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)
    for _ in range(30):
        time.sleep(0.1)
        if send("status"):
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
    require_evdev()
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
    require_evdev()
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


def main():
    p = argparse.ArgumentParser(prog="xboxctl", description="Control Claude Code with an Xbox controller")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("daemon"); d.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("start"); s.add_argument("--dry-run", action="store_true")
    sub.add_parser("stop")
    sub.add_parser("status")
    r = sub.add_parser("rumble"); r.add_argument("pattern", nargs="?", default="short")
    r.add_argument("-q", "--quiet", action="store_true")
    for n in ("pause", "resume", "toggle", "reload"):
        sub.add_parser(n)
    sub.add_parser("monitor")
    sub.add_parser("devices")
    sub.add_parser("print-config")
    args = p.parse_args()

    if args.cmd == "daemon":
        require_evdev()
        if send("status"):
            sys.exit("already running")
        asyncio.run(Daemon(dry_run=args.dry_run).run())
        return 0
    handlers = {
        "start": cmd_start, "stop": cmd_stop, "status": cmd_status,
        "rumble": cmd_simple("rumble"), "pause": cmd_simple("pause"), "resume": cmd_simple("resume"),
        "toggle": cmd_simple("toggle"), "reload": cmd_simple("reload"),
        "monitor": cmd_monitor, "devices": cmd_devices, "print-config": cmd_print_config,
    }
    return handlers[args.cmd](args) or 0


if __name__ == "__main__":
    sys.exit(main())
