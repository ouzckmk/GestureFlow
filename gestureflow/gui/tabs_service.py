"""Service Status tab: live daemon status with failure reasons."""

import json

from gi.repository import Gio, Gtk

from .common import _card, _page_title, _service_reason


class ServiceMixin:
    def _build_service_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_margin_start(16); page.set_margin_end(16)
        page.set_margin_top(14); page.set_margin_bottom(14)
        page.pack_start(_page_title(
            "Service Status",
            "Background service: systemctl --user status gestureflow • "
            "logs: journalctl --user -u gestureflow -f"), False, False, 0)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.service_label = Gtk.Label(label="Querying service status…", xalign=0)
        self.service_label.set_line_wrap(True)
        inner.pack_start(self.service_label, False, False, 0)
        btn = Gtk.Button(label="Refresh Status")
        btn.connect("clicked", lambda *_: self._refresh_status())
        inner.pack_start(btn, False, False, 0)
        page.pack_start(_card(inner), False, False, 0)
        return page

    # -- rows / bindings ----------------------------------------------------

    def _refresh_status(self):
        proxy = self._proxy()
        text = "Service is not running (start it with: systemctl --user start gestureflow)."
        if proxy is not None:
            try:
                res = proxy.call_sync("GetStatus", None, Gio.DBusCallFlags.NONE, 800, None)
                data = json.loads(res.get_child_value(0).get_string())
                text = (
                    f"Status: {'Enabled' if data.get('enabled') else 'Disabled'}\n"
                    f"Device: {data.get('device_name') or '-'} @ {data.get('device_path') or '-'}\n"
                    f"Uptime: {data.get('uptime_s')} s • RAM: {round((data.get('rss_kb') or 0)/1024, 1)} MB\n"
                    f"Recognized gestures: {data.get('recognized')} • Actions triggered: {data.get('dispatched')}\n"
                    f"Last action latency: {data.get('last_dispatch_ms')} ms (max {data.get('max_dispatch_ms')} ms)\n"
                    f"Assigned gestures: {data.get('bindings')}"
                )
            except Exception:  # noqa: BLE001, S110
                pass
            else:
                if not data.get("device_path"):
                    text += ("\nReason: touchpad not found — connect the device if needed; "
                             "if the problem persists, check your touchpad's "
                             "'input' group membership (groups command).")
        if text.startswith("Service is not running"):
            text += f"\nReason: {_service_reason()}"
        if hasattr(self, "service_label"):
            self.service_label.set_text(text)
        return text

    def _refresh_status_cb(self):
        self._refresh_status()
        return True

