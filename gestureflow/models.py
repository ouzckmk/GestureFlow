"""Shared data types and constants for GestureFlow."""
from dataclasses import dataclass, field

# evdev constants (avoid importing evdev in the pure recognizer)
EV_SYN = 0
EV_KEY = 1
EV_ABS = 3
SYN_REPORT = 0
ABS_MT_SLOT = 47
ABS_MT_TOUCH_MAJOR = 48
ABS_MT_POSITION_X = 53
ABS_MT_POSITION_Y = 54
ABS_MT_TOOL_TYPE = 55
ABS_MT_TRACKING_ID = 57
ABS_MT_PRESSURE = 58
TOOL_TYPE_FINGER = 1
TOOL_TYPE_PALM = 2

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

@dataclass
class GestureEvent:
    kind: str            # 'swipe' | 'pinch' | 'tap'
    fingers: int
    direction: str       # left/right/up/down/in/out or '' for tap
    phase: str           # 'start' | 'repeat' | 'end' | 'tap'
    distance: float = 0.0  # axis distance (swipe, device units) or ratio (pinch)
    timestamp_ms: float = 0.0

    @property
    def key(self):
        if self.kind == "tap":
            return f"tap_{self.fingers}"
        if self.kind == "corner":
            return f"corner_{self.fingers}_{self.direction}"
        if self.kind == "corner_double":
            return f"cornerdbl_{self.direction}"
        return f"{self.kind}_{self.fingers}_{self.direction}"

def is_touchpad_candidate(name, direct, pointer_like, has_mt_slot, has_mt_posx):
    """Reject touchscreens (INPUT_PROP_DIRECT) and non-touchpad devices."""
    if direct or name == "GestureFlow Virtual Touchpad":
        return False
    return bool(has_mt_slot and has_mt_posx and pointer_like)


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
