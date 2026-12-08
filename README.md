# GestureFlow

[![CI](https://github.com/ouzckmk/GestureFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/ouzckmk/GestureFlow/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/ouzckmk/GestureFlow)](https://github.com/ouzckmk/GestureFlow/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Simple touchpad gestures for Linux — volume, brightness, windows and more.

> **Beta:** Developed and tested on Pop!_OS 26.04 (COSMIC) with an ELAN
> touchpad. Reports from other distros/desktops/touchpads are welcome
> (please include `libinput list-devices`).

## Screenshots

![Gestures tab](docs/assets/settings-gestures.png)

![Detection Mode tab](docs/assets/settings-detection.png)

![Switching finger counts and corners](docs/assets/demo.gif)

<details>
<summary>More screenshots</summary>

![Corners tab](docs/assets/settings-corners.png)

![Service Status tab](docs/assets/settings-service.png)

</details>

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

**Option A — .deb package:** download the `.deb` from the
[latest release](https://github.com/ouzckmk/GestureFlow/releases/latest), then:

```bash
sudo apt install ./gestureflow_*_amd64.deb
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

## Security & Permissions

GestureFlow runs **100% locally — no network requests, no telemetry,
and it never logs keystrokes** (the daemon only talks to the local
session D-Bus, PipeWire/PulseAudio and sysfs). It needs the `input`
group (to read raw evdev multitouch events) and write access to
`/dev/uinput` (to create the virtual touchpad/keyboard it forwards
events through). If you prefer not to grab the device, set
`"grab": false` in the config for passive mode — the desktop's native
gestures then apply too.

## Compatibility & Status

`v1.0.0` is tested on **Pop!_OS 26.04 / COSMIC with an ELAN touchpad**
only. Other distros, desktop environments (GNOME/KDE presets are
provided but less tested) and touchpad models (Synaptics, Alps, Apple
Magic Trackpad, ...) are expected to mostly work, but may have rough
edges — please file a [bug report](.github/ISSUE_TEMPLATE/bug_report.yml)
with your `libinput list-devices` output if something behaves differently.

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
