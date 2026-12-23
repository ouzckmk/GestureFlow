"""Action editor dialog (per-gesture binding + fine tuning)."""

import os
import shlex
import shutil

from gi.repository import Adw, Gdk, GLib, Gtk

from ..models import SHORTCUT_KEY_NAMES, split_shortcut
from .common import (
    ACTION_LABELS,
    combo_row,
    gesture_key_label,
    list_apps,
    preserved_extras,
)

INVALID_INDEX = 4294967295


def _spin_row(title, value, lower, upper, step):
    return Adw.SpinRow(
        title=title,
        adjustment=Gtk.Adjustment(
            value=value, lower=lower, upper=upper,
            step_increment=step, page_increment=step),
    )


class ActionEditor(Adw.Window):
    """Compact single-column action editor.

    Only the field relevant to the selected action is shown. Validation
    explains *why* a value is rejected, inline, and disables Save.
    Fine-tuning (gain / repeat interval) lives in an expander.
    """

    CONTINUOUS = ("volume_up", "volume_down", "brightness_up", "brightness_down")
    MODES = ("continuous", "step", "once")

    def __init__(self, parent, key, current):
        super().__init__(
            title=f"Eylem Seç — {gesture_key_label(key)}",
            transient_for=parent,
            modal=True,
            default_width=460,
            resizable=False,
        )
        self._accepted = False
        self._capture_window = None
        self._action_ids = list(ACTION_LABELS)
        self._mode_ids = list(self.MODES)
        current = current or {"action": "none"}
        self._orig_action = current.get("action", "none")
        self._orig_binding = dict(current)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        cancel_btn = Gtk.Button(label="İptal")
        cancel_btn.connect("clicked", self._on_cancel)
        header.pack_start(cancel_btn)
        save_btn = Gtk.Button(label="Kaydet")
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", self._on_save)
        header.pack_end(save_btn)
        self._ok_btn = save_btn
        toolbar.add_top_bar(header)

        page = Adw.PreferencesPage()

        # Action
        action_group = Adw.PreferencesGroup(title="Eylem")
        self._warn = Adw.ActionRow(
            title="Servis yanıt vermiyor",
            subtitle="Değişiklikler kaydedildi ancak servis başlayana kadar etkili olmaz.",
        )
        self._warn.add_css_class("error")
        self._warn.set_visible(False)
        action_group.add(self._warn)
        action = current.get("action", "none")
        self.combo = combo_row(
            "Eylem",
            list(ACTION_LABELS.values()),
            self._action_ids.index(action) if action in self._action_ids else 0)
        self.combo.connect("notify::selected", self._on_action_changed)
        action_group.add(self.combo)
        page.add(action_group)

        # Conditional detail fields
        details = Adw.PreferencesGroup(title="Ayrıntılar")

        self._launch_hint = Adw.ActionRow(
            title="Başlatıcı notu",
            subtitle="Bu yalnızca başlatıcı tuşunu gönderir. "
                     "Belirli bir uygulamayı açmak için yukarıdan "
                     "“Uygulama başlat…” seçin.",
        )
        self._launch_hint.set_visible(False)
        details.add(self._launch_hint)

        self.cmd_entry = Adw.EntryRow(title="Komut")
        self.cmd_entry.set_text(current.get("command", ""))
        self.cmd_entry.set_tooltip_text("örn. playerctl play-pause")
        self.cmd_entry.connect("notify::text", lambda *_args: self._validate())
        details.add(self.cmd_entry)

        self.sc_entry = Adw.EntryRow(title="Kısayol")
        self.sc_entry.set_text(current.get("shortcut", ""))
        self.sc_entry.set_tooltip_text(
            "Tuş birleşimi (örn. Super+T). Harfler ve noktalama işaretleri "
            "ABD QWERTY evdev konumlarını kullanır; etkin klavye düzeniniz "
            "farklı semboller üretebilir."
        )
        self.sc_entry.connect("notify::text", lambda *_args: self._validate())
        capture_btn = Gtk.Button(label="Yakala")
        capture_btn.set_valign(Gtk.Align.CENTER)
        capture_btn.set_tooltip_text("Tuş birleşimini yakala")
        capture_btn.connect("clicked", self._capture)
        self.sc_entry.add_suffix(capture_btn)
        details.add(self.sc_entry)

        self.app_id = current.get("app_id", "") or None
        self.app_name = current.get("app_name", "") or ""
        if self.app_id and not self.app_name:
            for nm, aid, _ic in list_apps():
                if aid == self.app_id:
                    self.app_name = nm
                    break
        self.app_row = Adw.ActionRow(
            title="Uygulama",
            subtitle=self.app_name or self.app_id or "Uygulama seçilmedi",
        )
        pick_btn = Gtk.Button(label="Seç…")
        pick_btn.set_valign(Gtk.Align.CENTER)
        pick_btn.connect("clicked", self._pick_app)
        self.app_row.add_suffix(pick_btn)
        details.add(self.app_row)

        self.ws_spin = _spin_row(
            "Çalışma Alanı No", float(current.get("workspace", 1)), 1, 9, 1)
        details.add(self.ws_spin)

        self._error = Adw.ActionRow(title="Doğrulama", subtitle="")
        self._error.add_css_class("error")
        self._error.set_visible(False)
        details.add(self._error)
        page.add(details)

        # Behavior + fine tuning
        behavior = Adw.PreferencesGroup(title="Davranış")
        self.repeat_switch = Adw.SwitchRow(title="Kaydırırken tekrarla")
        self.repeat_switch.set_active(bool(current.get("repeat")))
        self.repeat_switch.connect(
            "notify::active", lambda *_args: (self._validate(), self._update_fine_tip()))
        behavior.add(self.repeat_switch)

        expander = Adw.ExpanderRow(title="İnce ayar")
        self.gain_spin = _spin_row(
            "Kazanç (hassasiyet çarpanı)",
            float(current.get("gain", 1.0)), 0.25, 3.0, 0.25)
        self.gain_spin.set_tooltip_text(
            "Ses/parlaklık için parmak hareketini değer değişimine çarpar. "
            "1.00 = varsayılan.")
        expander.add_row(self.gain_spin)

        self.rep_spin = _spin_row(
            "Tekrar aralığı (ms, 0 = genel)",
            float(int(current.get("repeat_ms", 0))), 0, 500, 10)
        self.rep_spin.set_tooltip_text(
            "Bu jest için tekrarlar arasındaki en kısa süre. "
            "0 = Algılama Modu'ndaki genel değer.")
        self.rep_spin.connect("notify::value", lambda *_args: self._update_fine_tip())
        expander.add_row(self.rep_spin)

        mode = current.get("step_mode", "continuous")
        self.mode_combo = combo_row(
            "Tetikleme modu",
            ["Sürekli tekrar", "Adım adım", "Jest başına bir kez"],
            self._mode_ids.index(mode) if mode in self._mode_ids else 0,
            subtitle="Sürekli: kaydırma boyunca tekrarlar. "
                     "Adım adım: her adım mesafesinde bir kez. "
                     "Bir kez: jest başına yalnızca bir kez tetiklenir.")
        self.mode_combo.connect(
            "notify::selected",
            lambda *_args: (self._update_step_sensitivity(), self._update_fine_tip()))
        expander.add_row(self.mode_combo)

        self.step_spin = _spin_row(
            "Adım mesafesi (birim)",
            float(int(current.get("step_px", 240))), 30, 1000, 20)
        self.step_spin.set_tooltip_text(
            "Adım modunda her tetikleme için gereken parmak hareketi "
            "(ELAN ≈ 31 birim = 1 mm).")
        self.step_spin.connect("notify::value", lambda *_args: self._update_fine_tip())
        expander.add_row(self.step_spin)

        self._fine_tip_row = Adw.ActionRow(title="İpucu", subtitle="")
        expander.add_row(self._fine_tip_row)
        behavior.add(expander)
        page.add(behavior)

        self._field_rows = {
            "command": self.cmd_entry,
            "shortcut": self.sc_entry,
            "launch": self.app_row,
            "workspace_goto": self.ws_spin,
        }

        toolbar.set_content(page)
        self.set_content(toolbar)

        self._on_action_changed(self.combo)
        self._check_daemon(parent)
        self._validate()

    # -- run loop (GTK4 has no Dialog.run) -----------------------------------

    def run(self):
        self._accepted = False
        loop = GLib.MainLoop()

        def on_close_request(*_args):
            if loop.is_running():
                loop.quit()
                return True  # keep widgets alive so result_binding() can be read
            return False

        self.connect("close-request", on_close_request)
        self.present()
        loop.run()
        return self._accepted

    def _on_cancel(self, _btn):
        self._accepted = False
        self.close()

    def _on_save(self, _btn):
        if self._validate():
            self._accepted = True
            self.close()

    # -- helpers --------------------------------------------------------------

    def _selected_action(self):
        ids = getattr(self, "_action_ids", None) or list(ACTION_LABELS)
        idx = self.combo.get_selected()
        if idx == INVALID_INDEX or idx >= len(ids):
            return "none"
        return ids[idx]

    def _selected_mode(self):
        ids = getattr(self, "_mode_ids", None) or list(self.MODES)
        idx = self.mode_combo.get_selected()
        if idx == INVALID_INDEX or idx >= len(ids):
            return "continuous"
        return ids[idx]

    def _check_daemon(self, parent):
        self._check_daemon_async(parent)

    def _check_daemon_async(self, parent):
        if hasattr(parent, "_dbus_status_async"):
            parent._dbus_status_async(self._on_daemon_status)
        else:
            self._on_daemon_status(False, "servis durumu API'si kullanılamıyor")

    def _on_daemon_status(self, ok, reason):
        if not ok:
            self._warn.set_subtitle(
                "Değişiklikler kaydedildi ancak servis başlayana kadar "
                f"etkili olmaz. Neden: {reason}")
            self._warn.set_visible(True)
        else:
            self._warn.set_visible(False)

    def _on_action_changed(self, _row=None, _param=None):
        action = self._selected_action()
        for act, row in self._field_rows.items():
            row.set_visible(act == action)
        self._launch_hint.set_visible(action == "app_launcher")
        # Shared rule with the quick-select path: switching to a different
        # action starts from clean fine-tuning defaults (repeat only for
        # continuous actions); staying on the original action restores
        # its saved preferences. This stops e.g. volume_up's repeat/gain/
        # step settings leaking into a new window_close binding.
        extras = preserved_extras(getattr(self, "_orig_binding", {}), action)
        self.repeat_switch.set_active(bool(extras.get("repeat", False)))
        self.gain_spin.set_value(float(extras.get("gain", 1.0)))
        self.rep_spin.set_value(float(extras.get("repeat_ms", 0)))
        mode = extras.get("step_mode", "continuous")
        self.mode_combo.set_selected(
            self._mode_ids.index(mode) if mode in self._mode_ids else 0)
        self.step_spin.set_value(float(extras.get("step_px", 240)))
        self.gain_spin.set_sensitive(action in self.CONTINUOUS)
        self.rep_spin.set_sensitive(self.repeat_switch.get_active())
        self._update_step_sensitivity()
        self._update_fine_tip()
        self._validate()

    def _update_fine_tip(self):
        if not hasattr(self, "_fine_tip_row"):
            return
        action = self._selected_action()
        mode = self._selected_mode()
        tips = []
        if action in self.CONTINUOUS:
            tips.append(
                "Ses/parlaklık Sürekli modda parmak konumunu izler; "
                "parmağınızı kaldırmadan yönü ters çevirirseniz değer "
                "bulunduğu yerden geri döner. 2.00× kazanç gereken parmak "
                "hareketini yarıya indirir.")
        elif mode == "once":
            tips.append(
                "Jest başına bir kez: parmağınızı kaldırmadan kaydırmaya "
                "devam etseniz bile eylem tekrarlanmaz; yeniden tetiklemek "
                "için parmaklarınızı kaldırıp tekrar kaydırın.")
        elif mode == "step":
            px = int(self.step_spin.get_value())
            tips.append(
                f"Adım adım: her {px} birimde (≈{px / 31:.0f} mm) bir "
                "tetikleme; yönü hemen değiştirmek diğer yöne adım atar. "
                "Daha sakin geçiş için 400–500, daha hızlı geçiş için "
                "150–200 deneyin.")
        elif action in ("app_next", "app_prev", "workspace_next", "workspace_prev",
                        "workspace_goto", "workspace_overview", "app_launcher"):
            tips.append(
                "Ayrık eylemler için Adım adım önerilir: her adımda bir "
                "uygulama/çalışma alanı değişir, böylece hassas "
                "durabilirsiniz. Adım mesafesini zevkinize göre ayarlayın.")
        else:
            tips.append(
                "Tetikleme modu bir kaydırmanın ne sıklıkla eyleme "
                "dönüşeceğini belirler. Ayrık eylemler için Adım adım veya "
                "Bir kez daha fazla kontrol sağlar; sürekli eylemler için "
                "Sürekli önerilir.")
        if self.repeat_switch.get_active() and int(self.rep_spin.get_value()) > 0:
            tips.append(
                f"Tekrar aralığı {int(self.rep_spin.get_value())} ms: bu jest "
                "en fazla bu sıklıkta tetiklenir.")
        self._fine_tip_row.set_subtitle("İpucu: " + " ".join(tips))

    def _update_step_sensitivity(self):
        if hasattr(self, "step_spin"):
            self.step_spin.set_sensitive(self._selected_mode() == "step")

    # -- validation with reasons -----------------------------------------

    def _validate(self):
        action = self._selected_action()
        if hasattr(self, "rep_spin") and hasattr(self, "repeat_switch"):
            self.rep_spin.set_sensitive(self.repeat_switch.get_active())
        reason = None
        if action == "command":
            cmd = self.cmd_entry.get_text().strip()
            if not cmd:
                reason = ("Komut boş olamaz: çalıştırılacak komutu yazın "
                          "veya farklı bir eylem seçin.")
            else:
                try:
                    parts = shlex.split(cmd)
                except ValueError as exc:
                    parts = []
                    reason = (f"Komut ayrıştırılamadı ({exc}): tırnak "
                              "işaretlerini kontrol edin.")
                if parts:
                    tok = parts[0]
                    found = (os.path.isfile(tok) and os.access(tok, os.X_OK)) if "/" in tok \
                        else shutil.which(tok)
                    if not found:
                        reason = (
                            f"Komut bulunamadı: '{tok}' PATH içinde değil. "
                            "Tam yolu kullanın (örn. /usr/bin/playerctl) veya "
                            "yazımı kontrol edin.")
        elif action == "shortcut":
            text = self.sc_entry.get_text().strip()
            if not text:
                reason = ("Kısayol boş olamaz: bir tuş birleşimi yazın veya "
                          "Yakala düğmesini kullanın.")
            else:
                known = SHORTCUT_KEY_NAMES
                for tok in split_shortcut(text):
                    if tok.lower() not in known:
                        reason = (
                            f"Kısayol ayrıştırılamadı: '{tok.strip()}' bilinen "
                            "bir tuş değil. Örnekler: Super+T, "
                            "Ctrl+Alt+Left, F5.")
                        break
        elif action == "launch" and not getattr(self, "app_id", None):
            reason = ("Uygulama seçilmedi: listeden seçmek için Seç… "
                      "düğmesini kullanın.")
        if reason:
            self._error.set_subtitle("⚠ " + reason)
            self._error.set_visible(True)
        else:
            self._error.set_visible(False)
        if self._ok_btn is not None:
            self._ok_btn.set_sensitive(reason is None)
        return reason is None

    def _capture(self, _btn):
        dlg = Adw.Window(
            title="Kısayol Yakala",
            transient_for=self,
            modal=True,
            default_width=360,
            default_height=160,
            resizable=False,
        )
        self._capture_window = dlg
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Gtk.Label(label="Kısayol Yakala"))
        toolbar.add_top_bar(header)
        prompt = Gtk.Label(
            label="Bir tuş birleşimine basın\n(örn. Super+T)",
            justify=Gtk.Justification.CENTER,
            xalign=0.5,
        )
        prompt.set_halign(Gtk.Align.CENTER)
        prompt.set_valign(Gtk.Align.CENTER)
        prompt.set_margin_start(24)
        prompt.set_margin_end(24)
        prompt.set_margin_top(24)
        prompt.set_margin_bottom(24)
        toolbar.set_content(prompt)
        dlg.set_content(toolbar)

        def close_capture():
            self._capture_window = None
            dlg.close()

        def on_close_request(*_args):
            self._capture_window = None
            return False

        dlg.connect("close-request", on_close_request)

        controller = Gtk.EventControllerKey()

        def on_key(_controller, keyval, _keycode, state):
            if keyval == Gdk.KEY_Escape:
                close_capture()
                return True
            mods = []
            mask = state & (
                Gdk.ModifierType.CONTROL_MASK
                | Gdk.ModifierType.ALT_MASK
                | Gdk.ModifierType.SUPER_MASK
                | Gdk.ModifierType.SHIFT_MASK
            )
            if mask & Gdk.ModifierType.CONTROL_MASK:
                mods.append("Ctrl")
            if mask & Gdk.ModifierType.ALT_MASK:
                mods.append("Alt")
            if mask & Gdk.ModifierType.SUPER_MASK:
                mods.append("Super")
            if mask & Gdk.ModifierType.SHIFT_MASK:
                mods.append("Shift")
            name = Gdk.keyval_name(keyval)
            if name and name.lower() not in ("control_l", "control_r", "alt_l", "alt_r",
                                             "super_l", "super_r", "shift_l", "shift_r",
                                             "iso_level3_shift"):
                pretty = {"KP_0": "0", "plus": "plus", "minus": "minus", "equal": "equal"}
                key_name = pretty.get(name, name)
                if len(key_name) == 1:
                    key_name = key_name.upper()
                elif key_name.startswith("KP_") and len(key_name) == 4:
                    key_name = key_name[3]
                combo = "+".join(mods + [key_name]) if mods else key_name
                self.sc_entry.set_text(combo)
                close_capture()
                return True
            return False

        controller.connect("key-pressed", on_key)
        dlg.add_controller(controller)
        dlg.present()

    # -- searchable app picker -------------------------------------------

    def _select_app(self, app_id, app_name):
        self.app_id = app_id
        self.app_name = app_name or app_id
        self.app_row.set_subtitle(self.app_name)
        self._validate()

    def _rebuild_picker_list(self, query):
        lst = self._picker_list
        child = lst.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            lst.remove(child)
            child = nxt
        self._picker_displayed = []
        q = (query or "").lower()
        for name, app_id, icon in self._picker_apps:
            if q and q not in name.lower() and q not in app_id.lower():
                continue
            row = Gtk.ListBoxRow()
            h = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            h.set_margin_start(12)
            h.set_margin_end(12)
            h.set_margin_top(6)
            h.set_margin_bottom(6)
            try:
                img = Gtk.Image.new_from_gicon(icon) \
                    if icon is not None else Gtk.Label(label="•")
                img.set_pixel_size(32)
            except Exception:  # noqa: BLE001
                img = Gtk.Label(label="•")
            img.set_size_request(32, 32)
            h.append(img)
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            nl = Gtk.Label(label=name, xalign=0)
            il = Gtk.Label(label=app_id, xalign=0)
            il.add_css_class("dim-label")
            vb.append(nl)
            vb.append(il)
            h.append(vb)
            row.set_child(h)
            lst.append(row)
            self._picker_displayed.append((app_id, name))

    def _build_app_picker(self):
        dlg = Adw.Window(
            title="Uygulama Seç",
            transient_for=self,
            modal=True,
            default_width=520,
            default_height=520,
            resizable=False,
        )
        self._picker_window = dlg
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        content.set_margin_start(12)
        content.set_margin_end(12)
        content.set_margin_top(12)
        content.set_margin_bottom(12)
        self._picker_search = Gtk.SearchEntry()
        self._picker_search.set_placeholder_text(
            "Uygulama ara… (örn. terminal)")
        self._picker_search.connect(
            "search-changed", lambda entry: self._rebuild_picker_list(entry.get_text()))
        content.append(self._picker_search)

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        self._picker_list = Gtk.ListBox()
        self._picker_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._picker_list.connect("row-activated", self._on_picker_row_activated)
        scroll.set_child(self._picker_list)
        content.append(scroll)

        toolbar.set_content(content)
        dlg.set_content(toolbar)
        self._picker_apps = list_apps()
        self._rebuild_picker_list("")
        return dlg

    def _on_picker_row_activated(self, _listbox, row):
        idx = row.get_index()
        displayed = getattr(self, "_picker_displayed", [])
        if 0 <= idx < len(displayed):
            app_id, name = displayed[idx]
            self._select_app(app_id, name)
        if hasattr(self, "_picker_window"):
            self._picker_window.close()

    def _pick_app(self, _btn):
        dlg = self._build_app_picker()
        dlg.present()
        self._picker_search.grab_focus()

    def result_binding(self):
        action = self._selected_action()
        binding = {"action": action}
        if action == "command" and self.cmd_entry.get_text().strip():
            binding["command"] = self.cmd_entry.get_text().strip()
        elif action == "shortcut" and self.sc_entry.get_text().strip():
            binding["shortcut"] = self.sc_entry.get_text().strip()
        elif action == "launch":
            if getattr(self, "app_id", None):
                binding["app_id"] = self.app_id
                if self.app_name:
                    binding["app_name"] = self.app_name
        elif action == "workspace_goto":
            binding["workspace"] = int(self.ws_spin.get_value())
        if self.repeat_switch.get_active() and action != "none":
            binding["repeat"] = True
        if action in self.CONTINUOUS:
            gain = float(self.gain_spin.get_value())
            if abs(gain - 1.0) > 1e-9:
                binding["gain"] = round(gain, 2)
        rep_ms = int(self.rep_spin.get_value())
        if rep_ms > 0 and self.repeat_switch.get_active():
            binding["repeat_ms"] = rep_ms
        mode = self._selected_mode()
        if mode != "continuous":
            binding["step_mode"] = mode
            if mode == "step":
                binding["step_px"] = int(self.step_spin.get_value())
        return binding
