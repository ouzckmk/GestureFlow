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

# 4) Build the Rust daemon (the only daemon implementation)
UNIT_SRC="$PROJECT_DIR/systemd/gestureflow.service"
CARGO_BIN=""
for c in "$HOME/.cargo/bin/cargo" "$(command -v cargo 2>/dev/null)"; do
  if [ -n "$c" ] && [ -x "$c" ]; then CARGO_BIN="$c"; break; fi
done
[ -n "$CARGO_BIN" ] || { echo "ERROR: cargo not found (needed for the Rust daemon)"; exit 1; }
echo "Building Rust daemon (cargo build --release)..."
(cd "$PROJECT_DIR/rust-daemon" && "$CARGO_BIN" build --release)
echo "Rust daemon ready."

# 5) systemd user unit (use the stable wrapper path, quoted for spaces)
mkdir -p "$UNIT_DIR"
sed "s#^ExecStart=.*#ExecStart=\"$BIN_DIR/gestureflow-daemon\"#" "$UNIT_SRC" > "$UNIT_DIR/gestureflow.service"

# 6) Desktop entry + icon
mkdir -p "$APPS_DIR" "$ICON_DIR"
sed "s#__GUI_BIN__#$BIN_DIR/gestureflow-gui#g" "$PROJECT_DIR/data/gestureflow.desktop" > "$APPS_DIR/gestureflow.desktop"
cp "$PROJECT_DIR/data/gestureflow.svg" "$ICON_DIR/gestureflow.svg"

# 7) Permissions: evdev read + uinput write need the `input` group;
#    on some distros /dev/uinput is root-only and needs a udev rule
TARGET_USER=$(id -un)
if [ "$(id -u)" -eq 0 ]; then
  PRIV=""
elif command -v sudo >/dev/null 2>&1; then
  PRIV="sudo"
elif command -v doas >/dev/null 2>&1; then
  PRIV="doas"
else
  PRIV=""
fi

run_privileged() {
  if [ -n "$PRIV" ]; then
    "$PRIV" "$@"
  else
    "$@"
  fi
}

user_in_input_group() {
  id -nG "$TARGET_USER" | tr ' ' '\n' | grep -qx input
}

NEED_RELOGIN=0
if ! user_in_input_group; then
  echo "Adding '$TARGET_USER' to the 'input' group (may ask for your password)..."
  if run_privileged usermod -aG input "$TARGET_USER"; then
    NEED_RELOGIN=1
    echo "  Added. Log out and back in for touchpad access."
  else
    echo "WARNING: could not add '$TARGET_USER' to the 'input' group."
    echo "         Fix: sudo usermod -aG input $TARGET_USER  (then log out and back in)"
  fi
fi

RULE_SRC="$PROJECT_DIR/data/99-gestureflow.rules"
RULE_DST="/etc/udev/rules.d/99-gestureflow.rules"
MODULES_SRC="$PROJECT_DIR/data/gestureflow-modules.conf"
MODULES_DST="/etc/modules-load.d/gestureflow.conf"
RULE_CHANGED=0
if [ ! -f "$RULE_DST" ] || ! cmp -s "$RULE_SRC" "$RULE_DST"; then
  echo "Installing udev rule to $RULE_DST (may ask for your password)..."
  if run_privileged install -D -m 644 "$RULE_SRC" "$RULE_DST"; then
    RULE_CHANGED=1
  else
    echo "WARNING: could not install the udev rule."
    echo "         Fix: sudo install -m 644 \"$RULE_SRC\" \"$RULE_DST\""
  fi
fi

MODULES_CHANGED=0
if [ ! -f "$MODULES_DST" ] || ! cmp -s "$MODULES_SRC" "$MODULES_DST"; then
  echo "Installing uinput autoload config to $MODULES_DST (may ask for your password)..."
  if run_privileged install -D -m 644 "$MODULES_SRC" "$MODULES_DST"; then
    MODULES_CHANGED=1
  else
    echo "WARNING: could not install the uinput module autoload config."
    echo "         Fix: sudo install -m 644 \"$MODULES_SRC\" \"$MODULES_DST\""
  fi
fi

if [ "$RULE_CHANGED" -eq 1 ] || [ "$MODULES_CHANGED" -eq 1 ] || [ ! -w /dev/uinput ]; then
  echo "Reloading udev rules and loading the uinput kernel module..."
  if command -v udevadm >/dev/null 2>&1; then
    run_privileged udevadm control --reload-rules || {
      echo "WARNING: could not reload udev rules."
      echo "         Fix: sudo udevadm control --reload-rules"
    }
  else
    echo "WARNING: udevadm not found; udev rules were not reloaded."
  fi
  if command -v modprobe >/dev/null 2>&1; then
    run_privileged modprobe uinput || {
      echo "WARNING: could not load the 'uinput' kernel module."
      echo "         Fix: sudo modprobe uinput"
    }
  else
    echo "WARNING: modprobe not found; load the 'uinput' module manually."
  fi
  if command -v udevadm >/dev/null 2>&1; then
    run_privileged udevadm trigger || {
      echo "WARNING: could not trigger udev events."
      echo "         Fix: sudo udevadm trigger"
    }
    run_privileged udevadm settle --timeout=10 >/dev/null 2>&1 || true
  fi
fi

if [ ! -w /dev/uinput ]; then
  echo "WARNING: /dev/uinput is not writable yet."
  if [ "$NEED_RELOGIN" -eq 1 ]; then
    echo "         Log out and back in, then restart the service:"
    echo "         systemctl --user restart gestureflow"
  else
    echo "         Check that '$TARGET_USER' is in the 'input' group, $RULE_DST exists,"
    echo "         and the uinput module is loaded (lsmod | grep uinput)."
  fi
fi

# 8) Enable + start (reenable removes stale default.target.wants symlinks;
#    restart picks up new binaries and udev/uinput permissions)
systemctl --user daemon-reload
systemctl --user reenable gestureflow.service
systemctl --user restart gestureflow.service

echo ""
echo "Installation complete. Status:"
systemctl --user --no-pager status gestureflow.service | head -12 || true
echo ""
echo "Settings GUI:  gestureflow-gui   (or from your app menu: GestureFlow)"
echo "Logs:          journalctl --user -u gestureflow -f"
