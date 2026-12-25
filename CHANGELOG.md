# Changelog

All notable changes to GestureFlow are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed

- New, simpler app icon that stays readable at small sizes and on dark
  backgrounds.
- Shorter README. Setup details, troubleshooting and uninstalling moved to
  `docs/GUIDE.md`.

## [1.5.1] - 2026-12-25

### Changed

- The daemon no longer wakes up 40 times per second while idle, which
  saves battery. Changes made in the settings app still apply at once;
  manual edits to the config file are picked up within 2 seconds.

### Fixed

- GNOME: brightness gestures work again on GNOME 49 and newer, which
  removed the interface GestureFlow used.
- GNOME: volume, brightness and mute gestures show the desktop's own
  on-screen indicator.

## [1.5.0] - 2026-12-25

### Added

- **Automatic** desktop preset, now the default: the daemon detects
  COSMIC, GNOME or KDE Plasma and sends that desktop's shortcuts. The
  detected desktop is in the service log and in D-Bus `GetStatus`.
- Hardware test guide and a compatibility report form.
- Undo (Ctrl+Z) for gesture and detection changes, and Reset to Defaults.
- The Service tab checks touchpad and `uinput` access, offers the command
  that fixes each problem, and has a Start at Login switch.
- Detection thresholds can be edited under Detection → Advanced.
- The touchpad map plays a gesture when you point at its card or make it.
- Keyboard shortcuts for the settings app, and an About window with
  details to paste into bug reports.

### Changed

- Settings app: the action menu is grouped and has icons, cards name the
  chosen app, shortcut or workspace, and the editor only shows settings
  that affect the gesture. Repeat and trigger mode are now one choice.
- Choosing Next app or Previous app starts in step-by-step mode, so the
  switcher no longer runs past the window you want.

### Fixed

- Recording a shortcut saves the physical key, so it replays correctly on
  Turkish and other non-US keyboard layouts, and Page Up, Page Down and
  shifted number keys can be recorded.
- The list view for narrow windows now appears; the window could not be
  made small enough to reach it.
- The selected tab is visible in the dark theme.
- A failed save no longer leaves unsaved values on screen.
- The setup warning no longer appears when the touchpad already works, and
  a missing `uinput` module is now reported.
- KDE Plasma: minimize window, workspace overview and go-to-workspace
  now use Plasma's default shortcuts.
- `./uninstall.sh` also removes the udev rule and `uinput` autoload file
  that `./install.sh` added. The README covers removing the packages.

### Upgrade note

- Existing settings keep their saved desktop. To use detection, pick
  **Automatic** under Detection → Desktop Environment.

## [1.4.3] - 2026-12-24

### Added

- The Gestures tab shows the last detected gesture live, with shortcuts
  to test or tune it.
- The Service tab has Restart and Copy Logs buttons.

### Changed

- Redesigned settings app: gestures are laid out on a touchpad map, with
  a list view for narrow windows.
- `./install.sh` now installs the udev rule and loads the `uinput` module
  at boot; the `.deb` and `.rpm` packages also load it at boot.

### Fixed

- With Exclusive Touchpad Grab on, taps with 3 or more fingers that
  trigger an action are no longer also delivered to the desktop, where
  they could cause an extra middle or right click.
- A mouse button released during a gesture is now released on the desktop
  too, instead of staying held after the gesture ends.

## [1.4.2] - 2026-12-22

### Fixed

- The systemd user unit is now wanted by `graphical-session.target`
  without pulling that target in from `default.target`, avoiding the
  reported GNOME/GDM login loop.

### Upgrade note

- If upgrading from v1.4.1, run
  `systemctl --user daemon-reload && systemctl --user reenable --now gestureflow`
  to remove the old `default.target.wants` link.

## [1.4.1] - 2026-12-09

### Known issue

- The systemd user unit shipped in v1.4.1 can start
  `graphical-session.target` too early during GDM login and cause a login
  loop. After upgrading, run
  `systemctl --user daemon-reload && systemctl --user reenable --now gestureflow`.

### Added

- First-run setup/health banner: warns about missing `input` group
  membership (with copyable fix command), non-writable `/dev/uinput`,
  or a stopped service (with a one-click async Start Service button).
- **Exclusive Touchpad Grab** toggle in the Detection tab: turn it off
  for passive mode; the daemon restarts its device session live on
  reload when the grab setting changes, no service restart required.
- Live **Last Gesture** readout: the daemon tracks the most recent
  dispatched gesture (`last_gesture` in D-Bus `GetStatus`) and the
  Service tab shows it human-readable (e.g. “4F Swipe Right → Volume
  Up”) for live gesture testing.
- Native GNOME and KDE Plasma D-Bus brightness backends ahead of the
  `brightnessctl`/sysfs fallbacks, each with proxy caching and backoff.

### Changed

- Safer default for `tap_2`: now unbound (`none`) so 2-finger taps do
  not conflict with desktop right-click out of the box; existing user
  configs keep their saved `tap_2` binding unchanged.
- Profile import is safer: a missing `bindings` key keeps the current
  defaults (explicit `{}` still clears), non-object profile roots are
  rejected, and binding changes/command actions require explicit
  confirmation before anything is applied.

### Fixed

- Action changes no longer carry the previous action’s repeat/gain/step
  settings into the new binding (in both the quick-select and editor
  paths), and `window_close` fires at most once per physical gesture —
  one swipe can no longer close multiple windows.
- `TestGesture` now shares the physical path’s gating rules
  (enabled/repeat/`once`/`step`/`repeat_ms`) with isolated state,
  reports success only when an action was actually accepted and
  dispatched, and the GUI distinguishes daemon rejection from
  connection failure and asks before side-effecting tests.
- Tap-triggered app switching releases Alt/Shift within the same
  dispatch; disabling gestures, changing bindings mid-gesture, or
  disconnecting the device cancels the active gesture immediately and
  stale queued events are generation-gated out, so keys never stick.
- One-shot volume/brightness (tap or `once` mode) now performs the
  discrete step action instead of computing a zero delta.
- Device hangup detection now triggers on any single error flag
  (`intersects`), `SYN_DROPPED` resyncs cleanly, stale device info is
  cleared from status on disconnect, and corrupt config reloads keep
  the last valid in-memory configuration instead of resetting to
  defaults.
- GTK4 polish: capture dialog heading, clipboard and async subprocess
  fixes, and KDE brightness uses the native OSD.

## [1.4.0] - 2026-12-09

### Added

- First-run setup/health banner: warns about missing `input` group
  membership (with copyable fix command), non-writable `/dev/uinput`,
  or a stopped service (with a one-click async Start Service button).
- **Exclusive Touchpad Grab** toggle in the Detection tab: turn it off
  for passive mode; the daemon now restarts its device session live on
  reload when the grab setting changes, no service restart required.
- Live **Last Gesture** readout: the daemon tracks the most recent
  dispatched gesture (`last_gesture` in D-Bus `GetStatus`) and the
  Service tab shows it human-readable (e.g. “4F Swipe Right → Volume
  Up”) for live gesture testing.
- Native GNOME and KDE Plasma D-Bus brightness backends
  (`org.gnome.SettingsDaemon.Power.Screen` and
  `org.kde.Solid.PowerManagement.Actions.BrightnessControl`) ahead of
  the `brightnessctl`/sysfs fallbacks, each with its own proxy
  caching and 30 s backoff.

### Changed

- Safer default for `tap_2`: now unbound (`none`) so 2-finger taps do
  not conflict with desktop right-click out of the box; existing user
  configs keep their saved `tap_2` binding unchanged.

### Fixed

- GTK4 clipboard call (`Gdk.Clipboard.set`), clean async service start
  via `Gio.Subprocess`, and KDE brightness now uses `setBrightness`
  so Plasma shows its native OSD.

## [1.3.0] - 2026-12-09

### Added

- GUI modernized to a compact, fixed-size (640×580) GTK4 + Libadwaita
  (`Adw 1`) design with zero custom CSS: `Adw.ViewSwitcher` header with
  Gestures/Detection/Service tabs, toast notifications instead of a
  status bar, per-gesture test buttons, and refreshed screenshots.

### Changed

- Header bar polish: the “Enabled” label next to the master switch was
  removed (tooltip: “Enable or disable gestures”) so the centered view
  switcher has more room.
- Packaging dependencies updated to GTK4/Libadwaita across `.deb`,
  `.rpm` (nfpm) and Arch `PKGBUILD`.

### Fixed

- Import/Export Profile dialogs use GTK4 `Gtk.ResponseType.ACCEPT` and
  `GFile.get_path()`, and hold a reference to the native file dialog so
  it cannot be garbage-collected prematurely.
- Shortcut Capture window holds a reference against premature GC, and
  its prompt now lives centered in the window body under a short
  “Capture Shortcut” header title.
- Single-instance activation reuses the existing window
  (`active_window`) instead of creating a new one on every activate.
- Removed deprecated `Widget.show()` call in the GTK4 app picker.
- Includes the v1.2.1 fixes: GUI `NameError` imports, non-COSMIC
  `brightnessctl`/sysfs fallback with backoff, mono audio parsing,
  cross-device corner normalization and `tap_1` fix, shortcut parsing,
  `dispatched` counter, English localization cleanup, and CI `ruff`.

## [1.2.1] - 2026-12-09

### Fixed

- GUI `NameError` fixes from the modular refactor: `Gio` import in the
  Service Status tab, `os` import in the action editor validation, and
  `_service_reason` import in the Detection Mode tab.
- Non-COSMIC brightness fallback chain completed: COSMIC D-Bus →
  `brightnessctl` → sysfs for both reading and writing, with a 30 s
  backoff so non-COSMIC desktops skip repeated failing D-Bus lookups.
- Mono audio sink volume parsing (`mono:` channel, Bluetooth HFP/HSP).
- Cross-device corner normalization using actual touchpad dimensions,
  and the bogus 1-finger `tap_1` event on pending-corner timeout.
- Shortcut capture retains `Shift` in multi-modifier combos and writes
  `plus`/`minus` words; shortcut tokenization (Rust and GUI) now handles
  trailing `+`/`-` keys including spaced forms like `Ctrl + -`.
- “Test selected gesture” button now tests the currently selected
  gesture (row interactions and finger/corner segments update it, with
  a tooltip showing the key), enable/disable reloads the daemon
  immediately, and the double-counted `dispatched` status counter is
  fixed.
- Leftover Turkish UI strings translated to English; distro-agnostic
  systemd/desktop descriptions and removal of ineffective `Nice=-5`.

### Changed

- CI now runs `ruff check` on the Python GUI/tests with zero warnings.
- Arch `PKGBUILD` bumped for the v1.2.1 source tarball; dead
  `edge_px`/`exact_finger_count` config fields removed from defaults
  (still safely ignored in existing user configs).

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
