//! Action executor: routing, desktop presets, dispatch.
//! Submodules: keyboard (uinput), cosmic (D-Bus backends), continuous (scrubbing).

pub mod continuous;
pub mod cosmic;
pub mod keyboard;

pub use keyboard::parse_shortcut;

use continuous::{ContState, LatestQueue};
use evdev::uinput::VirtualDevice;
use evdev::Key;
use keyboard::AltState;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use crate::config::Binding;
use crate::recognizer::GestureEvent;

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
            ("gnome", "workspace_next") => {
                vec![Key::KEY_LEFTCTRL, Key::KEY_LEFTALT, Key::KEY_RIGHT]
            }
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
            "volume_up" => Ok(self
                .continuous("volume", 1, event, binding.gain.unwrap_or(1.0))
                .await),
            "volume_down" => Ok(self
                .continuous("volume", -1, event, binding.gain.unwrap_or(1.0))
                .await),
            "brightness_up" => Ok(self
                .continuous("brightness", 1, event, binding.gain.unwrap_or(1.0))
                .await),
            "brightness_down" => Ok(self
                .continuous("brightness", -1, event, binding.gain.unwrap_or(1.0))
                .await),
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
    pub fn shutdown(&self) {
        self.cancel_inertia();
        self.release_all();
    }
}
