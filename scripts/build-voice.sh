#!/usr/bin/env bash
# Compile the on-device speech-to-text helper into ~/.jarvis/bin.
# The orchestrator resolves the binary by path, so it needs no source at runtime.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/apps/voice/jarvis-listen.swift"
PLIST="$ROOT/apps/voice/jarvis-listen.plist"
BUILD_DIR="$ROOT/.build/voice"
APP="$BUILD_DIR/JarvisListen.app"
MACOS="$APP/Contents/MacOS"
DEST="$MACOS/jarvis-listen"
RUNTIME_DIR="$HOME/.jarvis/bin"
RUNTIME_APP="$RUNTIME_DIR/JarvisListen.app"

if ! command -v swiftc >/dev/null 2>&1; then
  echo "swiftc not found. Install Xcode Command Line Tools: xcode-select --install" >&2
  exit 1
fi

# Ad-hoc `codesign --sign -` mints a new TCC identity every compile. macOS then
# shows JarvisListen as already allowed while AXIsProcessTrusted() is false, and
# boot prompts again. Skip the rebuild when sources have not changed.
if [[ "${FORCE_VOICE_BUILD:-}" != "1" && -x "$DEST" && "$DEST" -nt "$SRC" && "$DEST" -nt "$PLIST" ]]; then
  echo "JarvisListen up to date at $APP — skipping compile (keeps Accessibility identity)"
  if [[ ! -d "$RUNTIME_APP" ]]; then
    mkdir -p "$RUNTIME_DIR"
    cp -R "$APP" "$RUNTIME_APP"
    echo "Installed first copy at $RUNTIME_APP"
  else
    echo "Keeping existing $RUNTIME_APP (Accessibility identity preserved)"
  fi
  exit 0
fi

rm -rf "$APP"
mkdir -p "$MACOS"
echo "Compiling ${SRC}..."

# TCC resolves privacy descriptions through CFBundle. A bare CLI executable
# aborts even if the plist is embedded in its Mach-O, so package it as a
# background-only .app bundle.
cp "$PLIST" "$APP/Contents/Info.plist"
# SpeechAnalyzer requires the macOS 26 SDK. Swift 5 language mode keeps the
# actor/closure isolation rules permissive enough for the socket server.
swiftc -O -swift-version 5 -target arm64-apple-macos26.0 -o "$DEST" "$SRC"

chmod +x "$DEST"

# Signing the whole bundle gives TCC a stable identity for remembered grants.
codesign --force --deep --sign - "$APP" 2>/dev/null || echo "warning: ad-hoc codesign failed" >&2

# ~/.jarvis/bin is the one-time TCC identity. Do not replace it on every build.
mkdir -p "$RUNTIME_DIR"
if [[ -d "$RUNTIME_APP" && "${FORCE_VOICE_BUILD:-}" != "1" ]]; then
  echo "Keeping existing $RUNTIME_APP (Accessibility identity preserved)"
else
  rm -rf "$RUNTIME_APP"
  cp -R "$APP" "$RUNTIME_APP"
  echo "Installed $RUNTIME_APP"
fi
