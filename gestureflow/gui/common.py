"""Shared constants and helpers for the GestureFlow GUI."""
import subprocess
import threading

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from ..models import FINGER_COUNTS, parse_gesture_key

APP_NAME = "GestureFlow"
DBUS_NAME = "io.github.GestureFlow.Daemon"
DBUS_PATH = "/io/github/GestureFlow/Daemon"
DBUS_IFACE = "io.github.GestureFlow.Daemon"

ACTION_LABELS = {
    "none": "— Yok —",
    "volume_up": "Ses artır",
    "volume_down": "Ses azalt",
    "mute": "Sesi aç / kapat",
    "brightness_up": "Parlaklık artır",
    "brightness_down": "Parlaklık azalt",
    "app_next": "Sonraki uygulama (Alt+Tab)",
    "app_prev": "Önceki uygulama (Alt+Shift+Tab)",
    "workspace_next": "Sonraki çalışma alanı",
    "workspace_prev": "Önceki çalışma alanı",
    "workspace_goto": "Çalışma alanına git (No)",
    "workspace_overview": "Çalışma alanlarına genel bakış",
    "app_launcher": "Uygulama başlatıcı (Super)",
    "window_close": "Pencereyi kapat",
    "window_maximize": "Pencereyi büyüt",
    "window_minimize": "Pencereyi küçült",
    "launch": "Uygulama başlat…",
    "command": "Komut çalıştır…",
    "shortcut": "Kısayol ata…",
    "media_play_pause": "Oynat / Duraklat",
    "media_next": "Sonraki medya",
    "media_prev": "Önceki medya",
}

COLUMNS = [
    ("Sol", "left"), ("Sağ", "right"), ("Yukarı", "up"), ("Aşağı", "down"),
    ("İçe sıkıştır", "pinch_in"), ("Dışa aç", "pinch_out"), ("Dokun", "tap"),
]

CONTINUOUS_ACTIONS = ("volume_up", "volume_down", "brightness_up", "brightness_down")

DIRECTION_LABELS = {
    "left": "sola",
    "right": "sağa",
    "up": "yukarı",
    "down": "aşağı",
    "in": "içe sıkıştır",
    "out": "dışa aç",
}

CORNER_LABELS = {
    "top_left": "sol üst",
    "top_right": "sağ üst",
    "bottom_left": "sol alt",
    "bottom_right": "sağ alt",
}

# Theme-aware CSS only: every colour comes from libadwaita named colours so
# light and dark system themes both work without hardcoded values.
GF_CSS = b"""
.gf-segment {
  background-color: alpha(@window_fg_color, 0.08);
  border-radius: 12px;
  padding: 4px;
}
.gf-segment button {
  min-height: 32px;
  padding: 0 12px;
  border: none;
  border-radius: 8px;
  background: none;
  box-shadow: none;
  color: @window_fg_color;
  font-weight: 500;
  transition: none;
}
.gf-segment button:hover {
  background-color: alpha(@window_fg_color, 0.06);
}
.gf-segment button:checked {
  background-color: @popover_bg_color;
  color: @popover_fg_color;
  box-shadow: 0 1px 3px alpha(@window_fg_color, 0.18);
  font-weight: 700;
}

.gf-card {
  background-color: @card_bg_color;
  color: @card_fg_color;
  border: 2px solid transparent;
  border-radius: 12px;
  box-shadow: 0 1px 3px alpha(@window_fg_color, 0.15);
}
.gf-card-unassigned {
  background-color: transparent;
  border: 2px dashed alpha(@window_fg_color, 0.32);
  box-shadow: none;
}
.gf-card-active {
  background-color: alpha(@accent_bg_color, 0.16);
  border-color: @accent_bg_color;
  box-shadow: none;
}
.gf-card-main {
  background: none;
  border: none;
  box-shadow: none;
  padding: 6px 10px;
  border-radius: 10px;
  color: inherit;
}
.gf-card-main:hover {
  background: none;
}
.gf-card-caption {
  font-size: 0.82em;
  opacity: 0.72;
}
.gf-card-action {
  font-weight: 700;
}
.gf-card-unassigned .gf-card-action {
  color: alpha(@window_fg_color, 0.62);
  font-weight: 600;
}
.gf-card-active .gf-card-action {
  color: @accent_color;
}
.gf-card-settings {
  min-width: 28px;
  min-height: 28px;
  padding: 0;
  margin: 4px;
  border: none;
  border-radius: 9999px;
  background: none;
  box-shadow: none;
  opacity: 0.62;
}
.gf-card-settings:hover {
  opacity: 1;
  background-color: alpha(@window_fg_color, 0.08);
}

.gf-pad {
  background-color: alpha(@window_fg_color, 0.08);
  border-radius: 24px;
  padding: 16px;
}
.gf-dot {
  background-color: alpha(@accent_bg_color, 0.75);
  border-radius: 9999px;
  min-width: 30px;
  min-height: 30px;
}
.gf-pad-hint {
  opacity: 0.68;
}

.gf-live {
  background-color: alpha(@accent_bg_color, 0.14);
  color: @accent_color;
  border-radius: 12px;
  padding: 8px 14px;
}
.gf-live label {
  color: @accent_color;
}
.gf-live button {
  border: none;
  border-radius: 8px;
  background: none;
  box-shadow: none;
  color: @accent_color;
  min-height: 32px;
  padding: 0 10px;
  font-weight: 600;
}
.gf-live button:hover {
  background-color: alpha(@accent_color, 0.12);
}
.gf-live button:disabled {
  opacity: 0.45;
}

.gf-swap {
  border-radius: 12px;
  min-height: 36px;
  padding: 0 14px;
}
.gf-menu-item {
  border-radius: 8px;
  padding: 7px 8px;
}
.gf-action-popover button {
  border-radius: 8px;
  padding: 7px 10px;
}
"""

_css_installed = False


def install_theme_css():
    """Install the small theme-aware stylesheet once per process."""
    global _css_installed
    if _css_installed:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(GF_CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _css_installed = True


def segment_box(items, on_toggled):
    """Create an equal-width segmented ToggleButton box.

    ``items`` is an iterable of ``(id, label)`` pairs. Returns
    ``(box, {id: button})``.
    """
    box = Gtk.Box(
        orientation=Gtk.Orientation.HORIZONTAL, homogeneous=True, spacing=0)
    box.add_css_class("gf-segment")
    buttons = {}
    prev = None
    for item_id, label in items:
        btn = Gtk.ToggleButton(label=label)
        if prev is not None:
            btn.set_group(prev)
        prev = btn
        btn.connect("toggled", on_toggled, item_id)
        box.append(btn)
        buttons[item_id] = btn
    return box, buttons


def icon_button(icon_name, label, tooltip=None):
    """A button with an icon and text label."""
    button = Gtk.Button()
    button.set_child(Adw.ButtonContent(icon_name=icon_name, label=label))
    if tooltip:
        button.set_tooltip_text(tooltip)
    return button


def short_action_label(action):
    """Compact action name for cards (no shortcut hint or ellipsis)."""
    if action in (None, "none"):
        return "+ Ata"
    label = ACTION_LABELS.get(action, str(action))
    label = label.split(" (", 1)[0]
    return label.rstrip("…").strip()


def preserved_extras(old_binding, new_action):
    """Fine-tuning extras to carry when a binding's action is (re)selected.

    Same action: keep the existing valid repeat/gain/repeat_ms/step
    preferences. Changed action: start clean — repeat is only enabled
    for continuous (volume/brightness) actions, so e.g. switching
    volume_up to window_close yields a one-shot close instead of
    inheriting ``repeat: true`` and closing multiple windows per swipe.
    """
    old = old_binding or {}
    if old.get("action") != new_action:
        return {"repeat": True} if new_action in CONTINUOUS_ACTIONS else {}
    extras = {}
    if old.get("repeat") is True:
        extras["repeat"] = True
    gain = old.get("gain")
    if isinstance(gain, (int, float)) and not isinstance(gain, bool) \
            and 0.1 <= float(gain) <= 5.0:
        extras["gain"] = round(float(gain), 2)
    rep_ms = old.get("repeat_ms")
    if isinstance(rep_ms, (int, float)) and not isinstance(rep_ms, bool) \
            and int(rep_ms) > 0:
        extras["repeat_ms"] = int(rep_ms)
    if old.get("step_mode") in ("step", "once"):
        extras["step_mode"] = old["step_mode"]
        step_px = old.get("step_px")
        if isinstance(step_px, (int, float)) and not isinstance(step_px, bool):
            extras["step_px"] = max(30, min(1000, int(step_px)))
    return extras


def combo_row(title, values, selected=0, subtitle="", tooltip_text=None):
    """Adw.ComboRow over a Gtk.StringList with a string expression.

    Model and expression must be attached (in this order) for the selected
    item's text to render in the closed row.
    """
    row = Adw.ComboRow(title=title)
    if tooltip_text:
        row.set_tooltip_text(tooltip_text)
    row.set_model(Gtk.StringList.new(list(values)))
    row.set_expression(
        Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
    if subtitle:
        row.set_subtitle(subtitle)
    row.set_selected(selected)
    return row


# Material 3 default light tokens
PRESETS = {
    "hizli": {
        "label": "Çok Hızlı",
        "desc": "En düşük eşikler; parmak hareketine anında yanıt.",
        "summary": "eşik 60 • adım 8 • 4 ms",
        "values": {"swipe_start_px": 60, "swipe_step_px": 8, "swipe_min_repeat_ms": 4,
                   "tap_max_ms": 260, "tap_max_move_px": 130, "corner_double_ms": 300,
                   "pinch_start_ratio": 0.04, "pinch_step_ratio": 0.015},
    },
    "normal": {
        "label": "Normal",
        "desc": "Dengeli algılama; hızlı ve güvenilir tetikleme.",
        "summary": "eşik 95 • adım 12 • 8 ms",
        "values": {"swipe_start_px": 95, "swipe_step_px": 12, "swipe_min_repeat_ms": 8,
                   "tap_max_ms": 320, "tap_max_move_px": 160, "corner_double_ms": 350,
                   "pinch_start_ratio": 0.06, "pinch_step_ratio": 0.02},
    },
    "yavas": {
        "label": "Yavaş",
        "desc": "Daha yüksek eşikler; yanlışlıkla tetiklemeyi en aza indirir.",
        "summary": "eşik 180 • adım 28 • 28 ms",
        "values": {"swipe_start_px": 180, "swipe_step_px": 28, "swipe_min_repeat_ms": 28,
                   "tap_max_ms": 380, "tap_max_move_px": 190, "corner_double_ms": 450,
                   "pinch_start_ratio": 0.10, "pinch_step_ratio": 0.04},
    },
}


def gesture_key(fingers, col_id):
    if col_id == "tap":
        return f"tap_{fingers}"
    if col_id == "pinch_in":
        return f"pinch_{fingers}_in"
    if col_id == "pinch_out":
        return f"pinch_{fingers}_out"
    return f"swipe_{fingers}_{col_id}"


def binding_summary(binding):
    if not binding or binding.get("action") in (None, "none"):
        return "Yok"
    label = ACTION_LABELS.get(binding["action"], binding["action"])
    extra = ""
    if binding["action"] == "launch":
        extra = binding.get("app_name") or binding.get("app_id", "")
    elif binding["action"] == "command":
        extra = binding.get("command", "")
    elif binding["action"] == "shortcut":
        extra = binding.get("shortcut", "")
    elif binding["action"] == "workspace_goto":
        extra = str(binding.get("workspace", 1))
    rep = " ⟳" if binding.get("repeat") else ""
    return (label + (f"\n{extra}" if extra else "") + rep)


def split_last_gesture(value):
    """Split a GetStatus 'key -> action' value into its two parts."""
    if not value:
        return None, None
    parts = [part.strip() for part in str(value).split("->", 1)]
    if len(parts) != 2 or not parts[0]:
        return None, None
    return parts[0], parts[1]


def gesture_segment(key):
    """Return the Gestures-tab segment for a gesture key."""
    if not key:
        return None
    if key.startswith(("cornerdbl_", "corner_")):
        return "corners"
    parsed = parse_gesture_key(key)
    if parsed is None:
        return None
    kind, fingers, _direction = parsed
    if kind in ("swipe", "pinch", "tap") and fingers in FINGER_COUNTS:
        return fingers
    return None


def gesture_key_label(key):
    """Short Turkish label for a gesture key, e.g. '4 parmak sağa'."""
    parsed = parse_gesture_key(key)
    if parsed is None:
        return key
    kind, fingers, direction = parsed
    if kind in ("swipe", "pinch"):
        return f"{fingers} parmak {DIRECTION_LABELS[direction]}"
    if kind == "tap":
        return f"{fingers} parmak dokunma"
    if kind == "cornerdbl":
        return f"{CORNER_LABELS[direction]} köşe çift dokunma"
    if kind == "corner":
        return f"{fingers} parmak {CORNER_LABELS[direction]} köşe"
    return key


def compact_gesture(value):
    """Format a GetStatus last_gesture value for the live gesture readout.

    Example: 'swipe_4_right -> volume_up' becomes
    '4 parmak sağa → Ses artır'.
    """
    key, action = split_last_gesture(value)
    if key is None:
        return str(value) if value else "-"
    if action in (None, "none"):
        label = "Atanmamış"
    else:
        label = ACTION_LABELS.get(action, action)
    return f"{gesture_key_label(key)} → {label}"


def list_apps():
    apps = []
    for info in Gio.AppInfo.get_all():
        if not isinstance(info, Gio.DesktopAppInfo):
            continue
        app_id = info.get_id()
        if not app_id:
            continue
        try:
            if info.get_is_hidden() or info.get_is_nodisplay():
                continue
        except Exception:  # noqa: BLE001, S110
            pass
        try:
            icon = info.get_icon()
        except Exception:  # noqa: BLE001
            icon = None
        apps.append((info.get_display_name() or app_id, app_id, icon))
    apps.sort(key=lambda x: x[0].lower())
    return apps


def _page_title(title, subtitle):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
    t = Gtk.Label(label=f"<big><b>{title}</b></big>", use_markup=True, xalign=0)
    s = Gtk.Label(label=subtitle, xalign=0, wrap=True)
    box.append(t)
    box.append(s)
    return box


def _card(child):
    frame = Gtk.Frame()
    frame.set_child(child)
    return frame


def run_in_background(operation, callback):
    """Run blocking service I/O away from GTK's thread and return on main."""
    def worker():
        try:
            result = operation()
        except Exception as exc:  # noqa: BLE001
            result = exc
        GLib.idle_add(callback, result)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return thread


def _service_reason():
    """Get service diagnostics; callers must run this off GTK's main thread."""
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", "gestureflow.service"],
                           check=False, capture_output=True, text=True, timeout=3)
        state = (r.stdout or "").strip()
        if state == "active":
            return ("servis etkin görünüyor ancak D-Bus yanıt vermiyor "
                    "(karışık sürüm çalışıyor olabilir); "
                    "'systemctl --user restart gestureflow' deneyin")
        if state == "failed":
            res = subprocess.run(["systemctl", "--user", "show", "-p", "Result",
                                  "--value", "gestureflow.service"],
                                 check=False, capture_output=True, text=True,
                                 timeout=3).stdout.strip()
            return (f"servis çöktü (Result={res or '?'}); son günlük satırları: "
                    "journalctl --user -u gestureflow -n 20")
        if state == "inactive":
            return ("servis durdurulmuş; başlatmak için: "
                    "'systemctl --user start gestureflow'")
        if "could not be found" in (r.stderr or "") or state == "not-found":
            return "servis birimi kurulu değil; ./install.sh çalıştırın"
        return f"systemctl durumu: {state or 'bilinmiyor'}"
    except Exception as exc:  # noqa: BLE001
        return f"durum sorgulanamadı ({exc})"
