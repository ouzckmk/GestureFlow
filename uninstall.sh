#!/bin/sh
# Usage: uninstall.sh [--purge]
PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
systemctl --user disable --now gestureflow.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/gestureflow.service"
rm -f "$HOME/.local/share/applications/gestureflow.desktop"
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/gestureflow.svg"
rm -f "$HOME/.local/bin/gestureflow-daemon" "$HOME/.local/bin/gestureflow-gui"
systemctl --user daemon-reload 2>/dev/null || true

# System files written by install.sh. Only remove unmodified copies; files
# owned by a .deb/.rpm package live under /usr/lib and are left alone.
if [ "$(id -u)" -eq 0 ]; then
  PRIV=""
elif command -v sudo >/dev/null 2>&1; then
  PRIV="sudo"
elif command -v doas >/dev/null 2>&1; then
  PRIV="doas"
else
  PRIV=""
fi

remove_system_file() {
  [ -f "$2" ] || return 0
  if ! cmp -s "$1" "$2"; then
    echo "Kept $2 (it differs from the version GestureFlow installs)."
    return 0
  fi
  echo "Removing $2 (may ask for your password)..."
  # $PRIV is intentionally unquoted: empty means run directly.
  if ! $PRIV rm -f "$2"; then
    echo "WARNING: could not remove $2"
    echo "         Fix: sudo rm $2"
  fi
}

remove_system_file "$PROJECT_DIR/data/99-gestureflow.rules" /etc/udev/rules.d/99-gestureflow.rules
remove_system_file "$PROJECT_DIR/data/gestureflow-modules.conf" /etc/modules-load.d/gestureflow.conf

if [ "$1" = "--purge" ]; then
  rm -rf "$HOME/.config/gestureflow"
  echo "Configuration removed entirely."
else
  echo "Configuration preserved: ~/.config/gestureflow/config.json"
fi
echo "Your user is still in the 'input' group, since other apps may need it."
echo "To leave it: sudo gpasswd -d $(id -un) input  (then log out and back in)"
echo "The /dev/uinput permissions reset on the next reboot."
echo "Removed. Your Touchégg configuration was not touched."
