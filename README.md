<p align="center">
  <img src="data/gestureflow.svg" alt="" width="112">
</p>

<h1 align="center">GestureFlow</h1>

<p align="center">Touchpad gestures for Linux: volume, brightness, windows and more.</p>

<p align="center">
  <a href="https://github.com/ouzckmk/GestureFlow/releases/latest"><img src="https://img.shields.io/github/v/release/ouzckmk/GestureFlow" alt="Latest release"></a>
  <a href="https://github.com/ouzckmk/GestureFlow/actions/workflows/ci.yml"><img src="https://github.com/ouzckmk/GestureFlow/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
</p>

<p align="center">
  <img src="docs/assets/settings-gestures.png" alt="GestureFlow settings: actions arranged around a touchpad map" width="640">
</p>

<details>
<summary>Demo and more screenshots</summary>

![A detected gesture lights up on the touchpad map, then its action is tuned](docs/assets/demo.webp)
![Detection tab](docs/assets/settings-detection.png)
![Service tab](docs/assets/settings-service.png)

</details>

## Features

- Swipes, pinches, taps and corner double-taps with 2–5 fingers
- Volume and brightness that follow your fingers
- Any gesture can run a shortcut, an app or a window action
- Shortcuts that match COSMIC, GNOME or KDE Plasma automatically
- Runs locally: no network requests, no telemetry, no keystroke logging

## Default gestures

| Gesture | Action |
|---|---|
| 3-finger swipe ←/→ | Next / previous app |
| 4-finger swipe ←/→ | Volume down / up |
| 4-finger swipe ↑/↓ | Brightness up / down |
| 5-finger swipe ←/→ | Previous / next workspace |
| 3/4-finger pinch | Brightness / volume |
| 3/4/5-finger tap | Overview / launcher / mute |
| Corner double-tap | Close / maximize / minimize window |

## Install

Download the package from the
[latest release](https://github.com/ouzckmk/GestureFlow/releases/latest), then:

```bash
# Ubuntu 24.04+, Debian 13+, Pop!_OS 24.04+
sudo apt install ./gestureflow_*_amd64.deb

# Fedora
sudo dnf install ./gestureflow-*.x86_64.rpm
```

Allow access to the touchpad and start the service:

```bash
sudo usermod -aG input $USER
systemctl --user enable --now gestureflow
```

Log out and back in, then open **GestureFlow** from your app menu.

For openSUSE, Arch, older distributions or building from source, see the
[guide](docs/GUIDE.md#other-ways-to-install).

## Help

- [Guide](docs/GUIDE.md): setup, permissions, troubleshooting,
  [uninstalling](docs/GUIDE.md#uninstall) and development
- [Report a bug](https://github.com/ouzckmk/GestureFlow/issues/new?template=bug_report.yml)

GestureFlow is in beta and is tested daily only on Pop!_OS (COSMIC) with an
ELAN touchpad. On anything else, a
[10-minute hardware test](docs/TESTING.md) helps a lot.

## License

[MIT](LICENSE)
