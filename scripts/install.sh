#!/usr/bin/env sh
# Vein installer — downloads the standalone 1.9 MB native binary from GitHub Releases.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/ryanwaits/vein/main/scripts/install.sh | sh
#   VEIN_VERSION=v0.5.0-beta sh install.sh
set -eu

REPO="${VEIN_REPO:-ryanwaits/vein}"
VERSION="${VEIN_VERSION:-latest}"
INSTALL_DIR="${VEIN_INSTALL_DIR:-$HOME/.local/bin}"

OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
ARCH="$(uname -m)"

case "$OS" in
  darwin) OS_TAG="darwin" ;;
  linux)  OS_TAG="linux" ;;
  *)
    echo "vein install error: unsupported OS '$OS' (supported: darwin, linux)" >&2
    exit 1
    ;;
esac

case "$ARCH" in
  arm64|aarch64) ARCH_TAG="arm64" ;;
  x86_64|amd64)  ARCH_TAG="x86_64" ;;
  *)
    echo "vein install error: unsupported arch '$ARCH' (supported: arm64, x86_64)" >&2
    exit 1
    ;;
esac

ASSET="vein-${OS_TAG}-${ARCH_TAG}.tar.gz"
if [ "$VERSION" = "latest" ]; then
  # GitHub's releases/latest skips prereleases, so ask for the newest release of any kind.
  VERSION="$(curl -fsSL "https://api.github.com/repos/${REPO}/releases?per_page=1" \
    | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -n 1)"
  if [ -z "$VERSION" ]; then
    echo "vein install error: no release found for ${REPO}; set VEIN_VERSION to pick one" >&2
    exit 1
  fi
fi
BASE_URL="https://github.com/${REPO}/releases/download/${VERSION}"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "Downloading ${ASSET} from ${REPO} (${VERSION})..."
curl -fsSL "${BASE_URL}/${ASSET}" -o "${TMP_DIR}/${ASSET}"

if curl -fsSL "${BASE_URL}/SHA256SUMS" -o "${TMP_DIR}/SHA256SUMS" 2>/dev/null; then
  EXPECTED="$(grep " ${ASSET}\$" "${TMP_DIR}/SHA256SUMS" | awk '{print $1}')"
  if [ -n "$EXPECTED" ]; then
    if command -v sha256sum >/dev/null 2>&1; then
      ACTUAL="$(sha256sum "${TMP_DIR}/${ASSET}" | awk '{print $1}')"
    else
      ACTUAL="$(shasum -a 256 "${TMP_DIR}/${ASSET}" | awk '{print $1}')"
    fi
    if [ "$EXPECTED" != "$ACTUAL" ]; then
      echo "vein install error: checksum mismatch for ${ASSET}" >&2
      echo "  expected: $EXPECTED" >&2
      echo "  actual:   $ACTUAL" >&2
      exit 1
    fi
  fi
fi

mkdir -p "$INSTALL_DIR"
tar -xzf "${TMP_DIR}/${ASSET}" -C "$TMP_DIR"
install -m 0755 "${TMP_DIR}/vein" "${INSTALL_DIR}/vein"

echo "Installed vein to ${INSTALL_DIR}/vein"
"${INSTALL_DIR}/vein" version
case ":$PATH:" in
  *":${INSTALL_DIR}:"*) ;;
  *) echo "Add to PATH: export PATH=\"${INSTALL_DIR}:\$PATH\"" ;;
esac
