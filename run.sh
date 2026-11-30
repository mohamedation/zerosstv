#!/usr/bin/env bash
# Launch from a source tree (dev / sideload). Framebuffer path like zDR.
cd "$(dirname "$0")"
if [ -n "${ZEROSSTV_FB:-}" ]; then
  FB="$ZEROSSTV_FB"
elif [ -n "${LV_LINUX_FBDEV_DEVICE:-}" ]; then
  FB="$LV_LINUX_FBDEV_DEVICE"
elif [ -e /dev/fb_lcd ]; then
  FB=/dev/fb_lcd
elif [ -e /dev/fb0 ]; then
  FB=/dev/fb0
else
  FB=""
fi
KBD=/dev/input/by-path/platform-3f804000.i2c-event
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python
ARGS=()
if [ -n "$FB" ]; then
  ARGS+=(--fb "$FB")
else
  ARGS+=(--soft)
fi
[ -e "$KBD" ] && ARGS+=(--kbd "$KBD")
exec "$PY" -m zerosstv "${ARGS[@]}" "$@"
