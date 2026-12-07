# GestureFlow

Simple touchpad gestures for Linux — volume, brightness, windows and more.

> **Beta:** Developed and tested on Pop!_OS 26.04 (COSMIC) with an ELAN
> touchpad. Reports from other distros/desktops/touchpads are welcome
> (please include `libinput list-devices`).

## Features

- Swipes, pinches, taps and corner double-taps with 2–5 fingers —
  every action can be reassigned
- Volume and brightness follow your fingers smoothly; swipe back
  mid-gesture to reverse without lifting
- Precise stepping for app/workspace switching, adjustable per gesture
- Response presets (Very Fast / Normal / Slow) and desktop presets
  for COSMIC, GNOME and KDE Plasma
- Lightweight Rust daemon (~5 MB RAM at idle); settings apply instantly

## Default gestures

| Gesture | Action |
|---|---|
| 3-finger swipe ←/→ | Previous / next app |
| 4-finger swipe ←/→ | Volume down / up |
| 4-finger swipe ↑/↓ | Brightness up / down |
| 5-finger swipe ←/→ | Previous / next workspace |
| 3/4-finger pinch | Brightness / volume |
| 2–5 finger tap | Play-pause / overview / launcher / mute |
| Corner double-tap | Close / maximize / minimize window |

## Install

**Option A — .deb package** (from the [latest release](https://github.com/ouzckmk/GestureFlow/releases)):

```bash
sudo apt install ./gestureflow_1.0.0_amd64.deb
systemctl --user enable --now gestureflow.service
```

**Option B — from source:**

```bash
# Ubuntu / Pop!_OS
sudo apt install python3-gi python3-evdev pulseaudio-utils brightnessctl cargo
# Fedora:  sudo dnf install python3-gobject python3-evdev pulseaudio-utils brightnessctl cargo
# Arch:    sudo pacman -S python-gobject python-evdev pulseaudio-utils brightnessctl cargo

git clone https://github.com/ouzckmk/GestureFlow.git && cd GestureFlow
sudo usermod -aG input $USER   # then log out and back in
./install.sh
```

If `/dev/uinput` is not writable, install the bundled udev rule:

```bash
sudo install -m 644 data/99-gestureflow.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
```

Then open **GestureFlow** from your app menu (or run `gestureflow-gui`).

## Troubleshooting

```bash
gestureflow-daemon --diag                  # device, permissions, session checks
journalctl --user -u gestureflow -f        # live logs
```

If gestures interfere with your desktop's native ones, set
`"grab": false` in `~/.config/gestureflow/config.json` (passive mode)
and restart the service.

## Uninstall

```bash
./uninstall.sh           # keeps your configuration
./uninstall.sh --purge   # removes it too
```

## Development

```bash
cd rust-daemon && cargo test --release && cargo build --release
python3 -m unittest tests.test_recognizer -v
python3 tests/test_e2e.py    # synthetic-touchpad end-to-end test
```

## License

MIT
