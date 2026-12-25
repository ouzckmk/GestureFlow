//! Continuous volume/brightness scrubbing: latest-wins workers,
//! rubber-band bounds, signed travel and flick inertia.

use std::sync::{Arc, Mutex};
use std::time::Instant;
use tokio::sync::Notify;

use super::cosmic::{
    with_external_timeout, COSMIC_IFACE, COSMIC_NAME, COSMIC_PATH, EXTERNAL_IO_TIMEOUT,
    GNOME_IFACE, GNOME_NAME, GNOME_PATH, KDE_IFACE, KDE_NAME, KDE_PATH,
};
use super::Executor;
use crate::recognizer::GestureEvent;
use evdev::Key;

pub(super) struct LatestQueue<T> {
    inner: Mutex<Option<T>>,
    notify: Notify,
}

impl<T> LatestQueue<T> {
    pub(super) fn new() -> Self {
        LatestQueue {
            inner: Mutex::new(None),
            notify: Notify::new(),
        }
    }
    fn submit(&self, v: T) {
        *self.inner.lock().unwrap() = Some(v);
        self.notify.notify_one();
    }
    async fn take(&self) -> T {
        loop {
            if let Some(v) = self.inner.lock().unwrap().take() {
                return v;
            }
            self.notify.notified().await;
        }
    }
}

pub(super) struct ContState {
    family: String,
    sign: i32,
    baseline: f64,
    seg_first: f64,
    last_units: f64,
    scale: f64,
    max_u: f64,
    hist: Vec<(f64, f64)>,
    vel_units: f64,
}

/// Finger travel not yet turned into media key presses.
pub(super) struct MediaKeyTravel {
    family: String,
    last_dist: f64,
    /// Signed, in percent; positive raises.
    pending: f64,
}

pub(super) fn media_key(family: &str, raise: bool) -> Key {
    match (family, raise) {
        ("volume", true) => Key::KEY_VOLUMEUP,
        ("volume", false) => Key::KEY_VOLUMEDOWN,
        (_, true) => Key::KEY_BRIGHTNESSUP,
        (_, false) => Key::KEY_BRIGHTNESSDOWN,
    }
}

pub(super) fn is_one_shot(phase: &str, step_mode: &str) -> bool {
    phase == "tap" || step_mode == "once"
}

pub(super) fn discrete_step_method(family: &str, sign: i32) -> &'static str {
    match (family, sign) {
        ("volume", 1) => "VolumeUp",
        ("volume", _) => "VolumeDown",
        ("brightness", 1) => "IncreaseDisplayBrightness",
        _ => "DecreaseDisplayBrightness",
    }
}

pub(super) fn rubber_clamp(value: f64, max_u: f64) -> f64 {
    let limit = max_u * 0.06;
    let stiffness = 0.6;
    let band = |x: f64| (1.0 - (1.0 / (x * stiffness / limit + 1.0))) * limit;
    if value < 0.0 {
        -band(-value)
    } else if value > max_u {
        max_u + band(value - max_u)
    } else {
        value
    }
}

impl Executor {
    pub(super) fn set_units(&self, family: &str, units: f64) -> bool {
        if family == "volume" {
            self.vol_q.submit(units.round() as i64);
        } else {
            self.bri_q.submit(units);
        }
        true
    }
    pub(super) fn cancel_inertia(&self) {
        if let Some(h) = self.inertia.lock().unwrap().take() {
            h.abort();
        }
    }
    pub(super) fn maybe_start_inertia(self: &Arc<Self>, family: &str) {
        let (vel, cur, max_u) = {
            let guard = self.cont.lock().unwrap();
            let Some(st) = guard.as_ref() else { return };
            if st.family != family {
                return;
            }
            (st.vel_units, st.last_units, st.max_u)
        };
        if vel.abs() < max_u * 1.2 {
            return;
        }
        self.cancel_inertia();
        let ex = self.clone();
        let fam = family.to_string();
        let handle = tokio::spawn(async move {
            let mut cur = cur;
            let mut vel = vel;
            let mut last = Instant::now();
            let start = Instant::now();
            loop {
                tokio::time::sleep(std::time::Duration::from_millis(12)).await;
                let now = Instant::now();
                let dt = (now - last).as_secs_f64().min(0.05);
                last = now;
                cur += vel * dt;
                vel *= (-dt / 0.12_f64).exp();
                let clamped = cur.clamp(0.0, max_u);
                ex.set_units(&fam, clamped);
                if clamped <= 0.0
                    || clamped >= max_u
                    || start.elapsed().as_secs_f64() > 0.6
                    || vel.abs() < max_u * 0.03
                {
                    break;
                }
            }
        });
        *self.inertia.lock().unwrap() = Some(handle.abort_handle());
    }
    pub(super) async fn continuous(
        self: &Arc<Self>,
        family: &str,
        sign: i32,
        event: &GestureEvent,
        gain: f64,
        step_mode: &str,
    ) -> bool {
        // One-shot contexts (a tap with zero travel, or a binding in
        // "once" trigger mode where only the start event is accepted)
        // would compute a zero delta in the continuous scrubber; use
        // the discrete step actions instead so they actually take effect.
        if is_one_shot(&event.phase, step_mode) {
            if self.uses_media_keys() {
                self.tap_key(media_key(family, sign > 0));
                return true;
            }
            return self.call_daemon(discrete_step_method(family, sign)).await;
        }
        if self.uses_media_keys() {
            self.media_key_scrub(family, sign, event, gain);
            return true;
        }
        let (max_u, mut scale) = if family == "volume" {
            (
                65536.0,
                if event.kind == "pinch" {
                    65536.0 / 0.45
                } else {
                    65536.0 / 1800.0
                },
            )
        } else if event.kind == "pinch" {
            (100.0, 100.0 / 0.45)
        } else {
            (100.0, 100.0 / 1800.0)
        };
        scale *= gain.clamp(0.1, 5.0);
        let dist = event.distance;
        let ts = if event.timestamp_ms != 0.0 {
            event.timestamp_ms
        } else {
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs_f64() * 1000.0)
                .unwrap_or(0.0)
        };

        enum Act {
            Fresh,
            Segment(f64),
            Continue,
        }
        let act = {
            let g = self.cont.lock().unwrap();
            match g.as_ref() {
                Some(st) if st.family == family && st.sign != sign => Act::Segment(st.last_units),
                Some(st) if st.family == family => Act::Continue,
                _ => Act::Fresh,
            }
        };
        match act {
            Act::Fresh => {
                let baseline = if family == "volume" {
                    self.read_volume_raw().await
                } else {
                    self.read_brightness_pct().await
                };
                let Some(baseline) = baseline else {
                    return self.call_daemon(discrete_step_method(family, sign)).await;
                };
                self.cancel_inertia();
                *self.cont.lock().unwrap() = Some(ContState {
                    family: family.into(),
                    sign,
                    baseline,
                    seg_first: dist,
                    last_units: baseline,
                    scale,
                    max_u,
                    hist: Vec::new(),
                    vel_units: 0.0,
                });
            }
            Act::Segment(cur) => {
                let mut g = self.cont.lock().unwrap();
                if let Some(st) = g.as_mut() {
                    st.sign = sign;
                    st.baseline = cur;
                    st.seg_first = dist;
                    st.scale = scale;
                }
            }
            Act::Continue => {}
        }

        let (target, changed) = {
            let mut g = self.cont.lock().unwrap();
            let st = g.as_mut().unwrap();
            st.scale = scale;
            st.hist.push((ts, dist));
            while let Some((t0, _)) = st.hist.first() {
                if ts - *t0 > 150.0 {
                    st.hist.remove(0);
                } else {
                    break;
                }
            }
            let move_sign = if dist >= st.seg_first { 1.0 } else { -1.0 };
            if st.hist.len() >= 2 {
                let (t0, d0) = st.hist[0];
                let (t1, d1) = *st.hist.last().unwrap();
                if t1 > t0 {
                    let vel_dist = (d1 - d0) / ((t1 - t0) / 1000.0);
                    st.vel_units = sign as f64 * move_sign * vel_dist * scale;
                }
            }
            let raw_target = st.baseline + sign as f64 * move_sign * (dist - st.seg_first) * scale;
            let target = rubber_clamp(raw_target, st.max_u).clamp(0.0, st.max_u);
            let changed = target.round() != st.last_units.round();
            if changed {
                st.last_units = target;
            }
            (target, changed)
        };
        if changed {
            self.set_units(family, target);
        }
        true
    }
    /// Follow the fingers with media key presses, at the same travel per
    /// percent as direct scrubbing.
    fn media_key_scrub(&self, family: &str, sign: i32, event: &GestureEvent, gain: f64) {
        // GNOME moves volume by 2% with Shift held and brightness by 5%.
        let step = if family == "volume" { 2.0 } else { 5.0 };
        let full_range = if event.kind == "pinch" { 0.45 } else { 1800.0 };
        let percent_per_unit = 100.0 / full_range * gain.clamp(0.1, 5.0);
        let presses = {
            let mut guard = self.media_travel.lock().unwrap();
            let fresh =
                event.phase == "start" || !guard.as_ref().is_some_and(|t| t.family == family);
            if fresh {
                *guard = Some(MediaKeyTravel {
                    family: family.into(),
                    last_dist: event.distance,
                    pending: 0.0,
                });
            }
            let travel = guard.as_mut().unwrap();
            let moved = (event.distance - travel.last_dist).abs();
            travel.last_dist = event.distance;
            travel.pending += sign as f64 * moved * percent_per_unit;
            let presses = (travel.pending / step).trunc();
            travel.pending -= presses * step;
            presses as i32
        };
        let key = media_key(family, presses > 0);
        for _ in 0..presses.unsigned_abs().min(50) {
            if family == "volume" {
                self.combo_tap(&[Key::KEY_LEFTSHIFT, key]);
            } else {
                self.tap_key(key);
            }
        }
    }
    pub fn reset_cont(&self) {
        self.cancel_inertia();
        *self.media_travel.lock().unwrap() = None;
        *self.cont.lock().unwrap() = None;
    }
}

pub(super) fn spawn_volume_worker(q: Arc<LatestQueue<i64>>) {
    tokio::spawn(async move {
        loop {
            let raw = q.take().await;
            let mut command = tokio::process::Command::new("pactl");
            command
                .args(["set-sink-volume", "@DEFAULT_SINK@", &raw.to_string()])
                .kill_on_drop(true)
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null());
            let _ = with_external_timeout(EXTERNAL_IO_TIMEOUT, command.status()).await;
        }
    });
}

fn cosmic_disabled(until: Option<Instant>, now: Instant) -> bool {
    until.map(|t| now < t).unwrap_or(false)
}

pub(super) fn spawn_brightness_worker(q: Arc<LatestQueue<f64>>, conn2: Option<zbus::Connection>) {
    tokio::spawn(async move {
        // COSMIC is tried first, then GNOME, then KDE; each backend has
        // its own proxy cache + 30 s backoff so services that are absent
        // on this desktop are not retried on every brightness frame.
        let mut cosmic_proxy = None;
        let mut cosmic_max: i32 = 65535;
        let mut cosmic_disabled_until: Option<Instant> = None;
        let mut gnome_proxy = None;
        let mut gnome_disabled_until: Option<Instant> = None;
        let mut kde_proxy = None;
        let mut kde_max: i32 = 10000;
        let mut kde_disabled_until: Option<Instant> = None;
        loop {
            let pct = q.take().await;
            let mut written = false;
            if let Some(c) = conn2.clone() {
                let now = Instant::now();
                if !cosmic_disabled(cosmic_disabled_until, now) {
                    if cosmic_proxy.is_none() {
                        cosmic_proxy = with_external_timeout(
                            EXTERNAL_IO_TIMEOUT,
                            zbus::Proxy::new(&c, COSMIC_NAME, COSMIC_PATH, COSMIC_IFACE),
                        )
                        .await
                        .and_then(Result::ok);
                        if cosmic_proxy.is_none() {
                            cosmic_disabled_until = Some(now + std::time::Duration::from_secs(30));
                        } else if let Some(p) = &cosmic_proxy {
                            if let Ok(v) = Executor::prop_get_i32(p, "MaxDisplayBrightness").await {
                                if v > 0 {
                                    cosmic_max = v;
                                }
                            }
                        }
                    }
                    if let Some(p) = &cosmic_proxy {
                        let raw = (pct / 100.0 * cosmic_max as f64)
                            .round()
                            .clamp(0.0, cosmic_max as f64) as i32;
                        if with_external_timeout(
                            EXTERNAL_IO_TIMEOUT,
                            p.set_property("DisplayBrightness", raw),
                        )
                        .await
                        .is_some_and(|result| result.is_ok())
                        {
                            written = true;
                            cosmic_disabled_until = None;
                        } else {
                            cosmic_proxy = None;
                            cosmic_disabled_until =
                                Some(Instant::now() + std::time::Duration::from_secs(30));
                        }
                    }
                }
                if !written && !cosmic_disabled(gnome_disabled_until, Instant::now()) {
                    if gnome_proxy.is_none() {
                        gnome_proxy = with_external_timeout(
                            EXTERNAL_IO_TIMEOUT,
                            zbus::Proxy::new(&c, GNOME_NAME, GNOME_PATH, GNOME_IFACE),
                        )
                        .await
                        .and_then(Result::ok);
                        if gnome_proxy.is_none() {
                            gnome_disabled_until =
                                Some(Instant::now() + std::time::Duration::from_secs(30));
                        }
                    }
                    if let Some(p) = &gnome_proxy {
                        let raw = pct.clamp(0.0, 100.0).round() as i32;
                        if with_external_timeout(
                            EXTERNAL_IO_TIMEOUT,
                            p.set_property("Brightness", raw),
                        )
                        .await
                        .is_some_and(|result| result.is_ok())
                        {
                            written = true;
                            gnome_disabled_until = None;
                        } else {
                            gnome_proxy = None;
                            gnome_disabled_until =
                                Some(Instant::now() + std::time::Duration::from_secs(30));
                        }
                    }
                }
                if !written && !cosmic_disabled(kde_disabled_until, Instant::now()) {
                    if kde_proxy.is_none() {
                        kde_proxy = with_external_timeout(
                            EXTERNAL_IO_TIMEOUT,
                            zbus::Proxy::new(&c, KDE_NAME, KDE_PATH, KDE_IFACE),
                        )
                        .await
                        .and_then(Result::ok);
                        match &kde_proxy {
                            None => {
                                kde_disabled_until =
                                    Some(Instant::now() + std::time::Duration::from_secs(30));
                            }
                            Some(p) => match Executor::call_i32(p, "brightnessMax").await {
                                Some(v) if v > 0 => kde_max = v,
                                _ => {
                                    kde_proxy = None;
                                    kde_disabled_until =
                                        Some(Instant::now() + std::time::Duration::from_secs(30));
                                }
                            },
                        }
                    }
                    if let Some(p) = &kde_proxy {
                        let raw = (pct / 100.0 * kde_max as f64)
                            .round()
                            .clamp(0.0, kde_max as f64) as i32;
                        if with_external_timeout(
                            EXTERNAL_IO_TIMEOUT,
                            p.call_method("setBrightness", &(raw,)),
                        )
                        .await
                        .is_some_and(|result| result.is_ok())
                        {
                            written = true;
                            kde_disabled_until = None;
                        } else {
                            kde_proxy = None;
                            kde_disabled_until =
                                Some(Instant::now() + std::time::Duration::from_secs(30));
                        }
                    }
                }
            }
            if !written && !Executor::brightnessctl_set_pct(pct).await {
                let _ = Executor::sysfs_write_pct(pct);
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::{cosmic_disabled, discrete_step_method, is_one_shot, rubber_clamp};
    use std::time::{Duration, Instant};

    #[test]
    fn rubber_clamp_boundaries() {
        // Inside the range: unchanged.
        assert_eq!(rubber_clamp(0.0, 100.0), 0.0);
        assert_eq!(rubber_clamp(50.0, 100.0), 50.0);
        assert_eq!(rubber_clamp(100.0, 100.0), 100.0);
        // Overshoot is compressed into the 6% rubber band.
        let below = rubber_clamp(-10.0, 100.0);
        assert!(below < 0.0 && below > -6.0, "below={below}");
        let above = rubber_clamp(110.0, 100.0);
        assert!(above > 100.0 && above < 106.0, "above={above}");
        // Monotonic and bounded even for extreme travel.
        let far = rubber_clamp(1000.0, 100.0);
        assert!(far > above && far < 106.0, "far={far}");
        let far_below = rubber_clamp(-1000.0, 100.0);
        assert!(
            far_below < below && far_below > -6.0,
            "far_below={far_below}"
        );
    }

    #[test]
    fn one_shot_detection_and_discrete_methods() {
        assert!(is_one_shot("tap", "continuous"));
        assert!(is_one_shot("start", "once"));
        assert!(!is_one_shot("start", "continuous"));
        assert!(!is_one_shot("repeat", "step"));
        assert_eq!(discrete_step_method("volume", 1), "VolumeUp");
        assert_eq!(discrete_step_method("volume", -1), "VolumeDown");
        assert_eq!(
            discrete_step_method("brightness", 1),
            "IncreaseDisplayBrightness"
        );
        assert_eq!(
            discrete_step_method("brightness", -1),
            "DecreaseDisplayBrightness"
        );
    }

    #[test]
    fn cosmic_backoff_window() {
        let now = Instant::now();
        assert!(!cosmic_disabled(None, now));
        assert!(cosmic_disabled(
            Some(now + Duration::from_secs(30)),
            now + Duration::from_secs(29)
        ));
        assert!(!cosmic_disabled(
            Some(now + Duration::from_secs(30)),
            now + Duration::from_secs(31)
        ));
    }
}
