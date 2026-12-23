"""Detection Mode tab: response-speed presets and desktop preset."""

from gi.repository import Adw, Gtk

from .common import PRESETS, combo_row

DESKTOP_VALUES = ["cosmic", "gnome", "kde"]
DESKTOP_LABELS = ["COSMIC", "GNOME", "KDE Plasma"]
ADVANCED_FIELDS = (
    ("swipe_start_px", "Kaydırma başlangıç eşiği", "px"),
    ("swipe_step_px", "Kaydırma adımı", "px"),
    ("swipe_min_repeat_ms", "En kısa tekrar aralığı", "ms"),
    ("tap_max_ms", "Dokunma süresi üst sınırı", "ms"),
    ("tap_max_move_px", "Dokunma hareketi üst sınırı", "px"),
    ("corner_double_ms", "Köşe çift dokunma aralığı", "ms"),
    ("pinch_start_ratio", "Sıkıştırma başlangıç oranı", ""),
    ("pinch_step_ratio", "Sıkıştırma adım oranı", ""),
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

        speed_group = Adw.PreferencesGroup(title="Tepki Hızı")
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
            title="Özel eşikler kullanılıyor",
            subtitle="İçe aktarılmış profil. Bir ön ayar seçerek varsayılana dönün.",
        )
        self._preset_custom.set_visible(False)
        speed_group.add(self._preset_custom)

        self._advanced_expander = Adw.ExpanderRow(
            title="Gelişmiş",
            subtitle="Etkin ön ayar için teknik eşikler",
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

        desk_group = Adw.PreferencesGroup(title="Masaüstü Ortamı")
        current = self.cfg.get("desktop_preset", "cosmic")
        self._desktop_combo = combo_row(
            "Masaüstü Ortamı",
            DESKTOP_LABELS,
            DESKTOP_VALUES.index(current) if current in DESKTOP_VALUES else 0,
            subtitle="Pencere / çalışma alanı kısayol birleşimleri",
            tooltip_text=(
                "Pencere/çalışma alanı kısayol birleşimlerini masaüstünüze "
                "göre ayarlar: büyütme (COSMIC Super+M, GNOME Super+Up, "
                "KDE Super+PageUp), küçültme ve çalışma alanı değiştirme "
                "tuşları."))
        self._desktop_combo.connect(
            "notify::selected", self._on_desktop_changed)
        desk_group.add(self._desktop_combo)
        page.add(desk_group)

        device_group = Adw.PreferencesGroup(title="Aygıt")
        self._grab_refreshing = False
        self._grab_switch = Adw.SwitchRow(
            title="Özel Dokunmatik Yüzey Yakalama",
            subtitle=(
                "Yerel masaüstü jestleriyle çakışırsa pasif mod için kapatın"),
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
        state = "açık" if device["grab"] else "kapalı (pasif mod)"

        def reload_finished(reloaded, reason):
            if reloaded:
                self._toast(
                    f"Dokunmatik yüzey yakalama {state} (servise gönderildi)")
            else:
                self._toast(
                    "Yakalama ayarı kaydedildi ancak servise gönderilemedi. "
                    f"Neden: {reason}")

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
        if name == self.cfg.get("desktop_preset", "cosmic"):
            return
        self.cfg["desktop_preset"] = name
        labels = {"cosmic": "COSMIC", "gnome": "GNOME", "kde": "KDE Plasma"}

        def reload_finished(reloaded, reason):
            if reloaded:
                self._toast(
                    f"Masaüstü ön ayarı uygulandı: "
                    f"{labels.get(name, name)} (servise gönderildi)")
            else:
                self._toast(
                    "Masaüstü ön ayarı kaydedildi ancak servise "
                    f"gönderilemedi. Neden: {reason}")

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
                    f"Algılama modu uygulandı: {p['label']} "
                    "(servise gönderildi)")
            else:
                self._toast(
                    f"Mod kaydedildi ancak servise gönderilemedi. "
                    f"Neden: {reason}")

        self._save(reload_finished)
