#!/usr/bin/env bash
# Build the AppStore .deb for zeroSSTV (architecture: all).
set -euo pipefail
ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if ! command -v dpkg-buildpackage >/dev/null 2>&1; then
  echo "dpkg-buildpackage not found. On macOS/Linux without Debian tooling, use:"
  echo "  docker run --rm -v \"\$PWD\":/src -w /src debian:trixie bash scripts/build-deb.sh"
  exit 1
fi
export DEBIAN_FRONTEND=noninteractive
dpkg-buildpackage -us -uc -b -j"$(nproc 2>/dev/null || sysctl -n hw.ncpu)"
mkdir -p "$ROOT/dist"
if ls /zerosstv_*.deb >/dev/null 2>&1; then
  cp -v /zerosstv_*.deb "$ROOT/dist/"
fi
if ls "$ROOT"/../zerosstv_*.deb >/dev/null 2>&1; then
  cp -v "$ROOT"/../zerosstv_*.deb "$ROOT/dist/"
fi
ls -lh "$ROOT/dist"/zerosstv_*.deb
