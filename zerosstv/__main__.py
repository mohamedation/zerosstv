"""python -m zerosstv [--sim] | decode FILE.wav | selftest"""
import argparse
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(prog="zerosstv", description="zeroSSTV — Slow-Scan TV for Cardputer Zero + RTL-SDR")
    ap.add_argument("--sim", action="store_true", help="simulated SDR (no dongle) - for desktop testing")
    ap.add_argument("--soft", action="store_true", help="software framebuffer (desktop Tk preview; no /dev/fb*)")
    ap.add_argument("--fb", default=None, help="framebuffer device (default: /dev/fb_lcd or /dev/fb0)")
    ap.add_argument("--scale", type=int, default=1, help="Tk preview scale (desktop --soft only)")
    ap.add_argument("--fullscreen", action="store_true", help="ignored (fb is always full panel)")
    ap.add_argument("--device", type=int, default=0, help="RTL-SDR device index")
    ap.add_argument("--ppm", type=int, default=0, help="RTL-SDR frequency correction")
    ap.add_argument("--direct-sampling", choices=("auto", "off", "q", "i"), default="auto",
                    help="HF direct sampling: auto (V4=off, else Q below 24 MHz), off, q, i")
    ap.add_argument("--kbd", default=None, help="evdev keyboard path (TCA8418); default Cardputer Zero node")
    sub = ap.add_subparsers(dest="cmd")
    d = sub.add_parser("decode", help="decode a recorded WAV to PNG(s)")
    d.add_argument("wav")
    d.add_argument("--mode", default=None, help="force mode: m1 m2 s1 s2 r36 pd50 pd90 pd120 pd180")
    d.add_argument("--out", default=None)
    sub.add_parser("selftest", help="encode+decode every mode with synthetic audio")
    a = ap.parse_args(argv)

    if a.cmd == "decode":
        from .engine import DecodeJob
        j = DecodeJob(a.wav, a.mode, a.out)
        j.run()
        print(j.error or "\n".join(j.saved) or "no SSTV image found")
        return 1 if j.error else 0
    if a.cmd == "selftest":
        from .selftest import run
        return run()
    from .ui import App
    App(a).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
