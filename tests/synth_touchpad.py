"""Synthetic MT touchpad over /dev/uinput.

Creates a virtual touchpad with the same ranges as the real ELAN device and
emits scripted gestures, so the daemon can be tested without physical fingers.
"""
import time

from evdev import AbsInfo, UInput
from evdev import ecodes as e

NAME = "GestureFlowSynthTouchpad"
X_MAX, Y_MAX = 3831, 2424
CX, CY = X_MAX // 2, Y_MAX // 2

def _abs(code, lo, hi, res=0):
    return (code, AbsInfo(value=0, min=lo, max=hi, fuzz=0, flat=0, resolution=res))

def make_device():
    caps = {
        e.EV_ABS: [
            _abs(e.ABS_MT_SLOT, 0, 9),
            _abs(e.ABS_MT_POSITION_X, 0, X_MAX, 31),
            _abs(e.ABS_MT_POSITION_Y, 0, Y_MAX, 31),
            _abs(e.ABS_MT_TRACKING_ID, 0, 65535),
            _abs(e.ABS_MT_TOOL_TYPE, 0, 2),
            _abs(e.ABS_MT_TOUCH_MAJOR, 0, 10),
        ],
        e.EV_KEY: [e.BTN_TOUCH, e.BTN_TOOL_FINGER],
    }
    return UInput(caps, name=NAME, version=1)

class Synth:
    def __init__(self, dev):
        self.dev = dev
        self._tid = 100

    def _frame(self, points):
        dev = self.dev
        for slot in range(10):
            dev.write(e.EV_ABS, e.ABS_MT_SLOT, slot)
            if slot < len(points):
                x, y = points[slot]
                dev.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, self._tid + slot)
                dev.write(e.EV_ABS, e.ABS_MT_TOOL_TYPE, e.TOOL_FINGER if hasattr(e, "TOOL_FINGER") else 1)
                dev.write(e.EV_ABS, e.ABS_MT_POSITION_X, int(x))
                dev.write(e.EV_ABS, e.ABS_MT_POSITION_Y, int(y))
                dev.write(e.EV_ABS, e.ABS_MT_TOUCH_MAJOR, 4)
            else:
                dev.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, -1)
        dev.write(e.EV_KEY, e.BTN_TOUCH, 1 if points else 0)
        dev.syn()
        self._tid += 16

    def _pause(self, ms):
        time.sleep(ms / 1000.0)

    @staticmethod
    def _spread(n, gap=300, cx=CX, cy=CY):
        return [(cx + (i - (n - 1) / 2) * gap, cy) for i in range(n)]

    def swipe(self, fingers, direction, distance=600, steps=8, frame_ms=10):
        base = self._spread(fingers)
        vec = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}[direction]
        self._frame(base); self._pause(frame_ms)
        for i in range(1, steps + 1):
            t = distance * i / steps
            self._frame([(x + vec[0] * t, y + vec[1] * t) for x, y in base])
            self._pause(frame_ms)
        self._frame([]); self._pause(60)

    def pinch(self, fingers, direction, steps=8, frame_ms=10):
        if direction == "out":
            gaps = [300 + 45 * i for i in range(steps + 1)]
        else:
            gaps = [620 - 40 * i for i in range(steps + 1)]
        for g in gaps:
            self._frame(self._spread(fingers, gap=g))
            self._pause(frame_ms)
        self._frame([]); self._pause(60)

    def tap(self, fingers, hold_ms=60):
        self._frame(self._spread(fingers)); self._pause(hold_ms)
        self._frame([]); self._pause(60)
