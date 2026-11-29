"""Cardputer Zero keyboard input via TCA8418 evdev (same approach as zDR / pwr).

On device we read `/dev/input/by-path/platform-3f804000.i2c-event` directly.
Desktop soft-preview feeds extra actions from the Tk window (no SDL).
Nav uses the Zero layout: plain F/Z/X/C = Up/Left/Down/Right (plus real arrows).
"""
from __future__ import annotations

import os
import select
import struct
from typing import Iterable, List, Optional

EV_KEY = 0x01
KEY_ESC, KEY_1, KEY_2, KEY_3, KEY_4, KEY_5 = 1, 2, 3, 4, 5, 6
KEY_6, KEY_7, KEY_8, KEY_9, KEY_0 = 7, 8, 9, 10, 11
KEY_BACKSPACE, KEY_Q, KEY_R = 14, 16, 19
KEY_ENTER, KEY_F = 28, 33
KEY_Z, KEY_X, KEY_C = 44, 45, 46
KEY_DOT, KEY_SPACE = 52, 57
KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_DOWN = 103, 105, 106, 108
KEY_KPENTER = 96

_EVENT_FMT = "llHHi"
_EVENT_SIZE = struct.calcsize(_EVENT_FMT)

DEFAULT_KBD = "/dev/input/by-path/platform-3f804000.i2c-event"

_NAV = {
    KEY_UP: "up", KEY_F: "up",
    KEY_DOWN: "down", KEY_X: "down",
    KEY_LEFT: "left", KEY_Z: "left",
    KEY_RIGHT: "right", KEY_C: "right",
    KEY_ENTER: "enter", KEY_KPENTER: "enter", KEY_SPACE: "enter",
    KEY_ESC: "back", KEY_BACKSPACE: "back", KEY_Q: "back",
    KEY_R: "record",
}
_DIGITS = {
    KEY_1: "1", KEY_2: "2", KEY_3: "3", KEY_4: "4", KEY_5: "5",
    KEY_6: "6", KEY_7: "7", KEY_8: "8", KEY_9: "9", KEY_0: "0",
    KEY_DOT: ".",
}


def _resolve_path(path: Optional[str] = None) -> Optional[str]:
    env = os.environ.get("ZEROSSTV_KBD") or os.environ.get("ZDR_KBD")
    for p in (path, env, DEFAULT_KBD):
        if p and os.path.exists(p):
            return p
    return None


class EvdevKeys:
    """Non-blocking TCA8418 / Linux keyboard reader."""

    def __init__(self, path: Optional[str] = None):
        self.path = _resolve_path(path)
        self.fd = None
        self.name = ""
        self.cardputer_zero = False
        if not self.path:
            return
        try:
            self.fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            self.fd = None
            return
        self.name = os.path.basename(self.path)
        if "3f804000" in self.path or "tca8418" in self.path.lower():
            self.cardputer_zero = True
        km = os.environ.get("ZEROSSTV_KEYMAP", "")
        if km.lower() in ("cardputer-zero", "cz", "1"):
            self.cardputer_zero = True

    @property
    def ok(self):
        return self.fd is not None

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def poll(self) -> list:
        if self.fd is None:
            return []
        out = []
        while True:
            try:
                r, _, _ = select.select([self.fd], [], [], 0)
            except (ValueError, OSError):
                break
            if not r:
                break
            try:
                data = os.read(self.fd, _EVENT_SIZE * 32)
            except BlockingIOError:
                break
            except OSError:
                break
            for i in range(0, len(data) - _EVENT_SIZE + 1, _EVENT_SIZE):
                _sec, _usec, typ, code, value = struct.unpack_from(_EVENT_FMT, data, i)
                if typ != EV_KEY or value != 1:
                    continue
                a = _NAV.get(code) or _DIGITS.get(code)
                if a:
                    out.append(a)
        return out


class Input:
    """Prefer TCA8418 evdev; accept optional extra actions (desktop Tk preview)."""

    def __init__(self, path=None):
        self.evdev = EvdevKeys(path)

    @property
    def source(self) -> str:
        if self.evdev.ok:
            tag = "cardputer-zero" if self.evdev.cardputer_zero else "evdev"
            return f"{tag}:{self.evdev.name or self.evdev.path}"
        return "extra"

    def poll(self, extra: Optional[Iterable[str]] = None) -> List[str]:
        actions = list(self.evdev.poll())
        if extra:
            actions.extend(extra)
        return actions

    def close(self):
        self.evdev.close()
