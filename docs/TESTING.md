# Hardware test (about 10 minutes)

GestureFlow has only been used daily on Pop!_OS / COSMIC with an ELAN
touchpad. This checklist is for trying it on another desktop or touchpad.
Results are useful even when everything works.

Most wanted: **GNOME**, **KDE Plasma**, and any **non-ELAN touchpad**
(Synaptics, Alps, Apple Magic Trackpad, ...).

## Before you start

- Install GestureFlow as described in the [README](../README.md#install),
  then log out and back in.
- Keep a USB mouse or the keyboard at hand. To turn GestureFlow off at any
  time, run `systemctl --user stop gestureflow`; the touchpad goes back to
  normal at once.
- Reset to default gestures if you have changed them.

## Checklist

**Setup**

- [ ] After logging in, the desktop loads normally and
      `systemctl --user status gestureflow` says `active (running)`.
- [ ] `journalctl --user -u gestureflow | grep desktop:` names your desktop.
- [ ] The settings app opens and shows no setup warning.

**Normal touchpad use**

- [ ] Pointer, click, tap-to-click, right-click and drag work as before.
- [ ] Two-finger scrolling works as before.

**Gestures**

- [ ] 3-finger swipe ←/→ switches apps.
- [ ] 4-finger swipe ←/→ changes volume, and reverses when you swipe back.
- [ ] 4-finger swipe ↑/↓ changes brightness.
- [ ] Volume and brightness show the desktop's on-screen indicator.
- [ ] 5-finger swipe ←/→ switches workspace (open two workspaces first).
- [ ] 3-finger tap opens the overview, 4-finger tap the launcher, 5-finger
      tap mutes.
- [ ] Corner double-tap: top-right maximizes, bottom-left minimizes,
      top-left closes the window (use an empty one).
- [ ] Nothing happens twice, such as a GestureFlow action together with a
      native desktop gesture.

**Robustness**

- [ ] Gestures still work after suspend and resume.
- [ ] Gestures still work after logging out and in again.
- [ ] After [uninstalling](../README.md#uninstall), the touchpad works
      normally.

## Report the result

Open a [compatibility report](https://github.com/ouzckmk/GestureFlow/issues/new?template=compatibility_report.yml)
and list the items that failed. Please include the touchpad section of
`sudo libinput list-devices`.
