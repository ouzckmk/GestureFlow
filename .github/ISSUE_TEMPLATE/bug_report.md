---
name: Bug report
about: Report a problem with gestures, detection, or installation
title: "[Bug] "
labels: bug
---

## Summary

What happened, and what did you expect instead?

## Environment

- Distro / version:
- Desktop environment (COSMIC, GNOME, KDE Plasma, ...):
- Session type (Wayland / X11):
- Touchpad model: paste the relevant section of `libinput list-devices`
- Input group membership (`id` output):
- `/dev/uinput` writable? (`ls -l /dev/uinput`)

## Logs

Paste the output of:

```
journalctl --user -u gestureflow -n 50
```

## Steps to reproduce

1.
2.
3.
