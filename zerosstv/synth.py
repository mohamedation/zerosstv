"""SSTV encoder + FM test-signal generator (used by self-test and --sim)."""
import numpy as np

from .sstv import RATE, BLACK_HZ, WHITE_HZ, MODE_BY_KEY


def pattern_image(w, h):
    """Smooth, colourful test pattern (gradients + big blocks)."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.zeros((h, w, 3), np.float32)
    img[..., 0] = 255 * x / w
    img[..., 1] = 255 * y / h
    img[..., 2] = 255 * (0.5 + 0.5 * np.sin((x + y) / 40.0))
    img[h // 4: h // 2, w // 8: w // 3] = (230, 40, 40)
    img[h // 2: 3 * h // 4, w // 2: 7 * w // 8] = (40, 60, 230)
    return img.astype(np.uint8)


def _hz(v):
    return BLACK_HZ + np.asarray(v, np.float32) / 255.0 * (WHITE_HZ - BLACK_HZ)


def _scan(vals, nsamp):
    return _hz(vals)[(np.arange(nsamp) * len(vals)) // nsamp]


def encode(mode, img, rate=RATE):
    """Return float32 audio (-1..1) for `img` (h,w,3 uint8) in `mode`."""
    spm = rate / 1000.0
    parts = []

    def tone(f, ms):
        parts.append(np.full(int(round(ms * spm)), f, np.float32))

    tone(1900, 300); tone(1200, 10); tone(1900, 300); tone(1200, 30)
    bits = [(mode.vis >> i) & 1 for i in range(7)]
    bits.append(sum(bits) % 2)
    for b in bits:
        tone(1100 if b else 1300, 30)
    tone(1200, 30)

    img = img.astype(np.float32)
    ulen = int(round(mode.unit_ms * spm))
    for u in range(mode.units):
        f = np.full(ulen, 1500.0, np.float32)
        s0 = int(round(mode.sync_off_ms * spm))
        f[s0: s0 + int(round(mode.sync_ms * spm))] = 1200.0
        ch = {}
        if mode.kind == "rgb":
            row = img[u]
            ch = {"r": row[:, 0], "g": row[:, 1], "b": row[:, 2]}
        else:
            rows = [img[2 * u], img[2 * u + 1]] if mode.kind == "pd" else [img[u]]
            ycc = []
            for r in rows:
                y = 0.299 * r[:, 0] + 0.587 * r[:, 1] + 0.114 * r[:, 2]
                ycc.append((y, np.clip((r[:, 0] - y) / 1.402 + 128, 0, 255), np.clip((r[:, 2] - y) / 1.772 + 128, 0, 255)))
            if mode.kind == "pd":
                ch = {"y0": ycc[0][0], "y1": ycc[1][0],
                      "ry": (ycc[0][1] + ycc[1][1]) / 2, "by": (ycc[0][2] + ycc[1][2]) / 2}
            else:
                nxt = img[min(u ^ 1, mode.height - 1)]
                yn = 0.299 * nxt[:, 0] + 0.587 * nxt[:, 1] + 0.114 * nxt[:, 2]
                if u % 2 == 0:
                    ch = {"y": ycc[0][0], "c": (ycc[0][1] + np.clip((nxt[:, 0] - yn) / 1.402 + 128, 0, 255)) / 2}
                else:
                    ch = {"y": ycc[0][0], "c": (ycc[0][2] + np.clip((nxt[:, 2] - yn) / 1.772 + 128, 0, 255)) / 2}
        for lab, off, sc in mode.chans:
            a = int(round(off * spm)); n = min(int(round(sc * spm)), ulen - a)
            f[a:a + n] = _scan(ch[lab], n)
        parts.append(f)
    freq = np.concatenate(parts)
    phase = np.cumsum(2 * np.pi * freq.astype(np.float64) / rate)
    return (0.8 * np.sin(phase)).astype(np.float32)


def default_demo(key="m2"):
    m = MODE_BY_KEY[key]
    return m, encode(m, pattern_image(m.width, m.height))
