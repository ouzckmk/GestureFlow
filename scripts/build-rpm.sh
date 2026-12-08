#!/bin/sh
# Build dist/gestureflow-<version>-1.x86_64.rpm via nfpm (mirrors the .deb layout).
# Requires: cargo, nfpm. VERSION may be passed as e.g. VERSION=1.1.0 (a leading
# "v" from a git tag is stripped).
set -e
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)

if [ -z "$VERSION" ]; then
  VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT_DIR/rust-daemon/Cargo.toml" | head -1)
else
  VERSION=$(printf '%s' "$VERSION" | sed 's/^v//')
fi
export VERSION

CARGO_BIN=""
for c in "$HOME/.cargo/bin/cargo" "$(command -v cargo 2>/dev/null)"; do
  if [ -n "$c" ] && [ -x "$c" ]; then CARGO_BIN="$c"; break; fi
done
[ -n "$CARGO_BIN" ] || { echo "ERROR: cargo not found (needed for the Rust daemon binary)"; exit 1; }
NFPM_BIN=""
for c in "$HOME/.local/bin/nfpm" "$(command -v nfpm 2>/dev/null)"; do
  if [ -n "$c" ] && [ -x "$c" ]; then NFPM_BIN="$c"; break; fi
done
[ -n "$NFPM_BIN" ] || { echo "ERROR: nfpm not found (https://github.com/goreleaser/nfpm/releases)"; exit 1; }

echo "Building Rust daemon ${VERSION}..."
(cd "$ROOT_DIR/rust-daemon" && "$CARGO_BIN" build --release)

mkdir -p "$ROOT_DIR/dist"
# Stage the Python package (preserves gestureflow/gui/ nesting, drops caches)
STAGE="$ROOT_DIR/dist/rpm-stage"
rm -rf "$STAGE"
mkdir -p "$STAGE/usr/lib/gestureflow"
cp -a "$ROOT_DIR/gestureflow" "$STAGE/usr/lib/gestureflow/gestureflow"
find "$STAGE" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
echo "Packaging .rpm with nfpm (version ${VERSION})..."
(cd "$ROOT_DIR" && "$NFPM_BIN" package -f packaging/nfpm.yaml -p rpm -t dist/)
ls -lh "$ROOT_DIR"/dist/gestureflow-*.x86_64.rpm
