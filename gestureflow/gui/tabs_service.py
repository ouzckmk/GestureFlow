"""Service Status tab: live daemon status with failure reasons."""

import json

from gi.repository import Adw, Gio, Gtk

from .common import ACTION_LABELS, _service_reason


def _human_gesture(value):
    """Format 'swipe_4_right -> volume_up' as '4F Swipe Right → Volume Up'."""
    if not value:
        return "-"
    parts = [p.strip() for p in str(value).split("->", 1)]
    if len(parts) != 2:
        return str(value)
    key, action = parts
    label = ACTION_LABELS.get(action, action)
    bits = key.split("_")
    gesture = key
    if key.startswith("swipe_") and len(bits) == 3:
        gesture = f"{bits[1]}F Swipe {bits[2].title()}"
    elif key.startswith("pinch_") and len(bits) == 3:
        gesture = f"{bits[1]}F Pinch {bits[2].title()}"
    elif key.startswith("tap_") and len(bits) == 2:
        gesture = f"{bits[1]}F Tap"
    elif key.startswith("cornerdbl_") and len(bits) == 3:
        corner = f"{bits[1].title()}-{bits[2].title()}"
        gesture = f"Corner Double-Tap {corner}"
    elif key.startswith("corner_") and len(bits) == 4:
        corner = f"{bits[2].title()}-{bits[3].title()}"
        gesture = f"{bits[1]}F Corner {corner}"
    return f"{gesture} → {label}"


class ServiceMixin:
    def _build_service_page(self):
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(title="Daemon Status")

        refresh = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh.add_css_class("flat")
        refresh.set_valign(Gtk.Align.CENTER)
        refresh.set_tooltip_text("Refresh Status")
        refresh.connect("clicked", lambda *_: self._refresh_status())
        group.set_header_suffix(refresh)

        self._svc_rows = {}
        for title in ("Status", "Device", "Uptime & RAM",
                      "Recognized / Dispatched", "Last Gesture",
                      "Last / Max Latency", "Assigned Gestures"):
            row = Adw.ActionRow()
            if hasattr(row, "set_use_markup"):
                row.set_use_markup(False)
            row.set_title(title)
            row.add_css_class("property")
            value = Gtk.Label(label="-", xalign=1)
            value.add_css_class("dim-label")
            value.add_css_class("numeric")
            value.set_valign(Gtk.Align.CENTER)
            row.add_suffix(value)
            group.add(row)
            self._svc_rows[title] = value

        self._svc_diag_row = Adw.ActionRow(title="Diagnostics")
        self._svc_diag_row.set_visible(False)
        group.add(self._svc_diag_row)

        page.add(group)
        return page

    def _set_svc(self, title, value):
        label = getattr(self, "_svc_rows", {}).get(title)
        if label is not None:
            label.set_text(str(value))

    def _refresh_status(self):
        proxy = self._proxy()
        data = None
        if proxy is not None:
            try:
                res = proxy.call_sync("GetStatus", None, Gio.DBusCallFlags.NONE, 800, None)
                data = json.loads(res.get_child_value(0).get_string())
            except Exception:  # noqa: BLE001
                data = None

        if data is not None:
            self._set_svc("Status", "Enabled" if data.get("enabled") else "Disabled")
            device = data.get("device_name") or "-"
            if data.get("device_path"):
                device += f" @ {data.get('device_path')}"
            self._set_svc("Device", device)
            ram = round((data.get("rss_kb") or 0) / 1024, 1)
            self._set_svc("Uptime & RAM", f"{data.get('uptime_s')} s • {ram} MB")
            self._set_svc(
                "Recognized / Dispatched",
                f"{data.get('recognized')} • {data.get('dispatched')}")
            self._set_svc("Last Gesture", _human_gesture(data.get("last_gesture")))
            self._set_svc(
                "Last / Max Latency",
                f"{data.get('last_dispatch_ms')} ms (max {data.get('max_dispatch_ms')} ms)")
            self._set_svc("Assigned Gestures", data.get("bindings"))
            if hasattr(self, "_svc_diag_row"):
                if not data.get("device_path"):
                    self._svc_diag_row.set_subtitle(
                        "Touchpad not found — connect the device if needed; "
                        "check your touchpad's 'input' group membership (groups command).")
                    self._svc_diag_row.set_visible(True)
                else:
                    self._svc_diag_row.set_visible(False)
            if hasattr(self, "_update_health_banner"):
                self._update_health_banner(True)
            return "Enabled" if data.get("enabled") else "Disabled"

        self._set_svc("Status", "Not running")
        for title in ("Device", "Uptime & RAM", "Recognized / Dispatched",
                      "Last Gesture", "Last / Max Latency", "Assigned Gestures"):
            self._set_svc(title, "-")
        if hasattr(self, "_svc_diag_row"):
            self._svc_diag_row.set_subtitle(
                f"Service is not running (start it with: "
                f"systemctl --user start gestureflow). {_service_reason()}")
            self._svc_diag_row.set_visible(True)
        if hasattr(self, "_update_health_banner"):
            self._update_health_banner(False)
        return "Service is not running"

    def _refresh_status_cb(self):
        self._refresh_status()
        return True
