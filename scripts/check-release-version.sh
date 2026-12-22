#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
  echo "usage: $0 v<tag-version>" >&2
  exit 2
fi

case "$1" in
  v*) TAG_VERSION=${1#v} ;;
  *)
    echo "ERROR: release tag must start with v: $1" >&2
    exit 1
    ;;
esac

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
CARGO_VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT_DIR/rust-daemon/Cargo.toml" | head -1)

if [ -z "$CARGO_VERSION" ]; then
  echo "ERROR: could not read version from rust-daemon/Cargo.toml" >&2
  exit 1
fi

if [ "$TAG_VERSION" != "$CARGO_VERSION" ]; then
  echo "ERROR: release tag version $TAG_VERSION does not match Cargo version $CARGO_VERSION" >&2
  exit 1
fi

echo "Release tag v$TAG_VERSION matches Cargo version."
