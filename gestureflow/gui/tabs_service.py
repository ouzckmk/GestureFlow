"""Service tab: daemon status, setup checks and technical details."""

import json
import os
import subprocess

from gi.repository import Adw, Gio, GLib, Gtk

from .common import (
    SERVICE_UNIT,
    compact_gesture,
    describe_unit_problem,
    query_service_unit,
    run_in_background,
    sentence_case,
    set_accessible_label,
)
from .health import (
    input_group_command,
    input_group_state,
    packaged_udev_rule,
    udev_fix_command,
    uinput_state,
)

LOG_LINE_COUNT = "200"

STATE_STYLES = {
    # state: (title, icon, css class)
    "checking": ("Checking…", "content-loading-symbolic", "dim-label"),
    "running": ("Running", "emblem-ok-symbolic", "success"),
    "paused": ("Paused", "media-playback-pause-symbolic", "warning"),
    "stopped": ("Not Running", "dialog-warning-symbolic", "error"),
    "no-touchpad": ("No Touchpad Found", "dialog-warning-symbolic", "error"),
    "restarting": ("Restarting…", "content-loading-symbolic", "dim-label"),
}

DETAIL_ROWS = (
    "Touchpad", "Device path", "Running for", "Memory", "Gestures detected",
    "Actions run", "Last gesture", "Last response time",
    "Slowest response time", "Assigned gestures",
)


def human_duration(seconds):
    """Round an uptime to its two largest units, e.g. '1 h 23 min'."""
    seconds = int(seconds or 0)
    if seconds < 60:
        return f"{seconds} s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} h {minutes} min"
    days, hours = divmod(hours, 24)
    return f"{days} d {hours} h"


def status_details(data):
    """Text for each details row from a GetStatus payload."""
    last = data.get("last_gesture")
    return {
        "Touchpad": data.get("device_name") or "–",
        "Device path": data.get("device_path") or "–",
        "Running for": human_duration(data.get("uptime_s")),
        "Memory": f"{(data.get('rss_kb') or 0) / 1024:.1f} MB",
        "Gestures detected": str(data.get("recognized") or 0),
        "Actions run": str(data.get("dispatched") or 0),
        "Last gesture": sentence_case(compact_gesture(last)) if last else "–",
        "Last response time": f"{data.get('last_dispatch_ms') or 0} ms",
        "Slowest response time": f"{data.get('max_dispatch_ms') or 0} ms",
        "Assigned gestures": str(data.get("bindings") or 0),
    }


class ServiceMixin:
    def _build_service_page(self):
        page = Adw.PreferencesPage()
        page.add(self._build_status_group())
        page.add(self._build_setup_group())
        page.add(self._build_details_group())
        return page

    def _build_status_group(self):
        group = Adw.PreferencesGroup()
        card = Gtk.Box(spacing=16)
        card.add_css_class("card")

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        for side in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{side}")(18)
        content.set_hexpand(True)

        top = Gtk.Box(spacing=16)
        self._svc_status_icon = Gtk.Image()
        self._svc_status_icon.add_css_class("gf-status-icon")
        self._svc_status_icon.set_valign(Gtk.Align.CENTER)
        top.append(self._svc_status_icon)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_hexpand(True)
        self._svc_status_title = Gtk.Label(xalign=0, wrap=True)
        self._svc_status_title.add_css_class("title-2")
        text.append(self._svc_status_title)
        self._svc_status_detail = Gtk.Label(xalign=0, wrap=True)
        self._svc_status_detail.add_css_class("dim-label")
        text.append(self._svc_status_detail)
        top.append(text)
        content.append(top)

        actions = Gtk.Box(spacing=8)
        self._svc_restart_btn = Gtk.Button()
        self._svc_restart_btn.connect("clicked", self._on_restart_clicked)
        actions.append(self._svc_restart_btn)
        self._svc_copy_btn = Gtk.Button()
        self._svc_copy_btn.set_child(Adw.ButtonContent(
            icon_name="edit-copy-symbolic", label="Copy Logs"))
        self._svc_copy_btn.set_tooltip_text(
            f"Copy the last {LOG_LINE_COUNT} log lines for a bug report")
        self._svc_copy_btn.connect("clicked", self._on_copy_logs_clicked)
        actions.append(self._svc_copy_btn)
        content.append(actions)
        card.append(content)
        group.add(card)
        self._set_service_state("checking", "Connecting to the service…")
        return group

    def _build_setup_group(self):
        group = Adw.PreferencesGroup(title="Setup")
        self._autostart_refreshing = False
        self._autostart_switch = Adw.SwitchRow(
            title="Start at Login",
            subtitle="Gestures work as soon as you log in")
        self._autostart_switch.set_sensitive(False)
        self._autostart_switch.connect(
            "notify::active", self._on_autostart_toggled)
        group.add(self._autostart_switch)
        self._setup_rows = {
            "input": self._make_setup_row(
                group, "Touchpad access",
                lambda: input_group_command(self._user_name())),
            "uinput": self._make_setup_row(
                group, "Virtual keyboard and touchpad",
                lambda: udev_fix_command(packaged_udev_rule())),
        }
        return group

    def _make_setup_row(self, group, title, command):
        row = Adw.ActionRow(title=title)
        row.set_use_markup(False)
        icon = Gtk.Image()
        row.add_prefix(icon)
        button = Gtk.Button(label="Copy Command")
        button.set_valign(Gtk.Align.CENTER)
        button.set_tooltip_text("Paste it into a terminal to fix this")
        button.connect("clicked", lambda _b: self._copy_text(
            command(), "Command copied. Paste it into a terminal."))
        row.add_suffix(button)
        group.add(row)
        return {"row": row, "icon": icon, "button": button}

    def _build_details_group(self):
        group = Adw.PreferencesGroup()
        expander = Adw.ExpanderRow(
            title="Details", subtitle="Touchpad, memory and response times")
        self._svc_details = expander
        self._svc_rows = {}
        for title in DETAIL_ROWS:
            row = Adw.ActionRow(title=title)
            value = Gtk.Label(label="–", xalign=1, wrap=True, selectable=True)
            value.set_justify(Gtk.Justification.RIGHT)
            value.add_css_class("dim-label")
            value.add_css_class("numeric")
            value.set_hexpand(True)
            value.set_can_focus(False)
            row.add_suffix(value)
            expander.add_row(row)
            self._svc_rows[title] = value
        group.add(expander)
        return group

    # -- setup checks --------------------------------------------------------

    @staticmethod
    def _user_name():
        return GLib.get_user_name() or str(os.getuid())

    def _copy_text(self, text, message):
        self.get_clipboard().set(text)
        self._toast(message)

    def _setup_problems(self, touchpad_found):
        """Current (input, uinput) states; a working touchpad proves access."""
        access = "ok" if touchpad_found else input_group_state()
        return access, uinput_state()

    def _refresh_setup_rows(self, access, uinput):
        self._set_setup_row("input", access, {
            "ok": "GestureFlow can read your touchpad",
            "relogin": "Log out and back in to finish the setup",
            "missing": "Your user is not in the “input” group. Run the "
                       "command, then log out and back in.",
        })
        self._set_setup_row("uinput", uinput, {
            "ok": "GestureFlow can send shortcuts and pointer movement",
            "missing": "The uinput module is not loaded, so shortcuts cannot "
                       "be sent.",
            "denied": "/dev/uinput is not writable, so shortcuts cannot be "
                      "sent.",
        })

    def _set_setup_row(self, name, state, descriptions):
        widgets = self._setup_rows[name]
        ok = state == "ok"
        widgets["row"].set_subtitle(descriptions[state])
        icon = widgets["icon"]
        icon.set_from_icon_name(
            "object-select-symbolic" if ok else "dialog-warning-symbolic")
        icon.remove_css_class("warning" if ok else "success")
        icon.add_css_class("success" if ok else "warning")
        widgets["button"].set_visible(state not in ("ok", "relogin"))

    # -- start at login --------------------------------------------------------

    def _refresh_autostart(self):
        def finished(unit):
            if getattr(self, "_window_open", True):
                self._show_autostart(unit)

        run_in_background(query_service_unit, finished)

    def _show_autostart(self, unit):
        state = unit.get("UnitFileState") if isinstance(unit, dict) else None
        self._autostart_refreshing = True
        try:
            self._autostart_switch.set_active(state == "enabled")
        finally:
            self._autostart_refreshing = False
        self._autostart_switch.set_sensitive(state in ("enabled", "disabled"))

    def _on_autostart_toggled(self, switch, _param=None):
        if self._autostart_refreshing:
            return
        enable = switch.get_active()
        switch.set_sensitive(False)

        def finished(problem):
            if problem:
                self._toast(f"Could not change this setting. {problem}")
            else:
                self._toast("GestureFlow starts at login" if enable
                            else "GestureFlow no longer starts at login")
            self._refresh_autostart()

        self._systemctl(["enable" if enable else "disable"], finished)

    def _systemctl(self, arguments, callback):
        """Run systemctl for the unit; calls back with an error or None."""
        def run():
            proc = subprocess.run(
                ["systemctl", "--user", *arguments, SERVICE_UNIT],
                check=False, capture_output=True, text=True, timeout=15)
            if proc.returncode == 0:
                return None
            return (proc.stderr or proc.stdout or "").strip() \
                or f"systemctl exited with code {proc.returncode}."

        run_in_background(run, lambda result: callback(
            str(result) if isinstance(result, Exception) else result))

    # -- status card -----------------------------------------------------------

    def _set_service_state(self, state, detail):
        title, icon_name, css_class = STATE_STYLES[state]
        self._svc_status_title.set_text(title)
        self._svc_status_icon.set_from_icon_name(icon_name)
        for name in ("success", "warning", "error", "dim-label"):
            self._svc_status_icon.remove_css_class(name)
        self._svc_status_icon.add_css_class(css_class)
        self._svc_status_detail.set_text(detail)
        stopped = state == "stopped"
        self._svc_restart_btn.set_child(Adw.ButtonContent(
            icon_name="media-playback-start-symbolic" if stopped
            else "view-refresh-symbolic",
            label="Start" if stopped else "Restart"))
        if stopped:
            self._svc_restart_btn.add_css_class("suggested-action")
        else:
            self._svc_restart_btn.remove_css_class("suggested-action")
        set_accessible_label(
            self._svc_restart_btn,
            "Start service" if stopped else "Restart service")

    def _schedule_status_refresh(self, delay_ms):
        def refresh_later():
            if getattr(self, "_window_open", True):
                self._refresh_status()
            return False

        GLib.timeout_add(delay_ms, refresh_later)

    def _on_restart_clicked(self, _btn=None):
        if getattr(self, "_svc_restart_busy", False):
            return
        self._svc_restart_busy = True
        self._service_reachable = False
        self._svc_restart_btn.set_sensitive(False)
        self._set_service_state(
            "restarting", "Waiting for the service to answer…")

        def finished(problem):
            self._svc_restart_busy = False
            self._svc_restart_btn.set_sensitive(True)
            if problem:
                self._toast(f"Could not start the service. {problem}")
                self._refresh_status()
                return
            self._schedule_status_refresh(600)
            self._schedule_status_refresh(1800)

        self._systemctl(["restart"], finished)

    def _on_copy_logs_clicked(self, _btn=None):
        self._svc_copy_btn.set_sensitive(False)

        def read_logs():
            proc = subprocess.run(
                ["journalctl", "--user", "-u", SERVICE_UNIT,
                 "-n", LOG_LINE_COUNT, "--no-pager"],
                check=False, capture_output=True, text=True, timeout=5)
            return (proc.stdout or "").strip(), (proc.stderr or "").strip()

        def finished(result):
            self._svc_copy_btn.set_sensitive(True)
            if isinstance(result, Exception):
                self._toast(f"Could not read the logs. {result}")
                return
            text, error = result
            if text and text != "-- No entries --":
                self._copy_text(text, "Logs copied")
            elif error:
                self._toast(f"Could not read the logs. {error}")
            else:
                self._toast("The service has no logs yet")

        run_in_background(read_logs, finished)

    # -- polling -----------------------------------------------------------------

    def _refresh_status(self):
        if not getattr(self, "_window_open", True):
            return
        request_id = getattr(self, "_status_refresh_id", 0) + 1
        self._status_refresh_id = request_id

        def apply_if_current(result):
            if (request_id == self._status_refresh_id
                    and getattr(self, "_window_open", True)):
                self._apply_service_status(result)

        run_in_background(self._fetch_service_status, apply_if_current)

    def _fetch_service_status(self):
        """Blocking D-Bus and systemctl work, dispatched through a worker."""
        proxy = self._proxy()
        if proxy is not None:
            try:
                res = proxy.call_sync(
                    "GetStatus", None, Gio.DBusCallFlags.NONE, 800, None)
                return json.loads(res.get_child_value(0).get_string()), None
            except (GLib.Error, ValueError):
                pass
        return None, describe_unit_problem(query_service_unit())

    def _apply_service_status(self, result):
        if getattr(self, "_svc_restart_busy", False):
            return
        data, reason = (None, str(result)) if isinstance(result, Exception) \
            else result
        self._last_status = data
        self._service_reachable = data is not None
        touchpad = bool(data and data.get("device_path"))
        access, uinput = self._setup_problems(touchpad)
        self._refresh_setup_rows(access, uinput)
        self._update_health_banner(data is not None, access, uinput)

        if data is None:
            self._set_service_state("stopped", reason)
            details = {}
        else:
            details = status_details(data)
            if not touchpad:
                self._set_service_state(
                    "no-touchpad",
                    "Connect a touchpad, or fix the setup steps below."
                    if (access, uinput) != ("ok", "ok")
                    else "Connect a touchpad. It is picked up automatically.")
            elif data.get("enabled") is False:
                self._set_service_state("paused", "Gestures are turned off")
            else:
                self._set_service_state("running", "Gestures are ready to use")
            self._set_detected_desktop(data.get("desktop"))
        for title, label in self._svc_rows.items():
            label.set_text(details.get(title, "–"))
        self._handle_live_gesture_status(
            data or {"last_gesture": None, "dispatched": None})

    def _refresh_status_cb(self):
        if not getattr(self, "_window_open", True):
            return False
        self._refresh_status()
        return True
