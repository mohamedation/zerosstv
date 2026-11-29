"""Frequency presets, decoder/operation choices, themes and output folders."""
import json
import os

HOME = os.environ.get("ZEROSSTV_HOME", os.path.expanduser("~/zerosstv"))
IMG_DIR = os.path.join(HOME, "images")
REC_DIR = os.path.join(HOME, "recordings")
CFG_DIR = os.path.expanduser("~/.config/zerosstv")
SETTINGS_PATH = os.path.join(CFG_DIR, "settings.json")

# HF entries need an HF-capable dongle (RTL-SDR Blog V4 or an upconverter).
PRESETS = [
    ("ISS 145.800 FM", 145_800_000, "nfm"),
    ("2m SSTV 144.500 FM", 144_500_000, "nfm"),
    ("20m 14.230 USB", 14_230_000, "usb"),
    ("15m 21.340 USB", 21_340_000, "usb"),
    ("10m 28.680 USB", 28_680_000, "usb"),
    ("40m 7.171 USB", 7_171_000, "usb"),
]

OPERATIONS = [
    ("live", "Live (+WAV if CPU slow)", "Live"),
    ("keep", "Live + keep WAV", "Keep WAV"),
    ("record", "Record only", "Record"),
]

# HF path for sticks without a V4-style upconverter (Nooelec / Blog V3 / generic R820T2) auto Q-branch below 24 MHz, off on Blog V4 (and above 24 MHz) still need testing
DIRECT_SAMPLING = [
    ("auto", "Auto"),
    ("off", "Off"),
    ("q", "On Q"),
    ("i", "On I"),
]


DOPPLER = [
    ("off", "Off (fine)"),
    ("coarse", "Coarse"),
    ("track", "Track (rate)"),
]

THEMES = [
    ("dark", "Dark"),
    ("amber", "Amber"),
    ("green", "CRT green"),
    ("ice", "Ice"),
]

THEME_COLORS = {
    "dark": {
        "BG": (8, 10, 14), "FG": (225, 232, 240), "DIM": (110, 120, 135),
        "ACC": (70, 190, 255), "WARN": (255, 170, 60), "OK": (90, 220, 120),
        "SEL": (28, 52, 80), "BAR": (30, 36, 46), "PANEL": (20, 24, 30),
    },
    "amber": {
        "BG": (11, 7, 4), "FG": (255, 176, 0), "DIM": (140, 90, 20),
        "ACC": (255, 200, 60), "WARN": (255, 120, 40), "OK": (200, 220, 80),
        "SEL": (60, 36, 8), "BAR": (40, 24, 10), "PANEL": (28, 16, 6),
    },
    "green": {
        "BG": (2, 12, 4), "FG": (80, 255, 120), "DIM": (28, 122, 56),
        "ACC": (120, 255, 160), "WARN": (220, 220, 60), "OK": (60, 230, 100),
        "SEL": (8, 48, 20), "BAR": (8, 32, 14), "PANEL": (4, 24, 10),
    },
    "ice": {
        "BG": (6, 10, 18), "FG": (210, 230, 255), "DIM": (90, 120, 160),
        "ACC": (140, 200, 255), "WARN": (255, 180, 100), "OK": (120, 230, 200),
        "SEL": (24, 40, 70), "BAR": (20, 32, 52), "PANEL": (14, 22, 36),
    },
}


def load_presets():
    """Extra presets: ~/.config/zerosstv/presets.json -> [{"name":..,"mhz":..,"mod":"nfm"}]"""
    p = list(PRESETS)
    path = os.path.join(CFG_DIR, "presets.json")
    try:
        with open(path) as f:
            for e in json.load(f):
                p.append((str(e["name"]), int(float(e["mhz"]) * 1e6), e.get("mod", "nfm")))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return p


def load_settings():
    try:
        with open(SETTINGS_PATH) as f:
            return json.load(f)
    except (OSError, ValueError, TypeError):
        return {}


def save_settings(data):
    try:
        os.makedirs(CFG_DIR, exist_ok=True)
        cur = load_settings()
        cur.update(data)
        with open(SETTINGS_PATH, "w") as f:
            json.dump(cur, f, indent=2)
    except OSError:
        pass
