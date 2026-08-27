#!/usr/bin/env bash
# Replace ~/Desktop/JARVIS.app with a freshly built bundle.
# Must delete the target first: `cp -R src dest.app` nests the bundle when dest exists.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/apps/hud/release/mac-arm64/JARVIS.app"
DEST="$HOME/Desktop/JARVIS.app"
ICON="$ROOT/apps/hud/build/icon.icns"

if [ ! -d "$SRC" ]; then
  echo "Build not found at $SRC. Run: npm run package:app" >&2
  exit 1
fi

if pgrep -f "$DEST/Contents/MacOS/JARVIS" >/dev/null 2>&1; then
  echo "Quitting running JARVIS..."
  osascript -e 'quit app "JARVIS"' >/dev/null 2>&1 || true
  pkill -f "$DEST/Contents/MacOS/JARVIS" >/dev/null 2>&1 || true
  sleep 2
fi

rm -rf "$DEST"
cp -R "$SRC" "$DEST"

if [ -f "$ICON" ]; then
  cp "$ICON" "$DEST/Contents/Resources/electron.icns"
fi

# Clear the quarantine flag and refresh Finder/LaunchServices caches
xattr -cr "$DEST" 2>/dev/null || true
touch "$DEST"

ASAR_TIME="$(stat -f '%Sm' "$DEST/Contents/Resources/app.asar")"
echo "Installed JARVIS.app to Desktop (app.asar: $ASAR_TIME)"

if [ -d "$DEST/JARVIS.app" ]; then
  echo "WARNING: nested bundle detected — install was not clean" >&2
  exit 1
fi

# Electron on macOS refuses to launch (silent exit 0, securityd -67062) when the
# asar hash differs from Info.plist ElectronAsarIntegrity. electron-builder 25.x
# with ad-hoc signing sometimes writes the plist before finalizing the asar, so
# the hash is stale on first install. Repair it in place and re-verify.
EXPECTED_HASH="$(plutil -extract 'ElectronAsarIntegrity.Resources/app\.asar.hash' raw \
  "$DEST/Contents/Info.plist" 2>/dev/null || true)"
if [ -n "$EXPECTED_HASH" ]; then
  ACTUAL_HASH="$(shasum -a 256 "$DEST/Contents/Resources/app.asar" | awk '{print $1}')"
  if [ "$ACTUAL_HASH" != "$EXPECTED_HASH" ]; then
    echo "ElectronAsarIntegrity stale — repairing..." >&2
    echo "  plist:    $EXPECTED_HASH" >&2
    echo "  asar:     $ACTUAL_HASH" >&2
    plutil -replace 'ElectronAsarIntegrity.Resources/app\.asar.hash' \
      -string "$ACTUAL_HASH" "$DEST/Contents/Info.plist"
    # Do NOT re-sign. electron-builder ships with `Info.plist=not bound` and
    # `Sealed Resources=none`, so patching Info.plist does not invalidate the
    # code signature. Re-signing here would strip the `linker-signed` flag from
    # the Electron binary and lose hardened-runtime entitlements, and the app
    # would die silently on next launch.
    NEW_EXPECTED="$(plutil -extract 'ElectronAsarIntegrity.Resources/app\.asar.hash' raw \
      "$DEST/Contents/Info.plist" 2>/dev/null || true)"
    if [ "$NEW_EXPECTED" != "$ACTUAL_HASH" ]; then
      echo "FATAL: could not patch Info.plist ElectronAsarIntegrity" >&2
      exit 1
    fi
    echo "  repaired: $ACTUAL_HASH"
  else
    echo "Integrity: app.asar matches ElectronAsarIntegrity ($ACTUAL_HASH)"
  fi
fi
