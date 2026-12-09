"""Main window: header bar, notebook shell, footer status bar."""

import json

from gi.repository import Gio, GLib, Gtk

from .. import config as config_mod
from ..models import FINGER_COUNTS
from .common import DBUS_IFACE, DBUS_NAME, DBUS_PATH, _service_reason
from .tabs_gestures import GesturesMixin
from .tabs_service import ServiceMixin
from .tabs_settings import SettingsMixin


class MainWindow(GesturesMixin, SettingsMixin, ServiceMixin, Gtk.Window):
    def __init__(self):
        super().__init__(title="GestureFlow — Touchpad Gestures")
        self.set_default_size(1180, 660)
        self.cfg = config_mod.load_config()
        self._row_combos = {}
        self._row_chips = {}
        self._row_tunes = {}
        self._current_finger = FINGER_COUNTS[0]
        self._current_segment = FINGER_COUNTS[0]
        self._selected_key = f"swipe_{FINGER_COUNTS[0]}_left"
        self._test_btn = None
        self._segments = {}
        self._preset_radios = {}
        self._refreshing = False
        self._preset_refreshing = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)

        header = Gtk.HeaderBar()
        header.set_title("GestureFlow")
        header.set_subtitle("Touchpad Gestures")
        header.set_show_close_button(True)
        self.set_titlebar(header)

        self.enabled_switch = Gtk.Switch()
        self.enabled_switch.set_active(bool(self.cfg.get("enabled", True)))
        self.enabled_switch.set_tooltip_text("Enable / disable the service")
        self.enabled_switch.connect("notify::active", self._on_enabled_toggled)
        hb = Gtk.Box(spacing=6)
        hb.pack_start(Gtk.Label(label="Enabled"), False, False, 0)
        hb.pack_start(self.enabled_switch, False, False, 0)
        header.pack_end(hb)

        reload_btn = Gtk.Button(label="Reload")
        reload_btn.connect("clicked", lambda *_: self._dbus_call_bool("Reload"))
        header.pack_end(reload_btn)

        notebook = Gtk.Notebook()
        notebook.append_page(self._build_matrix_page(), Gtk.Label(label="Gestures"))
        notebook.append_page(self._build_settings_page(), Gtk.Label(label="Detection Mode"))
        notebook.append_page(self._build_service_page(), Gtk.Label(label="Service Status"))
        root.pack_start(notebook, True, True, 0)

        statusbar = Gtk.Box(spacing=8)
        statusbar.set_margin_start(12); statusbar.set_margin_end(12)
        statusbar.set_margin_top(5); statusbar.set_margin_bottom(5)
        self.status_label = Gtk.Label(label="Ready", xalign=0)
        statusbar.pack_start(self.status_label, True, True, 0)
        test_btn = Gtk.Button(label="Test selected gesture")
        test_btn.connect("clicked", self._on_test_clicked)
        self._test_btn = test_btn
        statusbar.pack_start(test_btn, False, False, 0)
        root.pack_start(statusbar, False, False, 0)

        self._set_selected_key(self._selected_key)
        self._refresh_status()
        GLib.timeout_add(3000, self._refresh_status_cb)

    # -- gestures page -----------------------------------------------------

    def _save(self):
        config_mod.save_config(self.cfg)
        return self._dbus_call_bool("Reload")

    def _on_enabled_toggled(self, switch, _param):
        self.cfg["enabled"] = bool(switch.get_active())
        config_mod.save_config(self.cfg)
        self._dbus_call_bool("Reload")
        self._refresh_status()
        self.status_label.set_text("Service " + ("enabled" if self.cfg["enabled"] else "disabled"))

    def _set_selected_key(self, key):
        if not key:
            return
        self._selected_key = key
        btn = getattr(self, "_test_btn", None)
        if btn is not None:
            btn.set_tooltip_text(f"Test gesture: {key}")

    def _on_test_clicked(self, _btn):
        key = self._selected_key or "swipe_4_right"
        ok = self._dbus_test(key)
        if ok:
            self.status_label.set_text(f"Test gesture sent: {key} (ok)")
        else:
            self.status_label.set_text(
                f"Could not send test gesture ({key}). Reason: {_service_reason()}")

    # -- import / export ---------------------------------------------------

    def _on_export(self, _btn):
        dlg = Gtk.FileChooserDialog(title="Export profile", parent=self,
                                    action=Gtk.FileChooserAction.SAVE,
                                    buttons=("_Cancel", Gtk.ResponseType.CANCEL, "_Save", Gtk.ResponseType.OK))
        dlg.set_current_name("gestureflow-profile.json")
        dlg.set_do_overwrite_confirmation(True)
        if dlg.run() == Gtk.ResponseType.OK:
            path = dlg.get_filename()
            try:
                config_mod.save_config(self.cfg, path)
                self.status_label.set_text(f"Profile exported: {path}")
            except Exception as exc:  # noqa: BLE001
                self.status_label.set_text(f"Export failed: {exc}")
        dlg.destroy()

    def _on_import(self, _btn):
        dlg = Gtk.FileChooserDialog(title="Import profile", parent=self,
                                    action=Gtk.FileChooserAction.OPEN,
                                    buttons=("_Cancel", Gtk.ResponseType.CANCEL, "_Open", Gtk.ResponseType.OK))
        filt = Gtk.FileFilter()
        filt.set_name("JSON profile")
        filt.add_mime_type("application/json")
        dlg.add_filter(filt)
        if dlg.run() == Gtk.ResponseType.OK:
            path = dlg.get_filename()
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                self.cfg = config_mod.merge_config(raw)
                self.cfg["preset"] = self._match_preset(self.cfg.get("recognizer") or {})
                self._refresh_presets()
                if hasattr(self, "_desktop_combo"):
                    self._desktop_combo.set_active_id(self.cfg.get("desktop_preset", "cosmic"))
                self._save()
                self.enabled_switch.set_active(bool(self.cfg.get("enabled", True)))
                self._refresh_cells()
                self.status_label.set_text(f"Profile imported: {path}")
            except Exception as exc:  # noqa: BLE001
                self.status_label.set_text(f"Import failed: {exc}")
        dlg.destroy()

    # -- D-Bus ---------------------------------------------------------------

    def _proxy(self):
        try:
            return Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
                DBUS_NAME, DBUS_PATH, DBUS_IFACE, None)
        except Exception:  # noqa: BLE001
            return None

    def _dbus_call_bool(self, method):
        proxy = self._proxy()
        if proxy is None:
            return False
        try:
            res = proxy.call_sync(method, None, Gio.DBusCallFlags.NONE, 800, None)
            return bool(res.get_child_value(0).get_boolean())
        except Exception:  # noqa: BLE001
            return False

    def _dbus_test(self, key):
        proxy = self._proxy()
        if proxy is None:
            return False
        try:
            params = GLib.Variant("(s)", (key,))
            res = proxy.call_sync("TestGesture", params, Gio.DBusCallFlags.NONE, 1500, None)
            return bool(res.get_child_value(0).get_boolean())
        except Exception:  # noqa: BLE001
            return False

