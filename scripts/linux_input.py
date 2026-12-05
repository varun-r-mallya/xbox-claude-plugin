"""
Minimal Linux evdev/uinput access using only the Python standard library.

Covers what xbox-claude needs: enumerate /dev/input/event*, read device name/id,
capabilities and axis ranges, read events (sync or asyncio), grab, force-feedback
rumble, and create a virtual keyboard through /dev/uinput. No compiler, no pip.
"""

from __future__ import annotations

import asyncio
import errno
import fcntl
import glob
import os
import struct
from collections import namedtuple

# --------------------------------------------------------------------------- #
# Constants (linux/input-event-codes.h)
# --------------------------------------------------------------------------- #

EV_SYN, EV_KEY, EV_REL, EV_ABS, EV_FF = 0x00, 0x01, 0x02, 0x03, 0x15
SYN_REPORT = 0
FF_RUMBLE = 0x50
BUS_VIRTUAL = 0x06

KEY = {
    1: "KEY_ESC", 2: "KEY_1", 3: "KEY_2", 4: "KEY_3", 5: "KEY_4", 6: "KEY_5", 7: "KEY_6",
    8: "KEY_7", 9: "KEY_8", 10: "KEY_9", 11: "KEY_0", 12: "KEY_MINUS", 13: "KEY_EQUAL",
    14: "KEY_BACKSPACE", 15: "KEY_TAB", 16: "KEY_Q", 17: "KEY_W", 18: "KEY_E", 19: "KEY_R",
    20: "KEY_T", 21: "KEY_Y", 22: "KEY_U", 23: "KEY_I", 24: "KEY_O", 25: "KEY_P",
    26: "KEY_LEFTBRACE", 27: "KEY_RIGHTBRACE", 28: "KEY_ENTER", 29: "KEY_LEFTCTRL",
    30: "KEY_A", 31: "KEY_S", 32: "KEY_D", 33: "KEY_F", 34: "KEY_G", 35: "KEY_H", 36: "KEY_J",
    37: "KEY_K", 38: "KEY_L", 39: "KEY_SEMICOLON", 40: "KEY_APOSTROPHE", 41: "KEY_GRAVE",
    42: "KEY_LEFTSHIFT", 43: "KEY_BACKSLASH", 44: "KEY_Z", 45: "KEY_X", 46: "KEY_C",
    47: "KEY_V", 48: "KEY_B", 49: "KEY_N", 50: "KEY_M", 51: "KEY_COMMA", 52: "KEY_DOT",
    53: "KEY_SLASH", 54: "KEY_RIGHTSHIFT", 56: "KEY_LEFTALT", 57: "KEY_SPACE",
    58: "KEY_CAPSLOCK", 59: "KEY_F1", 60: "KEY_F2", 61: "KEY_F3", 62: "KEY_F4", 63: "KEY_F5",
    64: "KEY_F6", 65: "KEY_F7", 66: "KEY_F8", 67: "KEY_F9", 68: "KEY_F10", 87: "KEY_F11",
    88: "KEY_F12", 97: "KEY_RIGHTCTRL", 100: "KEY_RIGHTALT", 102: "KEY_HOME", 103: "KEY_UP",
    104: "KEY_PAGEUP", 105: "KEY_LEFT", 106: "KEY_RIGHT", 107: "KEY_END", 108: "KEY_DOWN",
    109: "KEY_PAGEDOWN", 110: "KEY_INSERT", 111: "KEY_DELETE", 125: "KEY_LEFTMETA",
    126: "KEY_RIGHTMETA", 139: "KEY_MENU", 158: "KEY_BACK", 167: "KEY_RECORD",
    172: "KEY_HOMEPAGE",
}
BTN = {
    304: ("BTN_A", "BTN_SOUTH"), 305: ("BTN_B", "BTN_EAST"), 306: "BTN_C",
    307: ("BTN_NORTH", "BTN_X"), 308: ("BTN_WEST", "BTN_Y"), 309: "BTN_Z",
    310: "BTN_TL", 311: "BTN_TR", 312: "BTN_TL2", 313: "BTN_TR2", 314: "BTN_SELECT",
    315: "BTN_START", 316: "BTN_MODE", 317: "BTN_THUMBL", 318: "BTN_THUMBR",
    544: "BTN_DPAD_UP", 545: "BTN_DPAD_DOWN", 546: "BTN_DPAD_LEFT", 547: "BTN_DPAD_RIGHT",
}
ABS = {
    0: "ABS_X", 1: "ABS_Y", 2: "ABS_Z", 3: "ABS_RX", 4: "ABS_RY", 5: "ABS_RZ",
    6: "ABS_THROTTLE", 7: "ABS_RUDDER", 8: "ABS_WHEEL", 9: "ABS_GAS", 10: "ABS_BRAKE",
    16: "ABS_HAT0X", 17: "ABS_HAT0Y",
}


class _Codes:
    """Attribute access like evdev.ecodes: e.KEY_ENTER, e.BTN_SOUTH, e.ABS_X ..."""

    def __init__(self):
        for table in (KEY, BTN, ABS):
            for code, names in table.items():
                for n in (names if isinstance(names, tuple) else (names,)):
                    setattr(self, n, code)
        for n in ("EV_SYN", "EV_KEY", "EV_REL", "EV_ABS", "EV_FF", "SYN_REPORT", "FF_RUMBLE",
                  "BUS_VIRTUAL"):
            setattr(self, n, globals()[n])
        self.KEY, self.BTN, self.ABS = KEY, BTN, ABS


ecodes = _Codes()

# --------------------------------------------------------------------------- #
# ioctl plumbing (asm-generic/ioctl.h)
# --------------------------------------------------------------------------- #

_IOC_WRITE, _IOC_READ = 1, 2


def _IOC(d, t, nr, size):
    return (d << 30) | (size << 16) | (ord(t) << 8) | nr


def _IO(t, nr):
    return _IOC(0, t, nr, 0)


def _IOR(t, nr, size):
    return _IOC(_IOC_READ, t, nr, size)


def _IOW(t, nr, size):
    return _IOC(_IOC_WRITE, t, nr, size)


_EVENT = struct.Struct("llHHi")           # struct input_event (timeval + type/code/value)
_ABSINFO = struct.Struct("iiiiii")        # value, min, max, fuzz, flat, resolution
_ID = struct.Struct("HHHH")               # bustype, vendor, product, version
_PTR = struct.calcsize("P")
_FF_SIZE = 48 if _PTR == 8 else 44        # sizeof(struct ff_effect)
_FF_UNION_OFF = 16                        # union offset (aligned to 8 on 64-bit, 4 on 32-bit)

EVIOCGID = _IOR("E", 0x02, _ID.size)
EVIOCSFF = _IOW("E", 0x80, _FF_SIZE)
EVIOCRMFF = _IOW("E", 0x81, 4)
EVIOCGRAB = _IOW("E", 0x90, 4)


def EVIOCGNAME(n):
    return _IOC(_IOC_READ, "E", 0x06, n)


def EVIOCGBIT(ev, n):
    return _IOC(_IOC_READ, "E", 0x20 + ev, n)


def EVIOCGABS(code):
    return _IOR("E", 0x40 + code, _ABSINFO.size)


UI_DEV_CREATE = _IO("U", 1)
UI_DEV_DESTROY = _IO("U", 2)
UI_DEV_SETUP = _IOW("U", 3, 8 + 80 + 4)   # struct uinput_setup
UI_SET_EVBIT = _IOW("U", 100, 4)
UI_SET_KEYBIT = _IOW("U", 101, 4)


def UI_GET_SYSNAME(n):
    return _IOC(_IOC_READ, "U", 44, n)


InputEvent = namedtuple("InputEvent", "type code value")
AbsInfo = namedtuple("AbsInfo", "value min max fuzz flat resolution")
DeviceInfo = namedtuple("DeviceInfo", "bustype vendor product version")


def _bits(buf: bytes) -> list[int]:
    return [i * 8 + b for i, byte in enumerate(buf) for b in range(8) if byte >> b & 1]


# --------------------------------------------------------------------------- #
# Input devices
# --------------------------------------------------------------------------- #

def list_devices() -> list[str]:
    return sorted(glob.glob("/dev/input/event*"), key=lambda p: int(p.rsplit("event", 1)[1]))


class InputDevice:
    def __init__(self, path: str):
        self.path = path
        try:
            self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
            self.writable = True
        except PermissionError:
            self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            self.writable = False
        try:
            buf = bytearray(256)
            fcntl.ioctl(self.fd, EVIOCGNAME(len(buf)), buf, True)
            self.name = bytes(buf).split(b"\0", 1)[0].decode(errors="replace")
            buf = bytearray(_ID.size)
            fcntl.ioctl(self.fd, EVIOCGID, buf, True)
            self.info = DeviceInfo(*_ID.unpack(buf))
        except OSError:
            os.close(self.fd)
            raise
        self._caps = None

    def capabilities(self) -> dict:
        """{EV_KEY: [codes], EV_ABS: [(code, AbsInfo)], EV_FF: [codes]}"""
        if self._caps is None:
            caps = {}
            for ev, nbytes in ((EV_KEY, 96), (EV_ABS, 8), (EV_FF, 16)):
                buf = bytearray(nbytes)
                try:
                    fcntl.ioctl(self.fd, EVIOCGBIT(ev, nbytes), buf, True)
                except OSError:
                    continue
                codes = _bits(buf)
                if not codes:
                    continue
                if ev == EV_ABS:
                    absl = []
                    for c in codes:
                        ab = bytearray(_ABSINFO.size)
                        fcntl.ioctl(self.fd, EVIOCGABS(c), ab, True)
                        absl.append((c, AbsInfo(*_ABSINFO.unpack(ab))))
                    codes = absl
                caps[ev] = codes
            self._caps = caps
        return self._caps

    def _parse(self, data: bytes):
        for i in range(0, len(data) - _EVENT.size + 1, _EVENT.size):
            _, _, t, c, v = _EVENT.unpack_from(data, i)
            yield InputEvent(t, c, v)

    def read_loop(self):
        import select
        while True:
            select.select([self.fd], [], [])
            try:
                data = os.read(self.fd, _EVENT.size * 64)
            except BlockingIOError:
                continue
            yield from self._parse(data)

    async def async_read_loop(self):
        loop = asyncio.get_running_loop()
        while True:
            fut = loop.create_future()
            loop.add_reader(self.fd, lambda: fut.done() or fut.set_result(None))
            try:
                await fut
            finally:
                loop.remove_reader(self.fd)
            try:
                data = os.read(self.fd, _EVENT.size * 64)
            except BlockingIOError:
                continue
            if not data:
                raise OSError(errno.ENODEV, "No such device")
            for ev in self._parse(data):
                yield ev

    def grab(self):
        fcntl.ioctl(self.fd, EVIOCGRAB, 1)

    def has_rumble(self) -> bool:
        return self.writable and FF_RUMBLE in self.capabilities().get(EV_FF, [])

    def rumble_start(self, ms: int, strong: int, weak: int) -> int:
        buf = bytearray(_FF_SIZE)
        struct.pack_into("HhH", buf, 0, FF_RUMBLE, -1, 0)
        struct.pack_into("HH", buf, 10, min(ms, 0xFFFF), 0)          # ff_replay
        struct.pack_into("HH", buf, _FF_UNION_OFF, strong, weak)      # ff_rumble_effect
        fcntl.ioctl(self.fd, EVIOCSFF, buf, True)
        eid = struct.unpack_from("h", buf, 2)[0]
        os.write(self.fd, _EVENT.pack(0, 0, EV_FF, eid, 1))
        return eid

    def rumble_erase(self, eid: int):
        fcntl.ioctl(self.fd, EVIOCRMFF, eid)

    def close(self):
        if self.fd >= 0:
            try:
                os.close(self.fd)
            finally:
                self.fd = -1


# --------------------------------------------------------------------------- #
# Virtual keyboard
# --------------------------------------------------------------------------- #

class UInput:
    def __init__(self, keys, name: str, vendor: int, product: int, version: int = 1):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
            for k in keys:
                fcntl.ioctl(self.fd, UI_SET_KEYBIT, k)
            setup = _ID.pack(BUS_VIRTUAL, vendor, product, version) + \
                name.encode()[:79].ljust(80, b"\0") + struct.pack("I", 0)
            fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
        except OSError:
            os.close(self.fd)
            raise
        self.path = None
        try:
            buf = bytearray(64)
            fcntl.ioctl(self.fd, UI_GET_SYSNAME(len(buf)), buf, True)
            sysname = bytes(buf).split(b"\0", 1)[0].decode()
            ev = glob.glob(f"/sys/devices/virtual/input/{sysname}/event*")
            if ev:
                self.path = "/dev/input/" + os.path.basename(ev[0])
        except OSError:
            pass

    def write(self, etype: int, code: int, value: int):
        os.write(self.fd, _EVENT.pack(0, 0, etype, code, value))

    def syn(self):
        self.write(EV_SYN, SYN_REPORT, 0)

    def close(self):
        if self.fd >= 0:
            try:
                fcntl.ioctl(self.fd, UI_DEV_DESTROY)
            except OSError:
                pass
            os.close(self.fd)
            self.fd = -1


def uinput_available() -> bool:
    return os.access("/dev/uinput", os.W_OK)
