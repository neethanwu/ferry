#!/bin/sh
# ferry installer for macOS:
#
#   curl -fsSL https://github.com/neethanwu/ferry/raw/main/install.sh | sh
#
# Downloads the latest release, checks it against its published checksum and puts the `ferry`
# command on your PATH. It changes nothing in your agents. Run it again any time to update.
set -eu
# The background runs with a short PATH; these hold the system's own tools.
PATH="$PATH:/usr/bin:/bin:/usr/sbin:/sbin"

releases=${FERRY_RELEASES:-https://github.com/neethanwu/ferry/releases/latest/download}
bin_dir=${FERRY_BIN_DIR:-}
name=ferry-macos-arm64.tar.gz

say() { printf '%s\n' "$1"; }
fail() { printf 'Could not install ferry: %s\n' "$1" >&2; exit 1; }

[ "$(uname -s)" = Darwin ] || fail "it runs on macOS only."
# Asked this way because a terminal under Rosetta says it is an Intel Mac.
[ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ] || fail "it needs a Mac with Apple silicon."
macos=$(sw_vers -productVersion)
[ "${macos%%.*}" -ge 15 ] || fail "it needs macOS 15 or later; this Mac has $macos."

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT INT TERM

curl -fsSL "$releases/$name" -o "$tmp/$name" || fail "the download didn't finish. Check your connection and try again."
curl -fsSL "$releases/$name.sha256" -o "$tmp/$name.sha256" || fail "the checksum didn't download. Try again."
(cd "$tmp" && shasum -a 256 -c "$name.sha256" >/dev/null 2>&1) || fail "the download doesn't match its published checksum."
tar -xzf "$tmp/$name" -C "$tmp" ferry || fail "the download is damaged."
version=$("$tmp/ferry" --version) || fail "the program doesn't run on this Mac."

if [ -z "$bin_dir" ]; then
  if [ -w /usr/local/bin ]; then bin_dir=/usr/local/bin; else bin_dir="$HOME/.local/bin"; fi
fi
mkdir -p "$bin_dir"
# Moved into place in one step, so a running ferry is never half replaced.
cp "$tmp/ferry" "$bin_dir/.ferry.new"
mv -f "$bin_dir/.ferry.new" "$bin_dir/ferry"

# With `ferry on`, the background goes on with the new version.
if [ -f "$HOME/Library/LaunchAgents/com.neethanwu.ferry.plist" ]; then
  launchctl kickstart -k "gui/$(id -u)/com.neethanwu.ferry" >/dev/null 2>&1 || true
fi

say "Installed $version in $bin_dir."
# An update leaves your shell's files alone.
[ -z "${FERRY_UPDATE:-}" ] || exit 0
case ":$PATH:" in
  *":$bin_dir:"*) ;;
  *)
    rc="$HOME/.zshrc"
    case "${SHELL:-}" in */bash) rc="$HOME/.bash_profile" ;; esac
    if ! grep -qsF "$bin_dir" "$rc"; then
      printf '\n# ferry\nexport PATH="%s:$PATH"\n' "$bin_dir" >> "$rc"
      say "Added $bin_dir to your PATH in $rc."
    fi
    say "Open a new terminal before you go on."
    ;;
esac
say ""
say "In a folder where you talked to an agent, run: ferry"
