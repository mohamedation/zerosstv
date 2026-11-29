"""Receiver engine: SDR source -> front end -> (waterfall, decoder, recorder)."""
import collections
import datetime
import os
import queue
import threading
import time

import numpy as np

from . import config
from .dsp import (AUDIO_RATE, CHUNK_IQ, CHUNK_S, IQ_RATE, USB_OFFSET_HZ, FrontEnd, Waterfall)
from .pngwrite import write_png
from .sstv import MODE_BY_KEY, SSTVDecoder
from .wavio import WavWriter, read_wav

LAG_LIMIT_S = 6.0


def _stamp():
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


class RtlSource:
    name = "RTL-SDR"

    def __init__(self, device=0, ppm=0, direct_sampling="auto"):
        self.device, self.ppm = device, ppm
        self.direct_policy = direct_sampling
        self.sdr, self.gains = None, []
        self.direct_mode = 0
        self.dongle_label = ""

    def open(self, freq_hz, gain_db):
        from .rtlsdr_min import RtlSdr
        self.sdr = RtlSdr(self.device)
        self.dongle_label = (self.sdr.product or self.sdr.manufacturer or "RTL-SDR").strip()
        self.sdr.sample_rate = IQ_RATE
        if self.ppm:
            self.sdr.freq_correction = self.ppm
        self._apply_direct(freq_hz)
        self.sdr.center_freq = freq_hz
        self.set_gain(gain_db)
        self.gains = [g / 10.0 for g in self.sdr.get_gains()]

    def _apply_direct(self, freq_hz):
        mode = self.sdr.resolve_direct_sampling(self.direct_policy, int(freq_hz))
        if mode != self.direct_mode or self.sdr.direct_sampling != mode:
            self.sdr.direct_sampling = mode
            self.direct_mode = mode

    def set_freq(self, hz):
        self._apply_direct(hz)
        self.sdr.center_freq = hz

    def set_gain(self, db):
        self.sdr.gain = "auto" if db is None else db

    def read(self):
        n = CHUNK_IQ
        raw = np.frombuffer(self.sdr.read_bytes(2 * n), np.uint8).astype(np.float32)
        iq = np.empty(n, np.complex64)
        iq.real = (raw[0::2] - 127.5) / 127.5
        iq.imag = (raw[1::2] - 127.5) / 127.5
        return iq

    def close(self):
        if self.sdr:
            self.sdr.close()
            self.sdr = None


class SimSource:
    """Fake dongle: an FM-modulated SSTV transmission with noise, for desktop testing."""
    name = "SIM"

    def __init__(self, mode_key="m2", snr_db=14.0, speed=1.0):
        from .synth import default_demo
        self.mode, self.audio = default_demo(mode_key)
        gap = np.zeros(8 * AUDIO_RATE, np.float32)
        self.stream = np.concatenate([gap, self.audio, gap[: 4 * AUDIO_RATE]])
        self.pos, self.phase, self.n, self.speed = 0, 0.0, 0, speed
        self.sigma = 10 ** (-snr_db / 20)
        self.gains, self.freq, self.t0 = [0.0, 10.0, 20.0, 30.0, 40.0], 0, None
        self.rng = np.random.default_rng(1)

    def open(self, freq_hz, gain_db):
        self.freq, self.t0 = freq_hz, time.time()

    def set_freq(self, hz):
        self.freq = hz

    def set_gain(self, db):
        pass

    def read(self):
        per = AUDIO_RATE // 10
        blk = np.take(self.stream, np.arange(self.pos, self.pos + per), mode="wrap")
        self.pos = (self.pos + per) % len(self.stream)
        up = np.repeat(blk, IQ_RATE // AUDIO_RATE).astype(np.float64)
        dphi = 2 * np.pi * (3000.0 * up + 2200.0) / IQ_RATE
        ph = self.phase + np.cumsum(dphi)
        self.phase = float(ph[-1] % (2 * np.pi))
        iq = np.exp(1j * ph).astype(np.complex64)
        iq += (self.rng.standard_normal(CHUNK_IQ) + 1j * self.rng.standard_normal(CHUNK_IQ)).astype(np.complex64) * np.float32(self.sigma / 1.4)
        self.n += 1
        wait = self.t0 + self.n * CHUNK_S / self.speed - time.time()
        if wait > 0:
            time.sleep(wait)
        return iq

    def close(self):
        pass


class Recorder:
    """Rolling 60 s audio ring + WAV spool. begin() flushes the ring first, so a
    recording can start *after* the leader tone was already heard."""
    RING_S = 60

    def __init__(self, outdir=None):
        self.dir = outdir or config.REC_DIR
        self.lock = threading.Lock()
        self.ring, self.ring_n = collections.deque(), 0
        self.w = self.path = None
        self.next_idx = 0
        self.stop_at = None
        self.delete = False
        self.freq = 0
        self.last_saved = None

    @property
    def active(self):
        return self.w is not None

    def push(self, idx, a16):
        with self.lock:
            self.ring.append((idx, a16))
            self.ring_n += len(a16)
            while self.ring_n > self.RING_S * AUDIO_RATE:
                self.ring_n -= len(self.ring.popleft()[1])
            if self.w:
                self._write(idx, a16)

    def _write(self, idx, a):
        if idx < self.next_idx:
            a, idx = a[self.next_idx - idx:], self.next_idx
        if not len(a):
            return
        if self.stop_at is not None and idx + len(a) >= self.stop_at:
            self.w.write(a[: max(self.stop_at - idx, 0)])
            self._close()
            return
        self.w.write(a)
        self.next_idx = idx + len(a)

    def begin(self, from_idx):
        with self.lock:
            if self.w:
                return self.path
            os.makedirs(self.dir, exist_ok=True)
            self.path = os.path.join(self.dir, f"zerosstv_{_stamp()}_{self.freq / 1e6:.3f}MHz.wav")
            self.w, self.next_idx, self.stop_at, self.delete = WavWriter(self.path, AUDIO_RATE), from_idx, None, False
            for i, a in list(self.ring):
                if self.w and i + len(a) > from_idx:
                    self._write(i, a)
            return self.path

    def stop(self, delete=False, at=None):
        with self.lock:
            if not self.w:
                return
            self.delete = delete
            if at is None or at <= self.next_idx:
                self._close()
            else:
                self.stop_at = at

    def _close(self):
        self.w.close()
        self.w = None
        if self.delete:
            try:
                os.remove(self.path)
            except OSError:
                pass
        else:
            self.last_saved = self.path


class Engine:
    """cfg: freq_hz, demod, mode, op, doppler ('off'|'coarse'|'track')"""

    def __init__(self, cfg, source):
        self.cfg, self.src = cfg, source
        self.freq = float(cfg["freq_hz"])
        self.demod = cfg["demod"]
        self.op = cfg["op"]
        self.doppler = cfg.get("doppler", "off")
        self.doppler_rate = 0.0
        self.rec = Recorder()
        self.rec.freq = self.freq
        self.stop_evt = threading.Event()
        self.decq = queue.Queue()
        self.rows = collections.deque(maxlen=64)
        self.snr = 0.0
        self.load = 0.0
        self.lag = 0.0
        self.audio_idx = 0
        self.gain_i = None
        self.pending = []
        self.message = "Starting…"
        self.error = None
        self.cur_mode = None
        self.image = None
        self.u, self.units = 0, 0
        self.n_images = 0
        self.fallbacks = 0
        self.last_image_path = None
        self.manual_rec = False

    # ---- control (UI thread) ----
    def start(self):
        threading.Thread(target=self._rx, daemon=True).start()
        if self.op != "record":
            threading.Thread(target=self._dec, daemon=True).start()
        else:
            self.message = "Record-only: capturing audio"

    def stop(self):
        self.stop_evt.set()
        time.sleep(0.25)
        self.rec.stop(delete=False)

    def tune_step(self):
        """Hz per ←/> press for frequency nudge (when not adjusting track rate)."""
        if self.doppler == "coarse":
            return 5000 if self.demod == "nfm" else 200
        return 1000 if self.demod == "nfm" else 50

    def rate_step(self):
        return 10.0 if self.demod == "nfm" else 2.0

    def tune(self, delta_hz):
        self.freq += delta_hz
        self.pending.append(("freq", self.freq))

    def doppler_rate_step(self, direction):
        """Adjust continuous Doppler rate (Hz/s). direction: +1 / -1."""
        self.doppler_rate += direction * self.rate_step()
        self.doppler_rate = max(-500.0, min(500.0, self.doppler_rate))
        self.message = f"Doppler rate {self.doppler_rate:+.0f} Hz/s"

    def gain_step(self, d):
        g = self.src.gains
        if not g:
            return
        if self.gain_i is None:
            self.gain_i = 0 if d > 0 else len(g) - 1
        else:
            self.gain_i += d
            if self.gain_i < 0 or self.gain_i >= len(g):
                self.gain_i = None
        self.pending.append(("gain", None if self.gain_i is None else g[self.gain_i]))

    @property
    def gain_text(self):
        return "AUTO" if self.gain_i is None else f"{self.src.gains[self.gain_i]:.0f}dB"

    def toggle_manual_rec(self):
        if self.rec.active:
            self.rec.stop(delete=False)
            self.manual_rec = False
            self.message = "Saved " + os.path.basename(self.rec.last_saved or "")
        else:
            self.rec.begin(self.audio_idx)
            self.manual_rec = True
            self.message = "Recording audio…"

    def pop_rows(self):
        out = []
        while self.rows:
            out.append(self.rows.popleft())
        return out

    # rx thread
    def _hw_freq(self):
        return self.freq - (USB_OFFSET_HZ if self.demod == "usb" else 0)

    def _rx(self):
        try:
            self.src.open(self._hw_freq(), None)
            fe, wf = FrontEnd(self.demod), Waterfall()
            if self.op == "record":
                self.rec.begin(0)
            while not self.stop_evt.is_set():
                while self.pending:
                    k, v = self.pending.pop(0)
                    (self.src.set_freq(self._hw_freq()) if k == "freq" else self.src.set_gain(v))
                if self.doppler == "track" and self.doppler_rate:
                    self.freq += self.doppler_rate * CHUNK_S
                    self.src.set_freq(self._hw_freq())
                iq = self.src.read()
                y, audio = fe.process(iq)
                row = wf.row(y)
                self.snr = float(row.max() - np.median(row))
                self.rows.append(row)
                a16 = (audio * 32767).astype(np.int16)
                idx = self.audio_idx
                self.audio_idx += len(a16)
                self.rec.push(idx, a16)
                if self.op != "record":
                    self.decq.put((idx, a16.astype(np.float32) / 32768.0))
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
        finally:
            try:
                self.src.close()
            except Exception:
                pass

    # decoder
    def _dec(self):
        dec = SSTVDecoder(AUDIO_RATE, self.cfg.get("mode"))
        skip_until = -1
        self.message = "Listening for SSTV header…"
        while not self.stop_evt.is_set():
            try:
                idx, a = self.decq.get(timeout=0.2)
            except queue.Empty:
                continue
            if idx < skip_until:
                continue
            t0 = time.perf_counter()
            events = dec.feed(a, idx)
            self.load = 0.95 * self.load + 0.05 * (time.perf_counter() - t0) / CHUNK_S
            for e in events:
                self._event(e, dec)
            self.lag = self.decq.qsize() * CHUNK_S
            if dec.state == "image" and self.lag > LAG_LIMIT_S:
                skip_until = self._fallback(dec)

    def _event(self, e, dec):
        k = e[0]
        if k == "vis":
            self.cur_mode, self.image, self.u, self.units = e[1], dec.image, 0, e[1].units
            self.message = f"VIS: {e[1].name}"
            self.rec.freq = self.freq
            if not self.manual_rec:
                self.rec.begin(max(e[2] - 2 * AUDIO_RATE, 0))
        elif k == "line":
            self.u, self.units = e[1], e[2]
            self.message = f"{self.cur_mode.name}  line {e[1]}/{e[2]}"
        elif k == "done":
            self.last_image_path = self._save_image(dec)
            self.n_images += 1
            self.message = "Saved " + os.path.basename(self.last_image_path)
            if not self.manual_rec:
                self.rec.stop(delete=(self.op != "keep"))
        elif k == "abort":
            if dec.image is not None and self.u > 8:
                self.last_image_path = self._save_image(dec, partial=True)
            self.message = "Signal lost - partial image saved"
            if not self.manual_rec:
                self.rec.stop(delete=(self.op != "keep"))
        elif k == "unknown":
            self.message = f"Unknown VIS code {e[1]} (ignored)"

    def _fallback(self, dec):
        """Decoder can't keep up: keep the audio on disk, drop live decode for this transmission."""
        end = dec.image_start + int((dec.mode.duration_s + 3) * AUDIO_RATE)
        if self.u > 8:
            self._save_image(dec, partial=True)
        self.rec.begin(max(dec.image_start - 3 * AUDIO_RATE, 0))
        self.rec.stop(delete=False, at=end)
        self.fallbacks += 1
        self.message = "CPU too slow: saving audio, decode later"
        dec.reset()
        self.image = None
        return end

    def _save_image(self, dec, partial=False):
        os.makedirs(config.IMG_DIR, exist_ok=True)
        p = os.path.join(config.IMG_DIR, f"zerosstv_{_stamp()}_{dec.mode.key}{'_partial' if partial else ''}.png")
        write_png(p, dec.image)
        return p


def list_recordings():
    try:
        files = [os.path.join(config.REC_DIR, f) for f in os.listdir(config.REC_DIR) if f.lower().endswith(".wav")]
    except OSError:
        return []
    return sorted(files, key=os.path.getmtime, reverse=True)


class DecodeJob(threading.Thread):
    """Decode a saved WAV (any number of images in it) into PNGs."""

    def __init__(self, path, mode_key=None, outdir=None):
        super().__init__(daemon=True)
        self.path, self.outdir = path, outdir or config.IMG_DIR
        self.force = MODE_BY_KEY.get(mode_key) if mode_key else None
        self.progress, self.image, self.mode, self.u, self.units = 0.0, None, None, 0, 0
        self.saved, self.done_flag, self.error, self.cancel = [], False, None, False

    def run(self):
        try:
            rate, a = read_wav(self.path)
            if rate != AUDIO_RATE:
                t = np.arange(int(len(a) * AUDIO_RATE / rate)) * rate / AUDIO_RATE
                a = np.interp(t, np.arange(len(a)), a).astype(np.float32)
            dec = SSTVDecoder(AUDIO_RATE, self.force)
            os.makedirs(self.outdir, exist_ok=True)
            base = os.path.splitext(os.path.basename(self.path))[0]
            step = AUDIO_RATE
            for i in range(0, len(a), step):
                if self.cancel:
                    break
                for e in dec.feed(a[i:i + step]):
                    if e[0] == "vis":
                        self.mode, self.image, self.units = e[1], dec.image, e[1].units
                    elif e[0] == "line":
                        self.u = e[1]
                    elif e[0] in ("done", "abort"):
                        self._save(dec, base, e[0] == "abort")
                self.progress = min(1.0, (i + step) / len(a))
            if dec.state == "image" and dec.u > 8:
                self._save(dec, base, True)
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
        self.done_flag = True

    def _save(self, dec, base, partial):
        p = os.path.join(self.outdir, f"{base}_{len(self.saved) + 1}_{dec.mode.key}{'_partial' if partial else ''}.png")
        write_png(p, dec.image)
        self.saved.append(p)
