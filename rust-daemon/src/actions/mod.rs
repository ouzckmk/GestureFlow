//! Action executor: routing, desktop presets, dispatch.
//! Submodules: keyboard (uinput), cosmic (D-Bus backends), continuous (scrubbing).

pub mod continuous;
pub mod cosmic;
pub mod keyboard;

pub use keyboard::parse_shortcut;

use continuous::{ContState, LatestQueue, MediaKeyTravel};
use evdev::uinput::VirtualDevice;
use evdev::Key;
use keyboard::AltState;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use crate::config::Binding;
use crate::recognizer::GestureEvent;

pub(super) type KeySink = Arc<Mutex<Vec<(Key, i32)>>>;

pub struct Executor {
    uinput: Mutex<Option<VirtualDevice>>,
    conn: Option<zbus::Connection>,
    cont: Mutex<Option<ContState>>,
    media_travel: Mutex<Option<MediaKeyTravel>>,
    alt: Mutex<AltState>,
    vol_q: Arc<LatestQueue<i64>>,
    bri_q: Arc<LatestQueue<f64>>,
    bri_max: Mutex<Option<i32>>,
    /// Configured preset: "auto", "cosmic", "gnome" or "kde".
    desktop: Mutex<String>,
    /// Desktop found at runtime, used while the preset is "auto".
    detected_desktop: Mutex<Option<String>>,
    inertia: Mutex<Option<tokio::task::AbortHandle>>,
    pub dispatched: AtomicU64,
    pub errors: AtomicU64,
    pub last_us: AtomicU64,
    pub max_us: AtomicU64,
    dispatch_lock: tokio::sync::Mutex<()>,
    gesture_generation: AtomicU64,
    close_sent: AtomicBool,
    key_sink: Mutex<Option<KeySink>>,
    dry_run: bool,
}

impl Executor {
    pub async fn new(conn: Option<zbus::Connection>) -> Arc<Self> {
        let vol_q = Arc::new(LatestQueue::<i64>::new());
        let bri_q = Arc::new(LatestQueue::<f64>::new());
        continuous::spawn_volume_worker(vol_q.clone());
        continuous::spawn_brightness_worker(bri_q.clone(), conn.clone());
        let ex = Arc::new(Executor {
            uinput: Mutex::new(None),
            conn,
            cont: Mutex::new(None),
            media_travel: Mutex::new(None),
            alt: Mutex::new(AltState::default()),
            vol_q,
            bri_q,
            bri_max: Mutex::new(None),
            desktop: Mutex::new("auto".into()),
            detected_desktop: Mutex::new(None),
            inertia: Mutex::new(None),
            dispatched: AtomicU64::new(0),
            errors: AtomicU64::new(0),
            last_us: AtomicU64::new(0),
            max_us: AtomicU64::new(0),
            dispatch_lock: tokio::sync::Mutex::new(()),
            gesture_generation: AtomicU64::new(0),
            close_sent: AtomicBool::new(false),
            key_sink: Mutex::new(None),
            dry_run: std::env::var("GESTUREFLOW_DRY_RUN").is_ok(),
        });
        ex.ensure_uinput();
        ex
    }
    pub fn gesture_generation(&self) -> u64 {
        self.gesture_generation.load(Ordering::Relaxed)
    }

    /// Cancel any in-flight gesture: bump the generation so queued stale
    /// events are dropped by dispatch_gated, release held keys, and reset
    /// continuous state. Idempotent — safe to call repeatedly.
    pub fn cancel_active_gesture(&self) {
        self.gesture_generation.fetch_add(1, Ordering::Relaxed);
        self.release_all();
        self.reset_cont();
        self.close_sent.store(false, Ordering::Relaxed);
    }

    pub async fn dispatch_gated(
        self: &Arc<Self>,
        binding: &Binding,
        event: &GestureEvent,
        generation: u64,
    ) -> bool {
        if generation != self.gesture_generation() {
            return false;
        }
        match tokio::time::timeout(
            std::time::Duration::from_secs(3),
            self.dispatch(binding, event),
        )
        .await
        {
            Ok(result) => result,
            Err(_) => {
                self.errors.fetch_add(1, Ordering::Relaxed);
                eprintln!(
                    "[gestureflow] action {} exceeded the 3s dispatch timeout",
                    binding.action
                );
                false
            }
        }
    }

    #[cfg(test)]
    pub(super) fn set_key_sink(&self, sink: KeySink) {
        *self.key_sink.lock().unwrap() = Some(sink);
    }

    pub(super) fn has_key_sink(&self) -> bool {
        self.key_sink.lock().unwrap().is_some()
    }

    pub async fn dispatch(self: &Arc<Self>, binding: &Binding, event: &GestureEvent) -> bool {
        let _dispatch_guard = self.dispatch_lock.lock().await;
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
        let d = self.effective_desktop();
        match (d.as_str(), action) {
            (_, "window_close") => vec![Key::KEY_LEFTALT, Key::KEY_F4],
            ("gnome", "window_maximize") => vec![Key::KEY_LEFTMETA, Key::KEY_UP],
            ("kde", "window_maximize") => vec![Key::KEY_LEFTMETA, Key::KEY_PAGEUP],
            (_, "window_maximize") => vec![Key::KEY_LEFTMETA, Key::KEY_M],
            ("cosmic", "window_minimize") => vec![Key::KEY_LEFTMETA, Key::KEY_LEFTCTRL, Key::KEY_M],
            ("kde", "window_minimize") => vec![Key::KEY_LEFTMETA, Key::KEY_PAGEDOWN],
            (_, "window_minimize") => vec![Key::KEY_LEFTMETA, Key::KEY_H],
            ("gnome", "workspace_next") => {
                vec![Key::KEY_LEFTCTRL, Key::KEY_LEFTALT, Key::KEY_RIGHT]
            }
            (_, "workspace_next") => vec![Key::KEY_LEFTMETA, Key::KEY_LEFTCTRL, Key::KEY_RIGHT],
            ("gnome", "workspace_prev") => vec![Key::KEY_LEFTCTRL, Key::KEY_LEFTALT, Key::KEY_LEFT],
            (_, "workspace_prev") => vec![Key::KEY_LEFTMETA, Key::KEY_LEFTCTRL, Key::KEY_LEFT],
            ("gnome", "workspace_overview") => vec![Key::KEY_LEFTMETA],
            (_, "workspace_overview") => vec![Key::KEY_LEFTMETA, Key::KEY_W],
            _ => vec![],
        }
    }
    pub fn set_desktop(&self, d: String) {
        *self.desktop.lock().unwrap() = d;
    }
    pub fn set_detected_desktop(&self, d: Option<String>) {
        *self.detected_desktop.lock().unwrap() = d;
    }
    /// The desktop whose shortcuts are sent: an explicit preset wins, then
    /// the detected desktop, then COSMIC.
    pub fn effective_desktop(&self) -> String {
        let preset = self.desktop.lock().unwrap().clone();
        if preset != "auto" {
            return preset;
        }
        self.detected_desktop
            .lock()
            .unwrap()
            .clone()
            .unwrap_or_else(|| "cosmic".into())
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
            *self.media_travel.lock().unwrap() = None;
            self.close_sent.store(false, Ordering::Relaxed);
            return Ok(true);
        }
        match action {
            "volume_up" => Ok(self
                .continuous(
                    "volume",
                    1,
                    event,
                    binding.gain.unwrap_or(1.0),
                    binding.step_mode.as_deref().unwrap_or("continuous"),
                )
                .await),
            "volume_down" => Ok(self
                .continuous(
                    "volume",
                    -1,
                    event,
                    binding.gain.unwrap_or(1.0),
                    binding.step_mode.as_deref().unwrap_or("continuous"),
                )
                .await),
            "brightness_up" => Ok(self
                .continuous(
                    "brightness",
                    1,
                    event,
                    binding.gain.unwrap_or(1.0),
                    binding.step_mode.as_deref().unwrap_or("continuous"),
                )
                .await),
            "brightness_down" => Ok(self
                .continuous(
                    "brightness",
                    -1,
                    event,
                    binding.gain.unwrap_or(1.0),
                    binding.step_mode.as_deref().unwrap_or("continuous"),
                )
                .await),
            "mute" => {
                *self.cont.lock().unwrap() = None;
                if self.uses_media_keys() {
                    self.tap_key(Key::KEY_MUTE);
                    return Ok(true);
                }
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
                    let combo = if self.effective_desktop() == "kde" {
                        // Plasma: Ctrl+F1..F4 (Meta+N starts taskbar entries)
                        [Key::KEY_LEFTCTRL, Key(Key::KEY_F1.code() + n - 1)]
                    } else {
                        [Key::KEY_LEFTMETA, Key(Key::KEY_1.code() + n - 1)]
                    };
                    self.combo_tap(&combo);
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
            "window_close" => {
                if event.phase == "tap" {
                    // Standalone tap: one-shot by definition, no end follows.
                    let c = self.desktop_combo(action);
                    self.combo_tap(&c);
                    self.close_sent.store(false, Ordering::Relaxed);
                    return Ok(true);
                }
                if event.phase == "start" {
                    self.close_sent.store(false, Ordering::Relaxed);
                }
                // At most one close per physical gesture, even for legacy
                // profiles carrying repeat=true (repeats are suppressed
                // here; end/start re-arms the guard).
                if self.close_sent.swap(true, Ordering::Relaxed) {
                    return Ok(false);
                }
                let c = self.desktop_combo(action);
                self.combo_tap(&c);
                Ok(true)
            }
            "window_maximize" | "window_minimize" => {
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
                let mut command = tokio::process::Command::new("gtk-launch");
                command
                    .arg(&app_id)
                    .kill_on_drop(true)
                    .stdout(std::process::Stdio::null())
                    .stderr(std::process::Stdio::null());
                let status =
                    cosmic::with_external_timeout(cosmic::EXTERNAL_IO_TIMEOUT, command.status())
                        .await
                        .and_then(Result::ok);
                Ok(status.is_some_and(|status| status.success()))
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
    pub fn shutdown(&self) {
        self.cancel_inertia();
        self.release_all();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn binding(json: serde_json::Value) -> Binding {
        serde_json::from_value(json).unwrap()
    }

    fn ev(kind: &str, fingers: u32, dir: &str, phase: &str, dist: f64, ts: f64) -> GestureEvent {
        GestureEvent {
            kind: kind.into(),
            fingers,
            direction: dir.into(),
            phase: phase.into(),
            distance: dist,
            timestamp_ms: ts,
        }
    }

    async fn fake_executor() -> (Arc<Executor>, Arc<Mutex<Vec<(Key, i32)>>>) {
        let ex = Executor::new(None).await;
        let sink = Arc::new(Mutex::new(Vec::new()));
        ex.set_key_sink(sink.clone());
        (ex, sink)
    }

    fn count(sink: &Arc<Mutex<Vec<(Key, i32)>>>, key: Key, val: i32) -> usize {
        sink.lock()
            .unwrap()
            .iter()
            .filter(|(k, v)| *k == key && *v == val)
            .count()
    }

    #[tokio::test]
    async fn auto_preset_follows_detected_desktop() {
        let (ex, _) = fake_executor().await;
        let minimize = || ex.desktop_combo("window_minimize");
        assert_eq!(ex.effective_desktop(), "cosmic");
        ex.set_detected_desktop(Some("gnome".into()));
        assert_eq!(minimize(), vec![Key::KEY_LEFTMETA, Key::KEY_H]);
        ex.set_detected_desktop(Some("kde".into()));
        assert_eq!(minimize(), vec![Key::KEY_LEFTMETA, Key::KEY_PAGEDOWN]);
        // An explicit choice is never overridden by detection.
        ex.set_desktop("gnome".into());
        assert_eq!(ex.effective_desktop(), "gnome");
    }

    #[tokio::test]
    async fn gnome_volume_and_brightness_send_media_keys() {
        let (ex, sink) = fake_executor().await;
        ex.set_desktop("gnome".into());
        let swipe = |dir: &str, phase: &str, dist: f64| ev("swipe", 4, dir, phase, dist, 16.0);

        // 180 px is 10%: five fine volume steps, each with Shift held.
        let up = binding(serde_json::json!({"action": "volume_up"}));
        let down = binding(serde_json::json!({"action": "volume_down"}));
        assert!(ex.dispatch(&up, &swipe("right", "start", 100.0)).await);
        assert_eq!(count(&sink, Key::KEY_VOLUMEUP, 1), 0);
        assert!(ex.dispatch(&up, &swipe("right", "repeat", 190.0)).await);
        assert!(ex.dispatch(&up, &swipe("right", "repeat", 281.0)).await);
        assert_eq!(count(&sink, Key::KEY_VOLUMEUP, 1), 5);
        assert_eq!(count(&sink, Key::KEY_VOLUMEUP, 0), 5);
        assert_eq!(count(&sink, Key::KEY_LEFTSHIFT, 1), 5);
        assert_eq!(count(&sink, Key::KEY_LEFTSHIFT, 0), 5);
        // Reversing without lifting goes back down.
        assert!(ex.dispatch(&down, &swipe("left", "repeat", 200.0)).await);
        assert_eq!(count(&sink, Key::KEY_VOLUMEDOWN, 1), 2);
        assert!(ex.dispatch(&down, &swipe("left", "end", 200.0)).await);

        // Shift+brightness means "this monitor only", so no Shift here.
        sink.lock().unwrap().clear();
        let bright = binding(serde_json::json!({"action": "brightness_up"}));
        assert!(ex.dispatch(&bright, &swipe("up", "start", 100.0)).await);
        assert!(ex.dispatch(&bright, &swipe("up", "repeat", 285.0)).await);
        assert_eq!(count(&sink, Key::KEY_BRIGHTNESSUP, 1), 2);
        assert_eq!(count(&sink, Key::KEY_LEFTSHIFT, 1), 0);

        // A tap is one normal key press.
        sink.lock().unwrap().clear();
        assert!(ex.dispatch(&up, &ev("tap", 3, "", "tap", 0.0, 16.0)).await);
        let mute = binding(serde_json::json!({"action": "mute"}));
        assert!(
            ex.dispatch(&mute, &ev("tap", 5, "", "tap", 0.0, 16.0))
                .await
        );
        assert_eq!(count(&sink, Key::KEY_VOLUMEUP, 1), 1);
        assert_eq!(count(&sink, Key::KEY_LEFTSHIFT, 1), 0);
        assert_eq!(count(&sink, Key::KEY_MUTE, 1), 1);
    }

    #[tokio::test]
    async fn kde_uses_plasma_default_shortcuts() {
        let (ex, sink) = fake_executor().await;
        ex.set_desktop("kde".into());
        assert_eq!(
            ex.desktop_combo("workspace_overview"),
            vec![Key::KEY_LEFTMETA, Key::KEY_W]
        );
        let goto = binding(serde_json::json!({"action": "workspace_goto", "workspace": 2}));
        assert!(
            ex.dispatch(&goto, &ev("tap", 3, "", "tap", 0.0, 16.0))
                .await
        );
        assert_eq!(count(&sink, Key::KEY_F2, 1), 1);
        assert_eq!(count(&sink, Key::KEY_LEFTCTRL, 0), 1);
        assert_eq!(count(&sink, Key::KEY_LEFTMETA, 1), 0);
    }

    #[tokio::test]
    async fn window_close_once_per_physical_gesture() {
        let (ex, sink) = fake_executor().await;
        // Legacy profile worst case: repeat=true carried onto window_close.
        let b = binding(serde_json::json!({"action": "window_close", "repeat": true}));
        let seq: Vec<GestureEvent> = [
            ("right", "start", 120.0, 0.0),
            ("right", "repeat", 180.0, 10.0),
            ("left", "repeat", 240.0, 20.0),
            ("right", "repeat", 300.0, 30.0),
            ("right", "end", 300.0, 40.0),
        ]
        .iter()
        .map(|(d, p, dist, ts)| ev("swipe", 4, d, p, *dist, *ts))
        .collect();
        for e in &seq {
            ex.dispatch(&b, e).await;
        }
        assert_eq!(
            count(&sink, Key::KEY_F4, 1),
            1,
            "one close per gesture: {:?}",
            sink.lock().unwrap()
        );
        assert_eq!(count(&sink, Key::KEY_F4, 0), 1);

        // Lifting fingers and swiping again is a new gesture: one more close.
        for e in [
            ev("swipe", 4, "right", "start", 120.0, 100.0),
            ev("swipe", 4, "right", "repeat", 180.0, 110.0),
            ev("swipe", 4, "right", "end", 180.0, 120.0),
        ] {
            ex.dispatch(&b, &e).await;
        }
        assert_eq!(count(&sink, Key::KEY_F4, 1), 2);
    }

    #[tokio::test]
    async fn tap_app_prev_is_balanced_without_sticking() {
        let (ex, sink) = fake_executor().await;
        let b = binding(serde_json::json!({"action": "app_prev", "repeat": true}));
        let e = ev("tap", 3, "", "tap", 0.0, 0.0);
        assert!(ex.dispatch(&b, &e).await);
        for key in [Key::KEY_LEFTALT, Key::KEY_LEFTSHIFT, Key::KEY_TAB] {
            assert_eq!(count(&sink, key, 1), 1, "{key:?} presses");
            assert_eq!(count(&sink, key, 0), 1, "{key:?} releases");
        }
        // Nothing left held: a later cleanup must not emit anything.
        let len = sink.lock().unwrap().len();
        ex.release_all();
        assert_eq!(sink.lock().unwrap().len(), len);
    }

    #[tokio::test]
    async fn swipe_app_next_holds_alt_then_cancel_releases_immediately() {
        let (ex, sink) = fake_executor().await;
        let b = binding(serde_json::json!({"action": "app_next", "repeat": true}));
        ex.dispatch(&b, &ev("swipe", 3, "right", "start", 160.0, 0.0))
            .await;
        ex.dispatch(&b, &ev("swipe", 3, "right", "repeat", 300.0, 16.0))
            .await;
        assert_eq!(count(&sink, Key::KEY_LEFTALT, 1), 1);
        assert_eq!(count(&sink, Key::KEY_LEFTALT, 0), 0);
        assert_eq!(count(&sink, Key::KEY_TAB, 1), 2);

        let stale_gen = ex.gesture_generation();
        ex.cancel_active_gesture();
        assert_eq!(
            count(&sink, Key::KEY_LEFTALT, 0),
            1,
            "cancel releases Alt without a new gesture"
        );

        // Idempotent: a second cancel emits nothing.
        let len = sink.lock().unwrap().len();
        ex.cancel_active_gesture();
        assert_eq!(sink.lock().unwrap().len(), len);

        // A queued pre-cancel event must not re-press keys.
        let stale = ev("swipe", 3, "right", "repeat", 400.0, 32.0);
        assert!(!ex.dispatch_gated(&b, &stale, stale_gen).await);
        assert_eq!(count(&sink, Key::KEY_TAB, 1), 2);
    }

    #[tokio::test]
    async fn swipe_app_next_end_releases_alt_once() {
        let (ex, sink) = fake_executor().await;
        let b = binding(serde_json::json!({"action": "app_next", "repeat": true}));
        ex.dispatch(&b, &ev("swipe", 3, "right", "start", 160.0, 0.0))
            .await;
        ex.dispatch(&b, &ev("swipe", 3, "right", "repeat", 300.0, 16.0))
            .await;
        ex.dispatch(&b, &ev("swipe", 3, "right", "end", 300.0, 32.0))
            .await;
        assert_eq!(count(&sink, Key::KEY_LEFTALT, 1), 1);
        assert_eq!(count(&sink, Key::KEY_LEFTALT, 0), 1);
        assert_eq!(count(&sink, Key::KEY_TAB, 1), 2);
    }
}
