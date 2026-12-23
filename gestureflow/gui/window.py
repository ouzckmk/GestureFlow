"""Main window: compact Adw shell with segmented header and toasts."""

import grp
import json
import os
import pwd
import shlex

from gi.repository import Adw, Gio, GLib, Gtk

from .. import config as config_mod
from ..models import FINGER_COUNTS
from .common import (
    DBUS_IFACE,
    DBUS_NAME,
    DBUS_PATH,
    _service_reason,
    install_theme_css,
    run_in_background,
    segment_box,
)
from .tabs_gestures import GesturesMixin
from .tabs_service import ServiceMixin
from .tabs_settings import SettingsMixin

LIVE_POLL_MS = 400
NARROW_WIDTH = 640
STATUS_REFRESH_MS = 3000
LAYOUT_WATCH_MS = 150


def _user_in_input_group():
    try:
        gid = grp.getgrnam("input").gr_gid
    except KeyError:
        return False
    gids = set(os.getgroups())
    gids.add(os.getgid())
    try:
        gids.add(pwd.getpwuid(os.getuid()).pw_gid)
    except (KeyError, OSError):
        pass
    return gid in gids


def _packaged_udev_rule():
    """Locate the bundled udev rule in source or package installs."""
    project_dir = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    candidates = (
        os.path.join(project_dir, "data", "99-gestureflow.rules"),
        "/usr/lib/udev/rules.d/99-gestureflow.rules",
        "/lib/udev/rules.d/99-gestureflow.rules",
    )
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def _udev_fix_command(rule_path):
    """Shell command to install the udev rule and refresh the service."""
    steps = []
    if rule_path:
        steps.append(
            f"sudo install -m 644 {shlex.quote(rule_path)} "
            "/etc/udev/rules.d/99-gestureflow.rules")
    steps.extend([
        ("printf 'uinput\\n' | sudo tee "
         "/etc/modules-load.d/gestureflow.conf >/dev/null"),
        "sudo udevadm control --reload-rules",
        "(sudo modprobe uinput || true)",
        "sudo udevadm trigger",
        "systemctl --user restart gestureflow.service",
    ])
    return " && ".join(steps)


def _import_plan(current_cfg, new_cfg):
    """Summarize binding changes in an imported profile.

    Returns (needs_confirmation, summary). Confirmation is required when
    bindings would be added/removed/changed or when the profile contains
    any ``command`` actions.
    """
    old = (current_cfg or {}).get("bindings") or {}
    new = (new_cfg or {}).get("bindings") or {}
    removed = sorted(k for k in old if k not in new)
    added = sorted(k for k in new if k not in old)
    changed = sorted(k for k in new if k in old and new[k] != old[k])
    lines = []
    if removed:
        lines.append(
            f"Kaldırılacak bağlama ({len(removed)}): {', '.join(removed)}")
    if added:
        lines.append(f"Eklenecek bağlama ({len(added)}): {', '.join(added)}")
    if changed:
        lines.append(
            f"Değiştirilecek bağlama ({len(changed)}): {', '.join(changed)}")
    commands = [
        (k, v.get("command", ""))
        for k, v in sorted(new.items())
        if isinstance(v, dict) and v.get("action") == "command" and v.get("command")
    ]
    if commands:
        lines.append("Bu profildeki komutlar:")
        lines.extend(f"• {k}: {cmd}" for k, cmd in commands)
    needs = bool(removed or added or changed or commands)
    summary = "\n".join(lines) if lines else "Bağlama değişikliği yok."
    return needs, summary


class MainWindow(GesturesMixin, SettingsMixin, ServiceMixin, Adw.ApplicationWindow):
    def __init__(self, application=None):
        kwargs = {
            "title": "GestureFlow — Dokunmatik Yüzey Jestleri",
            "default_width": 760,
            "default_height": 720,
            "resizable": True,
        }
        if application is not None:
            kwargs["application"] = application
        super().__init__(**kwargs)

        install_theme_css()

        self._window_open = True
        self._status_timer_id = 0
        self._live_timer_id = 0
        self._layout_timer_id = 0
        self._config_recovery_pending = False
        self._config_error = None
        try:
            self.cfg = config_mod.load_config()
        except config_mod.ConfigError as exc:
            self.cfg = config_mod.default_config()
            self._config_recovery_pending = True
            self._config_error = str(exc)
        self._row_combos = {}
        self._row_chips = {}
        self._row_tunes = {}
        self._row_marks = {}
        self._cards = {}
        self._segments = {}
        self._segment_groups = {}
        self._current_finger = FINGER_COUNTS[0]
        self._current_segment = FINGER_COUNTS[0]
        self._selected_key = f"swipe_{FINGER_COUNTS[0]}_left"
        self._nav_buttons = {}
        self._nav_syncing = False
        self._preset_radios = {}
        self._refreshing = False
        self._enabled_refreshing = False
        self._preset_refreshing = False
        self._desktop_refreshing = False
        self._file_dialog = None
        self._import_dialog = None
        self._banner_action = "copy-input"
        self._service_reachable = False
        self._live_poll_busy = False
        self._live_gesture_initialized = False
        self._live_gesture_raw = None
        self._live_dispatched = None
        self._gesture_highlight_id = 0
        self._highlighted_card = None
        self._highlighted_key = None
        self._last_gesture_key = None

        self.view_stack = Adw.ViewStack()
        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(self.view_stack)

        toolbar = Adw.ToolbarView()
        toolbar.set_content(self.toast_overlay)

        header = Adw.HeaderBar()
        nav_box, self._nav_buttons = segment_box(
            [
                ("gestures", "Jestler"),
                ("detection", "Algılama"),
                ("service", "Servis"),
            ],
            self._on_nav_toggled,
        )
        nav_box.set_hexpand(False)
        nav_box.set_halign(Gtk.Align.CENTER)
        nav_box.set_size_request(360, -1)
        header.set_title_widget(nav_box)

        menu_button = Gtk.MenuButton()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.set_tooltip_text("Menü")
        menu_button.set_popover(self._build_menu_popover())
        header.pack_end(menu_button)
        toolbar.add_top_bar(header)

        self.disabled_banner = Adw.Banner()
        self.disabled_banner.set_title("Jestler kapalı")
        self.disabled_banner.set_button_label("Aç")
        self.disabled_banner.set_revealed(False)
        self.disabled_banner.connect(
            "button-clicked", self._on_disabled_banner_clicked)
        toolbar.add_top_bar(self.disabled_banner)

        self.health_banner = Adw.Banner()
        self.health_banner.set_revealed(False)
        self.health_banner.connect(
            "button-clicked", self._on_health_banner_button)
        toolbar.add_top_bar(self.health_banner)

        gestures_page = self.view_stack.add_titled(
            self._build_matrix_page(), "gestures", "Jestler")
        gestures_page.set_icon_name("input-touchpad-symbolic")
        detection_page = self.view_stack.add_titled(
            self._build_settings_page(), "detection", "Algılama")
        detection_page.set_icon_name("preferences-system-symbolic")
        service_page = self.view_stack.add_titled(
            self._build_service_page(), "service", "Servis")
        service_page.set_icon_name("system-run-symbolic")

        self.view_stack.connect(
            "notify::visible-child-name", self._on_view_changed)
        self.view_stack.set_visible_child_name("gestures")
        self._sync_nav_buttons("gestures")

        self.set_content(toolbar)
        self._add_window_actions()
        self._update_disabled_banner()
        self._refresh_status()
        self._status_timer_id = GLib.timeout_add(
            STATUS_REFRESH_MS, self._refresh_status_cb)
        self._live_timer_id = GLib.timeout_add(
            LIVE_POLL_MS, self._live_poll_cb)
        self._layout_timer_id = GLib.timeout_add(
            LAYOUT_WATCH_MS, self._layout_watch_cb)
        self.connect("close-request", self._on_close_request)
        if self._config_recovery_pending:
            self._offer_config_recovery()

    # -- header / navigation -----------------------------------------------

    def _build_menu_popover(self):
        popover = Gtk.Popover()
        popover.set_has_arrow(False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_size_request(220, -1)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(6)
        box.set_margin_end(6)

        switch_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        switch_label = Gtk.Label(label="Jestler açık", xalign=0)
        switch_label.set_hexpand(True)
        switch_row.append(switch_label)
        self.enabled_switch = Gtk.Switch()
        self.enabled_switch.set_active(bool(self.cfg.get("enabled", True)))
        self.enabled_switch.set_valign(Gtk.Align.CENTER)
        self.enabled_switch.set_tooltip_text("Jestleri aç veya kapat")
        self.enabled_switch.connect("notify::active", self._on_enabled_toggled)
        switch_row.append(self.enabled_switch)
        box.append(switch_row)
        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        menu_items = (
            ("Servisi Yeniden Yükle", "reload"),
            ("Profili İçe Aktar…", "import-profile"),
            ("Profili Dışa Aktar…", "export-profile"),
        )
        for label_text, action_name in menu_items:
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("gf-menu-item")
            label = Gtk.Label(label=label_text, xalign=0)
            btn.set_child(label)
            btn.connect(
                "clicked", self._on_menu_item_clicked,
                popover, action_name)
            box.append(btn)
        popover.set_child(box)
        return popover

    def _on_menu_item_clicked(self, _btn, popover, action_name):
        popover.popdown()
        action = self.lookup_action(action_name)
        if action is not None:
            action.activate(None)

    def _on_nav_toggled(self, btn, name):
        if getattr(self, "_nav_syncing", False):
            return
        if btn.get_active():
            self.view_stack.set_visible_child_name(name)

    def _on_view_changed(self, *_args):
        name = self.view_stack.get_visible_child_name()
        self._sync_nav_buttons(name)

    def _sync_nav_buttons(self, name):
        self._nav_syncing = True
        try:
            for key, btn in self._nav_buttons.items():
                active = key == name
                if btn.get_active() != active:
                    btn.set_active(active)
        finally:
            self._nav_syncing = False

    # -- responsive layout / window lifetime -------------------------------

    def _layout_watch_cb(self):
        if not getattr(self, "_window_open", False):
            return False
        self._update_responsive_layout()
        return True

    def _update_responsive_layout(self):
        stack = getattr(self, "_gestures_stack", None)
        if stack is None:
            return
        width = self.get_width()
        if width <= 0:
            return
        target = "narrow" if width < NARROW_WIDTH else "wide"
        if stack.get_visible_child_name() != target:
            stack.set_visible_child_name(target)

    def _on_close_request(self, *_args):
        self._window_open = False
        for attr in ("_status_timer_id", "_live_timer_id", "_layout_timer_id"):
            source_id = getattr(self, attr, 0)
            if source_id:
                GLib.source_remove(source_id)
                setattr(self, attr, 0)
        if hasattr(self, "_clear_gesture_highlight"):
            self._clear_gesture_highlight()
        return False

    # -- feedback -----------------------------------------------------------

    def _toast(self, msg):
        overlay = getattr(self, "toast_overlay", None)
        if overlay is not None:
            toast = Adw.Toast.new(msg)
            toast.set_timeout(2)
            overlay.add_toast(toast)

    # -- first-run health banner ------------------------------------------

    def _show_banner(self, title, button_label, action):
        self._banner_action = action
        self.health_banner.set_title(title)
        self.health_banner.set_button_label(button_label)
        self.health_banner.set_revealed(True)

    def _update_health_banner(self, daemon_ok=True):
        banner = getattr(self, "health_banner", None)
        if banner is None:
            return
        if not _user_in_input_group():
            self._show_banner(
                "Touchpad erişimi için kullanıcınızı 'input' grubuna ekleyip "
                "oturumu kapatıp açın",
                "Komutu Kopyala",
                "copy-input",
            )
            return
        if os.path.exists("/dev/uinput") and not os.access("/dev/uinput", os.W_OK):
            self._show_banner(
                "/dev/uinput yazılabilir değil — sanal aygıt yönlendirmesi "
                "için udev kuralı gerekli",
                "Komutu Kopyala",
                "copy-udev",
            )
            return
        if not daemon_ok:
            self._show_banner(
                "GestureFlow servisi çalışmıyor",
                "Servisi Başlat",
                "start-service",
            )
            return
        banner.set_revealed(False)

    def _update_disabled_banner(self):
        banner = getattr(self, "disabled_banner", None)
        if banner is not None:
            banner.set_revealed(not bool(self.cfg.get("enabled", True)))

    def _on_disabled_banner_clicked(self, _banner):
        if not self.enabled_switch.get_active():
            self.enabled_switch.set_active(True)
        elif not self.cfg.get("enabled", True):
            self._set_enabled_setting(True)

    def _on_health_banner_button(self, _banner):
        kind = getattr(self, "_banner_action", "copy-input")
        if kind == "copy-input":
            user = os.environ.get("USER") or str(os.getuid())
            self.get_clipboard().set(f"sudo usermod -aG input {user}")
            self._toast("Komut kopyalandı")
        elif kind == "copy-udev":
            self.get_clipboard().set(
                _udev_fix_command(_packaged_udev_rule()))
            self._toast("Komut kopyalandı")
        elif kind == "start-service":
            Gio.Subprocess.new(
                ["systemctl", "--user", "enable", "--now", "gestureflow"],
                Gio.SubprocessFlags.NONE,
            )
            self._toast("Servis başlatılıyor…")

            def refresh_later():
                if getattr(self, "_window_open", True):
                    self._refresh_status()
                return False

            GLib.timeout_add(1200, refresh_later)

    def _add_window_actions(self):
        def on_reload(_action, _param):
            def finished(reloaded, reason):
                if reloaded:
                    self._toast("Servis yeniden yüklendi")
                else:
                    self._toast(
                        f"Servis yeniden yüklenemedi. Neden: {reason}")

            self._dbus_call_bool_async("Reload", finished)

        actions = (
            ("reload", on_reload),
            ("import-profile", lambda *_args: self._on_import()),
            ("export-profile", lambda *_args: self._on_export()),
        )
        for name, callback in actions:
            action = Gio.SimpleAction(name=name)
            action.connect("activate", callback)
            self.add_action(action)

    # -- gestures page -----------------------------------------------------

    def _save(self, on_reload=None):
        if self._config_recovery_pending:
            self._toast(
                "Kaydetmeden önce yapılandırma kurtarmayı onaylayın")
            return False
        try:
            config_mod.save_config(self.cfg)
        except (config_mod.ConfigError, OSError) as exc:
            self._toast(f"Kaydedilemedi: {exc}")
            return False

        self._dbus_call_bool_async(
            "Reload", on_reload or self._save_reload_finished)
        return True

    def _save_reload_finished(self, reloaded, reason):
        if reloaded:
            self._toast("Değişiklikler kaydedildi ve servise gönderildi")
        else:
            self._toast(
                "Değişiklikler kaydedildi ancak servise gönderilemedi. "
                f"Neden: {reason}")

    # -- enabled switch ----------------------------------------------------

    def _sync_enabled_switch(self):
        switch = getattr(self, "enabled_switch", None)
        if switch is None:
            return
        self._enabled_refreshing = True
        try:
            switch.set_active(bool(self.cfg.get("enabled", True)))
        finally:
            self._enabled_refreshing = False
        self._update_disabled_banner()

    def _set_enabled_setting(self, enabled):
        switch = getattr(self, "enabled_switch", None)
        if switch is not None and switch.get_active() != enabled:
            switch.set_active(enabled)
        else:
            self._store_enabled_setting(enabled)

    def _store_enabled_setting(self, enabled):
        if self._config_recovery_pending:
            self._sync_enabled_switch()
            self._toast(
                "Kaydetmeden önce yapılandırma kurtarmayı onaylayın")
            return
        previous = bool(self.cfg.get("enabled", True))
        if enabled == previous:
            self._update_disabled_banner()
            return
        self.cfg["enabled"] = enabled
        try:
            config_mod.save_config(self.cfg)
        except (config_mod.ConfigError, OSError) as exc:
            self.cfg["enabled"] = previous
            self._sync_enabled_switch()
            self._toast(f"Kaydedilemedi: {exc}")
            return
        self._update_disabled_banner()

        def reload_finished(reloaded, reason):
            self._refresh_status()
            self._update_disabled_banner()
            if reloaded:
                self._toast(
                    "Jestler açıldı" if enabled else "Jestler kapatıldı")
            else:
                self._toast(
                    "Ayar kaydedildi ancak servis yeniden yükleyemedi. "
                    f"Neden: {reason}")

        self._dbus_call_bool_async("Reload", reload_finished)

    def _on_enabled_toggled(self, switch, _param):
        if self._enabled_refreshing:
            return
        if self._config_recovery_pending:
            self._sync_enabled_switch()
            self._toast(
                "Kaydetmeden önce yapılandırma kurtarmayı onaylayın")
            return
        self._store_enabled_setting(bool(switch.get_active()))

    def _offer_config_recovery(self):
        dlg = Adw.AlertDialog(
            heading="Yapılandırma dosyası geçersiz",
            body=(
                f"{self._config_error}\n\n"
                "GestureFlow dosyayı değiştirmedi. Dokunmadan bırakabilir "
                "veya özgün dosyayı "
                f"{config_mod.CONFIG_PATH}.bak olarak koruduktan sonra "
                "varsayılanlarla değiştirebilirsiniz."
            ),
        )
        dlg.add_response("keep", "Dosyayı Koru")
        dlg.add_response(
            "replace", "Yedekle ve Varsayılanı Kullan")
        dlg.set_response_appearance(
            "replace", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("keep")
        dlg.set_close_response("keep")

        def on_response(_dialog, response):
            if response != "replace":
                return
            try:
                config_mod.save_config(self.cfg, backup_corrupt=True)
            except (config_mod.ConfigError, OSError) as exc:
                self._toast(f"Yapılandırma kurtarılamadı: {exc}")
                return
            self._config_recovery_pending = False
            self._config_error = None

            def reload_finished(reloaded, reason):
                if reloaded:
                    self._toast(
                        "Bozuk yapılandırma yedeklendi; varsayılanlar "
                        "kaydedildi")
                else:
                    self._toast(
                        "Varsayılanlar kaydedildi ancak servis yeniden "
                        f"yükleyemedi. Neden: {reason}")

            self._dbus_call_bool_async("Reload", reload_finished)

        dlg.connect("response", on_response)
        dlg.present(self)

    def _set_selected_key(self, key):
        if key:
            self._selected_key = key

    # -- import / export ---------------------------------------------------

    def _on_export(self):
        dlg = Gtk.FileChooserNative(
            title="Profili dışa aktar",
            action=Gtk.FileChooserAction.SAVE,
            accept_label="_Kaydet",
            cancel_label="_İptal",
        )
        dlg.set_transient_for(self)
        dlg.set_current_name("gestureflow-profile.json")

        def on_response(dialog, response):
            if response == Gtk.ResponseType.ACCEPT:
                gfile = dialog.get_file()
                path = gfile.get_path() if gfile else None
                try:
                    config_mod.save_config(self.cfg, path)
                    self._toast(f"Profil dışa aktarıldı: {path}")
                except Exception as exc:  # noqa: BLE001
                    self._toast(f"Dışa aktarma başarısız: {exc}")
            dialog.destroy()
            self._file_dialog = None

        self._file_dialog = dlg
        dlg.connect("response", on_response)
        dlg.show()

    def _on_import(self):
        dlg = Gtk.FileChooserNative(
            title="Profili içe aktar",
            action=Gtk.FileChooserAction.OPEN,
            accept_label="_Aç",
            cancel_label="_İptal",
        )
        dlg.set_transient_for(self)
        filt = Gtk.FileFilter()
        filt.set_name("JSON profili")
        filt.add_mime_type("application/json")
        dlg.add_filter(filt)

        def on_response(dialog, response):
            if response == Gtk.ResponseType.ACCEPT:
                gfile = dialog.get_file()
                path = gfile.get_path() if gfile else None
                try:
                    with open(path, encoding="utf-8") as f:
                        raw = json.load(f)
                    if not isinstance(raw, dict):
                        self._toast(
                            f"İçe aktarma başarısız: {path} bir JSON "
                            "nesnesi değil")
                    else:
                        merged = config_mod.merge_config(raw)
                        merged["preset"] = self._match_preset(
                            merged.get("recognizer") or {})
                        needs, summary = _import_plan(self.cfg, merged)
                        if needs:
                            self._confirm_import(merged, path, summary)
                        else:
                            self._apply_imported_profile(merged, path)
                except Exception as exc:  # noqa: BLE001
                    self._toast(f"İçe aktarma başarısız: {exc}")
            dialog.destroy()
            self._file_dialog = None

        self._file_dialog = dlg
        dlg.connect("response", on_response)
        dlg.show()

    def _confirm_import(self, merged, path, summary):
        dlg = Adw.AlertDialog(
            heading="Profil içe aktarılsın mı?",
            body=f"{summary}\n\nBu profil uygulansın mı?",
        )
        dlg.add_response("cancel", "İptal")
        dlg.add_response("import", "Profili İçe Aktar")
        dlg.set_response_appearance(
            "import", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        self._import_dialog = dlg

        def on_response(_dialog, response):
            if response == "import":
                self._apply_imported_profile(merged, path)

        dlg.connect("response", on_response)
        dlg.present(self)

    def _apply_imported_profile(self, merged, path):
        self.cfg = merged
        self._refresh_presets()
        if hasattr(self, "_desktop_combo"):
            values = ["cosmic", "gnome", "kde"]
            idx = values.index(self.cfg.get("desktop_preset", "cosmic"))
            self._desktop_refreshing = True
            try:
                self._desktop_combo.set_selected(idx)
            finally:
                self._desktop_refreshing = False
        self._sync_enabled_switch()

        def reload_finished(reloaded, reason):
            if reloaded:
                self._toast(
                    f"Profil içe aktarıldı: {path} (servise gönderildi)")
            else:
                self._toast(
                    f"Profil içe aktarıldı: {path} (diske kaydedildi ancak "
                    f"servis yeniden yükleyemedi. Neden: {reason})")

        saved = self._save(reload_finished)
        self._refresh_cells()
        if hasattr(self, "_refresh_grab_switch"):
            self._refresh_grab_switch()
        if not saved:
            return

    # -- live gesture polling ---------------------------------------------

    def _fetch_live_status(self):
        """Lightweight GetStatus used for fast live-gesture feedback."""
        proxy = self._proxy()
        if proxy is None:
            return None
        try:
            res = proxy.call_sync(
                "GetStatus", None, Gio.DBusCallFlags.NONE, 500, None)
            return json.loads(res.get_child_value(0).get_string())
        except Exception:  # noqa: BLE001
            return None

    def _poll_live_gesture(self):
        if getattr(self, "_live_poll_busy", False):
            return
        if not getattr(self, "_window_open", False):
            return
        if not getattr(self, "_service_reachable", False):
            return
        if self.view_stack.get_visible_child_name() != "gestures":
            return
        self._live_poll_busy = True

        def finished(result):
            self._live_poll_busy = False
            if not getattr(self, "_window_open", False):
                return
            if isinstance(result, Exception) or result is None:
                self._service_reachable = False
                return
            self._handle_live_gesture_status(result)

        run_in_background(self._fetch_live_status, finished)

    def _live_poll_cb(self):
        if not getattr(self, "_window_open", False):
            return False
        self._poll_live_gesture()
        return True

    # -- D-Bus ---------------------------------------------------------------

    def _proxy(self):
        """Create a proxy synchronously; only called by background workers."""
        try:
            return Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
                DBUS_NAME, DBUS_PATH, DBUS_IFACE, None)
        except Exception:  # noqa: BLE001
            return None

    def _dispatch_background_pair(self, operation, callback):
        def finished(result):
            if isinstance(result, Exception):
                callback(False, str(result))
            else:
                callback(*result)

        run_in_background(operation, finished)

    def _dbus_status_async(self, callback):
        def check_status():
            proxy = self._proxy()
            if proxy is None:
                return False, _service_reason()
            try:
                proxy.call_sync(
                    "GetStatus", None, Gio.DBusCallFlags.NONE, 400, None)
                return True, None
            except Exception:  # noqa: BLE001
                return False, _service_reason()

        self._dispatch_background_pair(check_status, callback)

    def _dbus_call_bool(self, method):
        """Blocking D-Bus helper used only inside _dbus_call_bool_async."""
        proxy = self._proxy()
        if proxy is None:
            return False
        try:
            res = proxy.call_sync(
                method, None, Gio.DBusCallFlags.NONE, 800, None)
            return bool(res.get_child_value(0).get_boolean())
        except Exception:  # noqa: BLE001
            return False

    def _dbus_call_bool_async(self, method, callback):
        def call():
            ok = self._dbus_call_bool(method)
            return ok, None if ok else _service_reason()

        self._dispatch_background_pair(call, callback)

    def _dbus_test(self, key):
        """Blocking test helper; invoked only by _dbus_test_async's worker."""
        proxy = self._proxy()
        if proxy is None:
            return None
        try:
            params = GLib.Variant("(s)", (key,))
            res = proxy.call_sync(
                "TestGesture", params, Gio.DBusCallFlags.NONE, 1500, None)
            return bool(res.get_child_value(0).get_boolean())
        except Exception:  # noqa: BLE001
            return None

    def _dbus_test_async(self, key, callback):
        def call():
            result = self._dbus_test(key)
            reason = _service_reason() if result is None else None
            return result, reason

        def finished(result):
            if isinstance(result, Exception):
                callback(None, str(result))
            else:
                callback(*result)

        run_in_background(call, finished)
