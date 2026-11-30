# zeroSSTV

An SSTV receiver for the Cardputer Zero that uses an RTL-SDR.

There are three screens: Receive, Decode and Settings. You tune with the waterfall, and the picture draws in line by line as it comes in. If the CM0 can't keep up, it saves the audio as a WAV so you can decode it later.

<p align="center">
  <img src="store/screenshots/screenshot1.png" alt="Home" width="320" />
  <img src="store/screenshots/screenshot2.png" alt="Settings" width="320" />
  <img src="store/screenshots/screenshot3.png" alt="Receive" width="320" />
</p>

<p align="center">
  <img src="store/screenshots/theme-amber.png" alt="Amber" width="160" />
  <img src="store/screenshots/theme-green.png" alt="CRT green" width="160" />
  <img src="store/screenshots/theme-ice.png" alt="Ice" width="160" />
</p>

AppStore share code: **sstv**

## Hardware

- Cardputer Zero
- An RTL-SDR USB stick. I use a Nooelec NESDR Smart v5, but a Blog V4 or any generic RTL2832U should work too (please share your testings).
- An antenna for your band (2 m for the ISS). HF needs a V4-style stick or an upconverter.

## Dependencies

- `python3`
- `python3-numpy`
- `python3-pil` (framebuffer UI)
- `librtlsdr0` (dongle access, plus the udev rules for `plugdev`)

The `rtl-sdr` CLI package is optional.

## Install

```bash
sudo apt install ./zerosstv_0.2.0_all.deb
systemctl --user restart APPLaunch.service
```

Or from source:

```bash
./install.sh
./run.sh
```

Your user needs to be in `plugdev` (and usually `input` and `video`). Unplug and replug the stick after installing.

## Build

```bash
docker run --rm -v "$PWD":/src -w /src debian:trixie bash -c '
  apt-get update && apt-get install -y debhelper python3
  bash scripts/build-deb.sh'
```

You can also grab the artifact from Actions > Package deb.

## Desktop / no dongle

```bash
python3 -m zerosstv --sim --soft --scale 3
python3 -m zerosstv selftest
python3 -m zerosstv decode recording.wav --out ~/zerosstv/images
```

`--sim --soft` needs Tk and a display.

## Keys

- **F / Z / X / C**: up / left / down / right
- **Enter**: select
- **Esc / Backspace / Q**: back
- **R**: record
- In Settings, just type the frequency in MHz.

## Presets

Built in: ISS 145.800 FM, 144.500 FM, 14.230, 21.340, 28.680, and 7.171 USB.

To add your own, edit `~/.config/zerosstv/presets.json`:

```json
[{"name":"My repeater","mhz":145.5,"mod":"nfm"}]
```

## Modes

Martin M1/M2, Scottie S1/S2, Robot 36, and PD50/90/120/180. The mode is picked automatically from the VIS code.

Images go in `~/zerosstv/images` and recordings in `~/zerosstv/recordings`. Set `ZEROSSTV_HOME` to move both.

MIT licensed.