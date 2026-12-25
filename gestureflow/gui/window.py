"""Main window: compact Adw shell with segmented navigation and toasts."""

import copy
import json
import os

from gi.repository import Adw, Gio, GLib, Gtk

from .. import __version__
from .. import config as config_mod
from .common import (
    APP_NAME,
    DBUS_IFACE,
    DBUS_NAME,
    DBUS_PATH,
    _service_reason,
    gesture_key_label,
    install_theme_css,
    run_in_background,
    segment_box,
    sentence_case,
    set_accessible_label,
)
from .tabs_gestures import GesturesMixin
from .tabs_service import ServiceMixin
from .tabs_settings import SettingsMixin, match_preset

LIVE_POLL_MS = 400
STATUS_REFRESH_MS = 3000
NARROW_CONDITION = "max-width: 640sp"
WEBSITE = "https://github.com/ouzckmk/GestureFlow"

NAV_ITEMS = (
    ("gestures", "Gestures"),
    ("detection", "Detection"),
    ("service", "Service"),
)

# (action, accelerators, title) - also listed in the shortcuts window.
SHORTCUTS = (
    ("show-gestures", ("<Alt>1",), "Gestures"),
    ("show-detection", ("<Alt>2",), "Detection"),
    ("show-service", ("<Alt>3",), "Service"),
    ("undo", ("<Control>z",), "Undo last change"),
    ("import-profile", ("<Control>o",), "Import profile"),
    ("export-profile", ("<Control>s",), "Export profile"),
    ("shortcuts", ("<Control>question",), "Keyboard shortcuts"),
    ("close", ("<Control>w", "<Control>q"), "Close window"),
)


def _import_plan(current_cfg, new_cfg):
    """Summarize what an imported profile changes.

    Returns (needs_confirmation, summary). Confirmation is required when
    anything would change or when the profile contains any ``command``
    actions.
    """
    old = (current_cfg or {}).get("bindings") or {}
    new = (new_cfg or {}).get("bindings") or {}
    removed = sorted(k for k in old if k not in new)
    added = sorted(k for k in new if k not in old)
    changed = sorted(k for k in new if k in old and new[k] != old[k])
    other = any(
        (current_cfg or {}).get(section) != (new_cfg or {}).get(section)
        for section in ("enabled", "recognizer", "desktop_preset", "device"))

    lines = []
    for verb, keys in (
            ("Removes", removed), ("Adds", added), ("Changes", changed)):
        if keys:
            names = ", ".join(gesture_key_label(k) for k in keys)
            lines.append(f"{verb} {len(keys)}: {names}")
    if other:
        lines.append("Also replaces detection, desktop and touchpad settings")
    commands = [
        (k, v["command"])
        for k, v in sorted(new.items())
        if v.get("action") == "command" and v.get("command")
    ]
    if commands:
        lines.append("Commands this profile can run:")
        lines.extend(
            f"• {sentence_case(gesture_key_label(k))}: {cmd}"
            for k, cmd in commands)
    return bool(lines), "\n".join(lines) or "This profile changes nothing."


def shortcuts_window_xml():
    """GtkBuilder XML for the keyboard shortcuts window."""
    rows = "".join(
        f"""<child><object class="GtkShortcutsShortcut">
        <property name="title">{title}</property>
        <property name="accelerator">{GLib.markup_escape_text(" ".join(keys))}</property>
        </object></child>"""
        for _action, keys, title in SHORTCUTS)
    return f"""<interface><object class="GtkShortcutsWindow" id="window">
      <property name="modal">true</property>
      <child><object class="GtkShortcutsSection">
        <property name="section-name">main</property>
        <child><object class="GtkShortcutsGroup">
          <property name="title">{APP_NAME}</property>{rows}
        </object></child>
      </object></child>
    </object></interface>"""


class MainWindow(GesturesMixin, SettingsMixin, ServiceMixin, Adw.ApplicationWindow):
    def __init__(self, application=None):
        kwargs = {
            "title": APP_NAME,
            "default_width": 760,
            "default_height": 740,
            "icon_name": "gestureflow",
        }
        if application is not None:
            kwargs["application"] = application
        super().__init__(**kwargs)
        # Below this the list view no longer fits its controls.
        self.set_size_request(360, 420)

        install_theme_css()
        self._style_manager = Adw.StyleManager.get_default()
        self._style_handlers = [
            self._style_manager.connect(signal, self._sync_theme_classes)
            for signal in ("notify::dark", "notify::high-contrast")]
        self._sync_theme_classes()

        self._window_open = True
        self._config_recovery_pending = False
        self._config_error = None
        try:
            self.cfg = config_mod.load_config()
        except config_mod.ConfigError as exc:
            self.cfg = config_mod.default_config()
            self._config_recovery_pending = True
            self._config_error = str(exc)
        self._undo_cfg = None
        self._current_toast = None
        self._nav_syncing = False
        self._enabled_refreshing = False
        self._file_dialog = None
        self._service_reachable = False
        self._last_status = None
        self._live_poll_busy = False
        self._last_gesture_key = None

        self.view_stack = Adw.ViewStack()
        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(self.view_stack)

        toolbar = Adw.ToolbarView()
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        toolbar.set_content(content)
        self._build_navigation(toolbar)

        self.disabled_banner = Adw.Banner(
            title="Gestures are turned off", button_label="Turn On")
        self.disabled_banner.connect(
            "button-clicked", lambda _b: self.enabled_switch.set_active(True))
        content.append(self.disabled_banner)

        self.health_banner = Adw.Banner()
        self.health_banner.connect(
            "button-clicked",
            lambda _b: self.view_stack.set_visible_child_name("service"))
        self._health_problem = False
        content.append(self.health_banner)
        self.toast_overlay.set_vexpand(True)
        content.append(self.toast_overlay)

        for name, page in (
                ("gestures", self._build_matrix_page()),
                ("detection", self._build_settings_page()),
                ("service", self._build_service_page())):
            self.view_stack.add_named(page, name)
        self.view_stack.connect(
            "notify::visible-child-name", self._on_view_changed)
        self._on_view_changed()

        self.set_content(toolbar)
        breakpoint_ = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse(NARROW_CONDITION))
        breakpoint_.connect("apply", lambda _b: self._set_narrow(True))
        breakpoint_.connect("unapply", lambda _b: self._set_narrow(False))
        self.add_breakpoint(breakpoint_)

        self._add_window_actions()
        self._update_disabled_banner()
        self._refresh_status()
        self._refresh_autostart()
        self._status_timer_id = GLib.timeout_add(
            STATUS_REFRESH_MS, self._refresh_status_cb)
        self._live_timer_id = GLib.timeout_add(
            LIVE_POLL_MS, self._live_poll_cb)
        self.connect("close-request", self._on_close_request)
        if self._config_recovery_pending:
            self._offer_config_recovery()

    # -- header / navigation -----------------------------------------------

    def _build_navigation(self, toolbar):
        """Segmented tabs in the header, or at the bottom when narrow."""
        header = Adw.HeaderBar()
        self._nav_box, top_buttons = segment_box(
            NAV_ITEMS, self._on_nav_toggled)
        self._nav_box.set_halign(Gtk.Align.CENTER)
        self._nav_box.set_size_request(360, -1)
        self._nav_title = Adw.WindowTitle(title=APP_NAME)
        header.set_title_widget(self._nav_box)
        self._header = header

        self._menu_button = Gtk.MenuButton(
            icon_name="open-menu-symbolic", tooltip_text="Menu", primary=True)
        set_accessible_label(self._menu_button, "Menu")
        self._menu_button.set_popover(self._build_menu_popover())
        header.pack_end(self._menu_button)
        toolbar.add_top_bar(header)

        self._bottom_nav, bottom_buttons = segment_box(
            NAV_ITEMS, self._on_nav_toggled)
        for side in ("top", "bottom", "start", "end"):
            getattr(self._bottom_nav, f"set_margin_{side}")(8)
        self._bottom_nav.set_visible(False)
        toolbar.add_bottom_bar(self._bottom_nav)
        self._nav_buttons = {
            name: (top_buttons[name], bottom_buttons[name])
            for name, _label in NAV_ITEMS}

    def _build_menu_popover(self):
        popover = Gtk.Popover(has_arrow=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_size_request(230, -1)

        switch_row = Gtk.Box(spacing=12)
        switch_row.set_margin_top(4)
        switch_row.set_margin_bottom(6)
        switch_row.set_margin_start(8)
        switch_row.set_margin_end(8)
        switch_label = Gtk.Label(label="Gestures enabled", xalign=0)
        switch_label.set_hexpand(True)
        switch_row.append(switch_label)
        self.enabled_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.enabled_switch.set_active(bool(self.cfg.get("enabled", True)))
        set_accessible_label(self.enabled_switch, "Gestures enabled")
        self.enabled_switch.connect("notify::active", self._on_enabled_toggled)
        switch_row.append(self.enabled_switch)
        box.append(switch_row)

        for section in (
                (("Import Profile…", "import-profile"),
                 ("Export Profile…", "export-profile"),
                 ("Reset to Defaults…", "reset")),
                (("Keyboard Shortcuts", "shortcuts"),
                 (f"About {APP_NAME}", "about"))):
            separator = Gtk.Separator()
            separator.set_margin_top(4)
            separator.set_margin_bottom(4)
            box.append(separator)
            for text, action_name in section:
                button = Gtk.Button(action_name=f"win.{action_name}")
                button.add_css_class("flat")
                button.add_css_class("gf-menu-item")
                button.set_child(Gtk.Label(label=text, xalign=0))
                button.connect("clicked", lambda _b: popover.popdown())
                box.append(button)
        popover.set_child(box)
        return popover

    def _on_nav_toggled(self, btn, name):
        if btn.get_active() and not self._nav_syncing:
            self.view_stack.set_visible_child_name(name)

    def _on_view_changed(self, *_args):
        visible = self.view_stack.get_visible_child_name()
        self._nav_syncing = True
        try:
            for button in self._nav_buttons[visible]:
                button.set_active(True)
        finally:
            self._nav_syncing = False
        self._sync_health_banner()

    # -- appearance / window lifetime ---------------------------------------

    def _sync_theme_classes(self, *_args):
        for name, active in (
                ("gf-dark", self._style_manager.get_dark()),
                ("gf-contrast", self._style_manager.get_high_contrast())):
            self._toggle_class(self, name, active)

    def _set_narrow(self, narrow):
        self._toggle_class(self, "gf-narrow", narrow)
        self._header.set_title_widget(
            self._nav_title if narrow else self._nav_box)
        self._bottom_nav.set_visible(narrow)
        self._set_gestures_narrow(narrow)

    def _on_close_request(self, *_args):
        self._flush_pending_settings()
        self._window_open = False
        for source_id in (self._status_timer_id, self._live_timer_id):
            GLib.source_remove(source_id)
        for handler in self._style_handlers:
            self._style_manager.disconnect(handler)
        self._clear_gesture_highlight()
        return False

    # -- feedback -----------------------------------------------------------

    def _toast(self, message, undo=False):
        """Show one toast at a time, so feedback never lags behind."""
        if self._current_toast is not None:
            self._current_toast.dismiss()
        toast = Adw.Toast(title=message, use_markup=False)
        toast.set_timeout(5 if undo or len(message) > 60 else 3)
        if undo:
            toast.set_button_label("Undo")
            toast.set_action_name("win.undo")
        toast.connect("dismissed", self._on_toast_dismissed)
        self._current_toast = toast
        self.toast_overlay.add_toast(toast)

    def _on_toast_dismissed(self, toast):
        if self._current_toast is toast:
            self._current_toast = None

    def _update_health_banner(self, daemon_ok, access, uinput):
        problems = (
            (access == "missing", "GestureFlow needs access to your touchpad"),
            (access == "relogin", "Log out and back in to finish the setup"),
            (uinput != "ok", "GestureFlow cannot send shortcuts yet"),
            (not daemon_ok, "The GestureFlow service is not running"),
        )
        title = next((text for active, text in problems if active), None)
        self._health_problem = title is not None
        if title:
            self.health_banner.set_title(title)
            self.health_banner.set_button_label("Show Details")
        self._sync_health_banner()

    def _sync_health_banner(self):
        # The Service tab explains the same problem in full.
        self.health_banner.set_revealed(
            self._health_problem
            and self.view_stack.get_visible_child_name() != "service")

    def _update_disabled_banner(self):
        self.disabled_banner.set_revealed(
            not bool(self.cfg.get("enabled", True)))

    # -- actions --------------------------------------------------------------

    def _add_window_actions(self):
        def show(name):
            return lambda: self.view_stack.set_visible_child_name(name)

        callbacks = {
            "show-gestures": show("gestures"),
            "show-detection": show("detection"),
            "show-service": show("service"),
            "undo": self._undo,
            "import-profile": self._on_import,
            "export-profile": self._on_export,
            "reset": self._confirm_reset,
            "shortcuts": self._show_shortcuts,
            "about": self._show_about,
            "close": self.close,
        }
        for name, callback in callbacks.items():
            action = Gio.SimpleAction(name=name)
            action.connect(
                "activate", lambda _a, _p, callback=callback: callback())
            self.add_action(action)
        self.lookup_action("undo").set_enabled(False)
        application = self.get_application()
        if application is not None:
            for name, accelerators, _title in SHORTCUTS:
                application.set_accels_for_action(
                    f"win.{name}", list(accelerators))

    def _show_shortcuts(self):
        window = Gtk.Builder.new_from_string(
            shortcuts_window_xml(), -1).get_object("window")
        window.set_transient_for(self)
        window.present()

    def _show_about(self):
        status = self._last_status or {}
        about = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon="gestureflow",
            version=__version__,
            developer_name="GestureFlow contributors",
            comments="Touchpad gestures for Linux: volume, brightness, "
                     "windows, workspaces and more.",
            website=WEBSITE,
            issue_url=f"{WEBSITE}/issues/new/choose",
            license_type=Gtk.License.MIT_X11,
            copyright="© 2026 GestureFlow contributors",
        )
        gtk = (Gtk.get_major_version(), Gtk.get_minor_version(),
               Gtk.get_micro_version())
        adw = (Adw.get_major_version(), Adw.get_minor_version(),
               Adw.get_micro_version())
        facts = {
            "GestureFlow": __version__,
            "GTK": ".".join(map(str, gtk)),
            "libadwaita": ".".join(map(str, adw)),
            "Desktop": os.environ.get("XDG_CURRENT_DESKTOP", "unknown"),
            "Session": os.environ.get("XDG_SESSION_TYPE", "unknown"),
            "Desktop shortcuts": self.cfg.get("desktop_preset"),
            "Desktop shortcuts in use": status.get("desktop", "unknown"),
            "Touchpad": status.get("device_name") or "not found",
            "Service": "running" if self._last_status else "not running",
        }
        about.set_debug_info(
            "\n".join(f"{name}: {value}" for name, value in facts.items()))
        about.set_debug_info_filename("gestureflow-debug.txt")
        about.present(self)

    # -- saving -------------------------------------------------------------

    def _refresh_all(self):
        """Show ``self.cfg`` in every control."""
        self._refresh_cells()
        self._refresh_settings()
        self._sync_enabled_switch()

    def _commit_config(self, cfg, message, undoable=True):
        """Save a changed configuration, then tell the service.

        On failure nothing changes: the controls return to the saved values.
        """
        if self._config_recovery_pending:
            self._refresh_all()
            self._toast("Repair the configuration file before making changes")
            return False
        try:
            config_mod.save_config(cfg)
        except (config_mod.ConfigError, OSError) as exc:
            self._refresh_all()
            self._toast(f"Could not save. {exc}")
            return False
        previous, self.cfg = self.cfg, cfg
        self._undo_cfg = previous if undoable else None
        self.lookup_action("undo").set_enabled(undoable)
        self._refresh_all()

        def reload_finished(reloaded, _reason):
            if not getattr(self, "_window_open", True):
                return
            text = message if reloaded \
                else f"{message}. Applies when the service starts."
            # A newer change may have replaced this one's undo step.
            self._toast(text, undo=undoable and self._undo_cfg is previous)
            self._refresh_status()

        self._dbus_call_bool_async("Reload", reload_finished)
        return True

    def _undo(self):
        if self._undo_cfg is not None:
            self._commit_config(
                self._undo_cfg, "Change undone", undoable=False)

    def _confirm_reset(self):
        dlg = Adw.AlertDialog(
            heading="Reset to defaults?",
            body="All gestures and detection settings return to their "
                 "defaults. Export your profile first to keep a copy.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("reset", "Reset")
        dlg.set_response_appearance(
            "reset", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def on_response(_dialog, response):
            if response == "reset":
                cfg = config_mod.default_config()
                # Keep a manually chosen touchpad: it describes the hardware.
                device = self.cfg.get("device") or {}
                for field in ("match_name", "path"):
                    if device.get(field):
                        cfg["device"][field] = device[field]
                self._commit_config(cfg, "Defaults restored")

        dlg.connect("response", on_response)
        dlg.present(self)

    # -- enabled switch ----------------------------------------------------

    def _sync_enabled_switch(self):
        self._enabled_refreshing = True
        try:
            self.enabled_switch.set_active(bool(self.cfg.get("enabled", True)))
        finally:
            self._enabled_refreshing = False
        self._update_disabled_banner()

    def _on_enabled_toggled(self, switch, _param):
        if self._enabled_refreshing:
            return
        cfg = copy.deepcopy(self.cfg)
        cfg["enabled"] = switch.get_active()
        self._commit_config(
            cfg, "Gestures turned on" if cfg["enabled"]
            else "Gestures turned off", undoable=False)

    def _offer_config_recovery(self):
        dlg = Adw.AlertDialog(
            heading="Configuration file is invalid",
            body=(
                f"{self._config_error}\n\n"
                "The file was not changed. Keep it to repair it yourself, or "
                "start from the defaults. The original is then saved as "
                f"{config_mod.CONFIG_PATH}.bak."
            ),
        )
        dlg.add_response("keep", "Keep File")
        dlg.add_response(
            "replace", "Back Up and Use Defaults")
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
                self._toast(f"Could not replace the file. {exc}")
                return
            self._config_recovery_pending = False
            self._config_error = None

            def reload_finished(_reloaded, _reason):
                self._toast("Defaults saved. The old file is in config.json.bak")
                self._refresh_status()

            self._dbus_call_bool_async("Reload", reload_finished)

        dlg.connect("response", on_response)
        dlg.present(self)

    # -- import / export ---------------------------------------------------

    def _on_export(self):
        dlg = Gtk.FileChooserNative(
            title="Export Profile",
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
                    if path is None:
                        raise OSError("Choose a folder on this computer.")
                    config_mod.save_config(self.cfg, path)
                    self._toast(f"Profile exported to {os.path.basename(path)}")
                except (config_mod.ConfigError, OSError) as exc:
                    self._toast(f"Could not export the profile. {exc}")
            dialog.destroy()
            self._file_dialog = None

        self._file_dialog = dlg
        dlg.connect("response", on_response)
        dlg.show()

    def _on_import(self):
        dlg = Gtk.FileChooserNative(
            title="Import Profile",
            action=Gtk.FileChooserAction.OPEN,
            accept_label="_Open",
            cancel_label="_Cancel",
        )
        dlg.set_transient_for(self)
        filt = Gtk.FileFilter()
        filt.set_name("JSON profile")
        filt.add_mime_type("application/json")
        filt.add_pattern("*.json")
        dlg.add_filter(filt)

        def on_response(dialog, response):
            if response == Gtk.ResponseType.ACCEPT:
                gfile = dialog.get_file()
                path = gfile.get_path() if gfile else None
                self._load_profile(path)
            dialog.destroy()
            self._file_dialog = None

        self._file_dialog = dlg
        dlg.connect("response", on_response)
        dlg.show()

    def _load_profile(self, path):
        try:
            if path is None:
                raise OSError("Choose a file on this computer.")
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
        except OSError as exc:
            self._toast(f"Could not import the profile. {exc}")
            return
        except ValueError:
            raw = None
        if not isinstance(raw, dict) or "bindings" not in raw:
            self._toast("This file is not a GestureFlow profile")
            return
        merged = config_mod.merge_config(raw)
        merged["preset"] = match_preset(merged.get("recognizer") or {})
        needs, summary = _import_plan(self.cfg, merged)
        if needs:
            self._confirm_import(merged, summary)
        else:
            self._toast(summary)

    def _confirm_import(self, merged, summary):
        dlg = Adw.AlertDialog(heading="Import profile?", body=summary)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("import", "Import")
        dlg.set_response_appearance(
            "import", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def on_response(_dialog, response):
            if response == "import":
                self._commit_config(merged, "Profile imported")

        dlg.connect("response", on_response)
        dlg.present(self)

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
