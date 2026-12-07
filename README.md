# GestureFlow

Low-latency Linux touchpad gesture daemon with a GTK3 configurator:
2–5 finger swipes, pinches, taps and corner double-taps mapped to volume,
brightness, window/workspace switching, commands, shortcuts and app launches.

> **Beta / hardware note:** GestureFlow was developed and tested on
> Pop!_OS 26.04 (COSMIC) with an ELAN I2C touchpad. It aims to work on any
> Linux desktop and any MT-protocol-B touchpad (device sizes and resolution
> are read from the hardware), but testing on other distros, desktops and
> touchpad models is very welcome — please open an issue with your
> `libinput list-devices` output if something behaves differently.

## Features

- **Gestures:** 2/3/4/5-finger swipes (left/right/up/down), pinches
  (in/out), taps, and **corner double-taps** (four corners, any finger count)
- **Direction reversal without lifting** — swipe back mid-gesture and the
  opposite action takes over from the current value
- **Smooth continuous control** for volume/brightness: the value follows
  finger travel at full hardware precision, with rubber-band overshoot
  compression and flick inertia on release
- **Trigger modes** per gesture: Continuous, Step-by-step (adjustable step
  distance), or Once per gesture — for precise app/workspace switching
- **Detection presets:** Very Fast / Normal / Slow response profiles
- **Presets for actions:** volume, brightness, app switching (Alt+Tab),
  workspace switching, window close/maximize/minimize, media keys,
  launching apps, running commands, arbitrary shortcuts
- **Desktop presets** (COSMIC / GNOME / KDE Plasma) for
  window/workspace shortcut combinations
- **Low overhead:** the Rust daemon idles blocked in `poll()` (≈5 MB RSS,
  0% CPU); the GTK configurator only runs on demand. Settings hot-reload —
  no service restart needed.
- **No sudo at runtime:** evdev grab + a virtual touchpad let bound
  gestures suppress the desktop's native handling (e.g. COSMIC's 4-finger
  workspace swipe) while pointer movement, tapping and two-finger scroll
  keep working through the virtual device.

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
