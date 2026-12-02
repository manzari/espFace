#!/bin/sh
# Builds the standalone Home Assistant integration tree (custom_components/ at the root) that HACS installs from.
# Usage: tools/release/split-ha.sh export [dir]   copy the integration into dir (default build/release/espFace-homeassistant)
#        tools/release/split-ha.sh push           export and commit in a clone of ESPFACE_HA_REMOTE
# Env (push): ESPFACE_HA_REMOTE  repo URL (default ssh://git@git.hauptstadt.monster/manzari/espFace-homeassistant.git)
#             ESPFACE_HA_BRANCH  branch (default main); ESPFACE_PUSH=1 really pushes, otherwise the push is only printed
# The commit is tagged v<version> only when the monorepo HEAD carries that tag, so a tag there marks a real release.
set -e
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
HA="$ROOT/integrations/homeassistant"
OUT="$ROOT/build/release"
VER=$(sed -n 's/^  "version": "\([^"]*\)".*/\1/p' "$HA/custom_components/espface/manifest.json" | head -1)
GIT=${GIT:-git}
[ -n "$VER" ] || { echo "no version in manifest.json" >&2; exit 1; }

export_tree() { # $1 target dir
  rm -rf "$1"; mkdir -p "$1/custom_components"
  cp -R "$HA/custom_components/espface" "$1/custom_components/"
  find "$1" -name '__pycache__' -prune -exec rm -rf {} +
  cp "$HA/hacs.json" "$ROOT/LICENSE" "$1/"
  cp "$HA/README.hacs.md" "$1/README.md"
  bad=$(find "$1" -type l -o -name '*.pyc' -o -name '.*_cache')
  [ -z "$bad" ] || { echo "not allowed in the export: $bad" >&2; exit 1; }
  echo "exported the espFace Home Assistant integration $VER to $1" >&2
}

case "${1:-export}" in
  export) export_tree "${2:-$OUT/espFace-homeassistant}" ;;
  push)
    REMOTE=${ESPFACE_HA_REMOTE:-ssh://git@git.hauptstadt.monster/manzari/espFace-homeassistant.git}
    case "$VER" in *4*) echo "version $VER contains the digit 4, refusing" >&2; exit 1 ;; esac
    BR=${ESPFACE_HA_BRANCH:-main}
    SRC=$($GIT -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)
    WORK="$OUT/espFace-homeassistant-repo"; rm -rf "$WORK"
    if ! $GIT clone -q --branch "$BR" "$REMOTE" "$WORK" 2>/dev/null; then
      rm -rf "$WORK"; $GIT init -q -b "$BR" "$WORK"; $GIT -C "$WORK" remote add origin "$REMOTE"
    fi
    g() { $GIT -C "$WORK" -c user.name="${GIT_AUTHOR_NAME:-espFace release}" -c user.email="${GIT_AUTHOR_EMAIL:-release@espface.invalid}" "$@"; }
    find "$WORK" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
    export_tree "$OUT/espFace-homeassistant"; cp -R "$OUT/espFace-homeassistant/." "$WORK/"
    g add -A
    changed=1; g diff --cached --quiet && changed=0
    tagged=0; g rev-parse -q --verify "refs/tags/v$VER" >/dev/null && tagged=1
    release=0; $GIT -C "$ROOT" tag --points-at HEAD 2>/dev/null | grep -qx "v$VER" && release=1
    if [ $tagged = 1 ] && [ $changed = 1 ]; then echo "tag v$VER exists with other content; bump the version" >&2; exit 1; fi
    REFS=""
    if [ $changed = 1 ]; then g commit -q -m "espFace $VER (from monorepo $SRC)"; REFS="$BR"; fi
    if [ $release = 1 ] && [ $tagged = 0 ]; then g tag -a "v$VER" -m "espFace $VER"; REFS="$BR v$VER"; fi
    [ $release = 1 ] || echo "monorepo HEAD is not tagged v$VER: $BR is published without a tag" >&2
    if [ -z "$REFS" ]; then echo "nothing to publish, $REMOTE is up to date"; exit 0; fi
    if [ "${ESPFACE_PUSH:-0}" = 1 ]; then g push origin $REFS
    else echo "dry run; to publish: $GIT -C $WORK push origin $REFS   (or rerun with ESPFACE_PUSH=1)"; fi
    exit 0 ;;
  *) echo "usage: $0 export [dir] | push" >&2; exit 2 ;;
esac
