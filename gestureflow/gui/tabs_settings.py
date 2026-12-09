"""Detection Mode tab: response-speed presets and desktop preset."""

from gi.repository import Gtk

from .common import PRESETS, _page_title, _service_reason


class SettingsMixin:
    def _build_settings_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_margin_start(16); page.set_margin_end(16)
        page.set_margin_top(14); page.set_margin_bottom(14)
        page.pack_start(_page_title(
            "Detection Mode",
            "Choose the response speed. Each mode sets detection threshold, update step and repeat rate together."), False, False, 0)

        self._preset_radios = {}
        prev = None
        for name in ("hizli", "normal", "yavas"):
            p = PRESETS[name]
            frame = Gtk.Frame()
            if prev is None:
                radio = Gtk.RadioButton.new(None)
            else:
                radio = Gtk.RadioButton.new_from_widget(prev)
            prev = radio
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            t = Gtk.Label(label=f"<b>{p['label']}</b>", use_markup=True, xalign=0)
            d = Gtk.Label(label=p["desc"], xalign=0, wrap=True)
            s = Gtk.Label(label=p["summary"], xalign=0)
            vb.pack_start(t, False, False, 0)
            vb.pack_start(d, False, False, 0)
            vb.pack_start(s, False, False, 0)
            radio.add(vb)
            radio.connect("toggled", self._on_preset_toggled, name)
            frame.add(radio)
            page.pack_start(frame, False, False, 0)
            self._preset_radios[name] = radio

        desk_row = Gtk.Box(spacing=10)
        desk_row.pack_start(Gtk.Label(label="Desktop environment"), False, False, 0)
        self._desktop_combo = Gtk.ComboBoxText()
        self._desktop_combo.append("cosmic", "COSMIC")
        self._desktop_combo.append("gnome", "GNOME")
        self._desktop_combo.append("kde", "KDE Plasma")
        self._desktop_combo.set_active_id(self.cfg.get("desktop_preset", "cosmic"))
        self._desktop_combo.connect("changed", self._on_desktop_changed)
        self._desktop_combo.set_tooltip_text(
            "Adjusts window/workspace shortcut combinations for your desktop: "
            "maximize (COSMIC Super+M, GNOME Super+Up, KDE Super+PageUp), "
            "minimize and workspace switching keys.")
        desk_row.pack_start(self._desktop_combo, False, False, 0)
        page.pack_start(desk_row, False, False, 0)

        self._preset_custom = Gtk.Label(
            label="Custom thresholds are currently in use (imported profile). Select a mode to return to a preset.",
            xalign=0, wrap=True)
        self._preset_custom.set_visible(False)
        page.pack_start(self._preset_custom, False, False, 0)

        prof = Gtk.Box(spacing=8)
        export_btn = Gtk.Button(label="Export Profile…")
        export_btn.connect("clicked", self._on_export)
        import_btn = Gtk.Button(label="Import Profile…")
        import_btn.connect("clicked", self._on_import)
        prof.pack_start(export_btn, False, False, 0)
        prof.pack_start(import_btn, False, False, 0)
        page.pack_start(prof, False, False, 0)
        self._refresh_presets()
        return page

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

    def _on_desktop_changed(self, combo):
        name = combo.get_active_id() or "cosmic"
        self.cfg["desktop_preset"] = name
        reloaded = self._save()
        labels = {"cosmic": "COSMIC", "gnome": "GNOME", "kde": "KDE Plasma"}
        if reloaded:
            self.status_label.set_text(
                f"Desktop preset applied: {labels.get(name, name)} (sent to service)")
        else:
            self.status_label.set_text(
                f"Desktop preset saved but not sent to the service. Reason: {_service_reason()}")

    def _on_preset_clicked(self, _btn, name):
        p = PRESETS[name]
        rec = dict(self.cfg.get("recognizer") or {})
        rec.update(p["values"])
        self.cfg["recognizer"] = rec
        self.cfg["preset"] = name
        reloaded = self._save()
        self._refresh_presets()
        if reloaded:
            self.status_label.set_text(f"Detection mode applied: {p['label']} (sent to service)")
        else:
            self.status_label.set_text(
                f"Mode saved but not sent to the service. Reason: {_service_reason()}")

    # -- service page --------------------------------------------------------

