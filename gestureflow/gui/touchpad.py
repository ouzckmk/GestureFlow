"""Fingertips drawn on the touchpad map, with a short gesture preview."""

from gi.repository import Adw, Graphene, Gsk, Gtk

from ..models import parse_gesture_key

DOT_SIZE = 28
DOT_SPACING = 42
SWIPE_TRAVEL = 26
PREVIEW_MS = 1000
MIN_HEIGHT = 96

# Vertical offsets that follow the natural arc of a hand.
FINGER_ARC = {
    2: (0, 0),
    3: (8, 0, 6),
    4: (12, 2, 0, 9),
    5: (30, 8, 0, 3, 14),
}

SWIPE_VECTORS = {
    "left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


def _ease(value):
    """Smooth 0..1 ramp, clamped outside the range."""
    value = max(0.0, min(1.0, value))
    return value * value * (3 - 2 * value)


def finger_layout(fingers, key=None, progress=0.0):
    """Fingertip positions around (0, 0) at a point in a gesture preview.

    Returns ``[(x, y, scale, opacity), ...]``. Progress 0 and 1 are both the
    resting pose, so a finished or skipped animation leaves nothing behind.
    """
    arc = FINGER_ARC[fingers]
    middle = (fingers - 1) / 2
    lift = sum(arc) / fingers
    dots = [((i - middle) * DOT_SPACING, arc[i] - lift, 1.0, 1.0)
            for i in range(fingers)]
    parsed = parse_gesture_key(key) if key else None
    if parsed is None or not 0.0 < progress < 1.0:
        return dots
    kind, _fingers, direction = parsed

    # Move for the first 60 %, fade out, then fade back in at rest.
    travel = _ease(progress / 0.6)
    opacity = 1.0 - _ease((progress - 0.6) / 0.15)
    if progress > 0.8:
        travel = 0.0
        opacity = _ease((progress - 0.8) / 0.2)

    if kind == "swipe":
        dx, dy = SWIPE_VECTORS[direction]
        return [(x + dx * SWIPE_TRAVEL * travel, y + dy * SWIPE_TRAVEL * travel,
                 scale, opacity) for x, y, scale, _o in dots]
    if kind == "pinch":
        # Pinch in closes from the resting pose; pinch out opens into it.
        spread = 1.0 - 0.55 * (travel if direction == "in" else 1.0 - travel)
        if progress > 0.8:
            spread = 1.0
        return [(x * spread, y * spread, scale, opacity)
                for x, y, scale, _o in dots]
    if kind == "tap":
        press = _ease(progress / 0.25) - _ease((progress - 0.25) / 0.35)
        return [(x, y, 1.0 - 0.3 * press, 1.0 - 0.35 * press)
                for x, y, _s, _o in dots]
    return dots


class FingersView(Gtk.Widget):
    """Draws one dot per finger in the widget's CSS colour."""

    __gtype_name__ = "GestureFlowFingersView"

    def __init__(self, fingers):
        super().__init__()
        self._fingers = fingers
        self._key = None
        self._progress = 0.0
        self.add_css_class("gf-fingers")
        self.set_size_request(-1, MIN_HEIGHT)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.set_can_target(False)
        target = Adw.CallbackAnimationTarget.new(self._on_frame)
        self._animation = Adw.TimedAnimation.new(self, 0, 1, PREVIEW_MS, target)
        self._animation.set_easing(Adw.Easing.LINEAR)

    def preview(self, key):
        """Play a gesture once (skipped when system animations are off)."""
        self._key = key
        self._animation.reset()
        self._animation.play()

    def _on_frame(self, value, *_args):
        self._progress = value
        self.queue_draw()

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        # Shrink the whole hand so that a full swipe stays on the pad.
        needed = (self._fingers - 1) * DOT_SPACING + DOT_SIZE + 2 * SWIPE_TRAVEL
        fit = min(1.0, width / needed)
        color = self.get_color()
        base_alpha = color.alpha
        for x, y, scale, opacity in finger_layout(
                self._fingers, self._key, self._progress):
            size = DOT_SIZE * scale * fit
            rect = Graphene.Rect().init(
                width / 2 + x * fit - size / 2,
                height / 2 + y * fit - size / 2, size, size)
            clip = Gsk.RoundedRect()
            clip.init_from_rect(rect, size / 2)
            color.alpha = base_alpha * opacity
            snapshot.push_rounded_clip(clip)
            snapshot.append_color(color, rect)
            snapshot.pop()
