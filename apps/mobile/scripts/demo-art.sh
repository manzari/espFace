#!/usr/bin/env sh
# Regenerates assets/demo (the bed plan and the camera frames of the demo greenhouse) from scripts/demo-art.py.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
APP=$(cd "$HERE/.." && pwd)
docker run --rm -e OWNER="$(id -u):$(id -g)" -v "$APP":/a -w /a python:3.13-alpine sh -c "
  pip install -q --root-user-action=ignore pillow==11.3.0 >/dev/null || exit 1
  mkdir -p assets/demo && rm -f assets/demo/*.jpg assets/demo/*.png
  python scripts/demo-art.py assets/demo
  chown \$OWNER assets/demo assets/demo/*
"
