"""Detection Mode tab: response-speed presets and desktop preset."""

from gi.repository import Adw, Gtk

from .common import PRESETS, combo_row

DESKTOP_VALUES = ["cosmic", "gnome", "kde"]
DESKTOP_LABELS = ["COSMIC", "GNOME", "KDE Plasma"]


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
                subtitle=f"{p['desc']} • {p['summary']}",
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
            subtitle="Imported profile. Select a mode to return to a preset.",
        )
        self._preset_custom.set_visible(False)
        speed_group.add(self._preset_custom)
        page.add(speed_group)

        desk_group = Adw.PreferencesGroup(title="Desktop Environment")
        current = self.cfg.get("desktop_preset", "cosmic")
        self._desktop_combo = combo_row(
            "Desktop Environment",
            DESKTOP_LABELS,
            DESKTOP_VALUES.index(current) if current in DESKTOP_VALUES else 0,
            subtitle="Window / workspace shortcut combinations",
            tooltip_text=(
                "Adjusts window/workspace shortcut combinations for your desktop: "
                "maximize (COSMIC Super+M, GNOME Super+Up, KDE Super+PageUp), "
                "minimize and workspace switching keys."))
        self._desktop_combo.connect("notify::selected", self._on_desktop_changed)
        desk_group.add(self._desktop_combo)
        page.add(desk_group)

        device_group = Adw.PreferencesGroup(title="Device")
        self._grab_refreshing = False
        self._grab_switch = Adw.SwitchRow(
            title="Exclusive Touchpad Grab",
            subtitle="Turn off for passive mode if gestures conflict with native desktop gestures",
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
            switch.set_active(bool((self.cfg.get("device") or {}).get("grab", True)))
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
                self._toast(f"Exclusive touchpad grab {state} (sent to service)")
            else:
                self._toast(
                    f"Grab setting saved but not sent to the service. Reason: {reason}")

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
        if name == self.cfg.get("desktop_preset", "cosmic"):
            return
        self.cfg["desktop_preset"] = name
        labels = {"cosmic": "COSMIC", "gnome": "GNOME", "kde": "KDE Plasma"}

        def reload_finished(reloaded, reason):
            if reloaded:
                self._toast(
                    f"Desktop preset applied: {labels.get(name, name)} (sent to service)")
            else:
                self._toast(
                    "Desktop preset saved but not sent to the service. "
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
                self._toast(f"Detection mode applied: {p['label']} (sent to service)")
            else:
                self._toast(
                    f"Mode saved but not sent to the service. Reason: {reason}")

        self._save(reload_finished)
