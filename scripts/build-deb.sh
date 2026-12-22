#!/bin/sh
# Build dist/gestureflow_<version>_amd64.deb (system-wide install layout).
# Requires: cargo, dpkg-deb. Run from anywhere; paths resolve from this script.
set -e
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT_DIR/rust-daemon/Cargo.toml" | head -1)
ARCH=amd64
WORK="$ROOT_DIR/dist/deb-root"
OUT="$ROOT_DIR/dist/gestureflow_${VERSION}_${ARCH}.deb"

CARGO_BIN=""
for c in "$HOME/.cargo/bin/cargo" "$(command -v cargo 2>/dev/null)"; do
  if [ -n "$c" ] && [ -x "$c" ]; then CARGO_BIN="$c"; break; fi
done
[ -n "$CARGO_BIN" ] || { echo "ERROR: cargo not found (needed for the Rust daemon binary)"; exit 1; }
command -v dpkg-deb >/dev/null || { echo "ERROR: dpkg-deb not found"; exit 1; }

echo "Building Rust daemon ${VERSION}..."
(cd "$ROOT_DIR/rust-daemon" && "$CARGO_BIN" build --release)

rm -rf "$WORK"
LIB="$WORK/usr/lib/gestureflow"
mkdir -p "$LIB" \
         "$WORK/usr/bin" \
         "$WORK/usr/share/applications" \
         "$WORK/usr/share/icons/hicolor/scalable/apps" \
         "$WORK/usr/share/gestureflow/config" \
         "$WORK/usr/share/doc/gestureflow" \
         "$WORK/usr/lib/systemd/user" \
         "$WORK/usr/lib/modules-load.d" \
         "$WORK/lib/udev/rules.d" \
         "$WORK/DEBIAN"

# Rust binary + Python GUI package
install -m 755 "$ROOT_DIR/rust-daemon/target/release/gestureflow-daemon" "$LIB/gestureflow-daemon-bin"
cp -a "$ROOT_DIR/gestureflow" "$LIB/gestureflow"
find "$LIB/gestureflow" -name __pycache__ -type d -prune -exec rm -rf {} +

# Wrappers in /usr/bin
cat > "$WORK/usr/bin/gestureflow-daemon" <<'WRAP'
#!/bin/sh
exec /usr/lib/gestureflow/gestureflow-daemon-bin "$@"
WRAP
cat > "$WORK/usr/bin/gestureflow-gui" <<'WRAP'
#!/bin/sh
PYTHONPATH="/usr/lib/gestureflow${PYTHONPATH:+:$PYTHONPATH}" exec python3 -u -m gestureflow.gui "$@"
WRAP
chmod 755 "$WORK/usr/bin/gestureflow-daemon" "$WORK/usr/bin/gestureflow-gui"

# Desktop entry, icon, config template, docs
sed "s#__GUI_BIN__#/usr/bin/gestureflow-gui#g" "$ROOT_DIR/data/gestureflow.desktop" \
  > "$WORK/usr/share/applications/gestureflow.desktop"
install -m 644 "$ROOT_DIR/data/gestureflow.svg" "$WORK/usr/share/icons/hicolor/scalable/apps/gestureflow.svg"
install -m 644 "$ROOT_DIR/config/default.json" "$WORK/usr/share/gestureflow/config/default.json"
install -m 644 "$ROOT_DIR/README.md" "$WORK/usr/share/doc/gestureflow/README.md"
install -m 644 "$ROOT_DIR/LICENSE" "$WORK/usr/share/doc/gestureflow/copyright"

# systemd user unit + udev rule + uinput autoload
sed "s#__PROJECT_DIR__#/usr/lib/gestureflow#g; s#ExecStart=.*#ExecStart=/usr/bin/gestureflow-daemon#" \
  "$ROOT_DIR/systemd/gestureflow.service" > "$WORK/usr/lib/systemd/user/gestureflow.service"
install -m 644 "$ROOT_DIR/data/99-gestureflow.rules" "$WORK/lib/udev/rules.d/99-gestureflow.rules"
install -m 644 "$ROOT_DIR/data/gestureflow-modules.conf" "$WORK/usr/lib/modules-load.d/gestureflow.conf"

cat > "$WORK/DEBIAN/control" <<EOF
Package: gestureflow
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Maintainer: Oğuzhan Çakmak <ouzckmk06@gmail.com>
Depends: libc6 (>= 2.39), python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, libadwaita-1-0, pulseaudio-utils
Recommends: brightnessctl
Homepage: https://github.com/ouzckmk/GestureFlow
Description: Simple touchpad gestures for Linux
 Low-latency touchpad gesture daemon (Rust) with a GTK4/Libadwaita configurator:
 2-5 finger swipes, pinches, taps and corner double-taps mapped to
 volume, brightness, window/workspace switching, commands, shortcuts
 and app launches. Developed on Pop!_OS/COSMIC; works on other Linux
 desktops via pactl, brightnessctl/logind and sysfs.
EOF

cat > "$WORK/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
if command -v udevadm >/dev/null 2>&1; then
  udevadm control --reload-rules 2>/dev/null || true
fi
if command -v modprobe >/dev/null 2>&1; then
  modprobe uinput 2>/dev/null || true
fi
if command -v udevadm >/dev/null 2>&1; then
  udevadm trigger 2>/dev/null || true
elif command -v systemctl >/dev/null 2>&1; then
  systemctl daemon-reload >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
echo ""
echo "GestureFlow installed. Enable the service for your user with:"
echo "  systemctl --user enable --now gestureflow.service"
echo "Upgrading from an older version? Refresh the unit links with:"
echo "  systemctl --user daemon-reload && systemctl --user reenable --now gestureflow"
echo "Then open GestureFlow from your app menu."
echo "Note: your user needs the 'input' group (sudo usermod -aG input \$USER, then re-login)."
exit 0
POSTINST
chmod 755 "$WORK/DEBIAN/postinst"

mkdir -p "$(dirname "$OUT")"
dpkg-deb --root-owner-group --build "$WORK" "$OUT"
echo "Built: $OUT"
dpkg-deb --info "$OUT" | head -20
