"""Recognizer unit tests (pure logic, no hardware)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gestureflow.config import DEFAULT_RECOGNIZER
from gestureflow.recognizer import Recognizer
from gestureflow.models import (
    EV_ABS, EV_SYN, SYN_REPORT, ABS_MT_SLOT, ABS_MT_POSITION_X,
    ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID, ABS_MT_TOOL_TYPE,
)

CX, CY = 1900, 1200

def frame(rec, points, ts):
    """points: list of (x, y); tracking ids assigned by index. Returns events."""
    evs = []
    for slot in range(10):
        evs += rec.feed(EV_ABS, ABS_MT_SLOT, slot, ts)
        if slot < len(points):
            x, y = points[slot]
            evs += rec.feed(EV_ABS, ABS_MT_TRACKING_ID, 1000 + slot, ts)
            evs += rec.feed(EV_ABS, ABS_MT_TOOL_TYPE, 1, ts)
            evs += rec.feed(EV_ABS, ABS_MT_POSITION_X, int(x), ts)
            evs += rec.feed(EV_ABS, ABS_MT_POSITION_Y, int(y), ts)
        else:
            evs += rec.feed(EV_ABS, ABS_MT_TRACKING_ID, -1, ts)
    evs += rec.feed(EV_SYN, SYN_REPORT, 0, ts)
    return evs

def spread(n, cx=CX, cy=CY, gap=300):
    return [(cx + (i - (n - 1) / 2) * gap, cy) for i in range(n)]

def shift(points, dx, dy):
    return [(x + dx, y + dy) for x, y in points]

class RecognizerTest(unittest.TestCase):
    def setUp(self):
        self.rec = Recognizer(dict(DEFAULT_RECOGNIZER))
        self.ts = 0.0

    def step(self, points, dt=16):
        self.ts += dt
        return frame(self.rec, points, self.ts)

    def release(self):
        # two consecutive empty frames finalize (dropout tolerance)
        return self.step([]) + self.step([])

    def swipe(self, n, dx, dy):
        base = spread(n)
        out = []
        out += self.step(base)          # touchdown
        out += self.step(shift(base, dx * 0.5, dy * 0.5))
        out += self.step(shift(base, dx, dy))
        out += self.release()
        return out

    def test_swipe_right_4(self):
        evs = self.swipe(4, 400, 0)
        kinds = [(e.key, e.phase) for e in evs]
        self.assertIn(("swipe_4_right", "start"), kinds)
        self.assertIn(("swipe_4_right", "end"), kinds)

    def test_swipe_left_3(self):
        evs = self.swipe(3, -400, 0)
        self.assertTrue(any(e.key == "swipe_3_left" and e.phase == "start" for e in evs))

    def test_swipe_down_2(self):
        evs = self.swipe(2, 0, 400)
        self.assertTrue(any(e.key == "swipe_2_down" for e in evs))

    def test_swipe_up_5(self):
        evs = self.swipe(5, 0, -400)
        self.assertTrue(any(e.key == "swipe_5_up" for e in evs))

    def test_diagonal_does_not_lock(self):
        evs = self.swipe(3, 300, 300)
        self.assertFalse(any(e.phase == "start" for e in evs), evs)

    def test_tap_3(self):
        self.step(spread(3))
        evs = self.release()
        self.assertTrue(any(e.key == "tap_3" and e.phase == "tap" for e in evs))

    def test_long_press_is_not_tap(self):
        self.step(spread(3))
        for _ in range(30):
            self.step(spread(3), dt=16)  # ~480 ms
        evs = self.release()
        self.assertFalse(any(e.phase == "tap" for e in evs))

    def test_pinch_out(self):
        base = spread(2, gap=300)
        wide = spread(2, gap=500)
        evs = []
        evs += self.step(base)
        evs += self.step(wide)
        evs += self.release()
        self.assertTrue(any(e.key == "pinch_2_out" and e.phase == "start" for e in evs), evs)

    def test_pinch_in(self):
        base = spread(2, gap=600)
        narrow = spread(2, gap=350)
        evs = []
        evs += self.step(base)
        evs += self.step(narrow)
        evs += self.release()
        self.assertTrue(any(e.key == "pinch_2_in" for e in evs), evs)

    def test_pure_swipe_is_not_pinch(self):
        evs = self.swipe(2, 500, 0)
        self.assertFalse(any(e.kind == "pinch" for e in evs), evs)

    def test_single_finger_ignored(self):
        evs = self.swipe(1, 500, 0)
        self.assertEqual(evs, [])

    def test_sequential_finger_landing(self):
        # fingers land one by one (centroid jumps), then swipe right
        evs = []
        evs += self.step(spread(1))
        evs += self.step(spread(2))
        base3 = spread(3)
        evs += self.step(base3)
        evs += self.step(shift(base3, 450, 0))
        evs += self.release()
        self.assertTrue(any(e.key == "swipe_3_right" for e in evs), evs)
        self.assertFalse(any(e.kind == "tap" for e in evs))

    def test_repeat_on_long_swipe(self):
        base = spread(4)
        evs = []
        evs += self.step(base)
        for d in (180, 320, 460, 600, 740):
            evs += self.step(shift(base, d, 0))
        starts = [e for e in evs if e.key == "swipe_4_right" and e.phase in ("start", "repeat")]
        self.assertGreaterEqual(len(starts), 2, evs)

    def test_direction_reversal_without_lifting(self):
        base = spread(4)
        evs = []
        evs += self.step(base)
        evs += self.step(shift(base, 300, 0), dt=24)    # lock right
        evs += self.step(shift(base, 420, 0), dt=24)    # further right (repeat)
        evs += self.step(shift(base, 200, 0), dt=24)    # reverse: back left past anchor
        evs += self.step(shift(base, -100, 0), dt=24)   # continue left
        evs += self.release()
        keys = [(e.key, e.phase) for e in evs]
        self.assertIn(("swipe_4_right", "start"), keys)
        self.assertTrue(any(k == "swipe_4_left" and p == "repeat" for k, p in keys), keys)
        # signed distance: right steps positive, left steps smaller/negative
        dists = [(e.key, e.distance) for e in evs if e.phase in ("start", "repeat")]
        self.assertTrue(any(k == "swipe_4_left" and d < 170 for k, d in dists), dists)

    def test_pinch_reversal_without_lifting(self):
        evs = []
        evs += self.step(spread(2, gap=300))
        evs += self.step(spread(2, gap=520))   # lock out
        evs += self.step(spread(2, gap=400))   # reverse back in
        evs += self.step(spread(2, gap=240))   # continue in
        evs += self.release()
        keys = [(e.key, e.phase) for e in evs]
        self.assertIn(("pinch_2_out", "start"), keys)
        self.assertTrue(any(k == "pinch_2_in" for k, _p in keys), keys)

    def test_tap_sequential_landing_and_early_lift(self):
        # fingers land one by one, one lifts early, rest release later:
        # tap must still report the PEAK finger count (3)
        evs = []
        evs += self.step(spread(1))
        self.ts += 44; evs += self.step(spread(2))
        self.ts += 44; evs += self.step(spread(3))
        self.ts += 60; evs += self.step(spread(2))   # one lifted early
        evs += self.release()
        evs += self.release()  # second empty frame finalizes
        taps = [e for e in evs if e.phase == "tap"]
        self.assertEqual(len(taps), 1, evs)
        self.assertEqual(taps[0].key, "tap_3")

    def test_tap_slow_press_and_drift(self):
        # ~270 ms press (beyond the old 200 ms window) with ~80 units drift
        evs = []
        evs += self.step(spread(3))
        for dx in (30, 55, 80):
            self.ts += 80; evs += self.step(shift(spread(3), dx, 0))
        evs += self.release(); evs += self.release()
        taps = [e for e in evs if e.phase == "tap"]
        self.assertEqual(len(taps), 1, evs)

    def test_tap_single_frame_dropout(self):
        # one empty frame mid-tap (sensor dropout) must not finalize early
        evs = []
        evs += self.step(spread(3))
        evs += self.step([])           # single dropout frame
        evs += self.step(spread(3))    # fingers back
        evs += self.release()
        taps = [e for e in evs if e.phase == "tap"]
        self.assertEqual(len(taps), 1, evs)

    def test_tap_poll_finalizes_on_device_silence(self):
        # Real hardware sends ONE empty frame on lift then goes silent;
        # poll() must finalize the tap from the silence gap alone.
        evs = []
        evs += self.step(spread(3))
        evs += self.step([])  # lift: single empty frame, then silence
        out = self.rec.poll(self.ts + 30)
        taps = [e for e in out if e.phase == "tap"]
        self.assertEqual(len(taps), 1, out)
        self.assertEqual(self.rec.poll(self.ts + 100), [])

    def test_corner_double_tap_triggers(self):
        # two quick taps in the same corner (any finger count) -> corner double
        evs = []
        evs += self.step(spread(3, cx=250, cy=250))
        evs += self.release()
        self.ts += 60
        evs += self.step(spread(2, cx=250, cy=250))
        evs += self.release()
        dbl = [e for e in evs if e.kind == "corner_double"]
        self.assertEqual(len(dbl), 1, evs)
        self.assertEqual(dbl[0].key, "cornerdbl_top_left")
        self.assertFalse(any(e.phase == "tap" and e.kind == "tap" for e in evs))

    def test_corner_single_tap_falls_back_after_window(self):
        evs = []
        evs += self.step(spread(3, cx=3600, cy=2200))
        evs += self.release()
        self.assertFalse(any(e.phase == "tap" for e in evs))  # pending, held
        out = self.rec.poll(self.ts + 400)
        taps = [e for e in out if e.phase == "tap"]
        self.assertEqual(len(taps), 1, out)
        self.assertEqual(taps[0].key, "tap_3")

    def test_corner_slow_second_tap_no_double(self):
        evs = []
        evs += self.step(spread(3, cx=250, cy=250))
        evs += self.release()
        evs += self.rec.poll(self.ts + 400)  # window expires -> plain tap
        evs += self.step(spread(3, cx=250, cy=250))
        evs += self.release()
        evs += self.rec.poll(self.ts + 400)
        self.assertFalse(any(e.kind == "corner_double" for e in evs), evs)
        self.assertEqual(len([e for e in evs if e.key == "tap_3"]), 2, evs)

    def test_center_tap_is_plain_tap(self):
        evs = self.step(spread(3)) + self.release()
        taps = [e for e in evs if e.phase == "tap"]
        self.assertEqual(len(taps), 1, evs)
        self.assertEqual(taps[0].key, "tap_3")

    def test_corner_double_tap_one_finger(self):
        # natural corner double-tap uses ONE fingertip twice
        evs = []
        evs += self.step(spread(1, cx=250, cy=250))
        evs += self.release()
        self.ts += 60
        evs += self.step(spread(1, cx=250, cy=250))
        evs += self.release()
        dbl = [e for e in evs if e.kind == "corner_double"]
        self.assertEqual(len(dbl), 1, evs)
        self.assertEqual(dbl[0].key, "cornerdbl_top_left")

    def test_nonzero_min_swipes(self):
        cfg = dict(DEFAULT_RECOGNIZER)
        cfg.update({"device_min_x": -1000, "device_min_y": -500,
                    "device_width": 2831, "device_height": 1924})
        rec = Recognizer(cfg)
        base = spread(4, cx=0, cy=0)
        evs = frame(rec, base, 16.0)
        evs += frame(rec, shift(base, 300, 0), 32.0)
        self.assertTrue(any(e.key == "swipe_4_right" and e.phase == "start" for e in evs), evs)

    def test_resolution_scaling(self):
        cfg = dict(DEFAULT_RECOGNIZER)
        cfg.update({"device_res_x": 16, "device_res_y": 16,
                    "device_width": 1920, "device_height": 1212})
        rec = Recognizer(cfg)
        base = spread(4, cx=960, cy=606)
        evs = frame(rec, base, 16.0)
        evs += frame(rec, shift(base, 50, 0), 32.0)  # 50 raw == 100 reference units
        self.assertTrue(any(e.key == "swipe_4_right" and e.phase == "start" for e in evs), evs)

    def test_resolution_zero_fallback(self):
        cfg = dict(DEFAULT_RECOGNIZER)
        cfg.update({"device_res_x": 0, "device_res_y": 0,
                    "device_width": 7662, "device_height": 4848})
        rec = Recognizer(cfg)
        base = spread(4, cx=3831, cy=2424)
        evs = frame(rec, base, 16.0)
        evs += frame(rec, shift(base, 260, 0), 32.0)  # 260 raw == 130 reference units
        self.assertTrue(any(e.key == "swipe_4_right" and e.phase == "start" for e in evs), evs)

    def test_touchpad_candidate_filter(self):
        from gestureflow.models import is_touchpad_candidate
        self.assertFalse(is_touchpad_candidate("ELAN Touchpad", True, True, True, True))
        self.assertTrue(is_touchpad_candidate("ELAN0787 Touchpad", False, True, True, True))
        self.assertTrue(is_touchpad_candidate("Synaptics TM3276", False, True, True, True))
        self.assertFalse(is_touchpad_candidate("Generic Device", False, False, True, True))
        self.assertFalse(is_touchpad_candidate("Mouse", False, True, False, True))
        self.assertFalse(is_touchpad_candidate("GestureFlow Virtual Touchpad", False, True, True, True))

if __name__ == "__main__":
    unittest.main(verbosity=2)
