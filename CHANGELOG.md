# Changelog

All notable changes to GestureFlow are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [1.2.0] - 2026-12-08

### Added

- Multi-distro Linux packaging: Fedora/openSUSE `.rpm` packages built
  with nfpm (`packaging/nfpm.yaml`, `scripts/build-rpm.sh`) and an Arch
  Linux `PKGBUILD` under `packaging/aur/`. Tagged releases now attach
  both `.deb` and `.rpm` artifacts with an updated `SHA256SUMS.txt`.
- Automated package-install smoke tests in CI and the release workflow:
  `.deb` installs are verified in a clean Ubuntu 24.04 container and
  `.rpm` installs in a clean Fedora container before publishing.

### Changed

- The systemd user service description is now distro-agnostic
  (`GestureFlow touchpad gesture daemon`).

### Removed

- The deprecated Python fallback daemon and its separate systemd unit
  were removed; the Rust daemon is now the only implementation for
  gesture recognition and execution. The lightweight GTK3 configurator
  remains unchanged in behavior.

### Fixed

- Debian package dependency fix: clean Ubuntu installs now pull
  `gir1.2-gtk-3.0` so the GTK3 configurator imports correctly.

## [1.1.0] - 2026-12-08

### Added

- Cross-device portability: touchpad auto-detection (touchscreens
  rejected via `INPUT_PROP_DIRECT`), mirrored virtual-device input
  properties, and hardware-calibrated coordinate normalization
  (non-zero axis minimums, units-per-mm resolution scaling with
  range fallback) in both the Rust daemon and the Python fallback.
- Suspend/resume and hotplug recovery in the Rust daemon: fatal device
  errors release the virtual device and re-scan instead of stalling.
- Desktop presets (COSMIC / GNOME / KDE Plasma) for
  window/workspace shortcut combinations.
- Brightness fallback chain beyond COSMIC D-Bus:
  `brightnessctl` → systemd-logind → sysfs.
- Corner double-taps (any finger count) with per-corner actions, and
  per-gesture trigger modes (Continuous / Step-by-step / Once).
- Detection presets (Very Fast / Normal / Slow).

### Changed

- Full English localization of the GUI, installer scripts, desktop
  entry, systemd units and documentation.
- Modularized the GUI into a `gestureflow/gui/` package and the Rust
  actions into focused submodules (behavior-preserving refactor).
- CI: Rust job now gates on `cargo fmt --check`, `cargo check`,
  tests and clippy with `-D warnings` (with build caching);
  Python job byte-compiles all sources before running tests.
- Added an automated release workflow (`.deb` + `SHA256SUMS.txt`
  attached to tagged GitHub Releases).

## [1.0.0] - 2026-12-07

### Added

- Rust gesture daemon (~5 MB RSS): evdev grab with virtual-touchpad
  forwarding so bound gestures suppress native desktop handling while
  pointer/scroll keep working.
- Gesture recognizer: 2–5 finger swipes (any direction, reversible
  mid-gesture), pinches, taps with peak-finger-count detection, and
  poll-based finalization for devices that go silent after a lift.
- Smooth continuous volume/brightness scrubbing at full hardware
  precision (raw PipeWire volume, D-Bus brightness), rubber-band
  overshoot compression and flick inertia.
- GTK3 configurator (plain system theme): per-direction action
  assignment, direction reversal, detection presets, fine tuning
  (gain / repeat interval / trigger modes) with inline validation
  reasons, searchable app picker, profile import/export, and a
  Service Status page that explains failures.
- Python fallback daemon with the same semantics (used when Cargo is
  unavailable at install time or the Rust binary cannot run).
- Debian packaging (`scripts/build-deb.sh`), udev rule, systemd user
  service, and GitHub Actions CI.
