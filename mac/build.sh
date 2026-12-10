#!/bin/bash
# Build Batsy for Mac into dist/Batsy.app.   ./build.sh install  also puts it in ~/Applications and opens it.
set -euo pipefail
cd "$(dirname "$0")"
swift build -c release
APP=dist/Batsy.app
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp .build/release/BatsyMac "$APP/Contents/MacOS/Batsy"
cp Info.plist "$APP/Contents/Info.plist"
[ -f AppIcon.icns ] && cp AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
# A real signing identity keeps macOS permissions (Screen Recording, Accessibility...) across rebuilds; ad-hoc
# signing changes identity every build, and macOS asks again.
ID="${SIGN_ID:-$(security find-identity -v -p codesigning | awk -F'"' '/Apple Development|Developer ID/{print $2; exit}')}"
codesign --force --sign "${ID:--}" "$APP"
echo "built $APP (signed: ${ID:-ad-hoc})"
if [ "${1:-}" = install ]; then
  pkill -x Batsy 2>/dev/null || true
  rm -rf ~/Applications/Batsy.app
  cp -R "$APP" ~/Applications/
  /System/Library/CoreServices/pbs -update 2>/dev/null || true   # the Services menu
  open ~/Applications/Batsy.app
  echo "installed ~/Applications/Batsy.app"
fi
