"""Synthetic round-trip test of every mode (no hardware needed so i can test)."""
import numpy as np

from .sstv import MODES, decode_samples
from .synth import encode, pattern_image


def run(keys=None):
    bad = 0
    for m in MODES:
        if keys and m.key not in keys:
            continue
        img = pattern_image(m.width, m.height)
        a = np.concatenate([np.zeros(12000), encode(m, img), np.zeros(24000)]).astype(np.float32)
        out = decode_samples(a)
        err = np.abs(out[0][1].astype(float) - img).mean() if out else 999
        ok = bool(out) and out[0][0].key == m.key and out[0][2] and err < 8
        bad += not ok
        print(f"{m.name:11s} {'PASS' if ok else 'FAIL'}  mean error {err:.1f}")
    return 1 if bad else 0
