"""16-bit mono WAV writer + tolerant reader."""
import struct

import numpy as np


class WavWriter:
    """Writes a WAV and re-patches the header every few seconds, so a file
    survives a crash with (almost - not tested yet) all of its audio readable."""

    def __init__(self, path, rate):
        self.path, self.rate, self.n, self._last = path, rate, 0, 0
        self.f = open(path, "wb")
        self.f.write(self._hdr(0))

    def _hdr(self, nbytes):
        return (b"RIFF" + struct.pack("<I", 36 + nbytes) + b"WAVEfmt "
                + struct.pack("<IHHIIHH", 16, 1, 1, self.rate, self.rate * 2, 2, 16)
                + b"data" + struct.pack("<I", nbytes))

    def write(self, a16):
        self.f.write(np.ascontiguousarray(a16, dtype="<i2").tobytes())
        self.n += len(a16) * 2
        if self.n - self._last >= self.rate * 2 * 5:
            self.patch()

    def patch(self):
        pos = self.f.tell()
        self.f.seek(0)
        self.f.write(self._hdr(self.n))
        self.f.seek(pos)
        self.f.flush()
        self._last = self.n

    def close(self):
        if not self.f.closed:
            self.patch()
            self.f.close()


def read_wav(path):
    """Return (rate, float32 mono samples in -1..1). 16-bit PCM only."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a WAV file")
    pos, fmt, raw = 12, None, None
    while pos + 8 <= len(data):
        cid, sz = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        body = pos + 8
        if cid == b"fmt ":
            fmt = struct.unpack("<HHIIHH", data[body:body + 16])
        elif cid == b"data":
            end = body + sz if (sz and body + sz <= len(data)) else len(data)
            raw = data[body:end]
            break
        pos = body + sz + (sz & 1)
    if fmt is None or raw is None:
        raise ValueError("bad WAV")
    _, ch, rate, _, _, bits = fmt
    if bits != 16:
        raise ValueError("only 16-bit WAV is supported")
    a = np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        a = a[: len(a) // ch * ch].reshape(-1, ch)[:, 0]
    return rate, a
