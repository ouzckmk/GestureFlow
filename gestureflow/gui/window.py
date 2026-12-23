"""Main window: compact Adw shell with view-switcher header and toasts."""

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
    run_in_background,
)
from .tabs_gestures import GesturesMixin
from .tabs_service import ServiceMixin
from .tabs_settings import SettingsMixin

LIVE_POLL_MS = 400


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
        lines.append(f"Remove {len(removed)} binding(s): {', '.join(removed)}")
    if added:
        lines.append(f"Add {len(added)} binding(s): {', '.join(added)}")
    if changed:
        lines.append(f"Change {len(changed)} binding(s): {', '.join(changed)}")
    commands = [
        (k, v.get("command", ""))
        for k, v in sorted(new.items())
        if isinstance(v, dict) and v.get("action") == "command" and v.get("command")
    ]
    if commands:
        lines.append("Commands contained in this profile:")
        lines.extend(f"• {k}: {cmd}" for k, cmd in commands)
    needs = bool(removed or added or changed or commands)
    summary = "\n".join(lines) if lines else "No binding changes."
    return needs, summary


class MainWindow(GesturesMixin, SettingsMixin, ServiceMixin, Adw.ApplicationWindow):
    def __init__(self, application=None):
        kwargs = {
            "title": "GestureFlow — Touchpad Gestures",
            "default_width": 640,
            "default_height": 580,
            "resizable": False,
        }
        if application is not None:
            kwargs["application"] = application
        super().__init__(**kwargs)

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
        self._current_finger = FINGER_COUNTS[0]
        self._current_segment = FINGER_COUNTS[0]
        self._selected_key = f"swipe_{FINGER_COUNTS[0]}_left"
        self._segments = {}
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

        self.view_stack = Adw.ViewStack()
        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(self.view_stack)

        toolbar = Adw.ToolbarView()
        toolbar.set_content(self.toast_overlay)

        header = Adw.HeaderBar()
        switcher = Adw.ViewSwitcher()
        switcher.set_stack(self.view_stack)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)

        self.enabled_switch = Gtk.Switch()
        self.enabled_switch.set_active(bool(self.cfg.get("enabled", True)))
        self.enabled_switch.set_tooltip_text("Enable or disable gestures")
        self.enabled_switch.connect("notify::active", self._on_enabled_toggled)
        header.pack_end(self.enabled_switch)

        menu = Gio.Menu()
        menu.append("Reload Service", "win.reload")
        menu.append("Import Profile…", "win.import-profile")
        menu.append("Export Profile…", "win.export-profile")
        menu_button = Gtk.MenuButton()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.set_menu_model(menu)
        menu_button.set_tooltip_text("Menu")
        header.pack_end(menu_button)
        toolbar.add_top_bar(header)

        self.health_banner = Adw.Banner()
        self.health_banner.set_revealed(False)
        self.health_banner.connect("button-clicked", self._on_health_banner_button)
        toolbar.add_top_bar(self.health_banner)

        gestures_page = self.view_stack.add_titled(
            self._build_matrix_page(), "gestures", "Gestures")
        gestures_page.set_icon_name("input-touchpad-symbolic")
        detection_page = self.view_stack.add_titled(
            self._build_settings_page(), "detection", "Detection")
        detection_page.set_icon_name("preferences-system-symbolic")
        service_page = self.view_stack.add_titled(
            self._build_service_page(), "service", "Service")
        service_page.set_icon_name("system-run-symbolic")

        self.set_content(toolbar)
        self._add_window_actions()
        self._refresh_status()
        GLib.timeout_add(3000, self._refresh_status_cb)
        GLib.timeout_add(LIVE_POLL_MS, self._live_poll_cb)
        if self._config_recovery_pending:
            self._offer_config_recovery()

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
                "Add your user to the 'input' group and log out/in for touchpad access",
                "Copy Command",
                "copy-input",
            )
            return
        if os.path.exists("/dev/uinput") and not os.access("/dev/uinput", os.W_OK):
            self._show_banner(
                "/dev/uinput is not writable — the udev rule is required "
                "for virtual-device forwarding",
                "Copy Command",
                "copy-udev",
            )
            return
        if not daemon_ok:
            self._show_banner(
                "GestureFlow service is not running",
                "Start Service",
                "start-service",
            )
            return
        banner.set_revealed(False)

    def _on_health_banner_button(self, _banner):
        kind = getattr(self, "_banner_action", "copy-input")
        if kind == "copy-input":
            user = os.environ.get("USER") or str(os.getuid())
            self.get_clipboard().set(f"sudo usermod -aG input {user}")
            self._toast("Command copied")
        elif kind == "copy-udev":
            self.get_clipboard().set(
                _udev_fix_command(_packaged_udev_rule()))
            self._toast("Command copied")
        elif kind == "start-service":
            Gio.Subprocess.new(
                ["systemctl", "--user", "enable", "--now", "gestureflow"],
                Gio.SubprocessFlags.NONE,
            )
            self._toast("Starting service…")

            def refresh_later():
                self._refresh_status()
                return False

            GLib.timeout_add(1200, refresh_later)

    def _add_window_actions(self):
        def on_reload(_action, _param):
            def finished(reloaded, reason):
                if reloaded:
                    self._toast("Service reloaded")
                else:
                    self._toast(f"Could not reload service. Reason: {reason}")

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
            self._toast("Confirm configuration recovery before saving")
            return False
        try:
            config_mod.save_config(self.cfg)
        except (config_mod.ConfigError, OSError) as exc:
            self._toast(f"Could not save config: {exc}")
            return False

        self._dbus_call_bool_async("Reload", on_reload or self._save_reload_finished)
        return True

    def _save_reload_finished(self, reloaded, reason):
        if reloaded:
            self._toast("Changes saved and sent to the service")
        else:
            self._toast(f"Changes saved but not sent to the service. Reason: {reason}")

    def _on_enabled_toggled(self, switch, _param):
        if self._enabled_refreshing:
            return
        if self._config_recovery_pending:
            self._enabled_refreshing = True
            switch.set_active(bool(self.cfg.get("enabled", True)))
            self._enabled_refreshing = False
            self._toast("Confirm configuration recovery before saving")
            return
        previous = bool(self.cfg.get("enabled", True))
        self.cfg["enabled"] = bool(switch.get_active())
        try:
            config_mod.save_config(self.cfg)
        except (config_mod.ConfigError, OSError) as exc:
            self.cfg["enabled"] = previous
            self._enabled_refreshing = True
            switch.set_active(previous)
            self._enabled_refreshing = False
            self._toast(f"Could not save config: {exc}")
            return
        enabled = bool(self.cfg["enabled"])

        def reload_finished(reloaded, reason):
            self._refresh_status()
            if reloaded:
                self._toast("Service " + ("enabled" if enabled else "disabled"))
            else:
                self._toast(
                    "Setting saved, but the service could not reload it. "
                    f"Reason: {reason}")

        self._dbus_call_bool_async("Reload", reload_finished)

    def _offer_config_recovery(self):
        dlg = Adw.AlertDialog(
            heading="Configuration file is invalid",
            body=(
                f"{self._config_error}\n\n"
                "GestureFlow has not changed the file. You can keep it untouched "
                "or replace it with defaults after preserving the original as "
                f"{config_mod.CONFIG_PATH}.bak."
            ),
        )
        dlg.add_response("keep", "Keep File")
        dlg.add_response("replace", "Back Up and Use Defaults")
        dlg.set_response_appearance("replace", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("keep")
        dlg.set_close_response("keep")

        def on_response(_dialog, response):
            if response != "replace":
                return
            try:
                config_mod.save_config(self.cfg, backup_corrupt=True)
            except (config_mod.ConfigError, OSError) as exc:
                self._toast(f"Could not recover config: {exc}")
                return
            self._config_recovery_pending = False
            self._config_error = None
            def reload_finished(reloaded, reason):
                if reloaded:
                    self._toast("Corrupt config backed up; defaults saved")
                else:
                    self._toast(
                        "Defaults saved, but the service could not reload them. "
                        f"Reason: {reason}")

            self._dbus_call_bool_async("Reload", reload_finished)

        dlg.connect("response", on_response)
        dlg.present(self)

    def _set_selected_key(self, key):
        if key:
            self._selected_key = key

    # -- import / export ---------------------------------------------------

    def _on_export(self):
        dlg = Gtk.FileChooserNative(
            title="Export profile",
            action=Gtk.FileChooserAction.SAVE,
            accept_label="_Save",
            cancel_label="_Cancel",
        )
        dlg.set_transient_for(self)
        dlg.set_current_name("gestureflow-profile.json")

        def on_response(dialog, response):
            if response == Gtk.ResponseType.ACCEPT:
                gfile = dialog.get_file()
                path = gfile.get_path() if gfile else None
                try:
                    config_mod.save_config(self.cfg, path)
                    self._toast(f"Profile exported: {path}")
                except Exception as exc:  # noqa: BLE001
                    self._toast(f"Export failed: {exc}")
            dialog.destroy()
            self._file_dialog = None

        self._file_dialog = dlg
        dlg.connect("response", on_response)
        dlg.show()

    def _on_import(self):
        dlg = Gtk.FileChooserNative(
            title="Import profile",
            action=Gtk.FileChooserAction.OPEN,
            accept_label="_Open",
            cancel_label="_Cancel",
        )
        dlg.set_transient_for(self)
        filt = Gtk.FileFilter()
        filt.set_name("JSON profile")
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
                        self._toast(f"Import failed: {path} is not a JSON object")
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
                    self._toast(f"Import failed: {exc}")
            dialog.destroy()
            self._file_dialog = None

        self._file_dialog = dlg
        dlg.connect("response", on_response)
        dlg.show()

    def _confirm_import(self, merged, path, summary):
        dlg = Adw.AlertDialog(
            heading="Import profile?",
            body=f"{summary}\n\nApply this profile?",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("import", "Import Profile")
        dlg.set_response_appearance("import", Adw.ResponseAppearance.SUGGESTED)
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
        def reload_finished(reloaded, reason):
            if reloaded:
                self._toast(f"Profile imported: {path} (sent to service)")
            else:
                self._toast(
                    f"Profile imported: {path} (saved to disk, but the service "
                    f"could not reload it. Reason: {reason})")

        saved = self._save(reload_finished)
        self.enabled_switch.set_active(bool(self.cfg.get("enabled", True)))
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
            res = proxy.call_sync("GetStatus", None, Gio.DBusCallFlags.NONE, 500, None)
            return json.loads(res.get_child_value(0).get_string())
        except Exception:  # noqa: BLE001
            return None

    def _poll_live_gesture(self):
        if getattr(self, "_live_poll_busy", False):
            return
        if not getattr(self, "_service_reachable", False):
            return
        if self.view_stack.get_visible_child_name() != "gestures":
            return
        self._live_poll_busy = True

        def finished(result):
            self._live_poll_busy = False
            if isinstance(result, Exception) or result is None:
                self._service_reachable = False
                return
            self._handle_live_gesture_status(result)

        run_in_background(self._fetch_live_status, finished)

    def _live_poll_cb(self):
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
                proxy.call_sync("GetStatus", None, Gio.DBusCallFlags.NONE, 400, None)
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
            res = proxy.call_sync(method, None, Gio.DBusCallFlags.NONE, 800, None)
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
            res = proxy.call_sync("TestGesture", params, Gio.DBusCallFlags.NONE, 1500, None)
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
