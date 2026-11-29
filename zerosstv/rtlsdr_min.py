"""Minimal MIT ctypes binding to librtlsdr (only what zerosstv needs).

Debian/RPi `librtlsdr0` is built with DETACH_KERNEL_DRIVER=ON, so open() can
claim the dongle even if `dvb_usb_rtl28xxu` briefly attached — no blacklist
required (same approach as zDR / zeroSDR on Cardputer Zero).
"""
from __future__ import annotations

import ctypes
import ctypes.util
from ctypes import POINTER, byref, c_char, c_int, c_ubyte, c_uint32, c_void_p

TUNER_UNKNOWN, TUNER_E4000, TUNER_FC0012, TUNER_FC0013 = 0, 1, 2, 3
TUNER_FC2580, TUNER_R820T, TUNER_R828D = 4, 5, 6

DIRECT_OFF, DIRECT_I, DIRECT_Q = 0, 1, 2
HF_DIRECT_MAX_HZ = 24_000_000


class RtlSdrError(RuntimeError):
    pass


def _load():
    name = ctypes.util.find_library("rtlsdr")
    if not name:
        raise RtlSdrError("librtlsdr not found (install librtlsdr0)")
    lib = ctypes.CDLL(name)
    lib.rtlsdr_get_device_count.restype = c_uint32
    lib.rtlsdr_open.argtypes = [POINTER(c_void_p), c_uint32]
    lib.rtlsdr_open.restype = c_int
    lib.rtlsdr_close.argtypes = [c_void_p]
    lib.rtlsdr_close.restype = c_int
    lib.rtlsdr_set_sample_rate.argtypes = [c_void_p, c_uint32]
    lib.rtlsdr_set_sample_rate.restype = c_int
    lib.rtlsdr_get_sample_rate.argtypes = [c_void_p]
    lib.rtlsdr_get_sample_rate.restype = c_uint32
    lib.rtlsdr_set_center_freq.argtypes = [c_void_p, c_uint32]
    lib.rtlsdr_set_center_freq.restype = c_int
    lib.rtlsdr_get_center_freq.argtypes = [c_void_p]
    lib.rtlsdr_get_center_freq.restype = c_uint32
    lib.rtlsdr_set_freq_correction.argtypes = [c_void_p, c_int]
    lib.rtlsdr_set_freq_correction.restype = c_int
    lib.rtlsdr_set_tuner_gain_mode.argtypes = [c_void_p, c_int]
    lib.rtlsdr_set_tuner_gain_mode.restype = c_int
    lib.rtlsdr_set_tuner_gain.argtypes = [c_void_p, c_int]
    lib.rtlsdr_set_tuner_gain.restype = c_int
    lib.rtlsdr_get_tuner_gains.argtypes = [c_void_p, POINTER(c_int)]
    lib.rtlsdr_get_tuner_gains.restype = c_int
    lib.rtlsdr_get_tuner_type.argtypes = [c_void_p]
    lib.rtlsdr_get_tuner_type.restype = c_int
    lib.rtlsdr_set_direct_sampling.argtypes = [c_void_p, c_int]
    lib.rtlsdr_set_direct_sampling.restype = c_int
    lib.rtlsdr_get_direct_sampling.argtypes = [c_void_p]
    lib.rtlsdr_get_direct_sampling.restype = c_int
    lib.rtlsdr_get_usb_strings.argtypes = [c_void_p, POINTER(c_char), POINTER(c_char), POINTER(c_char)]
    lib.rtlsdr_get_usb_strings.restype = c_int
    lib.rtlsdr_reset_buffer.argtypes = [c_void_p]
    lib.rtlsdr_reset_buffer.restype = c_int
    lib.rtlsdr_read_sync.argtypes = [c_void_p, POINTER(c_ubyte), c_int, POINTER(c_int)]
    lib.rtlsdr_read_sync.restype = c_int
    return lib


class RtlSdr:
    """Tiny subset of the pyrtlsdr API used by engine.RtlSource."""

    def __init__(self, device_index=0):
        self._lib = _load()
        self.dev = c_void_p()
        n = self._lib.rtlsdr_get_device_count()
        if n == 0:
            raise RtlSdrError("No RTL-SDR devices found")
        if self._lib.rtlsdr_open(byref(self.dev), int(device_index)) != 0:
            raise RtlSdrError(f"rtlsdr_open({device_index}) failed")
        self._lib.rtlsdr_reset_buffer(self.dev)
        self._sample_rate = 0
        self._center_freq = 0
        self._gain = "auto"
        self._direct = DIRECT_OFF
        mfr = (c_char * 256)()
        prod = (c_char * 256)()
        serial = (c_char * 256)()
        self._lib.rtlsdr_get_usb_strings(self.dev, mfr, prod, serial)
        self.manufacturer = mfr.value.decode("utf-8", "ignore")
        self.product = prod.value.decode("utf-8", "ignore")
        self.serial = serial.value.decode("utf-8", "ignore")
        self.tuner_type = int(self._lib.rtlsdr_get_tuner_type(self.dev))

    def close(self):
        if getattr(self, "dev", None):
            self._lib.rtlsdr_close(self.dev)
            self.dev = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    @property
    def is_blog_v4(self) -> bool:
        """RTL-SDR Blog V4: HF via built-in upconverter — do NOT use direct sampling."""
        blob = f"{self.manufacturer} {self.product}".lower()
        if "v4" in blob and ("blog" in blob or "rtl-sdr" in blob or "rtlsdr" in blob):
            return True
        return "blog v4" in blob or "v4l" in blob

    @property
    def sample_rate(self):
        return self._sample_rate

    @sample_rate.setter
    def sample_rate(self, rate):
        if self._lib.rtlsdr_set_sample_rate(self.dev, int(rate)) < 0:
            raise RtlSdrError(f"set_sample_rate({rate}) failed")
        self._sample_rate = int(self._lib.rtlsdr_get_sample_rate(self.dev))

    @property
    def center_freq(self):
        return self._center_freq

    @center_freq.setter
    def center_freq(self, freq):
        if self._lib.rtlsdr_set_center_freq(self.dev, int(freq)) < 0:
            raise RtlSdrError(f"set_center_freq({freq}) failed")
        self._center_freq = int(self._lib.rtlsdr_get_center_freq(self.dev))

    @property
    def freq_correction(self):
        return 0

    @freq_correction.setter
    def freq_correction(self, ppm):
        if self._lib.rtlsdr_set_freq_correction(self.dev, int(ppm)) < 0:
            raise RtlSdrError(f"set_freq_correction({ppm}) failed")

    @property
    def gain(self):
        return self._gain

    @gain.setter
    def gain(self, gain):
        if gain == "auto":
            if self._lib.rtlsdr_set_tuner_gain_mode(self.dev, 0) < 0:
                raise RtlSdrError("set_tuner_gain_mode(auto) failed")
            self._gain = "auto"
            return
        if self._lib.rtlsdr_set_tuner_gain_mode(self.dev, 1) < 0:
            raise RtlSdrError("set_tuner_gain_mode(manual) failed")
        tenths = int(round(float(gain) * 10))
        if self._lib.rtlsdr_set_tuner_gain(self.dev, tenths) < 0:
            raise RtlSdrError(f"set_tuner_gain({gain}) failed")
        self._gain = float(gain)

    @property
    def direct_sampling(self):
        return self._direct

    @direct_sampling.setter
    def direct_sampling(self, mode):
        mode = int(mode)
        if self._lib.rtlsdr_set_direct_sampling(self.dev, mode) < 0:
            raise RtlSdrError(f"set_direct_sampling({mode}) failed")
        try:
            self._direct = int(self._lib.rtlsdr_get_direct_sampling(self.dev))
        except Exception:
            self._direct = mode

    def resolve_direct_sampling(self, policy: str, freq_hz: int) -> int:
        """Map UI policy > librtlsdr mode. policy: auto|off|q|i"""
        p = (policy or "auto").lower()
        if p in ("off", "0", "no"):
            return DIRECT_OFF
        if p in ("q", "on", "2"):
            return DIRECT_Q
        if p in ("i", "1"):
            return DIRECT_I
        if self.is_blog_v4:
            return DIRECT_OFF
        if freq_hz < HF_DIRECT_MAX_HZ:
            return DIRECT_Q
        return DIRECT_OFF

    def get_gains(self):
        n = self._lib.rtlsdr_get_tuner_gains(self.dev, None)
        if n <= 0:
            return []
        buf = (c_int * n)()
        n = self._lib.rtlsdr_get_tuner_gains(self.dev, buf)
        return [buf[i] for i in range(n)]

    def read_bytes(self, num_bytes):
        buf = (c_ubyte * num_bytes)()
        n_read = c_int()
        rc = self._lib.rtlsdr_read_sync(self.dev, buf, int(num_bytes), byref(n_read))
        if rc != 0:
            raise RtlSdrError(f"rtlsdr_read_sync failed ({rc})")
        return bytes(buf[: n_read.value])
