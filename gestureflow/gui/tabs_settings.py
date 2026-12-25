"""Detection Mode tab: response-speed presets and desktop preset."""

from gi.repository import Adw, Gtk

from .common import PRESETS, combo_row

DESKTOP_VALUES = ["auto", "cosmic", "gnome", "kde"]
DESKTOP_LABELS = ["Automatic", "COSMIC", "GNOME", "KDE Plasma"]
ADVANCED_FIELDS = (
    ("swipe_start_px", "Swipe start threshold", "px"),
    ("swipe_step_px", "Swipe step", "px"),
    ("swipe_min_repeat_ms", "Min repeat interval", "ms"),
    ("tap_max_ms", "Tap duration limit", "ms"),
    ("tap_max_move_px", "Tap movement limit", "px"),
    ("corner_double_ms", "Corner double-tap window", "ms"),
    ("pinch_start_ratio", "Pinch start ratio", ""),
    ("pinch_step_ratio", "Pinch step ratio", ""),
)


def _format_threshold(value, unit):
    if value is None:
        return "-"
    if isinstance(value, float):
        text = f"{value:g}"
    else:
        text = str(value)
    return f"{text} {unit}" if unit else text


def preset_subtitle(preset):
    return preset["desc"]


class SettingsMixin:
    def _build_settings_page(self):
        page = Adw.PreferencesPage()

        speed_group = Adw.PreferencesGroup(title="Response Speed")
        self._preset_radios = {}
        prev = None
        for name in ("hizli", "normal", "yavas"):
            p = PRESETS[name]
            row = Adw.ActionRow(
                title=p["label"],
                subtitle=preset_subtitle(p),
            )
            if prev is None:
                check = Gtk.CheckButton()
            else:
                check = Gtk.CheckButton(group=prev)
            prev = check
            check.set_valign(Gtk.Align.CENTER)
            check.connect("toggled", self._on_preset_toggled, name)
            row.add_prefix(check)
            if hasattr(row, "set_activatable_widget"):
                row.set_activatable_widget(check)
            speed_group.add(row)
            self._preset_radios[name] = check

        self._preset_custom = Adw.ActionRow(
            title="Custom thresholds in use",
            subtitle="Imported profile. Pick a preset to return to the default.",
        )
        self._preset_custom.set_visible(False)
        speed_group.add(self._preset_custom)

        self._advanced_expander = Adw.ExpanderRow(
            title="Advanced",
            subtitle="Technical thresholds for the active preset",
        )
        self._advanced_values = {}
        for field, label, unit in ADVANCED_FIELDS:
            adv_row = Adw.ActionRow(title=label)
            value = Gtk.Label(label="-", xalign=1)
            value.set_valign(Gtk.Align.CENTER)
            value.add_css_class("numeric")
            value.add_css_class("dim-label")
            adv_row.add_suffix(value)
            self._advanced_expander.add_row(adv_row)
            self._advanced_values[field] = (value, unit)
        speed_group.add(self._advanced_expander)
        page.add(speed_group)

        desk_group = Adw.PreferencesGroup(title="Desktop Environment")
        current = self.cfg.get("desktop_preset", "auto")
        self._desktop_combo = combo_row(
            "Desktop Environment",
            DESKTOP_LABELS,
            DESKTOP_VALUES.index(current) if current in DESKTOP_VALUES else 0,
            subtitle="Window / workspace shortcut combinations",
            tooltip_text=(
                "Automatic uses the desktop you are logged in to. "
                "Adjusts window/workspace shortcuts: "
                "maximize (COSMIC Super+M, GNOME Super+Up, KDE Super+PageUp), "
                "minimize and workspace switching keys."))
        self._desktop_combo.connect(
            "notify::selected", self._on_desktop_changed)
        desk_group.add(self._desktop_combo)
        page.add(desk_group)

        device_group = Adw.PreferencesGroup(title="Device")
        self._grab_refreshing = False
        self._grab_switch = Adw.SwitchRow(
            title="Exclusive Touchpad Grab",
            subtitle=(
                "Turn off for passive mode if it conflicts with native desktop gestures"),
        )
        self._grab_switch.set_active(
            bool((self.cfg.get("device") or {}).get("grab", True)))
        self._grab_switch.connect("notify::active", self._on_grab_toggled)
        device_group.add(self._grab_switch)
        page.add(device_group)

        self._refresh_presets()
        return page

    def _refresh_grab_switch(self):
        switch = getattr(self, "_grab_switch", None)
        if switch is None:
            return
        self._grab_refreshing = True
        try:
            switch.set_active(
                bool((self.cfg.get("device") or {}).get("grab", True)))
        finally:
            self._grab_refreshing = False

    def _on_grab_toggled(self, switch, _param=None):
        if getattr(self, "_grab_refreshing", False):
            return
        device = self.cfg.setdefault("device", {})
        device["grab"] = bool(switch.get_active())
        state = "on" if device["grab"] else "off (passive mode)"

        def reload_finished(reloaded, reason):
            if reloaded:
                self._toast(
                    f"Touchpad grab {state} (sent to service)")
            else:
                self._toast(
                    "Grab setting saved but could not send to service. "
                    f"Reason: {reason}")

        self._save(reload_finished)

    def _match_preset(self, rec):
        for name, p in PRESETS.items():
            if all(rec.get(k) == v for k, v in p["values"].items()):
                return name
        return "ozel"

    def _refresh_presets(self):
        if not hasattr(self, "_preset_radios"):
            return
        active = self._match_preset(self.cfg.get("recognizer") or {})
        self._preset_refreshing = True
        try:
            for name, radio in self._preset_radios.items():
                if name == active:
                    radio.set_active(True)
        finally:
            self._preset_refreshing = False
        if hasattr(self, "_preset_custom"):
            self._preset_custom.set_visible(active == "ozel")
        self._refresh_advanced()

    def _refresh_advanced(self):
        values = getattr(self, "_advanced_values", {})
        rec = self.cfg.get("recognizer") or {}
        for field, (label, unit) in values.items():
            label.set_text(_format_threshold(rec.get(field), unit))

    def _on_preset_toggled(self, radio, name):
        if radio.get_active() and not getattr(self, "_preset_refreshing", False):
            self._on_preset_clicked(None, name)

    def _on_desktop_changed(self, combo, _param=None):
        if getattr(self, "_desktop_refreshing", False):
            return
        idx = combo.get_selected()
        if idx == 4294967295 or idx >= len(DESKTOP_VALUES):
            return
        name = DESKTOP_VALUES[idx]
        if name == self.cfg.get("desktop_preset", "auto"):
            return
        self.cfg["desktop_preset"] = name
        labels = dict(zip(DESKTOP_VALUES, DESKTOP_LABELS))

        def reload_finished(reloaded, reason):
            if reloaded:
                self._toast(
                    f"Desktop preset applied: "
                    f"{labels.get(name, name)} (sent to service)")
            else:
                self._toast(
                    "Desktop preset saved but could not send to service. "
                    f"Reason: {reason}")

        self._save(reload_finished)

    def _on_preset_clicked(self, _btn, name):
        p = PRESETS[name]
        rec = dict(self.cfg.get("recognizer") or {})
        rec.update(p["values"])
        self.cfg["recognizer"] = rec
        self.cfg["preset"] = name
        self._refresh_presets()

        def reload_finished(reloaded, reason):
            if reloaded:
                self._toast(
                    f"Detection mode applied: {p['label']} "
                    "(sent to service)")
            else:
                self._toast(
                    "Mode saved but could not send to service. "
                    f"Reason: {reason}")

        self._save(reload_finished)
