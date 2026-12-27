#!/bin/sh
# Packs build/ferry the way a release carries it, in build/release.
set -eu
cd "$(dirname "$0")/.."
name=ferry-macos-arm64.tar.gz
rm -rf build/release
mkdir -p build/release
tar -czf "build/release/$name" -C build ferry -C .. LICENSE
(cd build/release && shasum -a 256 "$name" > "$name.sha256")
