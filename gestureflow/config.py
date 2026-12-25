"""Configuration: defaults, validation, atomic save, hot-load helpers."""
import json
import os
import tempfile

from .models import ACTION_TYPES, parse_gesture_key

CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".config", "gestureflow")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")


class ConfigError(ValueError):
    """The config file could not be loaded or would be overwritten unsafely."""


DEFAULT_RECOGNIZER = {
    # Coordinates are raw device units (ELAN: X 0..3831, Y 0..2424, ~31 units/mm)
    "swipe_start_px": 95,        # ~3 mm to lock (macOS/libinput commit ~1.5-3.5 mm)
    "swipe_step_px": 12,         # ~0.7 mm per update: frame-rate following
    "swipe_min_repeat_ms": 8,
    "swipe_dir_ratio": 1.35,     # dominant axis must be this much larger
    "pinch_start_ratio": 0.06,   # 6% separation change to lock
    "pinch_step_ratio": 0.02,    # 3% per repeat
    "tap_max_ms": 320,
    "tap_max_move_px": 160,      # ~5 mm (human taps drift; sequential landings)
    "settle_ms": 0,              # extra debounce after a gesture ends (0 = fastest)
    "gesture_timeout_ms": 3000,
    "min_pressure": 0,           # 0 = ignore pressure axis (ELAN has none)
    "corner_frac": 0.16,         # corner zone size as fraction of pad w/h
    "corner_double_ms": 350,     # max gap between the two corner taps
    "device_width": 3831,        # raw X max (reference: 3831 @ 32 units/mm)
    "device_height": 2424,       # raw Y max (reference: 2424 @ 32 units/mm)
    "device_min_x": 0,
    "device_min_y": 0,
    "device_res_x": 32,          # units/mm; 0 = fall back to range scaling
    "device_res_y": 32,
}

def _b(action, repeat=False):
    d = {"action": action}
    if repeat:
        d["repeat"] = True
    return d

DEFAULT_BINDINGS = {
    # 3 fingers: app switching (macOS-like, hold Alt while swiping).
    # Step mode: one app per ~260 units of travel, so the switcher can be
    # stopped precisely instead of flying past every window.
    "swipe_3_left": {"action": "app_next", "repeat": True, "step_mode": "step", "step_px": 260},
    "swipe_3_right": {"action": "app_prev", "repeat": True, "step_mode": "step", "step_px": 260},
    # 4 fingers: volume (right raises, left lowers)
    "swipe_4_right": _b("volume_up", True),
    "swipe_4_left": _b("volume_down", True),
    "swipe_4_up": _b("brightness_up", True),
    "swipe_4_down": _b("brightness_down", True),
    # 5 fingers: workspace switching
    "swipe_5_right": _b("workspace_next"),
    "swipe_5_left": _b("workspace_prev"),
    "swipe_5_up": _b("workspace_overview"),
    # pinch
    "pinch_3_out": _b("brightness_up", True),
    "pinch_3_in": _b("brightness_down", True),
    "pinch_4_out": _b("volume_up", True),
    "pinch_4_in": _b("volume_down", True),
    # taps
    "tap_3": _b("workspace_overview"),
    "tap_4": _b("app_launcher"),
    "tap_5": _b("mute"),
    "tap_2": _b("none"),
    # corner double-taps (any finger count; single tap falls back to tap_N)
    "cornerdbl_top_left": _b("window_close"),
    "cornerdbl_top_right": _b("window_maximize"),
    "cornerdbl_bottom_left": _b("window_minimize"),
}

def default_config():
    return {
        "version": 1,
        "enabled": True,
        "desktop_preset": "auto",
        "preset": "normal",
        "device": {"match_name": "", "path": None, "grab": True, "virtual_forward": True},
        "recognizer": dict(DEFAULT_RECOGNIZER),
        "bindings": {k: dict(v) for k, v in DEFAULT_BINDINGS.items()},
    }

def merge_config(raw):
    """Merge user dict over defaults and validate; invalid entries dropped."""
    cfg = default_config()
    if not isinstance(raw, dict):
        return cfg
    if isinstance(raw.get("enabled"), bool):
        cfg["enabled"] = raw["enabled"]
    if isinstance(raw.get("debug_tap"), bool):
        cfg["debug_tap"] = raw["debug_tap"]
    if raw.get("desktop_preset") in ("auto", "cosmic", "gnome", "kde"):
        cfg["desktop_preset"] = raw["desktop_preset"]
    if raw.get("preset") in ("hizli", "normal", "yavas", "ozel"):
        cfg["preset"] = raw["preset"]
    dev = raw.get("device") or {}
    if isinstance(dev, dict):
        if isinstance(dev.get("match_name"), str):
            cfg["device"]["match_name"] = dev["match_name"]
        if dev.get("path") is None or isinstance(dev.get("path"), str):
            cfg["device"]["path"] = dev.get("path")
        if isinstance(dev.get("grab"), bool):
            cfg["device"]["grab"] = dev["grab"]
        if isinstance(dev.get("virtual_forward"), bool):
            cfg["device"]["virtual_forward"] = dev["virtual_forward"]
    rec = raw.get("recognizer") or {}
    if isinstance(rec, dict):
        for k, v in rec.items():
            if k in DEFAULT_RECOGNIZER and isinstance(v, (int, float)) and not isinstance(v, bool):
                cfg["recognizer"][k] = v
    binds = raw.get("bindings")
    if isinstance(binds, dict):
        validated = {}
        for key, val in binds.items():
            if parse_gesture_key(key) is None or not isinstance(val, dict):
                continue
            action = val.get("action")
            if action not in ACTION_TYPES:
                continue
            entry = {"action": action}
            if val.get("repeat") is True:
                entry["repeat"] = True
            for opt in ("command", "shortcut", "app_id", "app_name"):
                if isinstance(val.get(opt), str) and val[opt]:
                    entry[opt] = val[opt]
            if action == "workspace_goto":
                try:
                    entry["workspace"] = max(1, min(9, int(val.get("workspace", 1))))
                except (TypeError, ValueError):
                    entry["workspace"] = 1
            # fine-tuning overrides (optional)
            if val.get("step_mode") in ("continuous", "step", "once"):
                entry["step_mode"] = val["step_mode"]
            sp = val.get("step_px")
            if isinstance(sp, (int, float)) and not isinstance(sp, bool):
                entry["step_px"] = max(30, min(1000, int(sp)))
            gain = val.get("gain")
            if isinstance(gain, (int, float)) and not isinstance(gain, bool):
                entry["gain"] = round(max(0.1, min(5.0, float(gain))), 2)
            rep = val.get("repeat_ms")
            if isinstance(rep, (int, float)) and not isinstance(rep, bool):
                rep_i = int(rep)
                if rep_i > 0:
                    entry["repeat_ms"] = max(0, min(5000, rep_i))
            validated[key] = entry
        cfg["bindings"] = validated
    return cfg

def load_config(path=None):
    path = path or CONFIG_PATH
    try:
        with open(path, "r", encoding="utf-8") as f:
            return merge_config(json.load(f))
    except FileNotFoundError:
        return default_config()
    except (OSError, UnicodeError, ValueError) as exc:
        raise ConfigError(f"Cannot load config {path}: {exc}") from exc


def _backup_corrupt_config(path, backup_corrupt):
    try:
        with open(path, "rb") as f:
            original = f.read()
    except FileNotFoundError:
        return
    try:
        json.loads(original.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        if not backup_corrupt:
            raise ConfigError(
                f"Refusing to overwrite corrupt config {path} without confirmation"
            ) from exc
        backup_path = path + ".bak"
        try:
            with open(backup_path, "xb") as backup:
                backup.write(original)
                backup.flush()
                os.fsync(backup.fileno())
        except FileExistsError as backup_exc:
            raise ConfigError(
                f"Refusing to overwrite existing config backup {backup_path}"
            ) from backup_exc


def save_config(cfg, path=None, *, backup_corrupt=False):
    path = os.fspath(path or CONFIG_PATH)
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    _backup_corrupt_config(path, backup_corrupt)
    fd, tmp = tempfile.mkstemp(prefix=".config-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
