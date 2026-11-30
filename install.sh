#!/usr/bin/env bash
# Dev / sideload install on the CardputerZero (Raspberry Pi OS / Debian).
# For AppStore submission use the .deb from `debian/` / CI instead.
# Needs network. Does NOT blacklist DVB — librtlsdr is built with
# DETACH_KERNEL_DRIVER=ON (same as zDR); the udev rule from librtlsdr0 is enough.
set -euo pipefail
sudo apt-get update
sudo apt-get install -y librtlsdr0 python3-numpy python3-pil
# Dongle node is root:plugdev via /lib/udev/rules.d/60-librtlsdr0.rules
sudo usermod -aG plugdev,input,video,render,audio "$USER" || true
echo
echo "Done. Re-plug the RTL-SDR dongle and log out/in once for group changes,"
echo "then:  ./run.sh"
echo "Optional package:  sudo dpkg -i dist/zerosstv_*_all.deb"
echo "RTL-SDR Blog V4 on older Bookworm images may need a newer librtlsdr (see README)."
