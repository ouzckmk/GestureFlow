#!/bin/sh
set -e
PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
CONFIG_DIR="$HOME/.config/gestureflow"
UNIT_DIR="$HOME/.config/systemd/user"
APPS_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"
BIN_DIR="$HOME/.local/bin"

echo "Installing GestureFlow from $PROJECT_DIR"

# 1) Backup any existing Touchégg config (we never modify it)
mkdir -p "$CONFIG_DIR/backups"
if [ -f "$HOME/.config/touchegg/touchegg.conf" ]; then
  cp -a "$HOME/.config/touchegg/touchegg.conf" "$CONFIG_DIR/backups/touchegg.conf.$(date +%Y%m%d%H%M%S)"
  echo "Touchégg config backed up to $CONFIG_DIR/backups/ (left unchanged)"
fi

# 2) Default user config (never overwrite an existing one)
mkdir -p "$CONFIG_DIR"
if [ ! -f "$CONFIG_DIR/config.json" ]; then
  cp "$PROJECT_DIR/config/default.json" "$CONFIG_DIR/config.json"
  echo "Default config created: $CONFIG_DIR/config.json"
fi

# 3) Launchers (absolute project path)
mkdir -p "$BIN_DIR"
for f in gestureflow-daemon gestureflow-gui; do
  ln -sf "$PROJECT_DIR/bin/$f" "$BIN_DIR/$f"
done

# 4) Build the Rust daemon if cargo is available; fall back to Python unit
UNIT_SRC="$PROJECT_DIR/systemd/gestureflow.service"
CARGO_BIN=""
for c in "$HOME/.cargo/bin/cargo" "$(command -v cargo 2>/dev/null)"; do
  if [ -n "$c" ] && [ -x "$c" ]; then CARGO_BIN="$c"; break; fi
done
if [ -n "$CARGO_BIN" ]; then
  echo "Building Rust daemon (cargo build --release)..."
  if (cd "$PROJECT_DIR/rust-daemon" && "$CARGO_BIN" build --release); then
    echo "Rust daemon ready."
  else
    echo "WARNING: Rust build failed; falling back to the Python daemon unit."
    UNIT_SRC="$PROJECT_DIR/systemd/gestureflow-python.service"
  fi
else
  echo "cargo not found; using the Python daemon unit."
  UNIT_SRC="$PROJECT_DIR/systemd/gestureflow-python.service"
fi

# 5) systemd user unit
mkdir -p "$UNIT_DIR"
sed "s#__PROJECT_DIR__#$PROJECT_DIR#g" "$UNIT_SRC" > "$UNIT_DIR/gestureflow.service"

# 6) Desktop entry + icon
mkdir -p "$APPS_DIR" "$ICON_DIR"
sed "s#__GUI_BIN__#$BIN_DIR/gestureflow-gui#g" "$PROJECT_DIR/data/gestureflow.desktop" > "$APPS_DIR/gestureflow.desktop"
cp "$PROJECT_DIR/data/gestureflow.svg" "$ICON_DIR/gestureflow.svg"

# 7) Permission checks (evdev read + uinput write need the `input` group;
#    on some distros /dev/uinput is root-only and needs a udev rule)
if ! id -nG "$USER" | grep -qw input; then
  echo "WARNING: user '$USER' is not in the 'input' group; touchpad events cannot be read."
  echo "         Fix: sudo usermod -aG input $USER  (then log out and back in)"
fi
if [ ! -w /dev/uinput ]; then
  echo "WARNING: /dev/uinput is not writable (virtual keyboard/device may fail)."
  echo "         Fix: sudo install -m 644 $PROJECT_DIR/data/99-gestureflow.rules /etc/udev/rules.d/ && sudo udevadm control --reload-rules && sudo udevadm trigger"
fi

# 8) Enable + start
systemctl --user daemon-reload
systemctl --user enable --now gestureflow.service

echo ""
echo "Installation complete. Status:"
systemctl --user --no-pager status gestureflow.service | head -12 || true
echo ""
echo "Settings GUI:  gestureflow-gui   (or from your app menu: GestureFlow)"
echo "Logs:          journalctl --user -u gestureflow -f"
echo "Diagnostics:   gestureflow-daemon --diag"
