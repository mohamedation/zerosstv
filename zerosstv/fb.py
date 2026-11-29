"""Framebuffer display (zDR style): RGB565 mmap to /dev/fb_lcd or /dev/fb0.

Draw into an RGB888 numpy canvas (Pillow for text/shapes), then flush to the
device. Soft mode keeps a memory buffer for desktop --sim (optional Tk preview).
"""
from __future__ import annotations

import ctypes
import fcntl
import mmap
import os
import time
from typing import List, Optional, Sequence, Tuple

import numpy as np

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError as e:
    raise SystemExit("Pillow required (python3-pil). Install: apt install python3-pil") from e

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602

Color = Tuple[int, int, int]
Rect = Tuple[int, int, int, int]  # x, y, w, h

_FONT_REGULAR = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
)
_FONT_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSansMono-Bold.ttf",
)


class _VarScreenInfo(ctypes.Structure):
    _fields_ = [
        ("xres", ctypes.c_uint32),
        ("yres", ctypes.c_uint32),
        ("xres_virtual", ctypes.c_uint32),
        ("yres_virtual", ctypes.c_uint32),
        ("xoffset", ctypes.c_uint32),
        ("yoffset", ctypes.c_uint32),
        ("bits_per_pixel", ctypes.c_uint32),
        ("grayscale", ctypes.c_uint32),
        ("red", ctypes.c_uint32 * 3),
        ("green", ctypes.c_uint32 * 3),
        ("blue", ctypes.c_uint32 * 3),
        ("transp", ctypes.c_uint32 * 3),
        ("nonstd", ctypes.c_uint32),
        ("activate", ctypes.c_uint32),
        ("height", ctypes.c_uint32),
        ("width", ctypes.c_uint32),
        ("accel_flags", ctypes.c_uint32),
        ("pixclock", ctypes.c_uint32),
        ("left_margin", ctypes.c_uint32),
        ("right_margin", ctypes.c_uint32),
        ("upper_margin", ctypes.c_uint32),
        ("lower_margin", ctypes.c_uint32),
        ("hsync_len", ctypes.c_uint32),
        ("vsync_len", ctypes.c_uint32),
        ("sync", ctypes.c_uint32),
        ("vmode", ctypes.c_uint32),
        ("rotate", ctypes.c_uint32),
        ("colorspace", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32 * 4),
    ]


class _FixScreenInfo(ctypes.Structure):
    _fields_ = [
        ("id", ctypes.c_char * 16),
        ("smem_start", ctypes.c_ulong),
        ("smem_len", ctypes.c_uint32),
        ("type", ctypes.c_uint32),
        ("type_aux", ctypes.c_uint32),
        ("visual", ctypes.c_uint32),
        ("xpanstep", ctypes.c_uint16),
        ("ypanstep", ctypes.c_uint16),
        ("ywrapstep", ctypes.c_uint16),
        ("line_length", ctypes.c_uint32),
        ("mmio_start", ctypes.c_ulong),
        ("mmio_len", ctypes.c_uint32),
        ("accel", ctypes.c_uint32),
        ("capabilities", ctypes.c_uint16),
        ("reserved", ctypes.c_uint16 * 2),
    ]


def default_fb_device() -> str:
    env = os.environ.get("ZEROSSTV_FB") or os.environ.get("LV_LINUX_FBDEV_DEVICE")
    if env:
        return env
    if os.path.exists("/dev/fb_lcd"):
        return "/dev/fb_lcd"
    return "/dev/fb0"


def _load_font(size: int, bold: bool = False):
    paths = (_FONT_BOLD + _FONT_REGULAR) if bold else _FONT_REGULAR
    for path in paths:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def rgb_to_rgb565(rgb: np.ndarray) -> np.ndarray:
    r = (rgb[..., 0].astype(np.uint16) >> 3) << 11
    g = (rgb[..., 1].astype(np.uint16) >> 2) << 5
    b = rgb[..., 2].astype(np.uint16) >> 3
    return (r | g | b).astype(np.uint16)


class Framebuffer:
    """zDR-compatible framebuffer: software back-buffer + mmap flush."""

    def __init__(self, device: Optional[str] = None):
        self.device = device or default_fb_device()
        self.fd = -1
        self.mm = None
        self.width = 320
        self.height = 170
        self.line_length = 640
        self.bpp = 16
        self.soft = False
        self._back = None

    def init(self) -> bool:
        try:
            self.fd = os.open(self.device, os.O_RDWR)
        except OSError:
            return False
        try:
            vinfo = _VarScreenInfo()
            finfo = _FixScreenInfo()
            fcntl.ioctl(self.fd, FBIOGET_VSCREENINFO, vinfo)
            fcntl.ioctl(self.fd, FBIOGET_FSCREENINFO, finfo)
            self.width = int(vinfo.xres) or 320
            self.height = int(vinfo.yres) or 170
            self.bpp = int(vinfo.bits_per_pixel) or 16
            self.line_length = int(finfo.line_length) or (self.width * (self.bpp // 8))
            size = max(int(finfo.smem_len), self.line_length * self.height)
            self.mm = mmap.mmap(self.fd, size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
            self._back = np.zeros((self.height, self.width), dtype=np.uint16)
            self.soft = False
            return True
        except OSError:
            self.close()
            return False

    def init_soft(self, w: int = 320, h: int = 170) -> bool:
        self.close()
        self.width, self.height = w, h
        self.line_length = w * 2
        self.bpp = 16
        self._back = np.zeros((h, w), dtype=np.uint16)
        self.soft = True
        return True

    def close(self):
        if self.mm is not None:
            try:
                self.mm.close()
            except Exception:
                pass
            self.mm = None
        if self.fd >= 0:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = -1

    def blit_rgb565(self, buf: np.ndarray):
        h = min(self.height, buf.shape[0])
        w = min(self.width, buf.shape[1])
        self._back[:h, :w] = buf[:h, :w]

    def update(self):
        if self._back is None or self.soft or self.mm is None:
            return
        if self.bpp != 16:
            return
        row_bytes = self.width * 2
        raw = np.ascontiguousarray(self._back).tobytes()
        if self.line_length == row_bytes:
            self.mm.seek(0)
            self.mm.write(raw)
            return
        for y in range(self.height):
            off = y * self.line_length
            self.mm[off:off + row_bytes] = raw[y * row_bytes:(y + 1) * row_bytes]


class Canvas:
    """RGB888 draw surface + fonts; flush() converts to RGB565 and updates FB."""

    def __init__(self, fb: Framebuffer):
        self.fb = fb
        self.w, self.h = fb.width, fb.height
        self.rgb = np.zeros((self.h, self.w, 3), dtype=np.uint8)
        self._img = Image.fromarray(self.rgb, "RGB")
        self._draw = ImageDraw.Draw(self._img)
        self.f = _load_font(12)
        self.fs = _load_font(10)
        self.font_b = _load_font(14, bold=True)
        self.fh = _load_font(16, bold=True)
        self.preview = None

    def sync_draw(self):
        self._img = Image.fromarray(self.rgb, "RGB")
        self._draw = ImageDraw.Draw(self._img)

    def fill(self, color: Color):
        self.rgb[:, :] = color
        self.sync_draw()

    def rect(self, box: Rect, fill: Optional[Color] = None, outline: Optional[Color] = None,
             width: int = 1, radius: int = 0):
        x, y, w, h = box
        xy = [x, y, x + max(w - 1, 0), y + max(h - 1, 0)]
        if radius > 0:
            self._draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)
        else:
            self._draw.rectangle(xy, fill=fill, outline=outline, width=width)

    def line(self, a, b, color: Color, width: int = 1):
        self._draw.line([tuple(a), tuple(b)], fill=color, width=width)

    def lines(self, pts: Sequence, color: Color, width: int = 1):
        if len(pts) > 1:
            self._draw.line([tuple(p) for p in pts], fill=color, width=width)

    def polygon(self, pts: Sequence, color: Color):
        self._draw.polygon([tuple(p) for p in pts], fill=color)

    def circle(self, xy, r: int, color: Color, width: int = 0):
        x, y = xy
        box = [x - r, y - r, x + r, y + r]
        if width:
            self._draw.ellipse(box, outline=color, width=width)
        else:
            self._draw.ellipse(box, fill=color)

    def text_width(self, s: str, font=None) -> int:
        font = font or self.f
        bbox = self._draw.textbbox((0, 0), s, font=font)
        return max(0, bbox[2] - bbox[0])

    def text(self, s: str, x: int, y: int, color: Color, font=None, right: bool = False):
        font = font or self.f
        if right:
            x = x - self.text_width(s, font)
        self._draw.text((x, y), s, fill=color, font=font)

    def blit_rgb(self, arr: np.ndarray, x: int, y: int):
        self.rgb[:] = np.asarray(self._img)
        h, w = arr.shape[:2]
        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(self.w, x + w), min(self.h, y + h)
        if x2 > x1 and y2 > y1:
            sx, sy = x1 - x, y1 - y
            self.rgb[y1:y2, x1:x2] = arr[sy:sy + (y2 - y1), sx:sx + (x2 - x1)]
        self.sync_draw()

    def blit_scaled(self, arr: np.ndarray, box: Rect):
        x, y, bw, bh = box
        if arr is None or arr.size == 0:
            return
        im = Image.fromarray(arr, "RGB")
        sc = min(bw / arr.shape[1], bh / arr.shape[0])
        nw, nh = max(1, int(arr.shape[1] * sc)), max(1, int(arr.shape[0] * sc))
        im = im.resize((nw, nh), Image.NEAREST)
        self.rgb[:] = np.asarray(self._img)
        y2, x2 = min(self.h, y + nh), min(self.w, x + nw)
        self.rgb[y:y2, x:x2] = np.asarray(im)[: y2 - y, : x2 - x]
        self.sync_draw()

    def flush(self):
        self.rgb[:] = np.asarray(self._img)
        self.fb.blit_rgb565(rgb_to_rgb565(self.rgb))
        self.fb.update()
        if self.preview is not None:
            self.preview.push(self.rgb)


class SoftPreview:
    """Desktop-only Tk window showing the soft framebuffer + key capture."""

    _KEYMAP = {
        "Up": "up", "Down": "down", "Left": "left", "Right": "right",
        "f": "up", "F": "up", "x": "down", "X": "down",
        "z": "left", "Z": "left", "c": "right", "C": "right",
        "Return": "enter", "KP_Enter": "enter", "space": "enter",
        "Escape": "back", "BackSpace": "back", "q": "back", "Q": "back",
        "r": "record", "R": "record",
    }

    def __init__(self, w: int, h: int, scale: int = 2):
        import tkinter as tk
        from PIL import ImageTk
        self._ImageTk = ImageTk
        self.scale = max(1, scale)
        self.root = tk.Tk()
        self.root.title("zeroSSTV")
        self.root.geometry(f"{w * self.scale}x{h * self.scale}")
        self.root.configure(bg="#000")
        self.label = tk.Label(self.root, borderwidth=0)
        self.label.pack(fill="both", expand=True)
        self._photo = None
        self._keys: List[str] = []
        self.closed = False
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<KeyPress>", self._on_key)
        self.root.focus_force()

    def _on_close(self):
        self.closed = True
        self._keys.append("quit")

    def _on_key(self, ev):
        a = self._KEYMAP.get(ev.keysym)
        if a:
            self._keys.append(a)
        elif ev.char in "0123456789.":
            self._keys.append(ev.char)

    def push(self, rgb: np.ndarray):
        im = Image.fromarray(rgb, "RGB")
        if self.scale != 1:
            im = im.resize((im.width * self.scale, im.height * self.scale), Image.NEAREST)
        self._photo = self._ImageTk.PhotoImage(im)
        self.label.configure(image=self._photo)
        self.root.update_idletasks()
        self.root.update()

    def poll_keys(self) -> List[str]:
        out, self._keys = self._keys, []
        return out

    def close(self):
        try:
            self.root.destroy()
        except Exception:
            pass


def open_display(device: Optional[str] = None, soft: bool = False,
                 scale: int = 1) -> Tuple[Framebuffer, Canvas]:
    fb = Framebuffer(device)
    if not soft and fb.init():
        return fb, Canvas(fb)
    fb.init_soft(320, 170)
    canvas = Canvas(fb)
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        try:
            canvas.preview = SoftPreview(320, 170, scale=max(1, scale))
        except Exception:
            canvas.preview = None
    return fb, canvas
