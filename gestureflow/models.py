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
        "=", "-", "+", "equal",
    }
    | {chr(ord("a") + i) for i in range(26)}
    | {str(i) for i in range(10)}
    | {f"f{i}" for i in range(1, 13)}
)


def split_shortcut(text):
    """Split a shortcut string into key tokens.

    ``+`` (and ``-`` for hyphen-separated combos such as ``Ctrl-A``) act as
    delimiters, except that a trailing ``+`` after a ``+`` delimiter or a
    trailing ``-`` after a ``+``/``-`` delimiter is the ``+``/``-`` key
    itself. This keeps ``Ctrl+-``, ``Ctrl++``, ``Ctrl+minus``,
    ``Ctrl+plus``, ``"Ctrl + -"`` and ``"Ctrl + +"`` intact instead of
    destroying the final key (whitespace around delimiters is ignored
    for the trailing-key check). The Rust daemon's ``parse_shortcut``
    implements the same tokenization.
    """
    text = text.strip()
    tokens = []
    current = ""
    length = len(text)

    def prev_non_ws(i):
        j = i - 1
        while j >= 0 and text[j].isspace():
            j -= 1
        return text[j] if j >= 0 else ""

    for i, ch in enumerate(text):
        if ch == "+":
            is_plus_key = i == length - 1 and (i == 0 or prev_non_ws(i) == "+")
            if is_plus_key:
                if current.strip():
                    tokens.append(current.strip())
                tokens.append("+")
                current = ""
            else:
                if current.strip():
                    tokens.append(current.strip())
                current = ""
        elif ch == "-":
            is_minus_key = i == length - 1 and (i == 0 or prev_non_ws(i) in "+-")
            if is_minus_key:
                if current.strip():
                    tokens.append(current.strip())
                tokens.append("-")
                current = ""
            else:
                if current.strip():
                    tokens.append(current.strip())
                current = ""
        else:
            current += ch
    if current.strip():
        tokens.append(current.strip())
    return tokens
