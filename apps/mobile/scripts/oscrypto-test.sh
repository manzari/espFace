#!/usr/bin/env sh
# Checks the iOS crypto path without a Mac: builds the Swift source of packages/espface_oscrypto for Linux, then runs
# the Flutter tests on that library through dart:ffi instead of on the Dart primitives.
# Usage: scripts/oscrypto-test.sh [flutter test args]
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
OUT=/w/apps/mobile/build/oscrypto

docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$REPO":/w -w /w "${SWIFT_IMAGE:-swift:6.0}" \
  sh apps/mobile/packages/espface_oscrypto/tool/linux-build.sh "$OUT"

DOCKER_EXTRA="-e ESPFACE_OSCRYPTO_LIB=$OUT/lib/libespface_oscrypto.so -e LD_LIBRARY_PATH=$OUT/lib" \
  exec "$HERE/flutter.sh" test "$@"
