# GestureFlow guide

- [Other ways to install](#other-ways-to-install)
- [Upgrading](#upgrading)
- [Desktop shortcuts](#desktop-shortcuts)
- [Custom shortcuts and keyboard layouts](#custom-shortcuts-and-keyboard-layouts)
- [Permissions](#permissions)
- [Troubleshooting](#troubleshooting)
- [Uninstall](#uninstall)
- [Development](#development)

## Other ways to install

The `.deb` requires `libc6 >= 2.39` (Ubuntu 24.04+ or Debian 13+). On older
distributions, build from source.

**openSUSE:** download the `.rpm` from the
[latest release](https://github.com/ouzckmk/GestureFlow/releases/latest), then:

```bash
sudo zypper install ./gestureflow-*.x86_64.rpm
```

**Arch Linux:** GestureFlow is not in the AUR yet. Build it from the
repository's PKGBUILD:

```bash
git clone https://github.com/ouzckmk/GestureFlow.git
cd GestureFlow/packaging/aur && makepkg -si
```

After installing any of these packages, follow the `usermod` and `systemctl`
steps in the [README](../README.md#install).

**From source:** install the dependencies for your distribution:

```bash
# Ubuntu / Pop!_OS
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 pulseaudio-utils brightnessctl cargo
# Fedora
sudo dnf install python3-gobject gtk4 libadwaita pulseaudio-utils brightnessctl cargo
# Arch
sudo pacman -S python-gobject gtk4 libadwaita pulseaudio-utils brightnessctl cargo
```

Then run the installer. It adds the udev rule, loads the `uinput` module at
boot and starts the service. It may ask for your sudo password.

```bash
git clone https://github.com/ouzckmk/GestureFlow.git && cd GestureFlow
./install.sh
```

## Upgrading

When upgrading from an older version, especially on GNOME, refresh the
service once so that its old startup link is removed:

```bash
systemctl --user daemon-reload && systemctl --user reenable --now gestureflow
```

Upgrades from v1.4.3 or older keep the saved desktop. To use automatic
detection, pick **Automatic** under **Detection → Desktop Environment**.

## Desktop shortcuts

GestureFlow detects COSMIC, GNOME and KDE Plasma and sends that desktop's
default shortcuts. You can also choose one under **Detection → Desktop
Environment**. Other desktops get the COSMIC shortcuts, so assign your own
with the **Shortcut** action.

2-finger taps are unassigned by default because desktops use them for
right-click. You can assign them in the Gestures tab.

**i3, Sway, Hyprland and other window managers:** the service starts with
`graphical-session.target`. If your window manager does not start that
target, run this from its startup configuration:

```bash
systemctl --user start gestureflow.service
```

## Custom shortcuts and keyboard layouts

Use **Record** in the shortcut editor. It saves the physical key you press,
so the shortcut works on Turkish Q/F and other layouts even if the saved name
looks different. On Turkish Q, for example, `ş` is saved as `semicolon`.

If you type a shortcut instead, use the key's US QWERTY name. Shortcuts are
sent as US QWERTY physical key positions and are not translated through the
active XKB keyboard layout.

## Permissions

GestureFlow makes no network requests, has no telemetry and never logs
keystrokes. It needs:

- **the `input` group**, to read finger positions from the touchpad
- **write access to `/dev/uinput`**, to create the virtual touchpad and
  keyboard it sends events through

By default it takes exclusive control of the touchpad and passes normal
movement on. To avoid that, turn off **Exclusive Touchpad Grab** in the
Detection tab. Your desktop's own gestures then work at the same time.

## Troubleshooting

**Gestures do nothing:** open the Service tab, which checks access to the
touchpad and `uinput`. If `/dev/uinput` is not writable, log out and back in,
then check it with `ls -l /dev/uinput`. Live logs:

```bash
journalctl --user -u gestureflow -f
```

**Gestures clash with your desktop's own:** turn **Exclusive Touchpad Grab**
on, so that only GestureFlow sees them, or unassign the gesture in the
Gestures tab.

**The pointer or scrolling misbehaves:** turn **Exclusive Touchpad Grab** off.

## Uninstall

**Package:** stop the service, then remove the package:

```bash
systemctl --user disable --now gestureflow
sudo apt remove gestureflow       # Debian / Ubuntu / Pop!_OS
# Fedora:   sudo dnf remove gestureflow
# openSUSE: sudo zypper remove gestureflow
# Arch:     sudo pacman -R gestureflow
rm -r ~/.config/gestureflow       # optional: delete your settings
```

**From source:** run this in the repository folder. It also removes the udev
rule and `uinput` autoload file, and may ask for your sudo password:

```bash
./uninstall.sh           # keeps your settings
./uninstall.sh --purge   # deletes them too
```

Both leave your user in the `input` group, because other apps may need it. To
leave the group, run `sudo gpasswd -d $USER input`, then log out and back in.

## Development

```bash
(cd rust-daemon && cargo test --release && cargo build --release)
python3 -m unittest tests.test_config_models tests.test_gui_imports tests.test_systemd_units -v
dbus-run-session -- xvfb-run -a python3 -m unittest tests.test_gui_window -v   # needs xvfb
python3 tests/test_e2e.py    # synthetic-touchpad end-to-end test
```
