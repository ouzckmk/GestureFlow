//! Pure gesture recognizer for Linux MT protocol B events.
//! Faithful port of the Python recognizer: slot tracking, swipe/pinch
//! locking with anchored incremental repeats (direction reversal works),
//! tap detection with peak finger count, corner double-tap pending logic,
//! and poll()-based finalization for devices that go silent after a lift.

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct RecCfg {
    pub swipe_start_px: f64,
    pub swipe_step_px: f64,
    pub swipe_min_repeat_ms: f64,
    pub swipe_dir_ratio: f64,
    pub pinch_start_ratio: f64,
    pub pinch_step_ratio: f64,
    pub tap_max_ms: f64,
    pub tap_max_move_px: f64,
    pub settle_ms: f64,
    pub gesture_timeout_ms: f64,
    pub min_pressure: f64,
    pub corner_frac: f64,
    pub corner_double_ms: f64,
    pub device_width: f64,
    pub device_height: f64,
    pub device_min_x: f64,
    pub device_min_y: f64,
    pub device_res_x: f64,
    pub device_res_y: f64,
}

impl Default for RecCfg {
    fn default() -> Self {
        RecCfg {
            swipe_start_px: 95.0,
            swipe_step_px: 12.0,
            swipe_min_repeat_ms: 8.0,
            swipe_dir_ratio: 1.35,
            pinch_start_ratio: 0.06,
            pinch_step_ratio: 0.02,
            tap_max_ms: 320.0,
            tap_max_move_px: 160.0,
            settle_ms: 0.0,
            gesture_timeout_ms: 3000.0,
            min_pressure: 0.0,
            corner_frac: 0.16,
            corner_double_ms: 350.0,
            device_width: 3831.0,
            device_height: 2424.0,
            device_min_x: 0.0,
            device_min_y: 0.0,
            device_res_x: 32.0,
            device_res_y: 32.0,
        }
    }
}

#[derive(Clone, Debug)]
pub struct GestureEvent {
    pub kind: String, // swipe | pinch | tap | corner_double
    pub fingers: u32,
    pub direction: String, // left/right/up/down/in/out/corner name/""
    pub phase: String,     // start | repeat | end | tap
    pub distance: f64,
    pub timestamp_ms: f64,
}

impl GestureEvent {
    pub fn key(&self) -> String {
        match self.kind.as_str() {
            "tap" => format!("tap_{}", self.fingers),
            "corner_double" => format!("cornerdbl_{}", self.direction),
            _ => format!("{}_{}_{}", self.kind, self.fingers, self.direction),
        }
    }
}

pub const EV_SYN: u16 = 0;
pub const EV_ABS: u16 = 3;
pub const SYN_REPORT: u16 = 0;
pub const SYN_DROPPED: u16 = 3;
pub const ABS_MT_SLOT: u16 = 47;
pub const ABS_MT_POSITION_X: u16 = 53;
pub const ABS_MT_POSITION_Y: u16 = 54;
pub const ABS_MT_TOOL_TYPE: u16 = 55;
pub const ABS_MT_TRACKING_ID: u16 = 57;
pub const ABS_MT_PRESSURE: u16 = 58;
pub const TOOL_TYPE_PALM: i32 = 2;
/// Silence after the last finger lifted before the touch is finalized.
const LIFT_SILENCE_MS: f64 = 20.0;

#[derive(Clone, Copy, Default)]
struct Slot {
    tracking_id: i32,
    x: f64,
    y: f64,
    pressure: i32,
    tool_type: i32,
    seen: bool,
}

#[derive(Clone, Copy, Debug)]
pub struct SlotSnapshot {
    pub slot: i32,
    pub tracking_id: i32,
    pub x: i32,
    pub y: i32,
    pub pressure: Option<i32>,
    pub tool_type: Option<i32>,
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum LockKind {
    Swipe,
    Pinch,
}

struct Candidate {
    fingers: u32,
    first_ts: f64,
    max_fingers: u32,
    start_ts: f64,
    start_cx: f64,
    start_cy: f64,
    start_pinch: f64,
    locked_kind: Option<LockKind>,
    locked_dir: Option<String>,
    axis: Option<char>,
    emitted: u32,
    last_emit_ts: f64,
    peak_dist: f64,
    anchor_cx: f64,
    anchor_cy: f64,
    anchor_pinch: f64,
    last_dir: Option<String>,
    last_cx: f64,
    last_cy: f64,
}

impl Candidate {
    fn new(fingers: u32, ts: f64, cx: f64, cy: f64, pinch: f64) -> Self {
        Candidate {
            fingers,
            first_ts: ts,
            max_fingers: fingers,
            start_ts: ts,
            start_cx: cx,
            start_cy: cy,
            start_pinch: pinch,
            locked_kind: None,
            locked_dir: None,
            axis: None,
            emitted: 0,
            last_emit_ts: 0.0,
            peak_dist: 0.0,
            anchor_cx: cx,
            anchor_cy: cy,
            anchor_pinch: pinch,
            last_dir: None,
            last_cx: cx,
            last_cy: cy,
        }
    }
}

pub struct Recognizer {
    cfg: RecCfg,
    slots: std::collections::HashMap<i32, Slot>,
    cur_slot: i32,
    cand: Option<Candidate>,
    settle_until: f64,
    empty_frames: u32,
    pub diag: String,
    pub diag_seq: u64,
    pub last_frame_ts: f64,
    pending_corner: Option<(String, u32, f64)>,
    pub frames: u64,
    pub recognized: u64,
}

impl Recognizer {
    pub fn new(cfg: RecCfg) -> Self {
        Recognizer {
            cfg,
            slots: Default::default(),
            cur_slot: 0,
            cand: None,
            settle_until: 0.0,
            empty_frames: 0,
            diag: String::new(),
            diag_seq: 0,
            last_frame_ts: 0.0,
            pending_corner: None,
            frames: 0,
            recognized: 0,
        }
    }

    pub fn update_config(&mut self, cfg: RecCfg) {
        self.cfg = cfg;
    }

    pub fn current_slot(&self) -> i32 {
        self.cur_slot
    }

    /// True while a touch is being tracked and has not been finalized yet.
    pub fn has_candidate(&self) -> bool {
        self.cand.is_some()
    }

    /// Finger count of the current touch if it can still end as a tap.
    pub fn possible_tap(&self, now_ms: f64) -> Option<u32> {
        self.cand
            .as_ref()
            .filter(|c| {
                c.locked_kind.is_none()
                    && now_ms - c.first_ts <= self.cfg.tap_max_ms
                    && c.peak_dist <= self.cfg.tap_max_move_px
            })
            .map(|c| c.max_fingers)
    }

    /// Finger count and time of a corner tap waiting for its second tap.
    pub fn pending_corner_tap(&self) -> Option<(u32, f64)> {
        self.pending_corner.as_ref().map(|(_, f, ts)| (*f, *ts))
    }

    /// True if the kernel last reported this slot as a palm.
    pub fn slot_is_palm(&self, slot: i32) -> bool {
        self.slots
            .get(&slot)
            .is_some_and(|s| s.tool_type == TOOL_TYPE_PALM)
    }

    /// Drop all in-flight tracking state (used after SYN_DROPPED so a
    /// partially lost frame cannot leak into the next gesture). Config
    /// and cumulative counters are preserved.
    pub fn reset(&mut self) {
        self.slots.clear();
        self.cur_slot = 0;
        self.cand = None;
        self.settle_until = 0.0;
        self.empty_frames = 0;
        self.pending_corner = None;
        self.last_frame_ts = 0.0;
    }

    pub fn resync(&mut self, current_slot: i32, slots: &[SlotSnapshot]) {
        self.reset();
        self.cur_slot = current_slot;
        for snapshot in slots {
            self.slots.insert(
                snapshot.slot,
                Slot {
                    tracking_id: snapshot.tracking_id,
                    x: self.norm_x(snapshot.x),
                    y: self.norm_y(snapshot.y),
                    pressure: snapshot.pressure.unwrap_or(0),
                    tool_type: snapshot.tool_type.unwrap_or(1),
                    seen: snapshot.tracking_id >= 0,
                },
            );
        }
    }

    pub fn feed(
        &mut self,
        ev_type: u16,
        ev_code: u16,
        ev_value: i32,
        ts_ms: f64,
    ) -> Vec<GestureEvent> {
        if ev_type == EV_SYN && ev_code == SYN_REPORT {
            self.frames += 1;
            return self.on_frame(ts_ms);
        }
        if ev_type != EV_ABS {
            return Vec::new();
        }
        let norm_xv = if ev_code == ABS_MT_POSITION_X {
            Some(self.norm_x(ev_value))
        } else {
            None
        };
        let norm_yv = if ev_code == ABS_MT_POSITION_Y {
            Some(self.norm_y(ev_value))
        } else {
            None
        };
        let slot = self.slots.entry(self.cur_slot).or_insert_with(|| Slot {
            tracking_id: -1,
            tool_type: 1,
            ..Default::default()
        });
        // NOTE: entry created for current slot before switch checks.
        match ev_code {
            ABS_MT_SLOT => self.cur_slot = ev_value,
            ABS_MT_TRACKING_ID => {
                slot.tracking_id = ev_value;
                if ev_value >= 0 {
                    slot.seen = true;
                }
            }
            ABS_MT_POSITION_X => slot.x = norm_xv.unwrap(),
            ABS_MT_POSITION_Y => slot.y = norm_yv.unwrap(),
            ABS_MT_PRESSURE => slot.pressure = ev_value,
            ABS_MT_TOOL_TYPE => slot.tool_type = ev_value,
            _ => {}
        }
        Vec::new()
    }

    fn active_points(&self) -> Vec<(f64, f64)> {
        let min_p = self.cfg.min_pressure;
        let mut pts = Vec::new();
        for s in self.slots.values() {
            if s.tracking_id < 0 || !s.seen {
                continue;
            }
            if s.tool_type == TOOL_TYPE_PALM {
                continue;
            }
            if min_p > 0.0 && s.pressure != 0 && (s.pressure as f64) < min_p {
                continue;
            }
            pts.push((s.x, s.y));
        }
        pts
    }

    fn norm_x(&self, raw: i32) -> f64 {
        let v = raw as f64 - self.cfg.device_min_x;
        if self.cfg.device_res_x > 0.0 {
            v * (32.0 / self.cfg.device_res_x)
        } else if self.cfg.device_width > self.cfg.device_min_x {
            v * (3831.0 / (self.cfg.device_width - self.cfg.device_min_x))
        } else {
            v
        }
    }

    fn norm_y(&self, raw: i32) -> f64 {
        let v = raw as f64 - self.cfg.device_min_y;
        if self.cfg.device_res_y > 0.0 {
            v * (32.0 / self.cfg.device_res_y)
        } else if self.cfg.device_height > self.cfg.device_min_y {
            v * (2424.0 / (self.cfg.device_height - self.cfg.device_min_y))
        } else {
            v
        }
    }

    pub fn active_count(&self) -> usize {
        self.active_points().len()
    }

    fn pinch_dist(pts: &[(f64, f64)]) -> f64 {
        if pts.len() < 2 {
            return 0.0;
        }
        let mut total = 0.0;
        let mut count = 0u32;
        for i in 0..pts.len() {
            for j in (i + 1)..pts.len() {
                total += ((pts[i].0 - pts[j].0).powi(2) + (pts[i].1 - pts[j].1).powi(2)).sqrt();
                count += 1;
            }
        }
        if count == 0 {
            0.0
        } else {
            total / count as f64
        }
    }

    fn ev(cand: &Candidate, phase: &str, ts: f64, value: f64, dir: Option<&str>) -> GestureEvent {
        let kind = match cand.locked_kind {
            Some(LockKind::Swipe) => "swipe",
            Some(LockKind::Pinch) => "pinch",
            None => "",
        };
        GestureEvent {
            kind: kind.to_string(),
            fingers: cand.fingers,
            direction: dir
                .or(cand.last_dir.as_deref())
                .or(cand.locked_dir.as_deref())
                .unwrap_or("")
                .to_string(),
            phase: phase.to_string(),
            distance: value,
            timestamp_ms: ts,
        }
    }

    fn finalize_empty(&mut self, ts: f64) -> Vec<GestureEvent> {
        let cfg = self.cfg;
        let mut events = Vec::new();
        let cand = match self.cand.take() {
            Some(c) => c,
            None => return events,
        };
        let dur = ts - cand.first_ts;
        if let Some(locked_kind) = cand.locked_kind {
            self.diag = format!(
                "outcome=swipe/pinch-locked kind={:?} dur={:.0}ms peak={:.0} maxf={}",
                locked_kind, dur, cand.peak_dist, cand.max_fingers
            );
            self.diag_seq += 1;
            events.push(Self::ev(&cand, "end", ts, 0.0, None));
            self.settle_until = ts + cfg.settle_ms;
        } else if dur > cfg.tap_max_ms {
            self.diag = format!(
                "outcome=no-tap reason=too-long dur={:.0}ms (limit {:.0}) peak={:.0} maxf={}",
                dur, cfg.tap_max_ms, cand.peak_dist, cand.max_fingers
            );
            self.diag_seq += 1;
        } else if cand.peak_dist > cfg.tap_max_move_px {
            self.diag = format!(
                "outcome=no-tap reason=moved dur={:.0}ms peak={:.0} (limit {:.0}) maxf={}",
                dur, cand.peak_dist, cfg.tap_max_move_px, cand.max_fingers
            );
            self.diag_seq += 1;
        } else {
            let w = self.norm_x(self.cfg.device_width as i32).max(1.0);
            let h = self.norm_y(self.cfg.device_height as i32).max(1.0);
            let fx = cand.last_cx / w;
            let fy = cand.last_cy / h;
            let horiz = if fx < cfg.corner_frac {
                Some("left")
            } else if fx > 1.0 - cfg.corner_frac {
                Some("right")
            } else {
                None
            };
            let vert = if fy < cfg.corner_frac {
                Some("top")
            } else if fy > 1.0 - cfg.corner_frac {
                Some("bottom")
            } else {
                None
            };
            if let (Some(v), Some(hz)) = (vert, horiz) {
                let corner = format!("{}_{}", v, hz);
                let pend = self.pending_corner.clone();
                if let Some((pc, _pf, pts)) = &pend {
                    if *pc == corner && ts - *pts <= cfg.corner_double_ms {
                        self.pending_corner = None;
                        self.diag = format!(
                            "outcome=CORNER-DOUBLE {} fingers={} dur={:.0}ms at=({:.0},{:.0})",
                            corner, cand.max_fingers, dur, cand.last_cx, cand.last_cy
                        );
                        self.diag_seq += 1;
                        events.push(GestureEvent {
                            kind: "corner_double".into(),
                            fingers: cand.max_fingers,
                            direction: corner,
                            phase: "tap".into(),
                            distance: 0.0,
                            timestamp_ms: ts,
                        });
                        self.recognized += events.len() as u64;
                        return events;
                    }
                }
                self.diag = format!(
                    "outcome=TAP-CORNER-PENDING {} fingers={} dur={:.0}ms at=({:.0},{:.0})",
                    corner, cand.max_fingers, dur, cand.last_cx, cand.last_cy
                );
                self.pending_corner = Some((corner, cand.max_fingers, ts));
                self.diag_seq += 1;
            } else if cand.max_fingers < 2 {
                self.diag = format!(
                    "outcome=no-tap reason=few-fingers dur={:.0}ms maxf={} at=({:.0},{:.0})",
                    dur, cand.max_fingers, cand.last_cx, cand.last_cy
                );
                self.diag_seq += 1;
            } else {
                self.pending_corner = None;
                self.diag = format!(
                    "outcome=TAP fingers={} dur={:.0}ms peak={:.0} at=({:.0},{:.0})",
                    cand.max_fingers, dur, cand.peak_dist, cand.last_cx, cand.last_cy
                );
                self.diag_seq += 1;
                events.push(GestureEvent {
                    kind: "tap".into(),
                    fingers: cand.max_fingers,
                    direction: String::new(),
                    phase: "tap".into(),
                    distance: 0.0,
                    timestamp_ms: ts,
                });
            }
        }
        self.recognized += events.len() as u64;
        events
    }

    pub fn poll(&mut self, now_ms: f64) -> Vec<GestureEvent> {
        let mut events = Vec::new();
        if self.cand.is_some()
            && self.active_count() == 0
            && now_ms - self.last_frame_ts > LIFT_SILENCE_MS
        {
            self.empty_frames = 0;
            events.extend(self.finalize_empty(now_ms));
        }
        if let Some((_, fingers, pts)) = self.pending_corner.clone() {
            if now_ms - pts > self.cfg.corner_double_ms {
                self.pending_corner = None;
                if fingers >= 2 {
                    events.push(GestureEvent {
                        kind: "tap".into(),
                        fingers,
                        direction: String::new(),
                        phase: "tap".into(),
                        distance: 0.0,
                        timestamp_ms: now_ms,
                    });
                }
            }
        }
        events
    }

    /// Time after which `poll` has work to do without any new device event.
    pub fn next_deadline(&self) -> Option<f64> {
        let lift = (self.cand.is_some() && self.active_count() == 0)
            .then_some(self.last_frame_ts + LIFT_SILENCE_MS);
        let corner = self
            .pending_corner
            .as_ref()
            .map(|(_, _, ts)| ts + self.cfg.corner_double_ms);
        lift.into_iter().chain(corner).reduce(f64::min)
    }

    fn on_frame(&mut self, ts: f64) -> Vec<GestureEvent> {
        self.last_frame_ts = ts;
        let cfg = self.cfg;
        let pts = self.active_points();
        let mut events: Vec<GestureEvent> = Vec::new();

        if pts.is_empty() {
            self.empty_frames += 1;
            if self.empty_frames < 2 && self.cand.is_some() {
                return events;
            }
            self.empty_frames = 0;
            return self.finalize_empty(ts);
        }
        self.empty_frames = 0;

        if ts < self.settle_until {
            return events;
        }

        let cx = pts.iter().map(|p| p.0).sum::<f64>() / pts.len() as f64;
        let cy = pts.iter().map(|p| p.1).sum::<f64>() / pts.len() as f64;
        let pinch = Self::pinch_dist(&pts);
        let n = pts.len() as u32;

        if self.cand.is_none() {
            self.cand = Some(Candidate::new(n, ts, cx, cy, pinch));
            return events;
        }

        // work on candidate fields via indices to satisfy the borrow checker
        {
            let cand = self.cand.as_mut().unwrap();
            cand.max_fingers = cand.max_fingers.max(n);
            cand.last_cx = cx;
            cand.last_cy = cy;
        }

        let cand_fingers = self.cand.as_ref().unwrap().fingers;
        if n != cand_fingers {
            let locked = self.cand.as_ref().unwrap().locked_kind.is_some();
            if locked {
                let c = self.cand.take().unwrap();
                events.push(Self::ev(&c, "end", ts, 0.0, None));
                self.cand = Some(Candidate::new(n, ts, cx, cy, pinch));
                self.recognized += events.len() as u64;
                return events;
            }
            let cand = self.cand.as_mut().unwrap();
            cand.start_ts = ts;
            cand.start_cx = cx;
            cand.start_cy = cy;
            cand.start_pinch = pinch;
            cand.peak_dist = 0.0;
            cand.fingers = n;
            return events;
        }

        if n < 2 {
            let cand = self.cand.as_mut().unwrap();
            let d = ((cx - cand.start_cx).powi(2) + (cy - cand.start_cy).powi(2)).sqrt();
            if d > cand.peak_dist {
                cand.peak_dist = d;
            }
            return events;
        }

        let (dx, dy, dist) = {
            let cand = self.cand.as_ref().unwrap();
            let dx = cx - cand.start_cx;
            let dy = cy - cand.start_cy;
            (dx, dy, (dx * dx + dy * dy).sqrt())
        };
        {
            let cand = self.cand.as_mut().unwrap();
            if dist > cand.peak_dist {
                cand.peak_dist = dist;
            }
        }

        // unlocked timeout re-baseline
        let timed_out = {
            let cand = self.cand.as_ref().unwrap();
            cand.locked_kind.is_none() && ts - cand.start_ts > cfg.gesture_timeout_ms
        };
        if timed_out {
            let cand = self.cand.as_mut().unwrap();
            cand.start_ts = ts;
            cand.start_cx = cx;
            cand.start_cy = cy;
            cand.start_pinch = pinch;
            cand.peak_dist = 0.0;
            return events;
        }

        let is_locked = self.cand.as_ref().unwrap().locked_kind.is_some();
        if !is_locked {
            let ratio = cfg.swipe_dir_ratio;
            let start_px = cfg.swipe_start_px;
            let mut lock_kind: Option<LockKind> = None;
            let mut lock_dir: Option<String> = None;
            let mut axis: Option<char> = None;
            {
                let cand = self.cand.as_ref().unwrap();
                if cand.start_pinch > 0.0 && pinch > 0.0 {
                    let change = (pinch - cand.start_pinch) / cand.start_pinch;
                    if change <= -cfg.pinch_start_ratio && dist < start_px {
                        lock_kind = Some(LockKind::Pinch);
                        lock_dir = Some("in".into());
                    } else if change >= cfg.pinch_start_ratio && dist < start_px {
                        lock_kind = Some(LockKind::Pinch);
                        lock_dir = Some("out".into());
                    }
                }
                if lock_kind.is_none() {
                    let adx = dx.abs();
                    let ady = dy.abs();
                    if adx >= start_px && adx >= ratio * ady {
                        lock_kind = Some(LockKind::Swipe);
                        axis = Some('h');
                        lock_dir = Some(if dx > 0.0 { "right" } else { "left" }.into());
                    } else if ady >= start_px && ady >= ratio * adx {
                        lock_kind = Some(LockKind::Swipe);
                        axis = Some('v');
                        lock_dir = Some(if dy > 0.0 { "down" } else { "up" }.into());
                    }
                }
            }
            match lock_kind {
                None => return events,
                Some(kind) => {
                    let cand = self.cand.as_mut().unwrap();
                    cand.locked_kind = Some(kind);
                    cand.locked_dir = lock_dir.clone();
                    cand.axis = axis;
                    cand.anchor_cx = cx;
                    cand.anchor_cy = cy;
                    cand.anchor_pinch = pinch;
                    cand.last_emit_ts = ts;
                    cand.last_dir = lock_dir;
                    cand.emitted = 1;
                    let value = match kind {
                        LockKind::Swipe => {
                            if axis == Some('h') {
                                dx
                            } else {
                                dy
                            }
                        }
                        LockKind::Pinch => {
                            if cand.start_pinch > 0.0 {
                                (pinch - cand.start_pinch) / cand.start_pinch
                            } else {
                                0.0
                            }
                        }
                    };
                    events.push(Self::ev(cand, "start", ts, value, None));
                    self.recognized += events.len() as u64;
                    return events;
                }
            }
        }

        // locked: incremental steps from the last emitted anchor
        if ts - self.cand.as_ref().unwrap().last_emit_ts < cfg.swipe_min_repeat_ms {
            return events;
        }
        let (kind, axis) = {
            let c = self.cand.as_ref().unwrap();
            (c.locked_kind.unwrap(), c.axis)
        };
        let (direction, value) = if kind == LockKind::Swipe {
            let step = cfg.swipe_step_px;
            let cand = self.cand.as_ref().unwrap();
            if axis == Some('h') {
                let dc = cx - cand.anchor_cx;
                if dc.abs() < step {
                    return events;
                }
                (if dc > 0.0 { "right" } else { "left" }, dx)
            } else {
                let dc = cy - cand.anchor_cy;
                if dc.abs() < step {
                    return events;
                }
                (if dc > 0.0 { "down" } else { "up" }, dy)
            }
        } else {
            let cand = self.cand.as_ref().unwrap();
            if cand.start_pinch <= 0.0 || pinch <= 0.0 || cand.anchor_pinch <= 0.0 {
                return events;
            }
            let signed = (pinch - cand.start_pinch) / cand.start_pinch;
            let anchor_signed = (cand.anchor_pinch - cand.start_pinch) / cand.start_pinch;
            let dc = signed - anchor_signed;
            if dc.abs() < cfg.pinch_step_ratio {
                return events;
            }
            (if dc > 0.0 { "out" } else { "in" }, signed)
        };

        let cand = self.cand.as_mut().unwrap();
        cand.anchor_cx = cx;
        cand.anchor_cy = cy;
        cand.anchor_pinch = pinch;
        cand.last_emit_ts = ts;
        cand.last_dir = Some(direction.to_string());
        cand.emitted += 1;
        events.push(Self::ev(cand, "repeat", ts, value, Some(direction)));
        self.recognized += events.len() as u64;
        events
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frame(rec: &mut Recognizer, points: &[(f64, f64)], ts: f64) -> Vec<GestureEvent> {
        let mut evs = Vec::new();
        for slot in 0..10i32 {
            evs.extend(rec.feed(EV_ABS, ABS_MT_SLOT, slot, ts));
            if (slot as usize) < points.len() {
                let (x, y) = points[slot as usize];
                evs.extend(rec.feed(EV_ABS, ABS_MT_TRACKING_ID, 1000 + slot, ts));
                evs.extend(rec.feed(EV_ABS, ABS_MT_TOOL_TYPE, 1, ts));
                evs.extend(rec.feed(EV_ABS, ABS_MT_POSITION_X, x as i32, ts));
                evs.extend(rec.feed(EV_ABS, ABS_MT_POSITION_Y, y as i32, ts));
            } else {
                evs.extend(rec.feed(EV_ABS, ABS_MT_TRACKING_ID, -1, ts));
            }
        }
        evs.extend(rec.feed(EV_SYN, SYN_REPORT, 0, ts));
        evs
    }

    fn spread(n: usize, cx: f64, cy: f64) -> Vec<(f64, f64)> {
        (0..n)
            .map(|i| (cx + (i as f64 - (n as f64 - 1.0) / 2.0) * 300.0, cy))
            .collect()
    }
    fn spread_gap(n: usize, cx: f64, cy: f64, gap: f64) -> Vec<(f64, f64)> {
        (0..n)
            .map(|i| (cx + (i as f64 - (n as f64 - 1.0) / 2.0) * gap, cy))
            .collect()
    }
    fn shift(pts: &[(f64, f64)], dx: f64, dy: f64) -> Vec<(f64, f64)> {
        pts.iter().map(|(x, y)| (x + dx, y + dy)).collect()
    }

    struct Harness {
        rec: Recognizer,
        ts: f64,
    }
    impl Harness {
        fn new() -> Self {
            Harness {
                rec: Recognizer::new(RecCfg::default()),
                ts: 0.0,
            }
        }
        fn step(&mut self, pts: &[(f64, f64)], dt: f64) -> Vec<GestureEvent> {
            self.ts += dt;
            frame(&mut self.rec, pts, self.ts)
        }
        fn release(&mut self) -> Vec<GestureEvent> {
            let mut a = self.step(&[], 16.0);
            a.extend(self.step(&[], 16.0));
            a
        }
        fn swipe(&mut self, n: usize, dx: f64, dy: f64) -> Vec<GestureEvent> {
            let base = spread(n, 1900.0, 1200.0);
            let mut out = self.step(&base, 16.0);
            out.extend(self.step(&shift(&base, dx * 0.5, dy * 0.5), 16.0));
            out.extend(self.step(&shift(&base, dx, dy), 16.0));
            out.extend(self.release());
            out
        }
    }

    #[test]
    fn swipe_right_4() {
        let mut h = Harness::new();
        let evs = h.swipe(4, 400.0, 0.0);
        assert!(
            evs.iter()
                .any(|e| e.key() == "swipe_4_right" && e.phase == "start"),
            "{:?}",
            evs.iter().map(|e| e.key()).collect::<Vec<_>>()
        );
        assert!(evs
            .iter()
            .any(|e| e.key() == "swipe_4_right" && e.phase == "end"));
    }

    #[test]
    fn swipe_left_and_up() {
        let mut h = Harness::new();
        let evs = h.swipe(3, -400.0, 0.0);
        assert!(evs
            .iter()
            .any(|e| e.key() == "swipe_3_left" && e.phase == "start"));
        let evs = h.swipe(5, 0.0, -400.0);
        assert!(evs
            .iter()
            .any(|e| e.key() == "swipe_5_up" && e.phase == "start"));
    }

    #[test]
    fn tap_basic_and_sequential() {
        let mut h = Harness::new();
        h.step(&spread(1, 1900.0, 1200.0), 16.0);
        h.ts += 44.0;
        h.step(&spread(2, 1900.0, 1200.0), 16.0);
        h.ts += 44.0;
        h.step(&spread(3, 1900.0, 1200.0), 16.0);
        h.ts += 60.0;
        h.step(&spread(2, 1900.0, 1200.0), 16.0);
        let evs = h.release();
        let taps: Vec<_> = evs.iter().filter(|e| e.phase == "tap").collect();
        assert_eq!(taps.len(), 1);
        assert_eq!(taps[0].key(), "tap_3");
    }

    #[test]
    fn pinch_and_reversal() {
        let mut h = Harness::new();
        let base = spread(2, 1900.0, 1200.0);
        let mut evs = h.step(&spread(2, 1900.0, 1200.0), 16.0);
        // widen pinch: move fingers apart around centre
        let wide = vec![(1900.0 - 400.0, 1200.0), (1900.0 + 400.0, 1200.0)];
        evs.extend(h.step(&wide, 24.0));
        assert!(
            evs.iter()
                .any(|e| e.key() == "pinch_2_out" && e.phase == "start"),
            "{:?}",
            evs.iter().map(|e| e.key()).collect::<Vec<_>>()
        );
        // reverse back in
        evs.extend(h.step(&base, 24.0));
        assert!(
            evs.iter().any(|e| e.key() == "pinch_2_in"),
            "{:?}",
            evs.iter().map(|e| e.key()).collect::<Vec<_>>()
        );
        let _ = base;
    }

    #[test]
    fn swipe_reversal_without_lifting() {
        let mut h = Harness::new();
        let base = spread(4, 1900.0, 1200.0);
        let mut evs = h.step(&base, 16.0);
        evs.extend(h.step(&shift(&base, 300.0, 0.0), 24.0));
        evs.extend(h.step(&shift(&base, 420.0, 0.0), 24.0));
        evs.extend(h.step(&shift(&base, 200.0, 0.0), 24.0));
        evs.extend(h.step(&shift(&base, -100.0, 0.0), 24.0));
        evs.extend(h.release());
        assert!(evs
            .iter()
            .any(|e| e.key() == "swipe_4_right" && e.phase == "start"));
        assert!(
            evs.iter()
                .any(|e| e.key() == "swipe_4_left" && e.phase == "repeat"),
            "{:?}",
            evs.iter()
                .map(|e| (e.key(), e.phase.clone()))
                .collect::<Vec<_>>()
        );
        // signed distance: the reversal step back toward the anchor is <170
        assert!(evs
            .iter()
            .any(|e| e.key() == "swipe_4_left" && e.distance < 170.0));
    }

    #[test]
    fn corner_double_one_finger() {
        let mut h = Harness::new();
        h.step(&spread(1, 250.0, 250.0), 16.0);
        h.release();
        h.ts += 60.0;
        h.step(&spread(1, 250.0, 250.0), 16.0);
        let evs = h.release();
        let dbl: Vec<_> = evs.iter().filter(|e| e.kind == "corner_double").collect();
        assert_eq!(
            dbl.len(),
            1,
            "{:?}",
            evs.iter().map(|e| e.key()).collect::<Vec<_>>()
        );
        assert_eq!(dbl[0].key(), "cornerdbl_top_left");
    }

    #[test]
    fn corner_single_fallback_poll() {
        let mut h = Harness::new();
        h.step(&spread(3, 3600.0, 2200.0), 16.0);
        let evs = h.release();
        assert!(evs.iter().all(|e| e.phase != "tap")); // pending held
        let out = h.rec.poll(h.ts + 400.0);
        let taps: Vec<_> = out.iter().filter(|e| e.phase == "tap").collect();
        assert_eq!(taps.len(), 1);
        assert_eq!(taps[0].key(), "tap_3");
    }

    #[test]
    fn corner_single_finger_timeout_emits_no_tap() {
        let mut h = Harness::new();
        h.step(&spread(1, 250.0, 250.0), 16.0);
        let evs = h.release();
        assert!(evs.iter().all(|e| e.phase != "tap")); // pending held
        let out = h.rec.poll(h.ts + 400.0);
        assert!(out.is_empty(), "{out:?}");
        assert!(h.rec.poll(h.ts + 800.0).is_empty());
    }

    #[test]
    fn right_corner_double_tap_on_smaller_touchpad() {
        let mut cfg = RecCfg::default();
        cfg.device_res_x = 32.0;
        cfg.device_res_y = 32.0;
        cfg.device_width = 2600.0;
        cfg.device_height = 1700.0;
        let mut rec = Recognizer::new(cfg);
        // Centroid x=2400 is past 84% of the 2600-wide pad (right corner),
        // but would be mid-pad on the 3831-wide reference device.
        let pts = [(2320.0, 220.0), (2480.0, 220.0)];
        let mut evs = frame(&mut rec, &pts, 16.0);
        evs.extend(frame(&mut rec, &[], 32.0));
        evs.extend(frame(&mut rec, &[], 48.0));
        evs.extend(frame(&mut rec, &pts, 108.0));
        evs.extend(frame(&mut rec, &[], 124.0));
        evs.extend(frame(&mut rec, &[], 140.0));
        let dbl: Vec<_> = evs.iter().filter(|e| e.kind == "corner_double").collect();
        assert_eq!(dbl.len(), 1, "{evs:?}");
        assert_eq!(dbl[0].key(), "cornerdbl_top_right");
    }

    /// The same physical motions must be recognized on pads whose axis
    /// ranges and resolutions differ from the ELAN reference device.
    #[test]
    fn default_gestures_work_across_touchpad_geometries() {
        // (name, min_x, max_x, res_x, min_y, max_y, res_y)
        let pads = [
            ("synaptics-ps2", 1472.0, 5472.0, 42.0, 1408.0, 4448.0, 62.0),
            ("i2c-hid-low-res", 0.0, 1228.0, 12.0, 0.0, 748.0, 12.0),
            (
                "magic-trackpad",
                -3678.0,
                3934.0,
                47.0,
                -2478.0,
                2587.0,
                44.0,
            ),
            ("no-resolution", 0.0, 2000.0, 0.0, 0.0, 1200.0, 0.0),
        ];
        for (name, min_x, max_x, res_x, min_y, max_y, res_y) in pads {
            let cfg = RecCfg {
                device_min_x: min_x,
                device_width: max_x,
                device_res_x: res_x,
                device_min_y: min_y,
                device_height: max_y,
                device_res_y: res_y,
                ..RecCfg::default()
            };
            // Units per millimetre; pads without a resolution are ~110x70 mm.
            let ux = if res_x > 0.0 { res_x } else { max_x / 110.0 };
            let uy = if res_y > 0.0 { res_y } else { max_y / 70.0 };
            let (cx, cy) = ((min_x + max_x) / 2.0, (min_y + max_y) / 2.0);
            let fingers = |n: usize, dx_mm: f64, dy_mm: f64| -> Vec<(f64, f64)> {
                (0..n)
                    .map(|i| {
                        let off = (i as f64 - (n as f64 - 1.0) / 2.0) * 10.0;
                        (cx + (off + dx_mm) * ux, cy + dy_mm * uy)
                    })
                    .collect()
            };
            let swipes = [
                (3, -12.0, 0.0, "swipe_3_left"),
                (4, 12.0, 0.0, "swipe_4_right"),
                (4, 0.0, -12.0, "swipe_4_up"),
                (5, 12.0, 0.0, "swipe_5_right"),
            ];
            for (n, dx, dy, key) in swipes {
                let mut rec = Recognizer::new(cfg);
                let mut evs = Vec::new();
                for step in 0..=6 {
                    let t = step as f64 / 6.0;
                    evs.extend(frame(
                        &mut rec,
                        &fingers(n, dx * t, dy * t),
                        16.0 * (step + 1) as f64,
                    ));
                }
                evs.extend(frame(&mut rec, &[], 128.0));
                evs.extend(frame(&mut rec, &[], 144.0));
                assert!(
                    evs.iter().any(|e| e.key() == key && e.phase == "start"),
                    "{name} {key}: {evs:?}"
                );
            }
            let mut rec = Recognizer::new(cfg);
            let mut evs = frame(&mut rec, &fingers(3, 0.0, 0.0), 16.0);
            evs.extend(frame(&mut rec, &[], 80.0));
            evs.extend(frame(&mut rec, &[], 96.0));
            evs.extend(rec.poll(600.0));
            assert!(evs.iter().any(|e| e.key() == "tap_3"), "{name}: {evs:?}");
        }
    }

    #[test]
    fn reset_clears_slots_and_pending_corner() {
        let mut h = Harness::new();
        h.step(&spread(3, 250.0, 250.0), 16.0);
        assert_eq!(h.rec.active_count(), 3);
        h.release(); // sets a pending corner tap
        h.rec.reset();
        assert_eq!(h.rec.active_count(), 0);
        assert!(h.rec.poll(h.ts + 400.0).is_empty());
        // A fresh gesture still works after reset.
        let evs = h.swipe(3, -400.0, 0.0);
        assert!(evs.iter().any(|e| e.key() == "swipe_3_left"));
    }

    #[test]
    fn resync_restores_active_slots_and_current_slot() {
        let mut rec = Recognizer::new(RecCfg::default());
        rec.resync(
            4,
            &[SlotSnapshot {
                slot: 4,
                tracking_id: 42,
                x: 1200,
                y: 800,
                pressure: Some(5),
                tool_type: Some(1),
            }],
        );

        assert_eq!(rec.active_count(), 1);
        assert_eq!(rec.current_slot(), 4);
    }

    #[test]
    fn reused_slot_keeps_position_when_kernel_omits_unchanged_axes() {
        let mut rec = Recognizer::new(RecCfg::default());
        rec.feed(EV_ABS, ABS_MT_SLOT, 2, 0.0);
        rec.feed(EV_ABS, ABS_MT_TRACKING_ID, 8, 0.0);
        rec.feed(EV_ABS, ABS_MT_POSITION_X, 1200, 0.0);
        rec.feed(EV_ABS, ABS_MT_POSITION_Y, 800, 0.0);
        rec.feed(EV_SYN, SYN_REPORT, 0, 16.0);

        rec.feed(EV_ABS, ABS_MT_TRACKING_ID, -1, 20.0);
        rec.feed(EV_SYN, SYN_REPORT, 0, 32.0);
        rec.feed(EV_SYN, SYN_REPORT, 0, 48.0);

        rec.feed(EV_ABS, ABS_MT_SLOT, 2, 52.0);
        rec.feed(EV_ABS, ABS_MT_TRACKING_ID, 9, 52.0);
        rec.feed(EV_SYN, SYN_REPORT, 0, 64.0);

        assert_eq!(
            rec.active_points(),
            vec![(rec.norm_x(1200), rec.norm_y(800))]
        );
    }

    #[test]
    fn swipe_down_2() {
        let mut h = Harness::new();
        let evs = h.swipe(2, 0.0, 400.0);
        assert!(evs.iter().any(|e| e.key() == "swipe_2_down"));
    }

    #[test]
    fn diagonal_does_not_lock() {
        let mut h = Harness::new();
        let evs = h.swipe(3, 300.0, 300.0);
        assert!(evs.iter().all(|e| e.phase != "start"), "{evs:?}");
    }

    #[test]
    fn center_tap_is_plain_tap() {
        let mut h = Harness::new();
        h.step(&spread(3, 1900.0, 1200.0), 16.0);
        let evs = h.release();
        let taps: Vec<_> = evs.iter().filter(|e| e.phase == "tap").collect();
        assert_eq!(taps.len(), 1);
        assert_eq!(taps[0].key(), "tap_3");
    }

    #[test]
    fn long_press_is_not_tap() {
        let mut h = Harness::new();
        h.step(&spread(3, 1900.0, 1200.0), 16.0);
        for _ in 0..30 {
            h.step(&spread(3, 1900.0, 1200.0), 16.0);
        }
        let evs = h.release();
        assert!(evs.iter().all(|e| e.phase != "tap"));
    }

    #[test]
    fn pinch_in() {
        let mut h = Harness::new();
        let mut evs = h.step(&spread_gap(2, 1900.0, 1200.0, 600.0), 16.0);
        evs.extend(h.step(&spread_gap(2, 1900.0, 1200.0, 350.0), 16.0));
        evs.extend(h.release());
        assert!(
            evs.iter()
                .any(|e| e.key() == "pinch_2_in" && e.phase == "start"),
            "{evs:?}"
        );
    }

    #[test]
    fn pinch_reversal_without_lifting() {
        let mut h = Harness::new();
        let mut evs = h.step(&spread_gap(2, 1900.0, 1200.0, 300.0), 16.0);
        evs.extend(h.step(&spread_gap(2, 1900.0, 1200.0, 520.0), 16.0));
        evs.extend(h.step(&spread_gap(2, 1900.0, 1200.0, 400.0), 16.0));
        evs.extend(h.step(&spread_gap(2, 1900.0, 1200.0, 240.0), 16.0));
        evs.extend(h.release());
        assert!(evs
            .iter()
            .any(|e| e.key() == "pinch_2_out" && e.phase == "start"));
        assert!(evs.iter().any(|e| e.key() == "pinch_2_in"));
    }

    #[test]
    fn pure_swipe_is_not_pinch() {
        let mut h = Harness::new();
        let evs = h.swipe(2, 500.0, 0.0);
        assert!(evs.iter().all(|e| e.kind != "pinch"), "{evs:?}");
    }

    #[test]
    fn single_finger_ignored() {
        let mut h = Harness::new();
        let evs = h.swipe(1, 500.0, 0.0);
        assert!(evs.is_empty());
    }

    #[test]
    fn sequential_finger_landing_swipe() {
        let mut h = Harness::new();
        let mut evs = h.step(&spread(1, 1900.0, 1200.0), 16.0);
        evs.extend(h.step(&spread(2, 1900.0, 1200.0), 16.0));
        let base3 = spread(3, 1900.0, 1200.0);
        evs.extend(h.step(&base3, 16.0));
        evs.extend(h.step(&shift(&base3, 450.0, 0.0), 16.0));
        evs.extend(h.release());
        assert!(evs.iter().any(|e| e.key() == "swipe_3_right"), "{evs:?}");
        assert!(evs.iter().all(|e| e.kind != "tap"));
    }

    #[test]
    fn repeat_on_long_swipe() {
        let mut h = Harness::new();
        let base = spread(4, 1900.0, 1200.0);
        let mut evs = h.step(&base, 16.0);
        for d in [180.0, 320.0, 460.0, 600.0, 740.0] {
            evs.extend(h.step(&shift(&base, d, 0.0), 16.0));
        }
        let starts = evs
            .iter()
            .filter(|e| e.key() == "swipe_4_right" && (e.phase == "start" || e.phase == "repeat"))
            .count();
        assert!(starts >= 2, "{evs:?}");
    }

    #[test]
    fn tap_slow_press_and_drift() {
        let mut h = Harness::new();
        let mut evs = h.step(&spread(3, 1900.0, 1200.0), 16.0);
        for dx in [30.0, 55.0, 80.0] {
            h.ts += 80.0;
            evs.extend(h.step(&shift(&spread(3, 1900.0, 1200.0), dx, 0.0), 16.0));
        }
        evs.extend(h.release());
        evs.extend(h.release());
        let taps: Vec<_> = evs.iter().filter(|e| e.phase == "tap").collect();
        assert_eq!(taps.len(), 1, "{evs:?}");
    }

    #[test]
    fn tap_single_frame_dropout() {
        let mut h = Harness::new();
        let mut evs = h.step(&spread(3, 1900.0, 1200.0), 16.0);
        evs.extend(h.step(&[], 16.0));
        evs.extend(h.step(&spread(3, 1900.0, 1200.0), 16.0));
        evs.extend(h.release());
        let taps: Vec<_> = evs.iter().filter(|e| e.phase == "tap").collect();
        assert_eq!(taps.len(), 1, "{evs:?}");
    }

    #[test]
    fn tap_poll_finalizes_on_device_silence() {
        let mut h = Harness::new();
        h.step(&spread(3, 1900.0, 1200.0), 16.0);
        h.step(&[], 16.0);
        let out = h.rec.poll(h.ts + 30.0);
        let taps: Vec<_> = out.iter().filter(|e| e.phase == "tap").collect();
        assert_eq!(taps.len(), 1, "{out:?}");
        assert!(h.rec.poll(h.ts + 100.0).is_empty());
    }

    #[test]
    fn corner_double_tap_triggers() {
        let mut h = Harness::new();
        let mut evs = h.step(&spread(3, 250.0, 250.0), 16.0);
        evs.extend(h.release());
        h.ts += 60.0;
        evs.extend(h.step(&spread(2, 250.0, 250.0), 16.0));
        evs.extend(h.release());
        let dbl: Vec<_> = evs.iter().filter(|e| e.kind == "corner_double").collect();
        assert_eq!(dbl.len(), 1, "{evs:?}");
        assert_eq!(dbl[0].key(), "cornerdbl_top_left");
        assert!(evs.iter().all(|e| !(e.kind == "tap" && e.phase == "tap")));
    }

    #[test]
    fn corner_slow_second_tap_no_double() {
        let mut h = Harness::new();
        let mut evs = h.step(&spread(3, 250.0, 250.0), 16.0);
        evs.extend(h.release());
        evs.extend(h.rec.poll(h.ts + 400.0));
        evs.extend(h.step(&spread(3, 250.0, 250.0), 16.0));
        evs.extend(h.release());
        evs.extend(h.rec.poll(h.ts + 400.0));
        assert!(evs.iter().all(|e| e.kind != "corner_double"), "{evs:?}");
        assert_eq!(evs.iter().filter(|e| e.key() == "tap_3").count(), 2);
    }
}

#[cfg(test)]
mod normalization_tests {
    use super::*;

    fn frame(rec: &mut Recognizer, points: &[(i32, i32)], ts: f64) -> Vec<GestureEvent> {
        let mut evs = Vec::new();
        for slot in 0..10i32 {
            evs.extend(rec.feed(EV_ABS, ABS_MT_SLOT, slot, ts));
            if (slot as usize) < points.len() {
                let (x, y) = points[slot as usize];
                evs.extend(rec.feed(EV_ABS, ABS_MT_TRACKING_ID, 1000 + slot, ts));
                evs.extend(rec.feed(EV_ABS, ABS_MT_POSITION_X, x, ts));
                evs.extend(rec.feed(EV_ABS, ABS_MT_POSITION_Y, y, ts));
            } else {
                evs.extend(rec.feed(EV_ABS, ABS_MT_TRACKING_ID, -1, ts));
            }
        }
        evs.extend(rec.feed(EV_SYN, SYN_REPORT, 0, ts));
        evs
    }

    fn spread_raw(n: usize, cx: i32, cy: i32) -> Vec<(i32, i32)> {
        (0..n)
            .map(|i| (cx + ((i as i32) - (n as i32 - 1) / 2) * 300, cy))
            .collect()
    }

    #[test]
    fn nonzero_min_swipes() {
        let mut cfg = RecCfg::default();
        cfg.device_min_x = -1000.0;
        cfg.device_min_y = -500.0;
        cfg.device_width = 2831.0;
        cfg.device_height = 1924.0;
        let mut rec = Recognizer::new(cfg);
        let base = spread_raw(4, 0, 0);
        let mut evs = frame(&mut rec, &base, 16.0);
        let shifted: Vec<(i32, i32)> = base.iter().map(|(x, y)| (x + 300, *y)).collect();
        evs.extend(frame(&mut rec, &shifted, 32.0));
        assert!(
            evs.iter()
                .any(|e| e.key() == "swipe_4_right" && e.phase == "start"),
            "{:?}",
            evs.iter().map(|e| e.key()).collect::<Vec<_>>()
        );
    }

    #[test]
    fn resolution_scaling() {
        // 16 units/mm hardware: 50 raw units == 100 reference units > 95 start
        let mut cfg = RecCfg::default();
        cfg.device_res_x = 16.0;
        cfg.device_res_y = 16.0;
        cfg.device_width = 1920.0;
        cfg.device_height = 1212.0;
        let mut rec = Recognizer::new(cfg);
        let base = spread_raw(4, 960, 606);
        let mut evs = frame(&mut rec, &base, 16.0);
        let shifted: Vec<(i32, i32)> = base.iter().map(|(x, y)| (x + 50, *y)).collect();
        evs.extend(frame(&mut rec, &shifted, 32.0));
        assert!(
            evs.iter()
                .any(|e| e.key() == "swipe_4_right" && e.phase == "start"),
            "{:?}",
            evs.iter().map(|e| e.key()).collect::<Vec<_>>()
        );
    }

    #[test]
    fn resolution_zero_falls_back_to_range() {
        // resolution 0, double-width range: 260 raw == 130 reference units
        let mut cfg = RecCfg::default();
        cfg.device_res_x = 0.0;
        cfg.device_res_y = 0.0;
        cfg.device_width = 7662.0;
        cfg.device_height = 4848.0;
        let mut rec = Recognizer::new(cfg);
        let base = spread_raw(4, 3831, 2424);
        let mut evs = frame(&mut rec, &base, 16.0);
        let shifted: Vec<(i32, i32)> = base.iter().map(|(x, y)| (x + 260, *y)).collect();
        evs.extend(frame(&mut rec, &shifted, 32.0));
        assert!(
            evs.iter()
                .any(|e| e.key() == "swipe_4_right" && e.phase == "start"),
            "{:?}",
            evs.iter().map(|e| e.key()).collect::<Vec<_>>()
        );
    }
}
