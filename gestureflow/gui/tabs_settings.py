"""Detection tab: response speed, desktop shortcuts and touchpad grab."""

import copy

from gi.repository import Adw, GLib, Gtk

from .common import PRESETS, combo_row

SPIN_SAVE_DELAY_MS = 700
DESKTOP_VALUES = ["auto", "cosmic", "gnome", "kde"]
DESKTOP_LABELS = ["Automatic", "COSMIC", "GNOME", "KDE Plasma"]
# (field, title, subtitle, lower, upper, step, digits)
ADVANCED_FIELDS = (
    ("swipe_start_px", "Swipe start distance",
     "Finger travel before a swipe begins", 20, 500, 5, 0),
    ("swipe_step_px", "Swipe update distance",
     "Finger travel between updates", 4, 100, 1, 0),
    ("swipe_min_repeat_ms", "Swipe update interval",
     "Shortest time between updates, in ms", 0, 200, 1, 0),
    ("tap_max_ms", "Tap duration",
     "Longest touch that counts as a tap, in ms", 100, 800, 10, 0),
    ("tap_max_move_px", "Tap movement",
     "Finger drift allowed during a tap", 40, 500, 5, 0),
    ("corner_double_ms", "Corner double-tap time",
     "Longest gap between the two taps, in ms", 150, 800, 10, 0),
    ("pinch_start_ratio", "Pinch start",
     "Change in finger spacing before a pinch begins", 0.02, 0.3, 0.01, 3),
    ("pinch_step_ratio", "Pinch update",
     "Change in finger spacing between updates", 0.005, 0.1, 0.005, 3),
)


def match_preset(recognizer):
    """Name of the preset these thresholds equal, or 'ozel' (custom)."""
    for name, preset in PRESETS.items():
        if all(recognizer.get(k) == v for k, v in preset["values"].items()):
            return name
    return "ozel"


def desktop_subtitle(preset, detected):
    """Explain which desktop's shortcuts are in use."""
    if preset == "auto" and detected in DESKTOP_VALUES[1:]:
        label = DESKTOP_LABELS[DESKTOP_VALUES.index(detected)]
        return f"Using {label} shortcuts"
    return "For windows and workspaces"


class SettingsMixin:
    def _build_settings_page(self):
        page = Adw.PreferencesPage()
        self._settings_refreshing = False
        self._spin_save_id = 0
        self._detected_desktop = None

        speed_group = Adw.PreferencesGroup(title="Response Speed")
        self._preset_radios = {}
        group_button = None
        for name, preset in PRESETS.items():
            check = Gtk.CheckButton(group=group_button)
            group_button = group_button or check
            check.set_valign(Gtk.Align.CENTER)
            check.connect("toggled", self._on_preset_toggled, name)
            row = Adw.ActionRow(title=preset["label"], subtitle=preset["desc"])
            row.add_prefix(check)
            row.set_activatable_widget(check)
            speed_group.add(row)
            self._preset_radios[name] = check

        self._advanced_expander = Adw.ExpanderRow(title="Advanced")
        self._advanced_spins = {}
        for field, title, subtitle, lower, upper, step, digits in ADVANCED_FIELDS:
            spin = Adw.SpinRow(
                title=title, subtitle=subtitle, digits=digits,
                adjustment=Gtk.Adjustment(
                    lower=lower, upper=upper,
                    step_increment=step, page_increment=step))
            spin.connect("notify::value", self._on_advanced_changed)
            self._advanced_expander.add_row(spin)
            self._advanced_spins[field] = spin
        speed_group.add(self._advanced_expander)
        page.add(speed_group)

        desktop_group = Adw.PreferencesGroup(title="Desktop")
        self._desktop_combo = combo_row(
            "Desktop shortcuts", DESKTOP_LABELS,
            tooltip_text=(
                "Automatic uses the desktop you are logged in to. Desktops "
                "use different keys to maximize or minimize windows and to "
                "switch workspaces."))
        self._desktop_combo.connect(
            "notify::selected", self._on_desktop_changed)
        desktop_group.add(self._desktop_combo)
        page.add(desktop_group)

        device_group = Adw.PreferencesGroup(title="Touchpad")
        self._grab_switch = Adw.SwitchRow(
            title="Exclusive Touchpad Grab",
            subtitle="Stops your desktop's own gestures from running too. "
                     "Turn it off if the pointer or scrolling misbehaves.")
        self._grab_switch.connect("notify::active", self._on_grab_toggled)
        device_group.add(self._grab_switch)
        page.add(device_group)

        self._refresh_settings()
        return page

    # -- refresh ------------------------------------------------------------

    def _refresh_settings(self):
        """Show the current configuration without saving it again."""
        recognizer = self.cfg.get("recognizer") or {}
        active = match_preset(recognizer)
        self._settings_refreshing = True
        try:
            for name, radio in self._preset_radios.items():
                radio.set_active(name == active)
            for field, spin in self._advanced_spins.items():
                spin.set_value(float(recognizer.get(field, 0)))
            preset = self.cfg.get("desktop_preset", "auto")
            self._desktop_combo.set_selected(
                DESKTOP_VALUES.index(preset) if preset in DESKTOP_VALUES else 0)
            self._grab_switch.set_active(
                bool((self.cfg.get("device") or {}).get("grab", True)))
        finally:
            self._settings_refreshing = False
        self._advanced_expander.set_subtitle(
            "Custom values in use. Pick a speed above to reset them."
            if active == "ozel"
            else "Exact thresholds. 32 distance units are about 1 mm.")
        self._refresh_desktop_subtitle()

    def _refresh_desktop_subtitle(self):
        self._desktop_combo.set_subtitle(desktop_subtitle(
            self.cfg.get("desktop_preset", "auto"), self._detected_desktop))

    def _set_detected_desktop(self, desktop):
        if desktop != self._detected_desktop:
            self._detected_desktop = desktop
            self._refresh_desktop_subtitle()

    # -- changes ------------------------------------------------------------

    def _on_preset_toggled(self, radio, name):
        if self._settings_refreshing or not radio.get_active():
            return
        self._cancel_spin_save()
        preset = PRESETS[name]
        cfg = copy.deepcopy(self.cfg)
        cfg["recognizer"] = {**(cfg.get("recognizer") or {}), **preset["values"]}
        cfg["preset"] = name
        self._commit_config(cfg, f"Response speed: {preset['label']}")

    def _on_advanced_changed(self, _spin, _param):
        if self._settings_refreshing:
            return
        # Wait until the value settles instead of saving every step.
        self._cancel_spin_save()
        self._spin_save_id = GLib.timeout_add(
            SPIN_SAVE_DELAY_MS, self._save_advanced_cb)

    def _cancel_spin_save(self):
        if self._spin_save_id:
            GLib.source_remove(self._spin_save_id)
            self._spin_save_id = 0

    def _save_advanced_cb(self):
        self._spin_save_id = 0
        self._save_advanced()
        return False

    def _flush_pending_settings(self):
        """Save a threshold edit that is still waiting to settle."""
        if self._spin_save_id:
            self._cancel_spin_save()
            self._save_advanced()

    def _save_advanced(self):
        cfg = copy.deepcopy(self.cfg)
        recognizer = cfg.setdefault("recognizer", {})
        for field, _title, _sub, lower, upper, _step, digits in ADVANCED_FIELDS:
            value = round(self._advanced_spins[field].get_value(), digits)
            old = recognizer.get(field)
            # An imported value outside the range stays until it is edited.
            if old is None or value != max(lower, min(upper, old)):
                recognizer[field] = value if digits else int(value)
        if recognizer == self.cfg.get("recognizer"):
            return
        cfg["preset"] = match_preset(recognizer)
        self._commit_config(cfg, "Detection thresholds changed")

    def _on_desktop_changed(self, combo, _param=None):
        idx = combo.get_selected()
        if self._settings_refreshing or idx >= len(DESKTOP_VALUES):
            return
        if DESKTOP_VALUES[idx] == self.cfg.get("desktop_preset", "auto"):
            return
        self._detected_desktop = None
        cfg = copy.deepcopy(self.cfg)
        cfg["desktop_preset"] = DESKTOP_VALUES[idx]
        self._commit_config(cfg, f"Desktop shortcuts: {DESKTOP_LABELS[idx]}")

    def _on_grab_toggled(self, switch, _param=None):
        if self._settings_refreshing:
            return
        cfg = copy.deepcopy(self.cfg)
        cfg.setdefault("device", {})["grab"] = switch.get_active()
        self._commit_config(
            cfg, "Exclusive grab on" if switch.get_active()
            else "Exclusive grab off")
