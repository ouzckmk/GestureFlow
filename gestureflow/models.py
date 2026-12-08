"""Shared data types and constants for the GestureFlow GUI/config."""

FINGER_COUNTS = (2, 3, 4, 5)

# gesture slot keys: swipe_{n}_{left,right,up,down}, pinch_{n}_{in,out}, tap_{n}
def all_gesture_keys():
    keys = []
    for n in FINGER_COUNTS:
        for d in ("left", "right", "up", "down"):
            keys.append(f"swipe_{n}_{d}")
    for n in FINGER_COUNTS:
        for d in ("in", "out"):
            keys.append(f"pinch_{n}_{d}")
    for n in FINGER_COUNTS:
        keys.append(f"tap_{n}")
    for n in FINGER_COUNTS:
        for d in ("top_left", "top_right", "bottom_left", "bottom_right"):
            keys.append(f"corner_{n}_{d}")
    for d in ("top_left", "top_right", "bottom_left", "bottom_right"):
        keys.append(f"cornerdbl_{d}")
    return keys

def parse_gesture_key(key):
    """Return (kind, fingers, direction_or_None) or None if invalid."""
    parts = key.split("_")
    if len(parts) < 2:
        return None
    kind = parts[0]
    if kind == "cornerdbl":
        direction = "_".join(parts[1:])
        if direction not in ("top_left", "top_right", "bottom_left", "bottom_right"):
            return None
        return (kind, 0, direction)
    try:
        fingers = int(parts[1])
    except ValueError:
        return None
    if kind not in ("swipe", "pinch", "tap", "corner") or fingers not in FINGER_COUNTS:
        return None
    if kind == "tap":
        return (kind, fingers, None) if len(parts) == 2 else None
    if kind == "corner":
        if len(parts) != 4:
            return None
        direction = f"{parts[2]}_{parts[3]}"
        if direction not in ("top_left", "top_right", "bottom_left", "bottom_right"):
            return None
        return (kind, fingers, direction)
    if len(parts) != 3:
        return None
    direction = parts[2]
    valid = ("left", "right", "up", "down") if kind == "swipe" else ("in", "out")
    if direction not in valid:
        return None
    return (kind, fingers, direction)

# Action types usable in bindings
ACTION_TYPES = (
    "none",
    "volume_up", "volume_down", "mute",
    "brightness_up", "brightness_down",
    "app_next", "app_prev",
    "workspace_next", "workspace_prev", "workspace_goto", "workspace_overview",
    "app_launcher",
    "window_close", "window_maximize", "window_minimize",
    "launch", "command", "shortcut",
    "media_play_pause", "media_next", "media_prev",
)

# Shortcut key names accepted by the Rust daemon's shortcut parser. The GUI
# validates names only; the Rust daemon owns the evdev key-code mapping.
SHORTCUT_KEY_NAMES = frozenset(
    {
        "super", "win", "meta", "ctrl", "control", "alt", "shift",
        "tab", "space", "esc", "escape", "enter", "return",
        "backspace", "delete", "del", "home", "end",
        "pageup", "pgup", "pagedown", "pgdn",
        "left", "right", "up", "down",
        "xf86audiomute", "xf86audioraisevolume", "xf86audiolowervolume",
        "xf86audioprev", "xf86audionext", "xf86audioplay", "xf86audiopause",
        "xf86audiostop",
        "plus", "minus", "comma", "period", "slash", "backslash",
        "semicolon", "apostrophe", "bracketleft", "bracketright",
        "=", "-",
    }
    | {chr(ord("a") + i) for i in range(26)}
    | {str(i) for i in range(10)}
    | {f"f{i}" for i in range(1, 13)}
)
