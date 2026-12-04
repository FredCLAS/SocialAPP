#!/bin/bash
# Build SocialOps-<version>.dmg on macOS.
#   packaging/build_dmg.sh               build the disk image (macOS only, uses hdiutil)
#   packaging/build_dmg.sh --stage-only  assemble the folder only (any OS; for checking)
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
STAGE_ONLY=0
[ "${1:-}" = "--stage-only" ] && STAGE_ONLY=1
VERSION="$(git -C "$REPO" describe --tags --always --dirty 2>/dev/null || echo dev)"
OUT="${OUT:-$REPO/dist}"
WORK="$(mktemp -d)"
STAGE="$WORK/SocialOps"

mkdir -p "$STAGE/source"
(cd "$REPO" && tar -cf - \
  --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude='*.egg-info' \
  --exclude='*.db' --exclude='*.db-*' --exclude=dist --exclude=tests --exclude=docs \
  --exclude=config --exclude=.pytest_cache .) | (cd "$STAGE/source" && tar -xf -)
cp "$REPO/packaging/install.command" "$STAGE/install.command"
cp "$REPO/packaging/README-INSTALL.txt" "$STAGE/README-INSTALL.txt"
echo "$VERSION" > "$STAGE/VERSION"
chmod +x "$STAGE/install.command"

if [ "$STAGE_ONLY" = "1" ] || [ "$(uname)" != "Darwin" ]; then
  echo "Staged folder: $STAGE"
  if [ "$STAGE_ONLY" != "1" ]; then
    echo "hdiutil is macOS-only. Copy the staged folder to a Mac and run this script there."
    exit 2
  fi
  exit 0
fi

mkdir -p "$OUT"
DMG="$OUT/SocialOps-$VERSION.dmg"
rm -f "$DMG"
hdiutil create -volname "SocialOps" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
echo "Built $DMG"
