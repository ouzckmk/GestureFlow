"""Service Status tab: live daemon status with failure reasons."""

import json
import subprocess

from gi.repository import Adw, Gio, GLib, Gtk

from .common import _service_reason, compact_gesture, run_in_background

SERVICE_UNIT = "gestureflow.service"
LOG_LINE_COUNT = "200"


def _human_gesture(value):
    """Format 'swipe_4_right -> volume_up' as a Turkish summary."""
    if not value:
        return "-"
    return compact_gesture(value)


class ServiceMixin:
    def _build_service_page(self):
        page = Adw.PreferencesPage()

        status_group = Adw.PreferencesGroup()
        refresh = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh.add_css_class("flat")
        refresh.set_valign(Gtk.Align.CENTER)
        refresh.set_tooltip_text("Durumu Yenile")
        refresh.connect("clicked", lambda *_: self._refresh_status())
        status_group.set_header_suffix(refresh)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class("card")
        card_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card_content.set_margin_top(16)
        card_content.set_margin_bottom(16)
        card_content.set_margin_start(16)
        card_content.set_margin_end(16)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self._svc_status_icon = Gtk.Image.new_from_icon_name(
            "view-refresh-symbolic")
        self._svc_status_icon.set_pixel_size(36)
        self._svc_status_icon.set_valign(Gtk.Align.CENTER)
        self._svc_status_icon.add_css_class("dim-label")
        top.append(self._svc_status_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_hexpand(True)
        self._svc_status_title = Gtk.Label(label="Kontrol ediliyor…", xalign=0)
        self._svc_status_title.add_css_class("title-1")
        self._svc_status_title.set_wrap(True)
        text_box.append(self._svc_status_title)
        self._svc_status_detail = Gtk.Label(
            label="Servise bağlanılıyor…", xalign=0)
        self._svc_status_detail.add_css_class("dim-label")
        self._svc_status_detail.set_wrap(True)
        text_box.append(self._svc_status_detail)
        top.append(text_box)
        card_content.append(top)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._svc_restart_btn = Gtk.Button()
        self._svc_restart_btn.set_child(Adw.ButtonContent(
            icon_name="view-refresh-symbolic", label="Yeniden Başlat"))
        self._svc_restart_btn.set_tooltip_text(
            "GestureFlow servisini yeniden başlat")
        self._svc_restart_btn.connect("clicked", self._on_restart_clicked)
        actions.append(self._svc_restart_btn)

        self._svc_copy_btn = Gtk.Button()
        self._svc_copy_btn.set_child(Adw.ButtonContent(
            icon_name="edit-copy-symbolic", label="Günlükleri Kopyala"))
        self._svc_copy_btn.set_tooltip_text(
            "Son servis günlüklerini panoya kopyala")
        self._svc_copy_btn.connect("clicked", self._on_copy_logs_clicked)
        actions.append(self._svc_copy_btn)
        card_content.append(actions)

        card.append(card_content)
        status_group.add(card)
        page.add(status_group)

        details_group = Adw.PreferencesGroup()
        self._svc_details = Adw.ExpanderRow(
            title="Ayrıntılar",
            subtitle="Aygıt, bellek, sayaçlar ve gecikme",
        )
        self._svc_rows = {}
        for title in ("Aygıt", "Çalışma süresi ve RAM",
                      "Algılanan / Gönderilen", "Son Jest",
                      "Son / En Yüksek Gecikme", "Atanmış Jestler"):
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
            self._svc_details.add_row(row)
            self._svc_rows[title] = value

        self._svc_diag_row = Adw.ActionRow(title="Tanılama")
        self._svc_diag_row.set_visible(False)
        self._svc_details.add_row(self._svc_diag_row)
        details_group.add(self._svc_details)
        page.add(details_group)
        return page

    def _set_svc(self, title, value):
        label = getattr(self, "_svc_rows", {}).get(title)
        if label is not None:
            label.set_text(str(value))

    def _set_service_state(self, state, detail=None):
        title = getattr(self, "_svc_status_title", None)
        icon = getattr(self, "_svc_status_icon", None)
        if title is None or icon is None:
            return
        for widget in (title, icon):
            for css_class in ("success", "error", "dim-label"):
                widget.remove_css_class(css_class)
        if state == "running":
            title.set_text("Çalışıyor")
            icon.set_from_icon_name("object-select-symbolic")
            for widget in (title, icon):
                widget.add_css_class("success")
        elif state == "problem":
            title.set_text("Sorun")
            icon.set_from_icon_name("dialog-warning-symbolic")
            for widget in (title, icon):
                widget.add_css_class("error")
        elif state == "restarting":
            title.set_text("Yeniden başlatılıyor…")
            icon.set_from_icon_name("view-refresh-symbolic")
            for widget in (title, icon):
                widget.add_css_class("dim-label")
        else:
            title.set_text("Kontrol ediliyor…")
            icon.set_from_icon_name("view-refresh-symbolic")
            for widget in (title, icon):
                widget.add_css_class("dim-label")
        if detail is not None and hasattr(self, "_svc_status_detail"):
            self._svc_status_detail.set_text(detail)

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
        btn = getattr(self, "_svc_restart_btn", None)
        if btn is not None:
            btn.set_sensitive(False)
        self._set_service_state(
            "restarting", "Servisin geri gelmesi bekleniyor…")

        def restart():
            proc = subprocess.run(
                ["systemctl", "--user", "restart", SERVICE_UNIT],
                check=False, capture_output=True, text=True, timeout=15)
            message = (proc.stderr or proc.stdout or "").strip()
            return proc.returncode, message

        def finished(result):
            self._svc_restart_busy = False
            if btn is not None:
                btn.set_sensitive(True)
            if isinstance(result, Exception):
                self._toast(f"Servis yeniden başlatılamadı: {result}")
                self._refresh_status()
                return
            code, message = result
            if code == 0:
                self._toast("Servis yeniden başlatıldı")
                self._schedule_status_refresh(600)
                self._schedule_status_refresh(1800)
            else:
                detail = message or f"çıkış kodu {code}"
                self._toast(f"Yeniden başlatma başarısız: {detail}")
                self._refresh_status()

        run_in_background(restart, finished)

    def _on_copy_logs_clicked(self, _btn=None):
        if getattr(self, "_svc_copy_busy", False):
            return
        self._svc_copy_busy = True
        btn = getattr(self, "_svc_copy_btn", None)
        if btn is not None:
            btn.set_sensitive(False)

        def read_logs():
            proc = subprocess.run(
                ["journalctl", "--user", "-u", SERVICE_UNIT,
                 "-n", LOG_LINE_COUNT, "--no-pager"],
                check=False, capture_output=True, text=True, timeout=5)
            return (proc.returncode, (proc.stdout or "").strip(),
                    (proc.stderr or "").strip())

        def finished(result):
            self._svc_copy_busy = False
            if btn is not None:
                btn.set_sensitive(True)
            if isinstance(result, Exception):
                self._toast(f"Günlükler okunamadı: {result}")
                return
            code, text, error = result
            if code != 0 and not text:
                self._toast(
                    f"Günlükler okunamadı: {error or f'çıkış kodu {code}'}")
                return
            if not text or text == "-- No entries --":
                self._toast("Servis günlüğü bulunamadı")
                return
            self.get_clipboard().set(text)
            self._toast("Servis günlükleri kopyalandı")

        run_in_background(read_logs, finished)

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
        data = None
        if proxy is not None:
            try:
                res = proxy.call_sync(
                    "GetStatus", None, Gio.DBusCallFlags.NONE, 800, None)
                data = json.loads(res.get_child_value(0).get_string())
            except Exception:  # noqa: BLE001
                data = None
        if data is None:
            return None, _service_reason()
        return data, None

    def _apply_service_status(self, result):
        if isinstance(result, Exception):
            data, reason = None, str(result)
        else:
            data, reason = result
        if data is not None:
            self._service_reachable = True
            device = data.get("device_name") or "-"
            if data.get("device_path"):
                device += f" @ {data.get('device_path')}"
            self._set_svc("Aygıt", device)
            ram = round((data.get("rss_kb") or 0) / 1024, 1)
            self._set_svc(
                "Çalışma süresi ve RAM",
                f"{data.get('uptime_s')} sn • {ram} MB")
            self._set_svc(
                "Algılanan / Gönderilen",
                f"{data.get('recognized')} • {data.get('dispatched')}")
            self._set_svc(
                "Son Jest", _human_gesture(data.get("last_gesture")))
            self._set_svc(
                "Son / En Yüksek Gecikme",
                f"{data.get('last_dispatch_ms')} ms "
                f"(en yüksek {data.get('max_dispatch_ms')} ms)")
            self._set_svc("Atanmış Jestler", data.get("bindings"))
            if hasattr(self, "_svc_diag_row"):
                if not data.get("device_path"):
                    self._set_service_state(
                        "problem",
                        "Servis yanıt veriyor ancak dokunmatik yüzey "
                        "bulunamadı.")
                    self._svc_diag_row.set_subtitle(
                        "Dokunmatik yüzey bulunamadı — gerekirse aygıtı "
                        "bağlayın; 'input' grup üyeliğinizi kontrol edin "
                        "(groups komutu).")
                    self._svc_diag_row.set_visible(True)
                else:
                    detail = "Servis yanıt veriyor"
                    if not data.get("enabled"):
                        detail += " • jestler kapalı"
                    self._set_service_state("running", detail)
                    self._svc_diag_row.set_visible(False)
            if hasattr(self, "_handle_live_gesture_status"):
                self._handle_live_gesture_status(data)
            if hasattr(self, "_update_health_banner"):
                self._update_health_banner(True)
            return

        self._service_reachable = False
        self._set_service_state(
            "problem", reason or "Servis yanıt vermiyor")
        for title in ("Aygıt", "Çalışma süresi ve RAM",
                      "Algılanan / Gönderilen", "Son Jest",
                      "Son / En Yüksek Gecikme", "Atanmış Jestler"):
            self._set_svc(title, "-")
        if hasattr(self, "_svc_diag_row"):
            self._svc_diag_row.set_subtitle(
                f"Servis çalışmıyor (başlatmak için: "
                f"systemctl --user start gestureflow). {reason}")
            self._svc_diag_row.set_visible(True)
        if hasattr(self, "_handle_live_gesture_status"):
            self._handle_live_gesture_status(
                {"last_gesture": None, "dispatched": None})
        if hasattr(self, "_update_health_banner"):
            self._update_health_banner(False)

    def _refresh_status_cb(self):
        if not getattr(self, "_window_open", True):
            return False
        self._refresh_status()
        return True
