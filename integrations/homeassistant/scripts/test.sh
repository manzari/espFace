#!/bin/sh
# Home Assistant integration checks in Docker: ruff, client unit tests, HA tests, client against fake-device containers, hassfest.
# Usage: scripts/test.sh [all|lint|unit|ha|fake|hassfest] [pytest args]    (all = lint unit ha fake)
set -e
HERE="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
IMAGE=espface-ha-test
NET=espface-ha
FAKES="fake drop busy flaky legacy noenc reqenc"
GROUP=${1:-all}
[ $# -gt 0 ] && shift

image() { docker build -q -f "$ROOT/docker/ha-test.Dockerfile" -t $IMAGE "$ROOT" >/dev/null; }
run() {
  docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$ROOT":/w -w /w/integrations/homeassistant ${DOCKER_ARGS:-} "$@"
}
cleanup() { for n in $FAKES; do docker rm -f espface-ha-$n >/dev/null 2>&1 || true; done; docker network rm $NET >/dev/null 2>&1 || true; }
start() { name=$1; shift; docker run -d --network $NET --name espface-ha-$name espface-fake "$@" >/dev/null; }

lint() { run $IMAGE sh -c "ruff check --no-cache . && ruff format --no-cache --check ."; }
unit() { run $IMAGE pytest -p no:homeassistant tests/client "$@"; }
ha() { run $IMAGE pytest tests/ha "$@"; }
fake() {
  cleanup
  docker network create $NET >/dev/null
  docker build -q -f "$ROOT/docker/fake-device.Dockerfile" -t espface-fake "$ROOT" >/dev/null
  start fake --no-sim --pin=1234
  start drop --pin=1234 --drop-every 8
  start busy --no-sim --max-clients 1
  start flaky --no-sim --pin=1234 --flaky-auth
  start legacy --no-sim --no-page-all
  start noenc --no-sim --pin=1234 --no-enc
  start reqenc --no-sim --pin=1234 --require-enc
  set +e
  run --network $NET -e ESPFACE_FAKE_WS=ws://espface-ha-fake:8080/ws -e ESPFACE_FAKE_WS_DROP=ws://espface-ha-drop:8080/ws \
    -e ESPFACE_FAKE_WS_BUSY=ws://espface-ha-busy:8080/ws -e ESPFACE_FAKE_WS_FLAKY=ws://espface-ha-flaky:8080/ws \
    -e ESPFACE_FAKE_WS_LEGACY=ws://espface-ha-legacy:8080/ws \
    -e ESPFACE_FAKE_WS_NOENC=ws://espface-ha-noenc:8080/ws -e ESPFACE_FAKE_WS_REQENC=ws://espface-ha-reqenc:8080/ws $IMAGE pytest -p no:homeassistant tests/fake_device "$@"
  rc=$?
  set -e
  cleanup
  return $rc
}
# hassfest validates manifest, translations and imports the way HA core does for custom integrations.
hassfest() { docker run --rm -v "$HERE/custom_components":/github/workspace/custom_components:ro ghcr.io/home-assistant/hassfest; }

case "$GROUP" in
  lint|unit|ha|fake) image; $GROUP "$@" ;;
  hassfest) hassfest ;;
  all) image; lint; unit; ha; fake ;;
  *) echo "usage: $0 [all|lint|unit|ha|fake|hassfest] [pytest args]" >&2; exit 2 ;;
esac
