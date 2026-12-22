#!/bin/sh
if command -v udevadm >/dev/null 2>&1; then
  udevadm control --reload-rules 2>/dev/null || true
fi
if command -v modprobe >/dev/null 2>&1; then
  modprobe uinput 2>/dev/null || true
fi
if command -v udevadm >/dev/null 2>&1; then
  udevadm trigger 2>/dev/null || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
echo ""
echo "GestureFlow installed. Enable the service for your user with:"
echo "  systemctl --user enable --now gestureflow"
echo "Upgrading from an older version? Refresh the unit links with:"
echo "  systemctl --user daemon-reload && systemctl --user reenable --now gestureflow"
echo "Then open GestureFlow from your app menu."
echo "Note: your user needs the 'input' group (sudo usermod -aG input \$USER, then re-login)."
exit 0
