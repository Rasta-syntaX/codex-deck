#!/bin/bash
set -euo pipefail

if [[ $# != 1 || -z "$1" ]]; then
    echo 'Usage: bash build.sh <destination folder>' >&2
    exit 2
fi
src="$(cd "$(dirname "$0")" && pwd)"
app="$1/Codex Deck.app"
sdk="$(xcrun --sdk macosx --show-sdk-path)"
arch="$(uname -m)"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
xcrun --sdk macosx swiftc -O -parse-as-library -swift-version 5 \
    -sdk "$sdk" -target "$arch-apple-macosx14.0" \
    "$src/DeckApp.swift" "$src/DeckModel.swift" "$src/DeckGrid.swift" "$src/DeckDialogs.swift" \
    -o "$app/Contents/MacOS/CodexDeck"
plutil -lint "$src/Info.plist"
cp "$src/Info.plist" "$app/Contents/Info.plist"
cp "$src/../assets/deck.icns" "$src/../assets/deck.png" "$app/Contents/Resources/"
codesign --force --sign - --timestamp=none "$app"
codesign --verify --strict "$app"
printf 'Built %s\n' "$app"
