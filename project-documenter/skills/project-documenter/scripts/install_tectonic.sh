#!/usr/bin/env bash
# Install a pinned, checksum-verified Tectonic (LaTeX engine) without root.
#
# Usage: bash install_tectonic.sh [DEST_DIR]      (default: ~/.local/bin)
# Exit:  0 installed (prints the path), 1 download or checksum error, 2 unsupported platform
# Test hooks: TECTONIC_ARCHIVE (local archive instead of a download), TECTONIC_PLATFORM
set -euo pipefail

VERSION=0.17.0
DEST=${1:-"$HOME/.local/bin"}
PLATFORM=${TECTONIC_PLATFORM:-}

if [ -z "$PLATFORM" ]; then
  arch=$(uname -m)
  case "$arch" in amd64) arch=x86_64 ;; arm64) arch=aarch64 ;; esac
  PLATFORM="$arch-$(uname -s | tr '[:upper:]' '[:lower:]')"
fi

case "$PLATFORM" in
  x86_64-linux)
    target=x86_64-unknown-linux-musl
    sha256=8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7 ;;
  aarch64-linux)
    target=aarch64-unknown-linux-musl
    sha256=b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8 ;;
  x86_64-darwin)
    target=x86_64-apple-darwin
    sha256=7c90ef5b6ddb1eb1937e4337add5237b79338e4b9676459fa91187d24d6cdf80 ;;
  aarch64-darwin)
    target=aarch64-apple-darwin
    sha256=a3f1cac7c5678f01661a92212f58480ae3b0634115d880dbc59e2953ded45667 ;;
  *)
    echo "error: no Tectonic build for $PLATFORM. Install TeX Live instead." >&2
    exit 2 ;;
esac

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
archive="$tmp/tectonic.tar.gz"

if [ -n "${TECTONIC_ARCHIVE:-}" ]; then
  cp "$TECTONIC_ARCHIVE" "$archive"
else
  url="https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%40$VERSION/tectonic-$VERSION-$target.tar.gz"
  if ! curl -fsSL --retry 2 -o "$archive" "$url"; then
    echo "error: could not download $url" >&2
    exit 1
  fi
fi

if command -v sha256sum >/dev/null; then
  actual=$(sha256sum "$archive" | cut -d' ' -f1)
else
  actual=$(shasum -a 256 "$archive" | cut -d' ' -f1)
fi
if [ "$actual" != "$sha256" ]; then
  echo "error: checksum mismatch for Tectonic $VERSION ($PLATFORM)" >&2
  echo "  expected $sha256" >&2
  echo "  got      $actual" >&2
  exit 1
fi

tar -xzf "$archive" -C "$tmp" tectonic
mkdir -p "$DEST"
install -m 755 "$tmp/tectonic" "$DEST/tectonic"
echo "$DEST/tectonic"
