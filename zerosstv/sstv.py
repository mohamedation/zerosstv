"""SSTV decoder core (pure numpy): mode table, VIS detection, streaming decoder.

Pipeline:  audio -> instantaneous frequency (Hilbert) -> VIS header search ->
           per-line sync alignment -> pixel = mean frequency in pixel window.
Supported: Martin M1/M2, Scottie S1/S2, Robot 36, PD50/90/120/180.
"""
from dataclasses import dataclass

import numpy as np

RATE = 24_000
BLACK_HZ, WHITE_HZ = 1500.0, 2300.0


@dataclass(frozen=True)
class Mode:
    key: str
    name: str
    vis: int
    kind: str
    width: int
    height: int
    unit_ms: float
    sync_off_ms: float
    sync_ms: float
    chans: tuple

    @property
    def units(self):
        return self.height // 2 if self.kind == "pd" else self.height

    @property
    def duration_s(self):
        return self.units * self.unit_ms / 1000.0


def _martin(key, name, vis, scan):
    step, g = scan + 0.572, 4.862 + 0.572
    return Mode(key, name, vis, "rgb", 320, 256, g + 3 * step, 0.0, 4.862,
                (("g", g, scan), ("b", g + step, scan), ("r", g + 2 * step, scan)))


def _scottie(key, name, vis, scan):
    b = 1.5 + scan + 1.5
    sync_off = b + scan
    r = sync_off + 9.0 + 1.5
    return Mode(key, name, vis, "rgb", 320, 256, r + scan, sync_off, 9.0,
                (("g", 1.5, scan), ("b", b, scan), ("r", r, scan)))


def _pd(key, name, vis, scan, w, h):
    o = 20.0 + 2.08
    return Mode(key, name, vis, "pd", w, h, o + 4 * scan, 0.0, 20.0,
                (("y0", o, scan), ("ry", o + scan, scan), ("by", o + 2 * scan, scan), ("y1", o + 3 * scan, scan)))


MODES = [
    _martin("m1", "Martin M1", 44, 146.432),
    _martin("m2", "Martin M2", 40, 73.216),
    _scottie("s1", "Scottie S1", 60, 138.24),
    _scottie("s2", "Scottie S2", 56, 88.064),
    Mode("r36", "Robot 36", 8, "r36", 320, 240, 150.0, 0.0, 9.0, (("y", 12.0, 88.0), ("c", 106.0, 44.0))),
    _pd("pd50", "PD50", 93, 91.52, 320, 256),
    _pd("pd90", "PD90", 99, 170.24, 320, 256),
    _pd("pd120", "PD120", 95, 121.6, 640, 496),
    _pd("pd180", "PD180", 96, 183.04, 640, 496),
]
MODE_BY_KEY = {m.key: m for m in MODES}
MODE_BY_VIS = {m.vis: m for m in MODES}


def ycc_to_rgb(y, cr, cb):
    r = y + 1.402 * (cr - 128.0)
    g = y - 0.344136 * (cb - 128.0) - 0.714136 * (cr - 128.0)
    b = y + 1.772 * (cb - 128.0)
    return np.clip(np.stack([r, g, b], axis=-1), 0, 255)


class FreqTracker:
    """Streaming instantaneous-frequency estimator (127-tap Hilbert FIR)."""
    N = 127

    def __init__(self, rate=RATE):
        self.rate = rate
        n = np.arange(self.N) - self.N // 2
        h = np.zeros(self.N)
        odd = (n % 2) != 0
        h[odd] = 2.0 / (np.pi * n[odd])
        self.h = (h * np.hamming(self.N)).astype(np.float32)
        self.tail = np.zeros(self.N - 1, np.float32)
        self.prev = np.complex64(0)
        self.mtail = np.full(4, 1500.0, np.float32)

    def process(self, x):
        x = np.asarray(x, np.float32)
        buf = np.concatenate((self.tail, x))
        self.tail = buf[-(self.N - 1):]
        q = np.convolve(buf, self.h, "valid")
        i = buf[self.N // 2: self.N // 2 + len(x)]
        z = (i + 1j * q).astype(np.complex64)
        zz = np.concatenate(([self.prev], z))
        self.prev = z[-1]
        f = np.angle(zz[1:] * np.conj(zz[:-1])) * (self.rate / (2 * np.pi))
        f = np.clip(f, 800.0, 2700.0).astype(np.float32)
        p = np.concatenate((self.mtail, f))
        self.mtail = p[-4:]
        return np.median(np.lib.stride_tricks.sliding_window_view(p, 5), axis=1).astype(np.float32)


def _runs(mask):
    d = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return np.flatnonzero(d == 1), np.flatnonzero(d == -1)


def _median5(g):
    p = np.pad(g, 2, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(p, 5), axis=1)


def detect_vis(g):
    """g: mean frequency per millisecond. Returns (vis_code, end_ms, leader_ms) or None."""
    if len(g) < 700:
        return None
    gm = _median5(g)
    ls, le = _runs(np.abs(gm - 1900) < 100)
    for i in range(len(ls) - 1):
        if le[i] - ls[i] < 100 or le[i + 1] - ls[i + 1] < 100:
            continue
        if not 3 <= ls[i + 1] - le[i] <= 40:
            continue
        t1 = int(le[i + 1])
        if t1 + 300 > len(g):
            continue
        if abs(gm[t1 + 5:t1 + 25].mean() - 1200) > 150 or abs(gm[t1 + 275:t1 + 295].mean() - 1200) > 150:
            continue
        bits = [1 if gm[t1 + 45 + 30 * j - 10: t1 + 45 + 30 * j + 10].mean() < 1200 else 0 for j in range(8)]
        if sum(bits) % 2:
            continue
        return sum(b << j for j, b in enumerate(bits[:7])), t1 + 300, int(ls[i])
    return None


class SSTVDecoder:
    """Feed it audio chunks; it emits events and fills `self.image`.

    Events: ('vis', mode, leader_idx, start_idx) ('line', u, units) ('done',)
            ('abort',) ('unknown', vis_code)
    """
    HIST_S = 3.5

    def __init__(self, rate=RATE, force_mode=None):
        self.rate = rate
        self.force = force_mode
        self.trk = FreqTracker(rate)
        self.buf = np.empty(rate * 30, np.float32)
        self.len = 0
        self.base = 0
        self.next_idx = 0
        self.state = "search"
        self.mode = None
        self.image = None
        self.u = 0
        self.est = 0.0
        self.image_start = 0
        self._since = 0
        self._ignore_before = -1

    # helpers
    @property
    def end(self):
        return self.base + self.len

    def _append(self, f):
        need = self.len + len(f)
        if need > len(self.buf):
            nb = np.empty(max(need, 2 * len(self.buf)), np.float32)
            nb[: self.len] = self.buf[: self.len]
            self.buf = nb
        self.buf[self.len:need] = f
        self.len = need

    def _trim(self, keep_from):
        drop = int(min(max(keep_from - self.base, 0), self.len))
        if drop:
            self.buf[: self.len - drop] = self.buf[drop: self.len]
            self.len -= drop
            self.base += drop

    def reset(self):
        self.base, self.len = self.end, 0
        self.state, self.mode = "search", None
        self.trk = FreqTracker(self.rate)

    def feed(self, audio, idx=None):
        ev = []
        if idx is not None and idx != self.next_idx:
            if self.state == "image":
                ev.append(("abort",))
            self.state, self.len, self.base = "search", 0, idx
            self.trk = FreqTracker(self.rate)
            self.next_idx = idx
        self.next_idx += len(audio)
        self._append(self.trk.process(audio))
        if self.state == "search":
            self._since += len(audio)
            if self._since >= self.rate // 4:
                self._since = 0
                self._search(ev)
        if self.state == "image":
            self._advance(ev)
        return ev

    def _search(self, ev):
        spp = self.rate // 1000
        n = min(self.len, int(self.HIST_S * self.rate)) // spp * spp
        if n >= 1000 * spp:
            start = self.end - n
            seg = self.buf[self.len - n: self.len]
            g = seg.reshape(-1, spp).mean(axis=1)
            res = detect_vis(g)
            if res:
                code, e_ms, l_ms = res
                img_start = start + e_ms * spp
                if img_start > self._ignore_before:
                    mode = self.force or MODE_BY_VIS.get(code)
                    if mode is None:
                        self._ignore_before = img_start
                        ev.append(("unknown", code))
                    else:
                        self._begin(mode, img_start)
                        ev.append(("vis", mode, start + l_ms * spp, img_start))
                        return
        self._trim(self.end - int(self.HIST_S * self.rate))

    def _begin(self, mode, start):
        self.state, self.mode = "image", mode
        self.image = np.zeros((mode.height, mode.width, 3), np.uint8)
        self.u, self.est, self.miss = 0, float(start), 0
        self.image_start = int(start)
        self._ry = self._by = self._yprev = None

    # decoding
    def _pix(self, start, scan, width):
        e = np.rint(start - self.base + np.arange(width + 1) * (scan / width)).astype(np.int64)
        if e[0] < 0 or e[-1] > self.len:
            return np.zeros(width, np.float32)
        cs = np.concatenate(([0.0], np.cumsum(self.buf[e[0]:e[-1]], dtype=np.float64)))
        m = (cs[e[1:] - e[0]] - cs[e[:-1] - e[0]]) / np.maximum(np.diff(e), 1)
        return np.clip((m - BLACK_HZ) / (WHITE_HZ - BLACK_HZ), 0, 1).astype(np.float32) * 255

    def _advance(self, ev):
        m, spm = self.mode, self.rate / 1000.0
        ul = m.unit_ms * spm
        while self.u < m.units and self.end >= self.est + ul + 16 * spm:
            self._do_unit(ev)
            if self.miss >= 12:
                ev.append(("abort",))
                self.state = "search"
                self._trim(int(self.est))
                return
        self._trim(int(self.est - 0.05 * self.rate))
        if self.u >= m.units:
            ev.append(("done",))
            self.state = "search"
            self._ignore_before = int(self.est)

    def _find_sync(self, start, spm):
        """Lock onto the *trailing* edge of the 1200 Hz sync pulse (the first line's sync
        is glued to the 30 ms VIS stop bit, so its leading edge is not usable)."""
        m = self.mode
        win = (15 if self.u == 0 else 6) * spm
        L, Lp = int(m.sync_ms * spm), max(int(0.5 * spm), 4)
        lo = int(start + m.sync_off_ms * spm - win)
        a, b = lo - self.base, lo + int(2 * win) + L + Lp - self.base
        if a < 0 or b > self.len:
            return None
        seg = np.convolve(self.buf[a:b], np.ones(5, np.float32) / 5, "same")
        cs = np.concatenate(([0.0], np.cumsum(((seg < 1350) & (seg > 1000)).astype(np.float32))))
        c = np.arange(L, len(seg) - Lp + 1)
        score = (cs[c] - cs[c - L]) - (cs[c + Lp] - cs[c])
        best = score.max()
        if best < 0.55 * L:
            return None
        end = lo + c[score >= best - 1].mean()
        return end - L - m.sync_off_ms * spm

    def _do_unit(self, ev):
        m, spm = self.mode, self.rate / 1000.0
        start = self.est
        found = self._find_sync(start, spm)
        if found is None:
            self.miss += 1
        else:
            self.miss, start = 0, found
        v = {lab: self._pix(start + off * spm, sc * spm, m.width) for lab, off, sc in m.chans}
        u, img = self.u, self.image
        if m.kind == "rgb":
            img[u, :, 0], img[u, :, 1], img[u, :, 2] = v["r"], v["g"], v["b"]
        elif m.kind == "pd":
            img[2 * u] = ycc_to_rgb(v["y0"], v["ry"], v["by"])
            img[2 * u + 1] = ycc_to_rgb(v["y1"], v["ry"], v["by"])
        else:
            if u % 2 == 0:
                self._ry, self._yprev = v["c"], v["y"]
                img[u] = np.repeat(v["y"][:, None], 3, axis=1)
            else:
                if self._ry is not None:
                    img[u - 1] = ycc_to_rgb(self._yprev, self._ry, v["c"])
                    img[u] = ycc_to_rgb(v["y"], self._ry, v["c"])
        self.est = start + m.unit_ms * spm
        self.u += 1
        ev.append(("line", self.u, m.units))


def decode_samples(samples, rate=RATE, force_mode=None, chunk=None):
    """Convenience: decode a whole array, return list of (Mode, image, complete)."""
    if rate != RATE:
        t = np.arange(int(len(samples) * RATE / rate)) * rate / RATE
        samples = np.interp(t, np.arange(len(samples)), samples).astype(np.float32)
    dec, out, cur = SSTVDecoder(RATE, force_mode), [], None
    chunk = chunk or RATE
    for i in range(0, len(samples), chunk):
        for e in dec.feed(samples[i:i + chunk]):
            if e[0] == "vis":
                cur = e[1]
            elif e[0] in ("done", "abort"):
                out.append((cur, dec.image.copy(), e[0] == "done"))
    if dec.state == "image":
        out.append((dec.mode, dec.image.copy(), False))
    return out
