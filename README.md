<p align="center">
  <img src="data/gestureflow.svg" alt="GestureFlow logo" width="72">
</p>

<h1 align="center">GestureFlow</h1>

<p align="center">Simple touchpad gestures for Linux — volume, brightness, windows and more.</p>

<p align="center">
  <a href="https://github.com/ouzckmk/GestureFlow/actions/workflows/ci.yml"><img src="https://github.com/ouzckmk/GestureFlow/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/ouzckmk/GestureFlow/releases/latest"><img src="https://img.shields.io/github/v/release/ouzckmk/GestureFlow" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="License: MIT"></a>
</p>

> **Beta:** Developed and tested on Pop!_OS 26.04 (COSMIC) with an ELAN
> touchpad. Reports from other distros/desktops/touchpads are welcome
> (please include `libinput list-devices`).

![Gestures tab](docs/assets/settings-gestures.png)

<details>
<summary>Watch 10-second demo</summary>

![10-second demo: a detected gesture lights up on the touchpad map, then an action is tuned, followed by the Detection and Service tabs](docs/assets/demo.webp)

</details>

<details>
<summary>More screenshots</summary>

![Detection Mode tab](docs/assets/settings-detection.png)

![Service Status tab](docs/assets/settings-service.png)

</details>

## Features

- Swipes, pinches, taps and corner double-taps with 2–5 fingers —
  every action can be reassigned
- Volume and brightness follow your fingers smoothly; swipe back
  mid-gesture to reverse without lifting
- Precise stepping for app/workspace switching, adjustable per gesture
- Touchpad map that shows each gesture you make as it is detected
- Undo for gesture and detection changes, plus profile import, export and reset
- Response presets (Very Fast / Normal / Slow)
- Window and workspace shortcuts match your desktop (COSMIC, GNOME or
  KDE Plasma), detected automatically
- Lightweight Rust daemon (~5 MB RAM) with a compact GTK4/Libadwaita
  settings app; changes apply instantly

## Default gestures

| Gesture | Action |
|---|---|
| 3-finger swipe ←/→ | Next / previous app |
| 4-finger swipe ←/→ | Volume down / up |
| 4-finger swipe ↑/↓ | Brightness up / down |
| 5-finger swipe ←/→ | Previous / next workspace |
| 3/4-finger pinch | Brightness / volume |
| 3–5 finger tap | Overview / launcher / mute |
| Corner double-tap | Close / maximize / minimize window |

Note: 2-finger taps (`tap_2`) are unbound by default (`none`), so they do
not conflict with the desktop's right-click behavior out of the box; you
can assign `tap_2` in the Gestures tab if you want it. Passive mode can
be toggled directly in the Detection tab (**Exclusive Touchpad Grab**
off) if gestures conflict with native desktop gestures.

### Custom shortcut keyboard layouts

Shortcut actions emit Linux evdev key codes using **US QWERTY physical
key positions**; they are not translated from characters through the
active XKB keyboard layout. **Record** in the shortcut editor takes care
of this: it saves the physical key you press, so the shortcut works on
Turkish Q/F and other layouts even if the saved name looks different
(on Turkish Q, for example, `ş` is saved as `semicolon`). If you type a
shortcut instead, use the US QWERTY name of the key.

## Install

**Debian / Ubuntu / Pop!_OS (.deb):** the binary package requires
`libc6 >= 2.39` (Ubuntu 24.04+ or Debian 13+). Older distributions can
build GestureFlow from source. Download the `.deb` from the
[latest release](https://github.com/ouzckmk/GestureFlow/releases/latest), then:

```bash
sudo apt install ./gestureflow_*_amd64.deb
```

**Fedora / openSUSE (.rpm):** download the `.rpm` from the
[latest release](https://github.com/ouzckmk/GestureFlow/releases/latest), then:

```bash
sudo dnf install ./gestureflow-*.x86_64.rpm
# openSUSE: sudo zypper install ./gestureflow-*.x86_64.rpm
```

**Arch Linux:** GestureFlow is not yet available in the AUR, so it cannot
currently be installed with `yay` or `paru`. Build from the repository PKGBUILD:

```bash
git clone https://github.com/ouzckmk/GestureFlow.git
cd GestureFlow/packaging/aur && makepkg -si
```

**From source (any Linux distro):**

```bash
# Ubuntu / Pop!_OS
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 pulseaudio-utils brightnessctl cargo
# Fedora:  sudo dnf install python3-gobject gtk4 libadwaita pulseaudio-utils brightnessctl cargo
# Arch:    sudo pacman -S python-gobject gtk4 libadwaita pulseaudio-utils brightnessctl cargo

git clone https://github.com/ouzckmk/GestureFlow.git && cd GestureFlow
./install.sh
```

After a package install:

```bash
sudo usermod -aG input $USER
systemctl --user enable --now gestureflow
# then log out and back in
```

GestureFlow detects COSMIC, GNOME and KDE Plasma and sends that desktop's
default shortcuts. To choose one yourself, use **Detection → Desktop
Environment**. On other desktops it falls back to the COSMIC shortcuts, so
assign your own with the **Shortcut** action. If you upgraded from v1.4.3
or older, your saved setting is kept: pick **Automatic** there once.

Upgrading from an older version (especially on GNOME)? Refresh the user
unit and its enablement links so the stale `default.target.wants` symlink
is removed:

```bash
systemctl --user daemon-reload && systemctl --user reenable --now gestureflow
```

`./install.sh` installs the bundled udev rule from
`data/99-gestureflow.rules`, configures the `uinput` module to load at
boot, reloads udev and restarts the service automatically (it may ask
for your sudo password). Then open **GestureFlow** from your app menu
(or run `gestureflow-gui`). If `/dev/uinput` is still not writable, log
out and back in (or rerun `./install.sh`) and check `ls -l /dev/uinput`.

> **Standalone window managers (i3, Sway, Hyprland, etc.):** the service is
> bound to `graphical-session.target`. If your window manager does not start
> that target, start GestureFlow directly from your session startup (for
> example `systemctl --user start gestureflow.service`) so it runs with the
> session.

## Security & Permissions

GestureFlow runs **100% locally — no network requests, no telemetry,
and it never logs keystrokes** (the daemon only talks to the local
session D-Bus, PipeWire/PulseAudio and sysfs). It needs the `input`
group (to read raw evdev multitouch events) and write access to
`/dev/uinput` (to create the virtual touchpad/keyboard it forwards
events through). If you prefer not to grab the device, turn off
**Exclusive Touchpad Grab** in the Detection tab (or set `"grab": false`
in the config) for passive mode — the desktop's native gestures then
apply too.

## Compatibility & Status

GestureFlow is tested on **Pop!_OS 26.04 / COSMIC with an ELAN touchpad**
only. Other distros, desktop environments (GNOME/KDE presets are
provided but less tested) and touchpad models (Synaptics, Alps, Apple
Magic Trackpad, ...) are expected to mostly work, but may have rough
edges — please file a [bug report](https://github.com/ouzckmk/GestureFlow/issues/new?template=bug_report.yml)
with your `libinput list-devices` output if something behaves differently.

Tried it on another desktop or touchpad? The
[10-minute hardware test](docs/TESTING.md) shows what to check, and a
[compatibility report](https://github.com/ouzckmk/GestureFlow/issues/new?template=compatibility_report.yml)
helps even when everything works.

## Troubleshooting

```bash
journalctl --user -u gestureflow -f        # live logs
```

If gestures interfere with your desktop's native ones, turn off
**Exclusive Touchpad Grab** in the Detection tab (passive mode; it
applies immediately via a daemon reload, no restart needed).

## Uninstall

**Installed from a package:** stop the service first, then remove the
package:

```bash
systemctl --user disable --now gestureflow
sudo apt remove gestureflow       # Debian / Ubuntu / Pop!_OS
# Fedora:   sudo dnf remove gestureflow
# openSUSE: sudo zypper remove gestureflow
# Arch:     sudo pacman -R gestureflow
rm -r ~/.config/gestureflow       # optional: delete your settings
```

**Installed from source:** run this in the repository folder. It also
removes the udev rule and `uinput` autoload file that `install.sh` added
(it may ask for your sudo password):

```bash
./uninstall.sh           # keeps your configuration
./uninstall.sh --purge   # removes it too
```

Both leave your user in the `input` group, because other apps may need
it. To leave the group, run `sudo gpasswd -d $USER input`, then log out
and back in.

## Development

```bash
(cd rust-daemon && cargo test --release && cargo build --release)
python3 -m unittest tests.test_config_models tests.test_gui_imports tests.test_systemd_units -v
dbus-run-session -- xvfb-run -a python3 -m unittest tests.test_gui_window -v   # needs xvfb
python3 tests/test_e2e.py    # synthetic-touchpad end-to-end test
```

## License

MIT
