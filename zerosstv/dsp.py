"""RTL-SDR front end: 240 kS/s IQ -> 24 kS/s IQ + demodulated audio + waterfall rows.

Everything is numpy and sized for a 1 GHz Cortex-A53 (Pi CM0).
"""
import numpy as np

IQ_RATE = 240_000
AUDIO_RATE = 24_000
CHUNK_IQ = 24_000
CHUNK_AUDIO = CHUNK_IQ * AUDIO_RATE // IQ_RATE
CHUNK_S = CHUNK_IQ / IQ_RATE
USB_OFFSET_HZ = 12_000
NFFT = 256


def _lowpass(fc, fs, n):
    k = np.arange(n) - (n - 1) / 2
    h = np.sinc(2 * fc / fs * k) * np.hamming(n)
    return (h / h.sum()).astype(np.float32)


class FrontEnd:
    """demod = 'nfm' (VHF/UHF FM) or 'usb' (HF SSB)."""

    def __init__(self, demod="nfm"):
        self.demod = demod
        self.off = USB_OFFSET_HZ if demod == "usb" else 0
        n = np.arange(CHUNK_IQ)
        self.osc = np.exp(-2j * np.pi * self.off / IQ_RATE * n).astype(np.complex64)
        self.step = np.exp(-2j * np.pi * self.off / IQ_RATE * CHUNK_IQ)
        self.phase = 1 + 0j
        self.lp = _lowpass(9000, 48000, 31)
        self.tail1 = np.zeros(len(self.lp) - 1, np.complex64)
        k = np.arange(127) - 63
        proto = _lowpass(1200, AUDIO_RATE, 127)
        self.bp = (proto * np.exp(2j * np.pi * 1500 / AUDIO_RATE * k)).astype(np.complex64)
        self.tail2 = np.zeros(len(self.bp) - 1, np.complex64)
        self.prev = np.complex64(1)
        self.dc = None
        self.agc = 0.05

    def process(self, iq):
        """iq: complex64[CHUNK_IQ] -> (iq24 complex64, audio float32)."""
        if self.off:
            iq = iq * self.osc * np.complex64(self.phase)
            self.phase *= self.step
            self.phase /= abs(self.phase)
        x = iq.reshape(-1, 5).mean(axis=1)
        buf = np.concatenate((self.tail1, x))
        self.tail1 = buf[-(len(self.lp) - 1):]
        y = np.convolve(buf, self.lp, "valid")[::2].astype(np.complex64)
        if self.demod == "nfm":
            z = np.concatenate(([self.prev], y))
            self.prev = y[-1]
            audio = np.angle(z[1:] * np.conj(z[:-1])).astype(np.float32)
            m = float(audio.mean())
            self.dc = m if self.dc is None else 0.8 * self.dc + 0.2 * m
            audio -= np.float32(self.dc)
            audio *= 1.2
        else:
            buf2 = np.concatenate((self.tail2, y))
            self.tail2 = buf2[-(len(self.bp) - 1):]
            a = np.convolve(buf2, self.bp, "valid").real.astype(np.float32)
            rms = float(np.sqrt(np.mean(a * a))) + 1e-9
            self.agc = 0.9 * self.agc + 0.1 * rms
            audio = a * np.float32(0.3 / self.agc)
        return y, np.clip(audio, -1.0, 1.0)


class Waterfall:
    def __init__(self):
        self.win = np.hanning(NFFT).astype(np.float32)

    def row(self, iq24):
        m = len(iq24) // NFFT
        x = iq24[: m * NFFT].reshape(m, NFFT) * self.win
        X = np.fft.fftshift(np.fft.fft(x, axis=1), axes=1)
        p = (X.real ** 2 + X.imag ** 2).mean(axis=0)
        return (10 * np.log10(p + 1e-12)).astype(np.float32)
