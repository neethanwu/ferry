#!/bin/sh
# Runs install.sh against a package of build/ferry, offline and in an empty home.
set -eu
cd "$(dirname "$0")/.."
scripts/package.sh
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
mkdir "$root/home"
install() {
  env -i HOME="$root/home" TMPDIR="$root" SHELL=/bin/zsh PATH="$1" FERRY_RELEASES="$2" FERRY_BIN_DIR="$root/home/my bin" /bin/sh < install.sh
}
path=/usr/bin:/bin:/usr/sbin:/sbin
here="file://$(pwd | sed 's/ /%20/g')/build/release"

echo "First install"
install "$path" "$here" > "$root/out"
grep -q "Installed ferry " "$root/out"
grep -q "Open a new terminal" "$root/out"
cmp build/ferry "$root/home/my bin/ferry"
test "$(grep -c 'my bin' "$root/home/.zshrc")" = 1
PATH=$path HOME="$root/home" /bin/zsh -c '. "$HOME/.zshrc"; ferry --version' | grep -q '^ferry '

echo "Update"
install "$path" "$here" > "$root/out"
test "$(grep -c 'my bin' "$root/home/.zshrc")" = 1
install "$path:$root/home/my bin" "$here" > "$root/out"
if grep -q "new terminal" "$root/out"; then echo "Asked for a new terminal without need" >&2; exit 1; fi

echo "Damaged download"
cp -R build/release "$root/bad"
echo x >> "$root/bad/ferry-macos-arm64.tar.gz"
echo old > "$root/home/my bin/ferry"
if install "$path" "file://$root/bad" 2> "$root/err"; then echo "Installed a damaged download" >&2; exit 1; fi
grep -q "checksum" "$root/err"
test "$(cat "$root/home/my bin/ferry")" = old
echo "ok"
