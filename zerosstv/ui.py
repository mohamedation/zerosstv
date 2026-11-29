import math
import os
import signal
import time

import numpy as np

from . import config
from .engine import DecodeJob, Engine, RtlSource, SimSource, list_recordings
from .fb import open_display
from .keys import Input
from .sstv import MODES

W, H = 320, 170
WF_W, WF_H, WF_Y = 168, 110, 16
SETUP_PITCH = 20
SETUP_Y0 = 20
SETUP_VISIBLE = 6
SETUP_FOOTER_Y = 158

DECODER_CHOICES = [("auto", "Auto VIS")] + [(m.key, m.name) for m in MODES]
HUB = ("receive", "decode", "settings")


def _lut():
    stops = [(0, (0, 0, 40)), (70, (0, 40, 160)), (140, (0, 200, 220)), (200, (255, 230, 60)), (255, (255, 255, 255))]
    x = np.arange(256)
    return np.stack([np.interp(x, [s[0] for s in stops], [s[1][c] for s in stops]) for c in range(3)], axis=1).astype(np.uint8)


LUT = _lut()


def _blend(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


class App:
    def __init__(self, args):
        self.args = args
        soft = bool(getattr(args, "sim", False) and not getattr(args, "fb", None))
        if getattr(args, "soft", False):
            soft = True
        device = getattr(args, "fb", None)
        self.display, self.cv = open_display(device=device, soft=soft,
                                             scale=max(1, getattr(args, "scale", 1)))
        self.presets = config.load_presets()
        self.preset_i = self.dec_i = self.op_i = self.ds_i = self.dop_i = self.theme_i = 0
        self.row = 0
        self.scroll = 0
        self.hub_i = 0
        self._load_saved_choices()
        ds = getattr(args, "direct_sampling", None)
        if ds:
            for i, (k, _) in enumerate(config.DIRECT_SAMPLING):
                if k == ds:
                    self.ds_i = i
                    break
        self.apply_theme(config.THEMES[self.theme_i][0], persist=False)
        self.custom_hz = None
        self.entry = None
        self.screen = "home"
        self.eng = self.job = None
        self.files, self.file_i = [], 0
        self.wf = np.zeros((WF_H, WF_W, 3), np.uint8)
        self.floor = None
        self.preview_img, self.preview_u = None, -1
        self.running = True
        self.input = Input(getattr(args, "kbd", None))
        self._hub_phase = 0.0
        mode = "soft" if self.display.soft else self.display.device
        print(f"zeroSSTV display: {mode} {self.display.width}x{self.display.height}  keys: {self.input.source}")

    def _load_saved_choices(self):
        s = config.load_settings()
        for attr, key, table in (
            ("theme_i", "theme", config.THEMES),
            ("dop_i", "doppler", config.DOPPLER),
            ("ds_i", "direct_sampling", config.DIRECT_SAMPLING),
            ("op_i", "operation", config.OPERATIONS),
            ("dec_i", "decoder", DECODER_CHOICES),
        ):
            want = s.get(key)
            if not want:
                continue
            for i, row in enumerate(table):
                if row[0] == want:
                    setattr(self, attr, i)
                    break
        if "preset_i" in s:
            try:
                self.preset_i = max(0, min(int(s["preset_i"]), len(self.presets)))
            except (TypeError, ValueError):
                pass

    def persist_choices(self):
        config.save_settings({
            "theme": config.THEMES[self.theme_i][0],
            "doppler": config.DOPPLER[self.dop_i][0],
            "direct_sampling": config.DIRECT_SAMPLING[self.ds_i][0],
            "operation": config.OPERATIONS[self.op_i][0],
            "decoder": DECODER_CHOICES[self.dec_i][0],
            "preset_i": self.preset_i,
        })

    def apply_theme(self, key, persist=True):
        colors = config.THEME_COLORS.get(key) or config.THEME_COLORS["dark"]
        self.bg = colors["BG"]
        self.fg = colors["FG"]
        self.dim = colors["DIM"]
        self.acc = colors["ACC"]
        self.warn = colors["WARN"]
        self.ok = colors["OK"]
        self.sel = colors["SEL"]
        self.bar_bg = colors["BAR"]
        self.panel = colors["PANEL"]
        if persist:
            self.persist_choices()

    def status_line(self):
        freq = self.freq_label()
        if len(freq) > 24:
            freq = freq[:23] + "."
        op = config.OPERATIONS[self.op_i][2]
        return f"{freq}  ·  {op}"

    def setup_rows(self):
        return [
            ("Freq", self.freq_label()),
            ("Decode", DECODER_CHOICES[self.dec_i][1]),
            ("Mode", config.OPERATIONS[self.op_i][1]),
            ("Doppler", config.DOPPLER[self.dop_i][1]),
            ("HF dir", config.DIRECT_SAMPLING[self.ds_i][1]),
            ("Theme", config.THEMES[self.theme_i][1]),
            ("", ">> Receive now"),
        ]

    @property
    def n_setup(self):
        return len(self.setup_rows())

    def ensure_row_visible(self):
        if self.row < self.scroll:
            self.scroll = self.row
        elif self.row >= self.scroll + SETUP_VISIBLE:
            self.scroll = self.row - SETUP_VISIBLE + 1
        max_scroll = max(0, self.n_setup - SETUP_VISIBLE)
        self.scroll = max(0, min(self.scroll, max_scroll))

    def handle_action(self, a):
        if a == "quit":
            self.running = False
            return
        if self.entry is not None:
            return self.entry_action(a)
        {
            "home": self.home_key,
            "setup": self.setup_key,
            "rx": self.rx_key,
            "files": self.files_key,
            "decode": self.decode_key,
        }[self.screen](a)

    def decode_key(self, a):
        if a == "back":
            self.job.cancel = True
            self.screen = "files"

    def freq_label(self):
        if self.preset_i == len(self.presets):
            return "Custom " + (f"{self.custom_hz / 1e6:.4f}" if self.custom_hz else "(Enter)")
        return self.presets[self.preset_i][0]

    def home_key(self, a):
        if a in ("left", "up"):
            self.hub_i = (self.hub_i - 1) % 3
        elif a in ("right", "down"):
            self.hub_i = (self.hub_i + 1) % 3
        elif a == "enter":
            dest = HUB[self.hub_i]
            if dest == "receive":
                self.start_rx()
            elif dest == "decode":
                self.files, self.file_i, self.screen = list_recordings(), 0, "files"
            else:
                self.row, self.scroll, self.screen = 0, 0, "setup"
        elif a == "back":
            self.running = False

    def setup_key(self, a):
        n = len(self.presets) + 1
        if a == "up":
            self.row = (self.row - 1) % self.n_setup
            self.ensure_row_visible()
        elif a == "down":
            self.row = (self.row + 1) % self.n_setup
            self.ensure_row_visible()
        elif a in ("left", "right"):
            d = 1 if a == "right" else -1
            if self.row == 0:
                self.preset_i = (self.preset_i + d) % n
            elif self.row == 1:
                self.dec_i = (self.dec_i + d) % len(DECODER_CHOICES)
            elif self.row == 2:
                self.op_i = (self.op_i + d) % len(config.OPERATIONS)
            elif self.row == 3:
                self.dop_i = (self.dop_i + d) % len(config.DOPPLER)
            elif self.row == 4:
                self.ds_i = (self.ds_i + d) % len(config.DIRECT_SAMPLING)
            elif self.row == 5:
                self.theme_i = (self.theme_i + d) % len(config.THEMES)
                self.apply_theme(config.THEMES[self.theme_i][0])
            self.persist_choices()
        elif a == "enter":
            if self.row == 0 and self.preset_i == len(self.presets):
                self.entry = ""
            elif self.row == 6:
                self.persist_choices()
                self.start_rx()
        elif a == "back":
            self.persist_choices()
            self.screen = "home"

    def entry_action(self, a):
        if a == "enter":
            try:
                self.custom_hz = int(float(self.entry) * 1e6) if self.entry else self.custom_hz
            except ValueError:
                pass
            self.entry = None
            self.persist_choices()
        elif a == "back":
            if self.entry:
                self.entry = self.entry[:-1]
            else:
                self.entry = None
        elif a in "0123456789.":
            self.entry += a

    def start_rx(self):
        if self.preset_i == len(self.presets):
            if not self.custom_hz:
                self.hub_i = 2
                self.row, self.scroll, self.screen = 0, 0, "setup"
                self.entry = ""
                return
            hz, demod = self.custom_hz, ("nfm" if self.custom_hz > 30e6 else "usb")
        else:
            _, hz, demod = self.presets[self.preset_i]
        key = DECODER_CHOICES[self.dec_i][0]
        ds = config.DIRECT_SAMPLING[self.ds_i][0]
        dop = config.DOPPLER[self.dop_i][0]
        cfg = {
            "freq_hz": hz, "demod": demod, "op": config.OPERATIONS[self.op_i][0],
            "mode": None if key == "auto" else next(m for m in MODES if m.key == key),
            "direct_sampling": ds, "doppler": dop,
        }
        self.persist_choices()
        src = SimSource() if self.args.sim else RtlSource(self.args.device, self.args.ppm, direct_sampling=ds)
        self.eng = Engine(cfg, src)
        self.eng.start()
        self.wf[:] = 0
        self.floor, self.preview_img, self.preview_u = None, None, -1
        self.screen = "rx"

    def rx_key(self, a):
        e = self.eng
        if a == "back":
            e.stop()
            self.eng, self.screen = None, "home"
        elif a == "left":
            if e.doppler == "track":
                e.doppler_rate_step(-1)
            else:
                e.tune(-e.tune_step())
        elif a == "right":
            if e.doppler == "track":
                e.doppler_rate_step(+1)
            else:
                e.tune(+e.tune_step())
        elif a == "up":
            e.gain_step(+1)
        elif a == "down":
            e.gain_step(-1)
        elif a == "record":
            e.toggle_manual_rec()

    def push_rows(self):
        idx = np.linspace(0, 255, WF_W).astype(int)
        for row in self.eng.pop_rows():
            med = float(np.median(row))
            self.floor = med if self.floor is None else 0.95 * self.floor + 0.05 * med
            v = np.clip((row[idx] - self.floor - 3) / 32.0, 0, 1) * 255
            self.wf = np.roll(self.wf, 1, axis=0)
            self.wf[0] = LUT[v.astype(np.uint8)]

    def files_key(self, a):
        if a == "up" and self.files:
            self.file_i = (self.file_i - 1) % len(self.files)
        elif a == "down" and self.files:
            self.file_i = (self.file_i + 1) % len(self.files)
        elif a == "enter" and self.files:
            key = DECODER_CHOICES[self.dec_i][0]
            self.job = DecodeJob(self.files[self.file_i], None if key == "auto" else key)
            self.job.start()
            self.preview_img, self.preview_u = None, -1
            self.screen = "decode"
        elif a == "back":
            self.screen = "home"

    # helpers
    def text(self, s, x, y, col=None, font=None, right=False):
        self.cv.text(s, x, y, col if col is not None else self.fg, font=font, right=right)

    def bar(self, y, frac, col=None, x=4, w=W - 8, h=5):
        self.cv.rect((x, y, w, h), fill=self.bar_bg)
        fw = int(w * max(0, min(1, frac)))
        if fw > 0:
            self.cv.rect((x, y, fw, h), fill=col if col is not None else self.acc)

    def round_rect(self, box, fill, border=None, radius=8, width=1):
        self.cv.rect(box, fill=fill, outline=border, width=width if border else 0, radius=radius)

    def draw_preview(self, img, u, box):
        if img is None:
            return
        if u != self.preview_u:
            self.preview_img = img
            self.preview_u = u
        self.cv.blit_scaled(self.preview_img, box)

    def icon_receive(self, cx, cy, col):
        self.cv.polygon([(cx - 8, cy - 10), (cx - 8, cy + 10), (cx + 10, cy)], col)


    def icon_decode(self, cx, cy, col):
        for i, off in enumerate((-6, -2, 2)):
            self.cv.rect((cx - 12 + i, cy - 9 + off, 22, 14), outline=col, width=1, radius=2)
        self.cv.circle((cx - 2, cy - 2), 2, col)

    def icon_settings(self, cx, cy, col):
        self.cv.circle((cx, cy), 8, col, width=2)
        self.cv.circle((cx, cy), 3, col)
        for ang in range(0, 360, 45):
            rad = math.radians(ang)
            x0, y0 = cx + math.cos(rad) * 10, cy + math.sin(rad) * 10
            x1, y1 = cx + math.cos(rad) * 13, cy + math.sin(rad) * 13
            self.cv.line((x0, y0), (x1, y1), col, 2)

    def draw_wave_deco(self, rect, col, phase):
        x, y, w, h = rect
        mid = y + h // 2
        pts = []
        for i in range(0, w, 3):
            yy = mid + int(math.sin((i * 0.12) + phase) * (h * 0.28)
                           + math.sin((i * 0.05) + phase * 0.7) * (h * 0.12))
            pts.append((x + i, yy))
        self.cv.lines(pts, col, 1)

    def draw(self):
        self.cv.fill(self.bg)
        {
            "home": self.draw_home,
            "setup": self.draw_setup,
            "rx": self.draw_rx,
            "files": self.draw_files,
            "decode": self.draw_decode,
        }[self.screen]()
        self.cv.flush()

    def draw_home(self):
        self._hub_phase += 0.12
        self.text("zeroSSTV", 10, 6, self.acc, self.cv.fh)
        self.text(self.status_line(), 10, 28, self.fg, self.cv.fs)

        recv = (8, 48, W - 16, 52)
        recv_on = self.hub_i == 0
        fill = _blend(self.panel, self.sel, 0.85 if recv_on else 0.35)
        border = self.acc if recv_on else _blend(self.panel, self.acc, 0.35)
        self.round_rect(recv, fill, border, radius=10, width=2 if recv_on else 1)
        self.draw_wave_deco((recv[0] + 48, recv[1] + 8, recv[2] - 60, recv[3] - 16),
                            _blend(self.acc, self.bg, 0.55), self._hub_phase)
        cy = recv[1] + recv[3] // 2
        self.icon_receive(recv[0] + 22, cy, self.acc if recv_on else self.fg)
        self.text("RECEIVE", recv[0] + 42, recv[1] + 12, self.acc if recv_on else self.fg, self.cv.font_b)
        self.text("Live waterfall + decode", recv[0] + 42, recv[1] + 30, self.dim, self.cv.fs)

        gap = 8
        tw = (W - 16 - gap) // 2
        tiles = [
            (1, (8, 108, tw, 42), "DECODE", "Saved WAVs", self.icon_decode),
            (2, (8 + tw + gap, 108, tw, 42), "SETTINGS", "Freq · theme", self.icon_settings),
        ]
        for idx, rect, title, sub, icon in tiles:
            on = self.hub_i == idx
            fill = _blend(self.panel, self.sel, 0.85 if on else 0.35)
            border = self.acc if on else _blend(self.panel, self.acc, 0.3)
            self.round_rect(rect, fill, border, radius=10, width=2 if on else 1)
            icon(rect[0] + 22, rect[1] + rect[3] // 2, self.acc if on else self.fg)
            self.text(title, rect[0] + 42, rect[1] + 8, self.acc if on else self.fg, self.cv.font_b)
            self.text(sub, rect[0] + 42, rect[1] + 24, self.dim, self.cv.fs)

        self.text("Arrows select   Enter open   Esc quit", 10, 158, self.dim, self.cv.fs)

    def draw_setup(self):
        self.text("Settings", 6, 2, self.acc, self.cv.font_b)
        self.text("Esc back", W - 6, 4, self.dim, self.cv.fs, right=True)
        rows = self.setup_rows()
        n = len(rows)
        label_w = 58
        for vis, i in enumerate(range(self.scroll, min(self.scroll + SETUP_VISIBLE, n))):
            k, v = rows[i]
            y = SETUP_Y0 + vis * SETUP_PITCH
            if i == self.row:
                self.cv.rect((2, y - 3, W - 4, SETUP_PITCH - 1), fill=self.sel, radius=3)
            if k:
                self.text(k, 6, y, self.dim, self.cv.fs)
                self.text("<", label_w, y, self.acc, self.cv.fs)
                val = v[:24]
                vx = label_w + 12
                self.text(val, vx, y, self.fg, self.cv.fs)
                self.text(">", vx + self.cv.text_width(val, self.cv.fs) + 4, y, self.acc, self.cv.fs)
            else:
                self.text(v, 6, y, self.ok, self.cv.f)
        if self.scroll > 0:
            self.text("^", W - 10, SETUP_Y0 - 2, self.dim, self.cv.fs)
        if self.scroll + SETUP_VISIBLE < n:
            self.text("v", W - 10, SETUP_Y0 + SETUP_VISIBLE * SETUP_PITCH - 14, self.dim, self.cv.fs)
        if self.entry is not None:
            self.cv.rect((16, 48, W - 32, 44), fill=(0, 0, 0), outline=self.acc, width=1, radius=4)
            self.text("MHz:", 24, 54, self.dim, self.cv.fs)
            self.text(self.entry + "_", 24, 70, self.fg, self.cv.font_b)
        else:
            self.text("Up/Down scroll  L/R change  Enter", 6, SETUP_FOOTER_Y, self.dim, self.cv.fs)

    def draw_rx(self):
        e = self.eng
        self.push_rows()
        mhz = f"{e.freq / 1e6:.4f}"
        self.text(f"{mhz} {e.demod.upper()}", 4, 1, self.acc, self.cv.font_b)
        if e.doppler == "track":
            right = f"Dop{e.doppler_rate:+.0f}Hz/s"
        elif e.cur_mode and e.op != "record":
            right = e.cur_mode.name
        else:
            right = "REC ONLY" if e.op == "record" else "AUTO"
        self.text(right, W - 4, 3, self.fg, self.cv.fs, right=True)
        self.cv.blit_rgb(self.wf, 2, WF_Y)
        cx = 2 + WF_W // 2
        half = 6000 / 24000 * WF_W
        if e.demod == "nfm":
            for x in (cx - half / 2, cx + half / 2):
                self.cv.line((int(x), WF_Y + WF_H), (int(x), WF_Y + WF_H + 4), (255, 255, 255))
        else:
            x0 = cx + 300 / 24000 * WF_W
            self.cv.rect((int(x0), WF_Y + WF_H, int(2400 / 24000 * WF_W), 3), fill=(255, 255, 255))
        self.cv.line((cx, WF_Y), (cx, WF_Y + 3), self.warn)
        self.text("-12k", 2, WF_Y + WF_H + 4, self.dim, self.cv.fs)
        self.text("+12k", 2 + WF_W - 26, WF_Y + WF_H + 4, self.dim, self.cv.fs)
        px = 2 + WF_W + 4
        self.cv.rect((px, WF_Y, W - px - 2, WF_H), fill=self.panel)
        if e.image is not None and e.op != "record":
            self.draw_preview(e.image, e.u // 4, (px, WF_Y, W - px - 2, WF_H))
        else:
            self.text("no image yet", px + 22, WF_Y + 50, self.dim, self.cv.fs)
        y = WF_Y + WF_H + 17
        if e.error:
            self.text(e.error[:52], 4, y, self.warn, self.cv.fs)
            self.text("Esc: back", 4, y + 12, self.dim, self.cv.fs)
            return
        warn = e.fallbacks and "slow" in e.message
        if e.units and e.cur_mode and e.op != "record":
            self.bar(y - 2, e.u / e.units, self.ok, 4, W - 8, 3)
        ds = ""
        if isinstance(e.src, RtlSource) and e.src.direct_mode:
            ds = f" DS{e.src.direct_mode}"
        self.text(e.message[:46], 4, y + 3, self.warn if warn else self.fg, self.cv.fs)
        rec = "REC " if e.rec.active else ""
        self.text(f"{rec}SNR{e.snr:3.0f}dB G:{e.gain_text} CPU{int(e.load * 100):3d}%{ds}", 4, y + 14,
                  self.ok if e.rec.active else self.dim, self.cv.fs)

    def draw_files(self):
        self.text("Saved recordings", 6, 2, self.acc, self.cv.font_b)
        if not self.files:
            self.text("No recordings in", 8, 40, self.dim)
            self.text(config.REC_DIR[-36:], 8, 54, self.dim, self.cv.fs)
        top = max(0, min(self.file_i - 4, len(self.files) - 7))
        for n, p in enumerate(self.files[top:top + 7]):
            i, y = top + n, 22 + n * 19
            if i == self.file_i:
                self.cv.rect((3, y - 2, W - 6, 17), fill=self.sel, radius=3)
            self.text(os.path.basename(p)[5:31], 8, y, self.fg, self.cv.fs)
            self.text(f"{os.path.getsize(p) / 1e6:.1f}M", W - 6, y, self.dim, self.cv.fs, right=True)
        self.text("Enter: decode   Esc: home", 4, 158, self.dim, self.cv.fs)

    def draw_decode(self):
        j = self.job
        self.text("Decoding…" if not j.done_flag else "Finished", 6, 2, self.acc, self.cv.font_b)
        self.text(os.path.basename(j.path)[5:31], W - 6, 4, self.dim, self.cv.fs, right=True)
        self.bar(20, j.progress, self.acc, 4, W - 8, 6)
        if j.image is not None:
            self.draw_preview(j.image, j.u // 4 + len(j.saved) * 1000, (4, 32, 190, 120))
        info = [f"Mode: {j.mode.name if j.mode else '-'}", f"Line: {j.u}/{j.units}", f"Images: {len(j.saved)}"]
        for i, s in enumerate(info):
            self.text(s, 204, 36 + i * 14, self.fg, self.cv.fs)
        if j.saved:
            self.text("Saved to:", 204, 84, self.dim, self.cv.fs)
            self.text(os.path.basename(config.IMG_DIR) + "/", 204, 96, self.ok, self.cv.fs)
        if j.error:
            self.text(j.error[:50], 4, 150, self.warn, self.cv.fs)
        self.text("Esc: back", 4, 158, self.dim, self.cv.fs)

    def run(self):
        def _stop(signum, frame):
            self.running = False

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)
        last = [0.0]
        try:
            while self.running:
                extra = []
                if self.cv.preview is not None:
                    extra = self.cv.preview.poll_keys()
                    if self.cv.preview.closed:
                        self.running = False
                        break
                for a in self.input.poll(extra):
                    self.handle_action(a)
                    if not self.running:
                        break
                if not self.running:
                    break
                self.draw()
                now = time.monotonic()
                delay = (1.0 / 15.0) - (now - last[0])
                if delay > 0:
                    time.sleep(delay)
                last[0] = time.monotonic()
        finally:
            if self.eng:
                self.eng.stop()
            self.input.close()
            if self.cv.preview is not None:
                self.cv.preview.close()
            self.display.close()
