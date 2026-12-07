"""Pure gesture recognizer for Linux MT protocol B events.

Feed raw (type, code, value, timestamp_ms) tuples via feed(); events are
returned on SYN_REPORT frames. No evdev / D-Bus dependency -> unit-testable
and fast (microseconds per frame).

Latency design: a swipe fires the moment the centroid crosses swipe_start_px
while the fingers are still moving; repeats fire every swipe_step_px of extra
travel. Tap fires on release. No timers, no polling, no allocation-heavy work
in the hot path beyond small dataclass instances.
"""
import math

from .models import (
    GestureEvent, EV_SYN, EV_ABS, SYN_REPORT,
    ABS_MT_SLOT, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID,
    ABS_MT_TOOL_TYPE, ABS_MT_PRESSURE, TOOL_TYPE_PALM,
)

class _Slot:
    __slots__ = ("tracking_id", "x", "y", "pressure", "tool_type", "seen")
    def __init__(self):
        self.tracking_id = -1
        self.x = 0
        self.y = 0
        self.pressure = 0
        self.tool_type = 1
        self.seen = False

class _Candidate:
    __slots__ = ("fingers", "start_ts", "start_cx", "start_cy", "start_pinch",
                 "locked_kind", "locked_dir", "axis", "emitted", "last_emit_ts",
                 "peak_dist", "anchor_cx", "anchor_cy", "anchor_pinch", "last_dir",
                 "first_ts", "max_fingers", "last_cx", "last_cy")
    def __init__(self, fingers, ts, cx, cy, pinch):
        self.fingers = fingers
        self.first_ts = ts
        self.max_fingers = fingers
        self.start_ts = ts
        self.start_cx = cx
        self.start_cy = cy
        self.start_pinch = pinch
        self.locked_kind = None    # 'swipe' | 'pinch'
        self.locked_dir = None
        self.axis = None           # 'h' | 'v' for swipe (direction may reverse)
        self.emitted = 0
        self.last_emit_ts = 0.0
        self.peak_dist = 0.0
        self.anchor_cx = cx        # centroid at last emitted step
        self.anchor_cy = cy
        self.last_cx = cx
        self.last_cy = cy
        self.anchor_pinch = pinch  # pinch distance at last emitted step
        self.last_dir = None

class Recognizer:
    def __init__(self, cfg=None):
        self.cfg = cfg or {}
        self.slots = {}
        self.cur_slot = 0
        self.cand = None
        self._settle_until = 0.0
        self._empty_frames = 0
        self._diag = ""
        self.diag_seq = 0
        self.last_frame_ts = 0.0
        self._pending_corner = None  # (corner, fingers, ts) awaiting a double-tap
        self.reset_stats()

    def reset_stats(self):
        self.frames = 0
        self.recognized = 0

    def update_config(self, cfg):
        self.cfg = cfg or {}

    # ---- raw input -----------------------------------------------------
    def feed(self, ev_type, ev_code, ev_value, ts_ms):
        """Feed one event; returns list[GestureEvent] (usually empty)."""
        if ev_type == EV_SYN and ev_code == SYN_REPORT:
            self.frames += 1
            return self._on_frame(ts_ms)
        if ev_type != EV_ABS:
            return []
        slot = self.slots.get(self.cur_slot)
        if slot is None:
            slot = self.slots[self.cur_slot] = _Slot()
        if ev_code == ABS_MT_SLOT:
            self.cur_slot = ev_value
        elif ev_code == ABS_MT_TRACKING_ID:
            slot.tracking_id = ev_value
            if ev_value >= 0:
                slot.seen = True
        elif ev_code == ABS_MT_POSITION_X:
            slot.x = self._norm_x(ev_value)
        elif ev_code == ABS_MT_POSITION_Y:
            slot.y = self._norm_y(ev_value)
        elif ev_code == ABS_MT_PRESSURE:
            slot.pressure = ev_value
        elif ev_code == ABS_MT_TOOL_TYPE:
            slot.tool_type = ev_value
        return []

    feed_event = feed  # alias

    def _norm_x(self, raw):
        cfg = self.cfg
        v = raw - cfg.get("device_min_x", 0)
        res = cfg.get("device_res_x", 32) or 0
        if res > 0:
            return v * (32.0 / res)
        mx, mn = cfg.get("device_width", 3831), cfg.get("device_min_x", 0)
        return v * (3831.0 / (mx - mn)) if mx > mn else v

    def _norm_y(self, raw):
        cfg = self.cfg
        v = raw - cfg.get("device_min_y", 0)
        res = cfg.get("device_res_y", 32) or 0
        if res > 0:
            return v * (32.0 / res)
        mx, mn = cfg.get("device_height", 2424), cfg.get("device_min_y", 0)
        return v * (2424.0 / (mx - mn)) if mx > mn else v

    def active_count(self):
        """Number of currently tracked eligible fingers."""
        return len(self._active_points())

    # ---- frame processing ----------------------------------------------
    def _active_points(self):
        min_p = self.cfg.get("min_pressure", 0)
        pts = []
        for s in self.slots.values():
            if s.tracking_id < 0 or not s.seen:
                continue
            if s.tool_type == TOOL_TYPE_PALM:
                continue
            if min_p and s.pressure and s.pressure < min_p:
                continue
            pts.append((s.x, s.y))
        return pts

    @staticmethod
    def _pinch_dist(pts):
        if len(pts) < 2:
            return 0.0
        total = 0.0
        count = 0
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                total += math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1])
                count += 1
        return total / count if count else 0.0

    def _finalize_empty(self, ts):
        """Finalize the current candidate (all fingers lifted)."""
        cfg = self.cfg
        events = []
        if self.cand is None:
            return events
        cand, self.cand = self.cand, None
        _dur = ts - cand.first_ts
        if cand.locked_kind:
            self._diag = (f"outcome=swipe/pinch-locked kind={cand.locked_kind} "
                          f"dur={_dur:.0f}ms peak={cand.peak_dist:.0f} maxf={cand.max_fingers}")
            self.diag_seq += 1
            events.append(self._ev(cand, "end", ts))
            self._settle_until = ts + cfg.get("settle_ms", 0)
        elif _dur > cfg.get("tap_max_ms", 320):
            self._diag = (f"outcome=no-tap reason=too-long dur={_dur:.0f}ms "
                          f"(limit {cfg.get('tap_max_ms', 320)}) peak={cand.peak_dist:.0f} maxf={cand.max_fingers}")
            self.diag_seq += 1
        elif cand.peak_dist > cfg.get("tap_max_move_px", 160):
            self._diag = (f"outcome=no-tap reason=moved dur={_dur:.0f}ms "
                          f"peak={cand.peak_dist:.0f} (limit {cfg.get('tap_max_move_px', 160)}) maxf={cand.max_fingers}")
            self.diag_seq += 1
        else:
            # Corner zones: tap centroid in a corner region of the pad.
            # Corner double-taps accept ANY finger count (incl. 1-finger
            # taps, the natural way to tap a corner); plain center taps
            # still require >= 2 fingers.
            frac = cfg.get("corner_frac", 0.16)
            w = 3831.0  # normalized reference width
            h = 2424.0  # normalized reference height
            fx = cand.last_cx / w
            fy = cand.last_cy / h
            horiz = "left" if fx < frac else "right" if fx > 1 - frac else None
            vert = "top" if fy < frac else "bottom" if fy > 1 - frac else None
            if horiz and vert:
                corner = f"{vert}_{horiz}"
                pend = self._pending_corner
                if pend and pend[0] == corner and \
                        ts - pend[2] <= cfg.get("corner_double_ms", 350):
                    self._pending_corner = None
                    self._diag = (f"outcome=CORNER-DOUBLE {corner} fingers={cand.max_fingers} "
                                  f"dur={_dur:.0f}ms at=({cand.last_cx:.0f},{cand.last_cy:.0f})")
                    self.diag_seq += 1
                    events.append(GestureEvent("corner_double", cand.max_fingers,
                                               corner, "tap", 0.0, ts))
                else:
                    # first corner tap: hold pending; poll() emits the plain
                    # tap fallback if no second tap lands within the window
                    self._pending_corner = (corner, cand.max_fingers, ts)
                    self._diag = (f"outcome=TAP-CORNER-PENDING {corner} fingers={cand.max_fingers} "
                                  f"dur={_dur:.0f}ms at=({cand.last_cx:.0f},{cand.last_cy:.0f})")
                    self.diag_seq += 1
            elif cand.max_fingers < 2:
                self._diag = (f"outcome=no-tap reason=few-fingers dur={_dur:.0f}ms "
                              f"maxf={cand.max_fingers} at=({cand.last_cx:.0f},{cand.last_cy:.0f})")
                self.diag_seq += 1
            else:
                self._pending_corner = None
                self._diag = (f"outcome=TAP fingers={cand.max_fingers} dur={_dur:.0f}ms "
                              f"peak={cand.peak_dist:.0f} at=({cand.last_cx:.0f},{cand.last_cy:.0f})")
                self.diag_seq += 1
                events.append(GestureEvent("tap", cand.max_fingers, "", "tap", 0.0, ts))
        if self.slots:
            self.slots = {k: v for k, v in self.slots.items() if v.tracking_id >= 0}
        self.recognized += len(events)
        return events

    def poll(self, now_ms):
        """Finalize a candidate whose fingers lifted but whose device then
        went silent (no second empty frame ever arrives on real hardware
        between touches), and expire pending corner taps (single corner
        tap falls back to the plain tap binding)."""
        events = []
        if self.cand is not None and not self._active_points() \
                and now_ms - self.last_frame_ts > 20:
            self._empty_frames = 0
            events.extend(self._finalize_empty(now_ms))
        pend = self._pending_corner
        if pend and now_ms - pend[2] > self.cfg.get("corner_double_ms", 350):
            self._pending_corner = None
            events.append(GestureEvent("tap", pend[1], "", "tap", 0.0, now_ms))
        return events

    def _on_frame(self, ts):
        self.last_frame_ts = ts
        cfg = self.cfg
        pts = self._active_points()
        events = []

        if not pts:
            # Tolerate a single empty frame (sensor dropout mid-tap).
            # Finalize on the second empty frame, or via poll() once the
            # device has been silent for >20 ms after a lift (the common
            # case: hardware sends no further frames between touches).
            self._empty_frames += 1
            if self._empty_frames < 2 and self.cand is not None:
                return events
            self._empty_frames = 0
            return self._finalize_empty(ts)
        self._empty_frames = 0

        if ts < self._settle_until:
            return events

        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        pinch = self._pinch_dist(pts)
        n = len(pts)

        cand = self.cand
        if cand is None:
            self.cand = cand = _Candidate(n, ts, cx, cy, pinch)
            return events

        cand.max_fingers = max(cand.max_fingers, n)
        cand.last_cx, cand.last_cy = cx, cy

        if n != cand.fingers:
            if cand.locked_kind:
                events.append(self._ev(cand, "end", ts))
                self.cand = _Candidate(n, ts, cx, cy, pinch)
                self.recognized += len(events)
                return events
            # Count changed: centroid jumps artificially in both directions
            # (finger lands or lifts). Re-baseline movement measurement, but
            # keep first_ts (press start) and max_fingers (peak count) so
            # tap detection survives sequential landings and early lifts
            # without false swipe locks.
            cand.start_ts = ts
            cand.start_cx, cand.start_cy, cand.start_pinch = cx, cy, pinch
            cand.peak_dist = 0.0
            cand.fingers = n
            return events

        if n < 2:
            cand.peak_dist = max(cand.peak_dist,
                                  math.hypot(cx - cand.start_cx, cy - cand.start_cy))
            return events

        dx = cx - cand.start_cx
        dy = cy - cand.start_cy
        dist = math.hypot(dx, dy)
        cand.peak_dist = max(cand.peak_dist, dist)

        timeout = cfg.get("gesture_timeout_ms", 3000)
        if ts - cand.start_ts > timeout and not cand.locked_kind:
            cand.start_ts = ts
            cand.start_cx, cand.start_cy, cand.start_pinch = cx, cy, pinch
            cand.peak_dist = 0.0
            return events

        if cand.locked_kind is None:
            ratio = cfg.get("swipe_dir_ratio", 1.35)
            start_px = cfg.get("swipe_start_px", 140)
            # pinch first: pure pinch-in/out keeps the centroid almost still
            if cand.start_pinch > 0 and pinch > 0:
                change = (pinch - cand.start_pinch) / cand.start_pinch
                if change <= -cfg.get("pinch_start_ratio", 0.08) and dist < start_px:
                    cand.locked_kind, cand.locked_dir = "pinch", "in"
                elif change >= cfg.get("pinch_start_ratio", 0.08) and dist < start_px:
                    cand.locked_kind, cand.locked_dir = "pinch", "out"
            if cand.locked_kind is None:
                adx, ady = abs(dx), abs(dy)
                if adx >= start_px and adx >= ratio * ady:
                    cand.locked_kind = "swipe"
                    cand.axis = "h"
                    cand.locked_dir = "right" if dx > 0 else "left"
                elif ady >= start_px and ady >= ratio * adx:
                    cand.locked_kind = "swipe"
                    cand.axis = "v"
                    cand.locked_dir = "down" if dy > 0 else "up"
            if cand.locked_kind is None:
                return events
            # locked now: anchor at current position and fire 'start' at once.
            # distance is SIGNED displacement from gesture start (axis units
            # for swipe, ratio for pinch) so executors can scrub back/forth.
            cand.anchor_cx, cand.anchor_cy, cand.anchor_pinch = cx, cy, pinch
            cand.last_emit_ts = ts
            cand.last_dir = cand.locked_dir
            cand.emitted = 1
            if cand.locked_kind == "swipe":
                value = float(dx if cand.axis == "h" else dy)
            else:
                value = float((pinch - cand.start_pinch) / cand.start_pinch) if cand.start_pinch else 0.0
            events.append(self._ev(cand, "start", ts, value))
            self.recognized += len(events)
            return events

        # locked: incremental steps from the last emitted anchor. This makes
        # direction reversal work without lifting fingers: crossing one step
        # in the opposite direction emits the opposite binding's event.
        if ts - cand.last_emit_ts < cfg.get("swipe_min_repeat_ms", 20):
            return events
        if cand.locked_kind == "swipe":
            step = cfg.get("swipe_step_px", 55)
            if cand.axis == "h":
                dc = cx - cand.anchor_cx
                if abs(dc) >= step:
                    direction = "right" if dc > 0 else "left"
                    value = float(dx)  # signed total displacement
                else:
                    return events
            else:
                dc = cy - cand.anchor_cy
                if abs(dc) >= step:
                    direction = "down" if dc > 0 else "up"
                    value = float(dy)
                else:
                    return events
        else:  # pinch
            if cand.start_pinch <= 0 or pinch <= 0 or cand.anchor_pinch <= 0:
                return events
            signed = (pinch - cand.start_pinch) / cand.start_pinch
            anchor_signed = (cand.anchor_pinch - cand.start_pinch) / cand.start_pinch
            dc = signed - anchor_signed
            if abs(dc) < cfg.get("pinch_step_ratio", 0.05):
                return events
            direction = "out" if dc > 0 else "in"
            value = float(signed)

        cand.anchor_cx, cand.anchor_cy, cand.anchor_pinch = cx, cy, pinch
        cand.last_emit_ts = ts
        cand.last_dir = direction
        cand.emitted += 1
        events.append(self._ev(cand, "repeat", ts, value, direction))
        self.recognized += len(events)
        return events

    def _ev(self, cand, phase, ts, value=0.0, direction=None):
        return GestureEvent(cand.locked_kind, cand.fingers,
                            direction or cand.last_dir or cand.locked_dir or "",
                            phase, value, ts)
