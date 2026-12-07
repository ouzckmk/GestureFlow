# GestureFlow

Simple touchpad gestures for Linux. Swipe, pinch and tap your way to
volume, brightness, windows and more — with a small Rust daemon and a
simple settings app.

> **Beta / hardware note:** Developed and tested on Pop!_OS 26.04 (COSMIC)
> with an ELAN touchpad. It is built to work on any Linux desktop and
> MT-protocol-B touchpad — reports from other setups are very welcome
> (please include `libinput list-devices` output).

## Features

- Swipes, pinches, taps and corner double-taps with 2–5 fingers —
  every action can be reassigned
- Volume and brightness follow your fingers smoothly; swipe back
  mid-gesture to reverse without lifting
- Precise stepping for app/workspace switching, adjustable per gesture
- Response presets (Very Fast / Normal / Slow) and desktop presets
  (COSMIC / GNOME / KDE Plasma)
- Lightweight: ~5 MB RAM at idle, settings apply instantly

## Default gestures

| Gesture | Action |
|---|---|
| 3-finger swipe ←/→ | Previous / next app (step mode, ~8 mm per app) |
| 4-finger swipe ←/→ | Volume down / up (continuous) |
| 4-finger swipe ↑/↓ | Brightness up / down (continuous) |
| 5-finger swipe ←/→ | Previous / next workspace |
| 5-finger swipe ↑ | Workspace overview |
| 3-finger pinch out/in | Brightness up / down |
| 4-finger pinch out/in | Volume up / down |
| 2-finger tap | Play / pause |
| 3-finger tap | Workspace overview |
| 4-finger tap | App launcher (Super) |
| 5-finger tap | Mute toggle |
| Double-tap top-left corner | Close window |
| Double-tap top-right corner | Maximize window |
| Double-tap bottom-left corner | Minimize window |

Every cell can be reassigned from the GUI (including direction swaps and
per-gesture fine tuning: gain, repeat interval, trigger mode).

## Architecture

```
touchpad (evdev, grabbed)
   │
   ▼
Rust daemon ── recognizer (slot tracking, swipe/pinch/tap/corner logic)
   │                │
   │                ├─ bound gestures: frames suppressed, actions dispatched
   │                └─ everything else: forwarded to a virtual touchpad
   │                    (mirrored capabilities + input properties)
   ▼
actions: COSMIC D-Bus (volume/brightness) → fallbacks
         (brightnessctl → logind → sysfs), uinput keyboard for shortcuts,
         gtk-launch for apps, direct exec for commands
   ▲
GTK3 configurator ◄── D-Bus (io.github.GestureFlow.Daemon) ──┘
```

- `rust-daemon/` — the daemon (recognizer, actions, evdev loop, zbus API).
- `gestureflow/` — GTK3 configurator plus the Python fallback daemon
  (used automatically when Cargo is unavailable at install time).
- Config lives in `~/.config/gestureflow/config.json` (hot-reloaded via
  file watch + D-Bus `Reload`).

## Dependencies

One-line installs:

```bash
# Ubuntu / Pop!_OS
sudo apt install python3-gi python3-evdev pulseaudio-utils brightnessctl cargo

# Fedora
sudo dnf install python3-gobject python3-evdev pulseaudio-utils brightnessctl cargo

# Arch Linux
sudo pacman -S python-gobject python-evdev pulseaudio-utils brightnessctl cargo
```

## Installation

```bash
git clone https://github.com/<you>/GestureFlow.git
cd GestureFlow
./install.sh
```

`install.sh` builds the Rust daemon (or falls back to the Python daemon),
creates `~/.config/gestureflow/config.json` if missing, installs a
`systemd --user` service, a desktop entry and launchers, and checks the
permissions below. Your existing Touchégg config is backed up, never modified.

### Permissions (udev / groups)

GestureFlow needs to read raw touchpad events and write to `/dev/uinput`:

```bash
sudo usermod -aG input $USER   # then log out and back in
```

If `/dev/uinput` is not writable by your user, install the bundled rule:

```bash
sudo install -m 644 data/99-gestureflow.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
```

## Usage

- Open **GestureFlow** from your app menu (or run `gestureflow-gui`).
- **Gestures** tab: pick a finger count (or **Corners**), assign an action
  to each direction inline; use the reversal button to mirror directions.
- **Detection Mode** tab: choose Very Fast / Normal / Slow response, and
  your desktop preset (COSMIC / GNOME / KDE Plasma) for window shortcuts.
- **Service Status** tab: live daemon state, device, latency and counters —
  including the *reason* when something is wrong.
- Corner gestures: double-tap a corner quickly (within 350 ms). A single
  corner tap falls back to that finger count's normal tap assignment.
- Profiles can be exported/imported as JSON from the Detection Mode tab.

## Troubleshooting

```bash
gestureflow-daemon --diag                      # device, permissions, session checks
systemctl --user status gestureflow            # service state
journalctl --user -u gestureflow -f            # live logs
```

- **Pointer frozen after gestures:** the daemon forwards through a virtual
  touchpad; make sure no second instance is running
  (`pgrep -af gestureflow-daemon`) and check the journal for errors.
- **Native desktop gesture still interfering:** set `"grab": false` in
  `~/.config/gestureflow/config.json` (passive mode; the desktop's own
  gestures then also apply — see README notes in config/default.json),
  then `systemctl --user restart gestureflow`.
- **Volume/brightness not responding:** check the Service Status tab — it
  prints the concrete reason (service down, device not found, ...).
- **App not launching:** the action stores a desktop-file id; pick the app
  in the editor's searchable picker rather than typing a binary name.

## Uninstall

```bash
./uninstall.sh           # keeps your configuration
./uninstall.sh --purge   # also removes ~/.config/gestureflow
```

## Development

```bash
python3 -m unittest tests.test_recognizer -v   # Python recognizer tests
cd rust-daemon && cargo test --release          # Rust recognizer tests
cargo clippy --release -- -D warnings           # lint
python3 tests/test_e2e.py                       # synthetic-touchpad end-to-end (restores volume/brightness)
```

## License

MIT — see [LICENSE](LICENSE).
