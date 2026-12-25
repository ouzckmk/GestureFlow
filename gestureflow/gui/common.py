"""Shared constants and helpers for the GestureFlow GUI."""
import subprocess
import threading

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from ..models import FINGER_COUNTS, parse_gesture_key

APP_NAME = "GestureFlow"
DBUS_NAME = "io.github.GestureFlow.Daemon"
DBUS_PATH = "/io/github/GestureFlow/Daemon"
DBUS_IFACE = "io.github.GestureFlow.Daemon"
SERVICE_UNIT = "gestureflow.service"

ACTION_LABELS = {
    "none": "None",
    "volume_up": "Volume up",
    "volume_down": "Volume down",
    "mute": "Mute / unmute",
    "brightness_up": "Brightness up",
    "brightness_down": "Brightness down",
    "app_next": "Next app",
    "app_prev": "Previous app",
    "workspace_next": "Next workspace",
    "workspace_prev": "Previous workspace",
    "workspace_goto": "Go to workspace…",
    "workspace_overview": "Workspace overview",
    "app_launcher": "App launcher",
    "window_close": "Close window",
    "window_maximize": "Maximize window",
    "window_minimize": "Minimize window",
    "launch": "Open app…",
    "command": "Run command…",
    "shortcut": "Keyboard shortcut…",
    "media_play_pause": "Play / pause",
    "media_next": "Next track",
    "media_prev": "Previous track",
}

# Order and headings used by the action menu. Every action is listed once.
ACTION_GROUPS = (
    (None, ("none",)),
    ("Sound and brightness", (
        "volume_up", "volume_down", "mute",
        "brightness_up", "brightness_down")),
    ("Media", ("media_play_pause", "media_next", "media_prev")),
    ("Apps and windows", (
        "app_next", "app_prev", "app_launcher",
        "window_close", "window_maximize", "window_minimize")),
    ("Workspaces", (
        "workspace_next", "workspace_prev", "workspace_goto",
        "workspace_overview")),
    ("Custom", ("launch", "shortcut", "command")),
)

ACTION_ICONS = {
    "none": "action-unavailable-symbolic",
    "volume_up": "audio-volume-high-symbolic",
    "volume_down": "audio-volume-low-symbolic",
    "mute": "audio-volume-muted-symbolic",
    "brightness_up": "display-brightness-symbolic",
    "brightness_down": "display-brightness-symbolic",
    "app_next": "media-playlist-consecutive-symbolic",
    "app_prev": "media-playlist-consecutive-symbolic",
    "workspace_next": "go-last-symbolic",
    "workspace_prev": "go-first-symbolic",
    "workspace_goto": "go-jump-symbolic",
    "workspace_overview": "view-grid-symbolic",
    "app_launcher": "view-app-grid-symbolic",
    "window_close": "window-close-symbolic",
    "window_maximize": "window-maximize-symbolic",
    "window_minimize": "window-minimize-symbolic",
    "launch": "application-x-executable-symbolic",
    "command": "utilities-terminal-symbolic",
    "shortcut": "input-keyboard-symbolic",
    "media_play_pause": "media-playback-start-symbolic",
    "media_next": "media-skip-forward-symbolic",
    "media_prev": "media-skip-backward-symbolic",
}

# Actions that need a value, so choosing them opens the editor.
DETAIL_ACTIONS = ("command", "shortcut", "launch", "workspace_goto")

CONTINUOUS_ACTIONS = ("volume_up", "volume_down", "brightness_up", "brightness_down")
APP_SWITCH_ACTIONS = ("app_next", "app_prev")
# The daemon repeats these even when the binding has no ``repeat`` flag.
ALWAYS_REPEATING_ACTIONS = CONTINUOUS_ACTIONS + APP_SWITCH_ACTIONS

DEFAULT_STEP_PX = 240
APP_SWITCH_STEP_PX = 260


# Theme-aware CSS only: every colour comes from libadwaita named colours so
# light and dark system themes both work without hardcoded values. The
# window carries ``gf-dark`` / ``gf-contrast`` when those modes are active.
GF_CSS = """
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
.gf-dark .gf-segment button:checked {
  background-color: alpha(@window_fg_color, 0.18);
  color: @window_fg_color;
  box-shadow: none;
}
.gf-narrow .gf-segment button {
  padding: 0 4px;
}

.gf-card {
  background-color: @card_bg_color;
  color: @card_fg_color;
  border: 2px solid transparent;
  border-radius: 12px;
  box-shadow: 0 1px 3px alpha(@window_fg_color, 0.15);
  transition: background-color 150ms, border-color 150ms;
}
.gf-dark .gf-card {
  box-shadow: none;
}
.gf-card:hover {
  background-color: mix(@card_bg_color, @accent_bg_color, 0.08);
}
.gf-card-unassigned {
  background-color: transparent;
  border: 2px dashed alpha(@window_fg_color, 0.28);
  box-shadow: none;
}
.gf-card-unassigned:hover {
  background-color: alpha(@window_fg_color, 0.04);
}
.gf-card-active,
.gf-card-active:hover {
  background-color: alpha(@accent_bg_color, 0.16);
  border-color: @accent_bg_color;
  border-style: solid;
  box-shadow: none;
}
.gf-corner-card.gf-card-unassigned {
  background-color: @window_bg_color;
}
.gf-contrast .gf-card {
  border-color: alpha(@window_fg_color, 0.6);
}
.gf-card-main {
  background: none;
  border: none;
  box-shadow: none;
  padding: 6px 8px;
  border-radius: 10px;
  color: inherit;
}
.gf-card-caption {
  font-size: 0.82em;
  font-weight: 500;
  opacity: 0.72;
}
.gf-card-caption image {
  -gtk-icon-size: 12px;
}
.gf-card-action {
  font-weight: 700;
}
.gf-card-action image {
  -gtk-icon-size: 16px;
}
.gf-card-action image.gf-card-arrow {
  -gtk-icon-size: 12px;
  opacity: 0.7;
}
.gf-card-notes {
  font-size: 0.78em;
  font-weight: 400;
  opacity: 0.72;
}
.gf-card-unassigned .gf-card-action {
  color: alpha(@window_fg_color, 0.72);
  font-weight: 600;
}
.gf-card-active .gf-card-action {
  color: @accent_color;
}
.gf-card-settings {
  min-width: 26px;
  min-height: 26px;
  padding: 0;
  margin: 4px;
  border-radius: 9999px;
  opacity: 0.55;
}
.gf-card-settings:hover,
.gf-card-settings:focus-visible {
  opacity: 1;
}

.gf-pad {
  background-color: alpha(@window_fg_color, 0.07);
  border-radius: 20px;
  padding: 8px;
}
.gf-contrast .gf-pad {
  border: 1px solid alpha(@window_fg_color, 0.6);
}
.gf-fingers {
  color: alpha(@accent_bg_color, 0.85);
}

.gf-live {
  background-color: alpha(@window_fg_color, 0.05);
  border-radius: 12px;
  padding: 8px 8px 8px 14px;
  min-height: 36px;
  transition: background-color 200ms;
}
.gf-live-idle label,
.gf-live-idle image {
  opacity: 0.75;
}
.gf-live-detected {
  background-color: alpha(@accent_bg_color, 0.14);
}
.gf-live-detected > image,
.gf-live-detected > label,
.gf-live-detected button {
  color: @accent_color;
}

row.gf-row-active {
  background-color: alpha(@accent_bg_color, 0.16);
}
row.gf-row-unassigned .subtitle {
  opacity: 0.7;
}

.gf-menu-item {
  padding: 6px 8px;
  font-weight: 400;
}
.gf-action-popover > contents {
  padding: 0;
}
.gf-action-list {
  background: none;
  padding: 6px;
}
.gf-action-list row {
  border-radius: 8px;
  padding: 7px 10px;
}
.gf-action-heading {
  font-size: 0.82em;
  font-weight: 700;
  opacity: 0.6;
  margin: 10px 10px 4px 10px;
}
.gf-action-footer {
  border-top: 1px solid alpha(@window_fg_color, 0.12);
  padding: 6px;
}

.gf-status-icon {
  -gtk-icon-size: 32px;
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
    provider.load_from_string(GF_CSS)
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


def set_accessible_label(widget, label):
    """Name an icon-only widget for screen readers."""
    widget.update_property([Gtk.AccessibleProperty.LABEL], [label])


def icon_button(icon_name, label, tooltip=None):
    """A button with an icon and text label."""
    button = Gtk.Button()
    button.set_child(Adw.ButtonContent(icon_name=icon_name, label=label))
    if tooltip:
        button.set_tooltip_text(tooltip)
    return button


def short_action_label(action):
    """Compact action name for cards (no trailing ellipsis)."""
    if action in (None, "none"):
        return "Assign"
    return ACTION_LABELS.get(action, str(action)).rstrip("…").strip()


def binding_title(binding):
    """What a binding does, naming the chosen app, shortcut or workspace."""
    b = binding or {}
    action = b.get("action", "none")
    if action == "launch" and (b.get("app_name") or b.get("app_id")):
        return f"Open {b.get('app_name') or b['app_id']}"
    if action == "workspace_goto":
        return f"Go to workspace {b.get('workspace', 1)}"
    if action == "shortcut" and b.get("shortcut"):
        return b["shortcut"]
    return short_action_label(action)


def is_single_shot(key):
    """Taps and corner taps fire once, so repeat settings never apply."""
    return key.startswith(("tap_", "corner_", "cornerdbl_"))


def trigger_mode(binding):
    """How the daemon will actually repeat a swipe or pinch binding.

    Without ``repeat`` the daemon fires once, except for the actions it
    always repeats.
    """
    b = binding or {}
    mode = b.get("step_mode") or "continuous"
    repeats = b.get("repeat") is True \
        or b.get("action") in ALWAYS_REPEATING_ACTIONS
    if mode == "once" or not repeats:
        return "once"
    return mode


def trigger_fields(action, mode, step_px=DEFAULT_STEP_PX):
    """Binding fields that make the daemon behave like ``mode``."""
    if mode == "once":
        return {"step_mode": "once"} if action in ALWAYS_REPEATING_ACTIONS else {}
    if mode == "step":
        return {"repeat": True, "step_mode": "step", "step_px": int(step_px)}
    return {"repeat": True}


def preserved_extras(old_binding, new_action):
    """Fine-tuning extras to carry when a binding's action is (re)selected.

    Same action: keep the existing valid repeat/gain/repeat_ms/step
    preferences. Changed action: start from that action's defaults, so
    e.g. switching volume_up to window_close yields a one-shot close
    instead of inheriting ``repeat: true`` and closing multiple windows
    per swipe. App switching steps, so the switcher can be stopped on
    the wanted window.
    """
    old = old_binding or {}
    if old.get("action") != new_action:
        if new_action in CONTINUOUS_ACTIONS:
            return trigger_fields(new_action, "continuous")
        if new_action in APP_SWITCH_ACTIONS:
            return trigger_fields(new_action, "step", APP_SWITCH_STEP_PX)
        return {}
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


PRESETS = {
    "hizli": {
        "label": "Very Fast",
        "desc": "Reacts to the smallest movement.",
        "values": {"swipe_start_px": 60, "swipe_step_px": 8, "swipe_min_repeat_ms": 4,
                   "tap_max_ms": 260, "tap_max_move_px": 130, "corner_double_ms": 300,
                   "pinch_start_ratio": 0.04, "pinch_step_ratio": 0.015},
    },
    "normal": {
        "label": "Normal",
        "desc": "Quick and reliable. Recommended.",
        "values": {"swipe_start_px": 95, "swipe_step_px": 12, "swipe_min_repeat_ms": 8,
                   "tap_max_ms": 320, "tap_max_move_px": 160, "corner_double_ms": 350,
                   "pinch_start_ratio": 0.06, "pinch_step_ratio": 0.02},
    },
    "yavas": {
        "label": "Slow",
        "desc": "Needs larger movements, so fewer accidental gestures.",
        "values": {"swipe_start_px": 180, "swipe_step_px": 28, "swipe_min_repeat_ms": 28,
                   "tap_max_ms": 380, "tap_max_move_px": 190, "corner_double_ms": 450,
                   "pinch_start_ratio": 0.10, "pinch_step_ratio": 0.04},
    },
}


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


def sentence_case(text):
    return text[:1].upper() + text[1:]


def gesture_key_label(key):
    """Short label for a gesture key, e.g. '4-finger swipe right'."""
    parsed = parse_gesture_key(key)
    if parsed is None:
        return key
    kind, fingers, direction = parsed
    if kind == "swipe":
        if direction == "left":
            return f"{fingers}-finger swipe left"
        if direction == "right":
            return f"{fingers}-finger swipe right"
        if direction == "up":
            return f"{fingers}-finger swipe up"
        if direction == "down":
            return f"{fingers}-finger swipe down"
    elif kind == "pinch":
        if direction == "in":
            return f"{fingers}-finger pinch in"
        if direction == "out":
            return f"{fingers}-finger pinch out"
    elif kind == "tap":
        return f"{fingers}-finger tap"
    elif kind == "cornerdbl":
        if direction == "top_left":
            return "top-left corner double-tap"
        if direction == "top_right":
            return "top-right corner double-tap"
        if direction == "bottom_left":
            return "bottom-left corner double-tap"
        if direction == "bottom_right":
            return "bottom-right corner double-tap"
    elif kind == "corner":
        if direction == "top_left":
            return f"{fingers}-finger top-left corner"
        if direction == "top_right":
            return f"{fingers}-finger top-right corner"
        if direction == "bottom_left":
            return f"{fingers}-finger bottom-left corner"
        if direction == "bottom_right":
            return f"{fingers}-finger bottom-right corner"
    return key


def compact_gesture(value):
    """Format a GetStatus last_gesture value for the live gesture readout.

    Example: 'swipe_4_right -> volume_up' becomes
    '4-finger swipe right → Volume up'.
    """
    key, action = split_last_gesture(value)
    if key is None:
        return str(value) if value else "-"
    if action in (None, "none"):
        label = "Unassigned"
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


def query_service_unit():
    """Read the user unit's state; callers must run this off GTK's thread."""
    props = ("LoadState", "ActiveState", "Result", "UnitFileState")
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "show", SERVICE_UNIT,
             "-p", ",".join(props)],
            check=False, capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return {}
    return dict(
        line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)


def describe_unit_problem(unit):
    """Explain in plain words why the service is not answering."""
    if not unit:
        return "Could not reach systemd to check the service."
    if unit.get("LoadState") == "not-found":
        return "The service is not installed. Reinstall GestureFlow."
    state = unit.get("ActiveState")
    if state == "active":
        return "The service is running but not answering. Try restarting it."
    if state == "activating":
        return "The service is starting…"
    if state == "failed":
        result = unit.get("Result") or "unknown error"
        return f"The service stopped with an error ({result}). Copy the logs for details."
    return "The service is stopped."


def _service_reason():
    """Get service diagnostics; callers must run this off GTK's main thread."""
    return describe_unit_problem(query_service_unit())
