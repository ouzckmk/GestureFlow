//! Action executor: persistent COSMIC D-Bus proxy, one persistent virtual
//! keyboard (uinput), background latest-wins workers for volume
//! (pactl raw) and brightness (D-Bus property) so the input loop never
//! blocks. Continuous scrubbing mirrors the Python implementation:
//! signed travel, segment recapture on reversal, rubber-band bounds,
//! flick inertia on release.

use crate::config::Binding;
use crate::recognizer::GestureEvent;
use evdev::uinput::{VirtualDevice, VirtualDeviceBuilder};
use evdev::{AttributeSet, EventType, InputEvent, Key};
use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;
use tokio::sync::Notify;

const COSMIC_NAME: &str = "com.system76.CosmicSettingsDaemon";
const COSMIC_PATH: &str = "/com/system76/CosmicSettingsDaemon";
const COSMIC_IFACE: &str = "com.system76.CosmicSettingsDaemon";

fn keymap() -> &'static HashMap<String, Key> {
    static MAP: std::sync::OnceLock<HashMap<String, Key>> = std::sync::OnceLock::new();
    MAP.get_or_init(|| {
        let mut m: HashMap<String, Key> = HashMap::new();
        let mut add = |name: &str, k: Key| {
            m.insert(name.to_string(), k);
        };
        add("super", Key::KEY_LEFTMETA);
        add("win", Key::KEY_LEFTMETA);
        add("meta", Key::KEY_LEFTMETA);
        add("ctrl", Key::KEY_LEFTCTRL);
        add("control", Key::KEY_LEFTCTRL);
        add("alt", Key::KEY_LEFTALT);
        add("shift", Key::KEY_LEFTSHIFT);
        add("tab", Key::KEY_TAB);
        add("space", Key::KEY_SPACE);
        add("esc", Key::KEY_ESC);
        add("escape", Key::KEY_ESC);
        add("enter", Key::KEY_ENTER);
        add("return", Key::KEY_ENTER);
        add("backspace", Key::KEY_BACKSPACE);
        add("delete", Key::KEY_DELETE);
        add("del", Key::KEY_DELETE);
        add("home", Key::KEY_HOME);
        add("end", Key::KEY_END);
        add("pageup", Key::KEY_PAGEUP);
        add("pgup", Key::KEY_PAGEUP);
        add("pagedown", Key::KEY_PAGEDOWN);
        add("pgdn", Key::KEY_PAGEDOWN);
        add("left", Key::KEY_LEFT);
        add("right", Key::KEY_RIGHT);
        add("up", Key::KEY_UP);
        add("down", Key::KEY_DOWN);
        add("xf86audiomute", Key::KEY_MUTE);
        add("xf86audioraisevolume", Key::KEY_VOLUMEUP);
        add("xf86audiolowervolume", Key::KEY_VOLUMEDOWN);
        add("xf86audioprev", Key::KEY_PREVIOUSSONG);
        add("xf86audionext", Key::KEY_NEXTSONG);
        add("xf86audioplay", Key::KEY_PLAYPAUSE);
        add("xf86audiopause", Key::KEY_PLAYPAUSE);
        add("xf86audiostop", Key::KEY_STOPCD);
        add("plus", Key::KEY_EQUAL);
        add("minus", Key::KEY_MINUS);
        add("comma", Key::KEY_COMMA);
        add("period", Key::KEY_DOT);
        add("slash", Key::KEY_SLASH);
        add("backslash", Key::KEY_BACKSLASH);
        add("semicolon", Key::KEY_SEMICOLON);
        add("apostrophe", Key::KEY_APOSTROPHE);
        add("bracketleft", Key::KEY_LEFTBRACE);
        add("bracketright", Key::KEY_RIGHTBRACE);
        add("=", Key::KEY_EQUAL);
        add("-", Key::KEY_MINUS);
        for i in 0..26u8 {
            let ch = (b'a' + i) as char;
            let key = match i {
                0 => Key::KEY_A, 1 => Key::KEY_B, 2 => Key::KEY_C, 3 => Key::KEY_D,
                4 => Key::KEY_E, 5 => Key::KEY_F, 6 => Key::KEY_G, 7 => Key::KEY_H,
                8 => Key::KEY_I, 9 => Key::KEY_J, 10 => Key::KEY_K, 11 => Key::KEY_L,
                12 => Key::KEY_M, 13 => Key::KEY_N, 14 => Key::KEY_O, 15 => Key::KEY_P,
                16 => Key::KEY_Q, 17 => Key::KEY_R, 18 => Key::KEY_S, 19 => Key::KEY_T,
                20 => Key::KEY_U, 21 => Key::KEY_V, 22 => Key::KEY_W, 23 => Key::KEY_X,
                24 => Key::KEY_Y, _ => Key::KEY_Z,
            };
            m.insert(ch.to_string(), key);
        }
        let digits = [
            Key::KEY_0, Key::KEY_1, Key::KEY_2, Key::KEY_3, Key::KEY_4,
            Key::KEY_5, Key::KEY_6, Key::KEY_7, Key::KEY_8, Key::KEY_9,
        ];
        for (i, k) in digits.iter().enumerate() {
            m.insert(i.to_string(), *k);
        }
        let fkeys = [
            Key::KEY_F1, Key::KEY_F2, Key::KEY_F3, Key::KEY_F4, Key::KEY_F5, Key::KEY_F6,
            Key::KEY_F7, Key::KEY_F8, Key::KEY_F9, Key::KEY_F10, Key::KEY_F11, Key::KEY_F12,
        ];
        for (i, k) in fkeys.iter().enumerate() {
            m.insert(format!("f{}", i + 1), *k);
        }
        m
    })
}

pub fn parse_shortcut(text: &str) -> Option<Vec<Key>> {
    if text.is_empty() {
        return None;
    }
    let map = keymap();
    let mut out = Vec::new();
    for tok in text.replace('-', "+").split('+') {
        let t = tok.trim().to_lowercase();
        if t.is_empty() {
            continue;
        }
        out.push(*map.get(&t)?);
    }
    if out.is_empty() {
        None
    } else {
        Some(out)
    }
}

struct LatestQueue<T> {
    inner: Mutex<Option<T>>,
    notify: Notify,
}

impl<T> LatestQueue<T> {
    fn new() -> Self {
        LatestQueue { inner: Mutex::new(None), notify: Notify::new() }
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

struct ContState {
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

#[derive(Default)]
struct AltState {
    held: bool,
    shift: bool,
    since: Option<Instant>,
}

pub struct Executor {
    uinput: Mutex<Option<VirtualDevice>>,
    conn: Option<zbus::Connection>,
    cont: Mutex<Option<ContState>>,
    alt: Mutex<AltState>,
    vol_q: Arc<LatestQueue<i64>>,
    bri_q: Arc<LatestQueue<f64>>,
    bri_max: Mutex<Option<i32>>,
    desktop: Mutex<String>,
    inertia: Mutex<Option<tokio::task::AbortHandle>>,
    pub dispatched: AtomicU64,
    pub errors: AtomicU64,
    pub last_us: AtomicU64,
    pub max_us: AtomicU64,
    dry_run: bool,
}

fn rubber_clamp(value: f64, max_u: f64) -> f64 {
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
    pub async fn new(conn: Option<zbus::Connection>) -> Arc<Self> {
        let vol_q = Arc::new(LatestQueue::<i64>::new());
        let bri_q = Arc::new(LatestQueue::<f64>::new());
        // volume worker: pactl raw sets, latest wins
        {
            let q = vol_q.clone();
            tokio::spawn(async move {
                loop {
                    let raw = q.take().await;
                    let _ = tokio::process::Command::new("pactl")
                        .args(["set-sink-volume", "@DEFAULT_SINK@", &raw.to_string()])
                        .stdout(std::process::Stdio::null())
                        .stderr(std::process::Stdio::null())
                        .status()
                        .await;
                }
            });
        }
        // brightness worker: own D-Bus proxy in this task
        {
            let q = bri_q.clone();
            let conn2 = conn.clone();
            tokio::spawn(async move {
                let mut proxy = None;
                let mut bri_max: i32 = 65535;
                loop {
                    let pct = q.take().await;
                    let Some(c) = conn2.clone() else { continue };
                    if proxy.is_none() {
                        proxy = zbus::Proxy::new(&c, COSMIC_NAME, COSMIC_PATH, COSMIC_IFACE)
                            .await
                            .ok();
                        if let Some(p) = &proxy {
                            if let Ok(v) = Self::prop_get_i32(p, "MaxDisplayBrightness").await {
                                if v > 0 {
                                    bri_max = v;
                                }
                            }
                        }
                    }
                    if let Some(p) = &proxy {
                        let raw = (pct / 100.0 * bri_max as f64).round().clamp(0.0, bri_max as f64) as i32;
                        if p.set_property("DisplayBrightness", raw).await.is_err() {
                            proxy = None;
                        }
                    }
                    if proxy.is_none() {
                        let _ = Executor::sysfs_write_pct(pct);
                    }
                }
            });
        }
        let ex = Arc::new(Executor {
            uinput: Mutex::new(None),
            conn,
            cont: Mutex::new(None),
            alt: Mutex::new(AltState::default()),
            vol_q,
            bri_q,
            bri_max: Mutex::new(None),
            desktop: Mutex::new("cosmic".into()),
            inertia: Mutex::new(None),
            dispatched: AtomicU64::new(0),
            errors: AtomicU64::new(0),
            last_us: AtomicU64::new(0),
            max_us: AtomicU64::new(0),
            dry_run: std::env::var("GESTUREFLOW_DRY_RUN").is_ok(),
        });
        ex.ensure_uinput();
        ex
    }

    async fn prop_get_i32(
        proxy: &zbus::Proxy<'_>,
        name: &str,
    ) -> Result<i32, Box<dyn std::error::Error + Send + Sync>> {
        Ok(proxy.get_property::<i32>(name).await?)
    }

    async fn cosmic_proxy(&self) -> Option<zbus::Proxy<'static>> {
        let c = self.conn.clone()?;
        zbus::Proxy::new(&c, COSMIC_NAME, COSMIC_PATH, COSMIC_IFACE)
            .await
            .ok()
    }

    fn ensure_uinput(&self) {
        if self.dry_run {
            return;
        }
        let mut guard = self.uinput.lock().unwrap();
        if guard.is_some() {
            return;
        }
        let keys: Vec<Key> = keymap().values().cloned().collect();
        let attr: AttributeSet<Key> = keys.into_iter().collect();
        match VirtualDeviceBuilder::new()
            .and_then(|b| b.name("gestureflow-keys").with_keys(&attr))
            .and_then(|b| b.build())
        {
            Ok(dev) => *guard = Some(dev),
            Err(e) => eprintln!("[gestureflow] UInput unavailable: {}", e),
        }
    }

    fn emit_keys(&self, events: &[(Key, i32)]) {
        if self.dry_run {
            return;
        }
        self.ensure_uinput();
        let mut guard = self.uinput.lock().unwrap();
        if let Some(dev) = guard.as_mut() {
            let mut out: Vec<InputEvent> = events
                .iter()
                .map(|(k, v)| InputEvent::new(EventType::KEY, k.0, *v))
                .collect();
            out.push(InputEvent::new_now(EventType::SYNCHRONIZATION, 0, 0));
            let _ = dev.emit(&out);
        }
    }

    fn tap_key(&self, k: Key) {
        self.emit_keys(&[(k, 1), (k, 0)]);
    }
    fn combo_tap(&self, codes: &[Key]) {
        if codes.is_empty() {
            return;
        }
        let mut evs: Vec<(Key, i32)> = Vec::new();
        for c in &codes[..codes.len() - 1] {
            evs.push((*c, 1));
        }
        let last = codes[codes.len() - 1];
        evs.push((last, 1));
        evs.push((last, 0));
        for c in codes[..codes.len() - 1].iter().rev() {
            evs.push((*c, 0));
        }
        self.emit_keys(&evs);
    }

    pub fn release_all(&self) {
        let mut alt = self.alt.lock().unwrap();
        let mut evs = Vec::new();
        if alt.shift {
            evs.push((Key::KEY_LEFTSHIFT, 0));
            alt.shift = false;
        }
        if alt.held {
            evs.push((Key::KEY_LEFTALT, 0));
            alt.held = false;
        }
        drop(alt);
        if !evs.is_empty() {
            self.emit_keys(&evs);
        }
    }

    fn maybe_release_stale_alt(&self) {
        let stale = {
            let alt = self.alt.lock().unwrap();
            alt.held && alt.since.map(|t| t.elapsed().as_secs_f64() > 5.0).unwrap_or(false)
        };
        if stale {
            self.release_all();
        }
    }

    async fn call_daemon(&self, method: &str) -> bool {
        if let Some(p) = self.cosmic_proxy().await {
            if p.call_method(method, &()).await.is_ok() {
                return true;
            }
        }
        match method {
            "VolumeUp" | "VolumeDown" => {
                let arg = if method == "VolumeUp" { "+5%" } else { "-5%" };
                tokio::process::Command::new("pactl")
                    .args(["set-sink-volume", "@DEFAULT_SINK@", arg])
                    .stdout(std::process::Stdio::null())
                    .stderr(std::process::Stdio::null())
                    .status()
                    .await
                    .map(|s| s.success())
                    .unwrap_or(false)
            }
            "VolumeMuteToggle" => {
                tokio::process::Command::new("pactl")
                    .args(["set-sink-mute", "@DEFAULT_SINK@", "toggle"])
                    .stdout(std::process::Stdio::null())
                    .stderr(std::process::Stdio::null())
                    .status()
                    .await
                    .map(|s| s.success())
                    .unwrap_or(false)
            }
            _ => false,
        }
    }

    async fn read_volume_raw(&self) -> Option<f64> {
        let out = tokio::process::Command::new("pactl")
            .args(["get-sink-volume", "@DEFAULT_SINK@"])
            .output()
            .await
            .ok()?;
        let text = String::from_utf8_lossy(&out.stdout);
        let idx = text.find("front-left:")?;
        let rest = &text[idx + "front-left:".len()..];
        let num: String = rest.trim_start().chars().take_while(|c| c.is_ascii_digit()).collect();
        num.parse::<f64>().ok()
    }

    fn sysfs_backlight_files() -> Option<(std::path::PathBuf, std::path::PathBuf)> {
        for entry in std::fs::read_dir("/sys/class/backlight").ok()? {
            let entry = entry.ok()?;
            let b = entry.path().join("brightness");
            if b.exists() {
                return Some((b, entry.path().join("max_brightness")));
            }
        }
        None
    }

    fn sysfs_read_pct() -> Option<f64> {
        let (b, m) = Self::sysfs_backlight_files()?;
        let cur: f64 = std::fs::read_to_string(&b).ok()?.trim().parse().ok()?;
        let max: f64 = std::fs::read_to_string(&m).ok()?.trim().parse().ok()?;
        if max > 0.0 {
            Some(cur * 100.0 / max)
        } else {
            None
        }
    }

    fn sysfs_write_pct(pct: f64) -> bool {
        let Some((b, m)) = Self::sysfs_backlight_files() else {
            return false;
        };
        let Ok(max) = std::fs::read_to_string(&m) else { return false };
        let Ok(max) = max.trim().parse::<f64>() else { return false };
        if max <= 0.0 {
            return false;
        }
        let raw = (pct / 100.0 * max).round().clamp(0.0, max) as i64;
        std::fs::write(&b, raw.to_string()).is_ok()
    }

    async fn read_brightness_pct(&self) -> Option<f64> {
        let Some(p) = self.cosmic_proxy().await else {
            return Self::sysfs_read_pct();
        };
        let raw = Self::prop_get_i32(&p, "DisplayBrightness").await.ok()?;
        let cached = *self.bri_max.lock().unwrap();
        let maxv = match cached {
            Some(v) => v,
            None => {
                let v = Self::prop_get_i32(&p, "MaxDisplayBrightness")
                    .await
                    .ok()
                    .filter(|v| *v > 0)
                    .unwrap_or(65535);
                *self.bri_max.lock().unwrap() = Some(v);
                v
            }
        };
        Some(raw as f64 * 100.0 / maxv as f64)
    }

    fn set_units(&self, family: &str, units: f64) -> bool {
        if family == "volume" {
            self.vol_q.submit(units.round() as i64);
        } else {
            self.bri_q.submit(units);
        }
        true
    }

    fn cancel_inertia(&self) {
        if let Some(h) = self.inertia.lock().unwrap().take() {
            h.abort();
        }
    }

    fn maybe_start_inertia(self: &Arc<Self>, family: &str) {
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
                if clamped <= 0.0 || clamped >= max_u || start.elapsed().as_secs_f64() > 0.6
                    || vel.abs() < max_u * 0.03
                {
                    break;
                }
            }
        });
        *self.inertia.lock().unwrap() = Some(handle.abort_handle());
    }

    async fn continuous(
        self: &Arc<Self>,
        family: &str,
        sign: i32,
        event: &GestureEvent,
        gain: f64,
    ) -> bool {
        let (max_u, mut scale) = if family == "volume" {
            (
                65536.0,
                if event.kind == "pinch" { 65536.0 / 0.45 } else { 65536.0 / 1800.0 },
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
                    let method = match (family, sign) {
                        ("volume", 1) => "VolumeUp",
                        ("volume", _) => "VolumeDown",
                        ("brightness", 1) => "IncreaseDisplayBrightness",
                        _ => "DecreaseDisplayBrightness",
                    };
                    return self.call_daemon(method).await;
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

    pub async fn dispatch(self: &Arc<Self>, binding: &Binding, event: &GestureEvent) -> bool {
        self.maybe_release_stale_alt();
        let action = binding.action.as_str();
        if self.dry_run {
            println!(
                "[dry-run] action={} gesture={} phase={}",
                action,
                event.key(),
                event.phase
            );
            self.dispatched.fetch_add(1, Ordering::Relaxed);
            return true;
        }
        let t0 = Instant::now();
        let result = match self.run(action, binding, event).await {
            Ok(ok) => ok,
            Err(e) => {
                self.errors.fetch_add(1, Ordering::Relaxed);
                eprintln!("[gestureflow] action {} failed: {}", action, e);
                false
            }
        };
        let us = t0.elapsed().as_micros() as u64;
        self.last_us.store(us, Ordering::Relaxed);
        self.max_us.fetch_max(us, Ordering::Relaxed);
        if result {
            self.dispatched.fetch_add(1, Ordering::Relaxed);
        }
        result
    }

    fn desktop_combo(&self, action: &str) -> Vec<Key> {
        let d = self.desktop.lock().unwrap().clone();
        match (d.as_str(), action) {
            (_, "window_close") => vec![Key::KEY_LEFTALT, Key::KEY_F4],
            ("gnome", "window_maximize") => vec![Key::KEY_LEFTMETA, Key::KEY_UP],
            ("kde", "window_maximize") => vec![Key::KEY_LEFTMETA, Key::KEY_PAGEUP],
            (_, "window_maximize") => vec![Key::KEY_LEFTMETA, Key::KEY_M],
            ("cosmic", "window_minimize") => vec![Key::KEY_LEFTMETA, Key::KEY_LEFTCTRL, Key::KEY_M],
            (_, "window_minimize") => vec![Key::KEY_LEFTMETA, Key::KEY_H],
            ("gnome", "workspace_next") => vec![Key::KEY_LEFTCTRL, Key::KEY_LEFTALT, Key::KEY_RIGHT],
            (_, "workspace_next") => vec![Key::KEY_LEFTMETA, Key::KEY_LEFTCTRL, Key::KEY_RIGHT],
            ("gnome", "workspace_prev") => vec![Key::KEY_LEFTCTRL, Key::KEY_LEFTALT, Key::KEY_LEFT],
            (_, "workspace_prev") => vec![Key::KEY_LEFTMETA, Key::KEY_LEFTCTRL, Key::KEY_LEFT],
            ("gnome", "workspace_overview") => vec![Key::KEY_LEFTMETA],
            ("kde", "workspace_overview") => vec![Key::KEY_LEFTMETA, Key::KEY_S],
            (_, "workspace_overview") => vec![Key::KEY_LEFTMETA, Key::KEY_W],
            _ => vec![],
        }
    }

    pub fn set_desktop(&self, d: String) {
        *self.desktop.lock().unwrap() = d;
    }

    async fn run(
        self: &Arc<Self>,
        action: &str,
        binding: &Binding,
        event: &GestureEvent,
    ) -> Result<bool, Box<dyn std::error::Error + Send + Sync>> {
        if action == "none" {
            return Ok(true);
        }
        if event.phase == "end" && action != "app_next" && action != "app_prev" {
            let fam = match action {
                "volume_up" | "volume_down" => Some("volume"),
                "brightness_up" | "brightness_down" => Some("brightness"),
                _ => None,
            };
            if let Some(f) = fam {
                self.maybe_start_inertia(f);
            }
            *self.cont.lock().unwrap() = None;
            return Ok(true);
        }
        match action {
            "volume_up" => Ok(self.continuous("volume", 1, event, binding.gain.unwrap_or(1.0)).await),
            "volume_down" => Ok(self.continuous("volume", -1, event, binding.gain.unwrap_or(1.0)).await),
            "brightness_up" => Ok(self.continuous("brightness", 1, event, binding.gain.unwrap_or(1.0)).await),
            "brightness_down" => Ok(self.continuous("brightness", -1, event, binding.gain.unwrap_or(1.0)).await),
            "mute" => {
                *self.cont.lock().unwrap() = None;
                Ok(self.call_daemon("VolumeMuteToggle").await)
            }
            "app_next" => Ok(self.app_switch(false, event)),
            "app_prev" => Ok(self.app_switch(true, event)),
            "workspace_next" => {
                if event.phase != "end" {
                    let c = self.desktop_combo("workspace_next");
                    self.combo_tap(&c);
                }
                Ok(true)
            }
            "workspace_prev" => {
                if event.phase != "end" {
                    let c = self.desktop_combo("workspace_prev");
                    self.combo_tap(&c);
                }
                Ok(true)
            }
            "workspace_goto" => {
                if event.phase != "end" {
                    let n = binding.workspace.unwrap_or(1).clamp(1, 9) as u16;
                    // KEY_1 = 2, KEY_2 = 3, ... KEY_9 = 10
                    let code = n + 1;
                    self.emit_keys(&[
                        (Key::KEY_LEFTMETA, 1),
                        (Key(code), 1),
                        (Key(code), 0),
                        (Key::KEY_LEFTMETA, 0),
                    ]);
                }
                Ok(true)
            }
            "workspace_overview" => {
                if event.phase != "end" {
                    let c = self.desktop_combo("workspace_overview");
                    self.combo_tap(&c);
                }
                Ok(true)
            }
            "app_launcher" => {
                if event.phase != "end" {
                    self.tap_key(Key::KEY_LEFTMETA);
                }
                Ok(true)
            }
            "window_close" | "window_maximize" | "window_minimize" => {
                let c = self.desktop_combo(action);
                self.combo_tap(&c);
                Ok(true)
            }
            "media_play_pause" => {
                if event.phase != "end" {
                    self.tap_key(Key::KEY_PLAYPAUSE);
                }
                Ok(true)
            }
            "media_next" => {
                if event.phase != "end" {
                    self.tap_key(Key::KEY_NEXTSONG);
                }
                Ok(true)
            }
            "media_prev" => {
                if event.phase != "end" {
                    self.tap_key(Key::KEY_PREVIOUSSONG);
                }
                Ok(true)
            }
            "shortcut" => {
                if event.phase == "end" {
                    return Ok(true);
                }
                match parse_shortcut(binding.shortcut.as_deref().unwrap_or("")) {
                    Some(codes) => {
                        self.combo_tap(&codes);
                        Ok(true)
                    }
                    None => Ok(false),
                }
            }
            "launch" => {
                if event.phase == "end" {
                    return Ok(true);
                }
                let app_id = binding.app_id.clone().unwrap_or_default();
                if app_id.is_empty() {
                    return Ok(false);
                }
                let st = tokio::process::Command::new("gtk-launch")
                    .arg(&app_id)
                    .stdout(std::process::Stdio::null())
                    .stderr(std::process::Stdio::null())
                    .status()
                    .await;
                Ok(st.map(|s| s.success()).unwrap_or(false))
            }
            "command" => {
                if event.phase == "end" {
                    return Ok(true);
                }
                let cmd = binding.command.clone().unwrap_or_default();
                if cmd.is_empty() {
                    return Ok(false);
                }
                match shell_words::split(&cmd) {
                    Ok(parts) if !parts.is_empty() => {
                        let mut c = tokio::process::Command::new(&parts[0]);
                        c.args(&parts[1..])
                            .stdin(std::process::Stdio::null())
                            .stdout(std::process::Stdio::null())
                            .stderr(std::process::Stdio::null());
                        #[cfg(unix)]
                        c.process_group(0);
                        match c.spawn() {
                            Ok(_) => Ok(true),
                            Err(_) => Ok(false),
                        }
                    }
                    _ => Ok(false),
                }
            }
            _ => Ok(false),
        }
    }

    fn app_switch(&self, prev: bool, event: &GestureEvent) -> bool {
        if event.phase == "end" {
            self.release_all();
            return true;
        }
        let mut evs: Vec<(Key, i32)> = Vec::new();
        {
            let mut alt = self.alt.lock().unwrap();
            if !alt.held {
                evs.push((Key::KEY_LEFTALT, 1));
                alt.held = true;
                alt.since = Some(Instant::now());
                if prev {
                    evs.push((Key::KEY_LEFTSHIFT, 1));
                    alt.shift = true;
                }
            } else if prev && !alt.shift {
                evs.push((Key::KEY_LEFTSHIFT, 1));
                alt.shift = true;
            } else if !prev && alt.shift {
                evs.push((Key::KEY_LEFTSHIFT, 0));
                alt.shift = false;
            }
        }
        evs.push((Key::KEY_TAB, 1));
        evs.push((Key::KEY_TAB, 0));
        self.emit_keys(&evs);
        true
    }

    pub fn shutdown(&self) {
        self.cancel_inertia();
        self.release_all();
    }

    pub fn reset_cont(&self) {
        self.cancel_inertia();
        *self.cont.lock().unwrap() = None;
    }
}
