#!/bin/sh
# Usage: uninstall.sh [--purge]
systemctl --user disable --now gestureflow.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/gestureflow.service"
rm -f "$HOME/.local/share/applications/gestureflow.desktop"
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/gestureflow.svg"
rm -f "$HOME/.local/bin/gestureflow-daemon" "$HOME/.local/bin/gestureflow-gui"
systemctl --user daemon-reload 2>/dev/null || true
if [ "$1" = "--purge" ]; then
  rm -rf "$HOME/.config/gestureflow"
  echo "Configuration removed entirely."
else
  echo "Configuration preserved: ~/.config/gestureflow/config.json"
fi
echo "Removed. Your Touchégg configuration was not touched."
