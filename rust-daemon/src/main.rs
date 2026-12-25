//! GestureFlow daemon (Rust): passive-grab evdev reader with virtual
//! forwarding, gesture recognizer, action executor, D-Bus control API
//! (io.github.GestureFlow.Daemon) byte-compatible with the Python GUI.

mod actions;
mod config;
mod desktop;
mod recognizer;

use actions::Executor;
use config::{load_config, parse_gesture_key, Binding, Config};
use nix::poll::{PollFd, PollFlags, PollTimeout};
use nix::sys::eventfd::{EfdFlags, EventFd};
use recognizer::{
    GestureEvent, Recognizer, SlotSnapshot, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_PRESSURE,
    ABS_MT_SLOT, ABS_MT_TOOL_TYPE, ABS_MT_TRACKING_ID, EV_ABS, EV_SYN, SYN_DROPPED, SYN_REPORT,
    TOOL_TYPE_PALM,
};
use std::collections::HashMap;
use std::os::unix::io::{AsFd, BorrowedFd};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, RwLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const DBUS_NAME: &str = "io.github.GestureFlow.Daemon";
const DBUS_PATH: &str = "/io/github/GestureFlow/Daemon";
const VIRTUAL_NAME: &str = "GestureFlow Virtual Touchpad";

nix::ioctl_read_buf!(eviocgmtslots, b'E', 0x0a, i32);

const EV_KEY: u16 = 1;
const TOOL_TYPE_FINGER: i32 = 0;
/// BTN_LEFT..=BTN_TASK
const MOUSE_BUTTONS: std::ops::RangeInclusive<u16> = 0x110..=0x117;

#[derive(Clone, Debug)]
struct DeviceSnapshot {
    current_slot: i32,
    slots: Vec<SlotSnapshot>,
    pressed_keys: Vec<u16>,
}

/// How often the config file is checked for edits made outside the GUI,
/// which requests a reload over D-Bus instead. This is also the longest the
/// device loop sleeps, so keep it long: every wakeup costs battery.
const CONFIG_CHECK_INTERVAL: Duration = Duration::from_secs(2);
/// Buffered or suppressed frames are released after this long without fingers.
const STUCK_FRAMES_MS: f64 = 100.0;

/// Reload request that can wake the device loop out of `poll`.
struct ReloadSignal(EventFd);

impl ReloadSignal {
    fn new() -> Self {
        ReloadSignal(
            EventFd::from_flags(EfdFlags::EFD_NONBLOCK | EfdFlags::EFD_CLOEXEC)
                .expect("create reload eventfd"),
        )
    }
    fn request(&self) {
        let _ = self.0.arm();
    }
    /// Returns whether a reload was requested and clears the request.
    fn take(&self) -> bool {
        self.0.read().is_ok()
    }
}

/// Sleep until the device has events, a reload is requested or the timeout
/// passes. Returns the device's poll flags.
fn wait_for_events(device: BorrowedFd, reload: &ReloadSignal, timeout: Duration) -> PollFlags {
    let mut fds = [
        PollFd::new(device, PollFlags::POLLIN),
        PollFd::new(reload.0.as_fd(), PollFlags::POLLIN),
    ];
    let timeout = PollTimeout::try_from(timeout).unwrap_or(PollTimeout::MAX);
    match nix::poll::poll(&mut fds, timeout) {
        Ok(n) if n > 0 => fds[0].revents().unwrap_or(PollFlags::empty()),
        _ => PollFlags::empty(),
    }
}

fn log(msg: &str) {
    println!("[gestureflow] {}", msg);
}

fn epoch_ms() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64() * 1000.0)
        .unwrap_or(0.0)
}

pub struct Shared {
    cfg: RwLock<Config>,
    config_path: PathBuf,
    device_path: Mutex<Option<String>>,
    device_name: Mutex<Option<String>>,
    started: Instant,
    recognized: AtomicU64,
    frames: AtomicU64,
    io_calls: AtomicU64,
    busy: AtomicBool,
    frame_mode: Mutex<String>,
    reload_requested: ReloadSignal,
    physical_active: AtomicBool,
    last_gesture: Mutex<Option<String>>,
    executor: Arc<Executor>,
    conn: Option<zbus::Connection>,
}

impl Shared {
    fn status_json(&self) -> String {
        let cfg = self.cfg.read().unwrap();
        let dev_path = self.device_path.lock().unwrap().clone();
        let dev_name = self.device_name.lock().unwrap().clone();
        let dispatched = self.executor.dispatched.load(Ordering::Relaxed);
        let last_ms = self.executor.last_us.load(Ordering::Relaxed) as f64 / 1000.0;
        let max_ms = self.executor.max_us.load(Ordering::Relaxed) as f64 / 1000.0;
        serde_json::json!({
            "enabled": cfg.enabled,
            "device_path": dev_path,
            "device_name": dev_name,
            "uptime_s": (self.started.elapsed().as_secs_f64() * 10.0).round() / 10.0,
            "rss_kb": rss_kb(),
            "recognized": self.recognized.load(Ordering::Relaxed),
            "dispatched": dispatched,
            "last_dispatch_ms": (last_ms * 100.0).round() / 100.0,
            "max_dispatch_ms": (max_ms * 100.0).round() / 100.0,
            "bindings": cfg.bindings.len(),
            "frames": self.frames.load(Ordering::Relaxed),
            "busy": self.busy.load(Ordering::Relaxed),
            "io_calls": self.io_calls.load(Ordering::Relaxed),
            "frame_mode": self.frame_mode.lock().unwrap().clone(),
            "debug_tap": cfg.debug_tap,
            "desktop": self.executor.effective_desktop(),
            "last_gesture": self.last_gesture.lock().unwrap().clone(),
        })
        .to_string()
    }
}

fn format_last_gesture(key: &str, action: &str) -> String {
    format!("{key} -> {action}")
}

fn grab_wanted(cfg: &Config) -> bool {
    cfg.device.grab && cfg.device.virtual_forward
}

fn grab_changed(active_want_grab: bool, cfg: &Config) -> bool {
    grab_wanted(cfg) != active_want_grab
}

/// Strict live-reload load: returns None (keeping the previous in-memory
/// config) when the file cannot be read or parsed, instead of silently
/// resetting to defaults. Startup still uses load_config's defaults.
fn load_config_strict(path: &Path) -> Option<Config> {
    let text = match std::fs::read_to_string(path) {
        Ok(t) => t,
        Err(e) => {
            log(&format!(
                "config reload failed (keeping previous config): cannot read {}: {e}",
                path.display()
            ));
            return None;
        }
    };
    match serde_json::from_str::<serde_json::Value>(&text) {
        Ok(v) => Some(crate::config::merge_config(&v)),
        Err(e) => {
            log(&format!(
                "config reload failed (keeping previous config): cannot parse {}: {e}",
                path.display()
            ));
            None
        }
    }
}

fn reload_without_device(shared: &Shared) -> bool {
    if let Some(nc) = load_config_strict(&shared.config_path) {
        shared.executor.set_desktop(nc.desktop_preset.clone());
        *shared.cfg.write().unwrap() = nc;
        log("config reloaded (no device connected)");
        true
    } else {
        false
    }
}

fn rss_kb() -> u64 {
    match std::fs::read_to_string(format!("/proc/{}/status", std::process::id())) {
        Ok(text) => text
            .lines()
            .find(|l| l.starts_with("VmRSS:"))
            .and_then(|l| l.split_whitespace().nth(1))
            .and_then(|v| v.parse().ok())
            .unwrap_or(0),
        Err(_) => 0,
    }
}

fn resolve_binding(cfg: &Config, gev: &GestureEvent) -> Option<Binding> {
    if let Some(b) = cfg.bindings.get(&gev.key()) {
        return Some(b.clone());
    }
    if gev.kind == "corner" {
        // plain-tap fallback for corner taps without a corner assignment
        return cfg.bindings.get(&format!("tap_{}", gev.fingers)).cloned();
    }
    None
}

fn is_bound(cfg: &Config, key: &str) -> bool {
    cfg.enabled && cfg.bindings.get(key).is_some_and(|b| b.action != "none")
}

/// Whether a tap with this many fingers could trigger an action, either
/// directly or as part of a corner double-tap.
fn tap_may_be_claimed(cfg: &Config, fingers: u32) -> bool {
    is_bound(cfg, &format!("tap_{fingers}"))
        || cfg
            .bindings
            .keys()
            .any(|k| k.starts_with("cornerdbl_") && is_bound(cfg, k))
}

#[derive(Clone, Copy, PartialEq)]
enum FrameMode {
    Forward,
    Buffer,
    Suppress,
}

impl FrameMode {
    fn as_str(&self) -> &'static str {
        match self {
            FrameMode::Forward => "forward",
            FrameMode::Buffer => "buffer",
            FrameMode::Suppress => "suppress",
        }
    }
}

#[derive(Clone, Copy)]
struct RawEv {
    t: u16,
    c: u16,
    v: i32,
    ts: f64,
}

#[derive(Default)]
struct GateState {
    step_last: Option<(String, f64)>,
    last_dispatch: HashMap<String, f64>,
    active_key: Option<String>,
    active_action: Option<String>,
}

/// Shared acceptance rules for physical and synthetic (TestGesture)
/// gestures: enabled check, none rejection, repeat permission, trigger
/// mode (once/step), and per-binding repeat_ms throttle. Physical and
/// synthetic paths each own a GateState so their transient step/throttle
/// state never mixes.
fn gate_decision(
    enabled: bool,
    binding: &Binding,
    gev: &GestureEvent,
    state: &mut GateState,
) -> bool {
    if !enabled || binding.action == "none" {
        return false;
    }
    let action = binding.action.as_str();
    const CONTINUOUS: &[&str] = &[
        "volume_up",
        "volume_down",
        "brightness_up",
        "brightness_down",
    ];
    if gev.phase == "repeat"
        && !binding.repeat
        && action != "app_next"
        && action != "app_prev"
        && !CONTINUOUS.contains(&action)
    {
        return false;
    }
    let mode = binding.step_mode.as_deref().unwrap_or("continuous");
    let now_ms = gev.timestamp_ms;
    if gev.phase == "start" {
        state.step_last = Some((gev.key(), gev.distance));
    } else if gev.phase == "repeat" && mode == "once" {
        return false;
    } else if gev.phase == "repeat" && mode == "step" {
        let step_px = binding.step_px.unwrap_or(240) as f64;
        let (last_key, last_dist) = state.step_last.clone().unwrap_or_default();
        if gev.key() == last_key && (gev.distance - last_dist).abs() < step_px {
            return false;
        }
        state.step_last = Some((gev.key(), gev.distance));
    }
    if gev.phase == "repeat" {
        if let Some(rep_ms) = binding.repeat_ms {
            if rep_ms > 0 {
                let last = state
                    .last_dispatch
                    .get(&gev.key())
                    .copied()
                    .unwrap_or(-1e18);
                if now_ms - last < rep_ms as f64 {
                    return false;
                }
            }
        }
    }
    if ["start", "repeat", "tap"].contains(&gev.phase.as_str()) {
        state.last_dispatch.insert(gev.key(), now_ms);
    }
    match gev.phase.as_str() {
        "start" | "repeat" => {
            state.active_key = Some(gev.key());
            state.active_action = Some(action.to_string());
        }
        "tap" | "end" => {
            state.active_key = None;
            state.active_action = None;
        }
        _ => {}
    }
    true
}

struct LoopState {
    mode: FrameMode,
    buffer: Vec<Vec<RawEv>>,
    buffer_since: f64,
    pending: Vec<RawEv>,
    prev_n: usize,
    gate: GateState,
    diag_seen: u64,
}

impl LoopState {
    fn new() -> Self {
        LoopState {
            mode: FrameMode::Forward,
            buffer: Vec::new(),
            buffer_since: 0.0,
            pending: Vec::new(),
            prev_n: 0,
            gate: GateState::default(),
            diag_seen: 0,
        }
    }
}

/// Destination of forwarded frames (the virtual touchpad; a recorder in tests).
trait FrameSink {
    fn emit_events(&mut self, events: &[evdev::InputEvent]);
}

impl FrameSink for evdev::uinput::VirtualDevice {
    fn emit_events(&mut self, events: &[evdev::InputEvent]) {
        let _ = self.emit(events);
    }
}

fn write_frame<S: FrameSink>(virt: &mut S, frame: &[RawEv]) {
    let mut out: Vec<evdev::InputEvent> = Vec::with_capacity(frame.len() + 1);
    for e in frame {
        if e.t == EV_SYN {
            continue;
        }
        out.push(evdev::InputEvent::new(evdev::EventType(e.t), e.c, e.v));
    }
    out.push(evdev::InputEvent::new_now(
        evdev::EventType::SYNCHRONIZATION,
        0,
        0,
    ));
    virt.emit_events(&out);
}

fn virtual_release_events(physical_slot: i32) -> Vec<RawEv> {
    virtual_release_events_with_keys(physical_slot, &[])
}

fn virtual_release_events_with_keys(physical_slot: i32, supported_keys: &[u16]) -> Vec<RawEv> {
    let mut out = Vec::new();
    for slot in 0..10u16 {
        out.push(RawEv {
            t: EV_ABS,
            c: ABS_MT_SLOT,
            v: slot as i32,
            ts: 0.0,
        });
        out.push(RawEv {
            t: EV_ABS,
            c: ABS_MT_TRACKING_ID,
            v: -1,
            ts: 0.0,
        });
    }
    let mut key_codes = vec![325, 328, 333, 334, 335, 330];
    for code in supported_keys {
        if !key_codes.contains(code) {
            key_codes.push(*code);
        }
    }
    for code in key_codes {
        out.push(RawEv {
            t: EV_KEY,
            c: code,
            v: 0,
            ts: 0.0,
        });
    }
    out.push(RawEv {
        t: EV_ABS,
        c: ABS_MT_SLOT,
        v: physical_slot,
        ts: 0.0,
    });
    out
}

fn release_all_virtual<S: FrameSink>(virt: &mut S, physical_slot: i32) {
    write_frame(virt, &virtual_release_events(physical_slot));
}

/// Release the virtual contacts of a touch that GestureFlow consumed.
/// Fingers rarely land in the same frame, so the first two are usually
/// forwarded before the third one starts buffering. Lifting them normally
/// could be read as a two-finger tap (right click); marking them as palms
/// first is the MT protocol's way to cancel a contact.
fn cancel_virtual_contacts<S: FrameSink>(virt: &mut S, recognizer: &Recognizer) {
    let tool_types = |value: &dyn Fn(i32) -> i32| -> Vec<RawEv> {
        (0..10)
            .flat_map(|slot| [(ABS_MT_SLOT, slot), (ABS_MT_TOOL_TYPE, value(slot))])
            .map(|(c, v)| RawEv {
                t: EV_ABS,
                c,
                v,
                ts: 0.0,
            })
            .collect()
    };
    write_frame(virt, &tool_types(&|_| TOOL_TYPE_PALM));
    release_all_virtual(virt, recognizer.current_slot());
    // The kernel only reports changes, so put back what the physical
    // slots last reported or the next contact would stay a palm.
    let mut restore = tool_types(&|slot| {
        if recognizer.slot_is_palm(slot) {
            TOOL_TYPE_PALM
        } else {
            TOOL_TYPE_FINGER
        }
    });
    restore.push(RawEv {
        t: EV_ABS,
        c: ABS_MT_SLOT,
        v: recognizer.current_slot(),
        ts: 0.0,
    });
    write_frame(virt, &restore);
}

/// Pass on mouse button releases from a frame that is otherwise swallowed.
/// The press may have been forwarded before the gesture started, which
/// would leave the button held. Releases without a press are ignored by
/// the kernel.
fn forward_button_releases<S: FrameSink>(virt: &mut S, frame: &[RawEv]) {
    let releases: Vec<RawEv> = frame
        .iter()
        .filter(|e| e.t == EV_KEY && e.v == 0 && MOUSE_BUTTONS.contains(&e.c))
        .copied()
        .collect();
    if !releases.is_empty() {
        write_frame(virt, &releases);
    }
}

fn release_all_virtual_with_keys<S: FrameSink>(
    virt: &mut S,
    physical_slot: i32,
    supported_keys: &[u16],
) {
    write_frame(
        virt,
        &virtual_release_events_with_keys(physical_slot, supported_keys),
    );
}

fn virtual_snapshot_events(snapshot: &DeviceSnapshot) -> Vec<RawEv> {
    let mut out = Vec::new();
    for slot in &snapshot.slots {
        out.push(RawEv {
            t: EV_ABS,
            c: ABS_MT_SLOT,
            v: slot.slot,
            ts: 0.0,
        });
        out.push(RawEv {
            t: EV_ABS,
            c: ABS_MT_TRACKING_ID,
            v: slot.tracking_id,
            ts: 0.0,
        });
        if slot.tracking_id >= 0 {
            out.push(RawEv {
                t: EV_ABS,
                c: ABS_MT_POSITION_X,
                v: slot.x,
                ts: 0.0,
            });
            out.push(RawEv {
                t: EV_ABS,
                c: ABS_MT_POSITION_Y,
                v: slot.y,
                ts: 0.0,
            });
            if let Some(pressure) = slot.pressure {
                out.push(RawEv {
                    t: EV_ABS,
                    c: ABS_MT_PRESSURE,
                    v: pressure,
                    ts: 0.0,
                });
            }
            if let Some(tool_type) = slot.tool_type {
                out.push(RawEv {
                    t: EV_ABS,
                    c: ABS_MT_TOOL_TYPE,
                    v: tool_type,
                    ts: 0.0,
                });
            }
        }
    }
    for code in &snapshot.pressed_keys {
        out.push(RawEv {
            t: EV_KEY,
            c: *code,
            v: 1,
            ts: 0.0,
        });
    }
    out.push(RawEv {
        t: EV_ABS,
        c: ABS_MT_SLOT,
        v: snapshot.current_slot,
        ts: 0.0,
    });
    out
}

fn supported_key_codes(dev: &evdev::Device) -> Vec<u16> {
    dev.supported_keys()
        .map(|keys| keys.iter().map(|key| key.0).collect())
        .unwrap_or_default()
}

fn read_mt_slot_values(
    dev: &evdev::Device,
    axis: u16,
    slot_count: usize,
) -> std::io::Result<Vec<i32>> {
    use std::os::unix::io::AsRawFd;

    let mut values = vec![0; slot_count + 1];
    values[0] = axis as i32;
    unsafe { eviocgmtslots(dev.as_raw_fd(), &mut values) }.map_err(std::io::Error::from)?;
    Ok(values[1..].to_vec())
}

fn read_device_snapshot(dev: &evdev::Device) -> std::io::Result<DeviceSnapshot> {
    let axes = dev.supported_absolute_axes().ok_or_else(|| {
        std::io::Error::new(
            std::io::ErrorKind::InvalidData,
            "device has no absolute axes",
        )
    })?;
    for axis in [
        evdev::AbsoluteAxisType::ABS_MT_SLOT,
        evdev::AbsoluteAxisType::ABS_MT_POSITION_X,
        evdev::AbsoluteAxisType::ABS_MT_POSITION_Y,
        evdev::AbsoluteAxisType::ABS_MT_TRACKING_ID,
    ] {
        if !axes.contains(axis) {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                format!("device does not support {axis:?}"),
            ));
        }
    }
    let abs_state = dev.get_abs_state()?;
    let slot_info = abs_state[ABS_MT_SLOT as usize];
    let slot_count = slot_info
        .maximum
        .checked_sub(slot_info.minimum)
        .and_then(|count| count.checked_add(1))
        .and_then(|count| usize::try_from(count).ok())
        .filter(|count| *count > 0 && *count <= 1024)
        .ok_or_else(|| {
            std::io::Error::new(std::io::ErrorKind::InvalidData, "invalid MT slot range")
        })?;
    let tracking_ids = read_mt_slot_values(dev, ABS_MT_TRACKING_ID, slot_count)?;
    let positions_x = read_mt_slot_values(dev, ABS_MT_POSITION_X, slot_count)?;
    let positions_y = read_mt_slot_values(dev, ABS_MT_POSITION_Y, slot_count)?;
    let pressures = if axes.contains(evdev::AbsoluteAxisType::ABS_MT_PRESSURE) {
        Some(read_mt_slot_values(dev, ABS_MT_PRESSURE, slot_count)?)
    } else {
        None
    };
    let tool_types = if axes.contains(evdev::AbsoluteAxisType::ABS_MT_TOOL_TYPE) {
        Some(read_mt_slot_values(dev, ABS_MT_TOOL_TYPE, slot_count)?)
    } else {
        None
    };
    let slots = (0..slot_count)
        .map(|index| SlotSnapshot {
            slot: slot_info.minimum + index as i32,
            tracking_id: tracking_ids[index],
            x: positions_x[index],
            y: positions_y[index],
            pressure: pressures.as_ref().map(|values| values[index]),
            tool_type: tool_types.as_ref().map(|values| values[index]),
        })
        .collect();
    let pressed_keys = dev.get_key_state()?.iter().map(|key| key.0).collect();
    Ok(DeviceSnapshot {
        current_slot: slot_info.value,
        slots,
        pressed_keys,
    })
}

fn virtual_key_set(
    keys: Option<&evdev::AttributeSetRef<evdev::Key>>,
) -> evdev::AttributeSet<evdev::Key> {
    let mut set: evdev::AttributeSet<evdev::Key> =
        keys.map(|keys| keys.iter().collect()).unwrap_or_default();
    for code in [325, 328, 333, 334, 335, 330] {
        set.insert(evdev::Key(code));
    }
    set
}

struct LoopCtx<'a> {
    shared: &'a Arc<Shared>,
    actions: &'a ActionQueue,
    sig_tx: &'a tokio::sync::mpsc::Sender<String>,
}

type ActionCommand = (Binding, GestureEvent, u64);

#[derive(Clone)]
struct ActionQueue {
    cmd_tx: tokio::sync::mpsc::Sender<ActionCommand>,
    repeat_tx: tokio::sync::watch::Sender<Option<ActionCommand>>,
    end_tx: tokio::sync::mpsc::Sender<ActionCommand>,
    end_pending: Arc<AtomicBool>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum EnqueueResult {
    Queued,
    RepeatCoalesced,
    EndDeferred,
    DroppedWhileEndPending,
    CancelRequired,
}

fn try_queue_action(
    cmd_tx: &tokio::sync::mpsc::Sender<ActionCommand>,
    repeat_tx: &tokio::sync::watch::Sender<Option<ActionCommand>>,
    end_tx: &tokio::sync::mpsc::Sender<ActionCommand>,
    end_pending: &AtomicBool,
    command: ActionCommand,
) -> EnqueueResult {
    if end_pending.load(Ordering::Acquire) {
        return EnqueueResult::DroppedWhileEndPending;
    }
    let is_end = command.1.phase == "end";
    let is_repeat = command.1.phase == "repeat";
    if is_end {
        repeat_tx.send_replace(None);
    }
    match cmd_tx.try_send(command) {
        Ok(()) => {
            if is_repeat {
                repeat_tx.send_replace(None);
            }
            EnqueueResult::Queued
        }
        Err(tokio::sync::mpsc::error::TrySendError::Full(command)) if is_repeat => {
            repeat_tx.send_replace(Some(command));
            EnqueueResult::RepeatCoalesced
        }
        Err(tokio::sync::mpsc::error::TrySendError::Full(command)) if is_end => {
            end_pending.store(true, Ordering::Release);
            match end_tx.try_send(command) {
                Ok(()) => EnqueueResult::EndDeferred,
                Err(_) => {
                    end_pending.store(false, Ordering::Release);
                    EnqueueResult::CancelRequired
                }
            }
        }
        Err(tokio::sync::mpsc::error::TrySendError::Full(_))
        | Err(tokio::sync::mpsc::error::TrySendError::Closed(_)) => EnqueueResult::CancelRequired,
    }
}

impl<'a> LoopCtx<'a> {
    fn maybe_log_diag(&self, recognizer: &Recognizer, st: &mut LoopState) {
        let cfg = self.shared.cfg.read().unwrap();
        if cfg.debug_tap && recognizer.diag_seq != st.diag_seen {
            st.diag_seen = recognizer.diag_seq;
            log(&format!("tap-diag: {}", recognizer.diag));
        }
    }

    fn handle(&self, st: &mut LoopState, gev: &GestureEvent) {
        self.shared.recognized.fetch_add(1, Ordering::Relaxed);
        let _ = self.sig_tx.try_send(format!("{}|{}", gev.key(), gev.phase));
        let (enabled, binding) = {
            let cfg = self.shared.cfg.read().unwrap();
            (cfg.enabled, resolve_binding(&cfg, gev))
        };
        if !enabled {
            self.shared.executor.cancel_active_gesture();
            self.shared.physical_active.store(false, Ordering::Relaxed);
            st.gate.active_key = None;
            st.gate.active_action = None;
            return;
        }
        let Some(binding) = binding else {
            if gev.phase == "end" {
                self.shared.executor.release_all();
                st.gate.active_key = None;
                st.gate.active_action = None;
                self.shared.physical_active.store(false, Ordering::Relaxed);
            }
            return;
        };
        if binding.action == "none" {
            if gev.phase == "end" {
                self.shared.executor.release_all();
                st.gate.active_key = None;
                st.gate.active_action = None;
                self.shared.physical_active.store(false, Ordering::Relaxed);
            }
            return;
        }
        if !gate_decision(true, &binding, gev, &mut st.gate) {
            return;
        }
        if gev.phase == "start" {
            self.shared.physical_active.store(true, Ordering::Relaxed);
        } else if gev.phase == "end" || gev.phase == "tap" {
            self.shared.physical_active.store(false, Ordering::Relaxed);
        }
        let generation = self.shared.executor.gesture_generation();
        let last = format_last_gesture(&gev.key(), &binding.action);
        match try_queue_action(
            &self.actions.cmd_tx,
            &self.actions.repeat_tx,
            &self.actions.end_tx,
            &self.actions.end_pending,
            (binding, gev.clone(), generation),
        ) {
            EnqueueResult::Queued | EnqueueResult::RepeatCoalesced => {
                *self.shared.last_gesture.lock().unwrap() = Some(last);
            }
            EnqueueResult::EndDeferred => {
                self.shared.executor.cancel_active_gesture();
                self.actions.repeat_tx.send_replace(None);
                *self.shared.last_gesture.lock().unwrap() = Some(last);
            }
            EnqueueResult::DroppedWhileEndPending => {
                st.gate.active_key = None;
                st.gate.active_action = None;
                self.shared.physical_active.store(false, Ordering::Relaxed);
            }
            EnqueueResult::CancelRequired => {
                self.shared.executor.errors.fetch_add(1, Ordering::Relaxed);
                self.shared.executor.cancel_active_gesture();
                self.actions.repeat_tx.send_replace(None);
                st.gate.active_key = None;
                st.gate.active_action = None;
                if gev.phase == "end" || gev.phase == "tap" {
                    self.shared.physical_active.store(false, Ordering::Relaxed);
                }
            }
        }
    }

    fn set_mode(&self, st: &mut LoopState, mode: FrameMode) {
        st.mode = mode;
        *self.shared.frame_mode.lock().unwrap() = mode.as_str().to_string();
    }

    fn flush_buffer<S: FrameSink>(&self, st: &mut LoopState, virt: &mut S) {
        for f in std::mem::take(&mut st.buffer) {
            write_frame(virt, &f);
        }
        self.set_mode(st, FrameMode::Forward);
    }

    fn drop_buffer<S: FrameSink>(&self, st: &mut LoopState, virt: &mut S) {
        for f in std::mem::take(&mut st.buffer) {
            forward_button_releases(virt, &f);
        }
    }

    /// Decide what happens to a buffered touch once all fingers are up and
    /// the recognizer has finalized it: swallow it if it triggered (or, for
    /// a corner tap, will trigger) an action, otherwise hand it to the desktop.
    fn resolve_lifted_buffer<S: FrameSink>(
        &self,
        st: &mut LoopState,
        recognizer: &Recognizer,
        virt: &mut S,
        triggered: bool,
    ) {
        if st.mode != FrameMode::Buffer
            || recognizer.active_count() > 0
            || recognizer.has_candidate()
        {
            return;
        }
        let corner_claimed = recognizer
            .pending_corner_tap()
            .is_some_and(|(fingers, ts)| {
                ts >= st.buffer_since
                    && is_bound(&self.shared.cfg.read().unwrap(), &format!("tap_{fingers}"))
            });
        if triggered || corner_claimed {
            self.drop_buffer(st, virt);
            cancel_virtual_contacts(virt, recognizer);
            self.set_mode(st, FrameMode::Forward);
        } else {
            self.flush_buffer(st, virt);
        }
    }

    /// Work that does not depend on new device events: finalize lifts into
    /// silence, expire corner taps, and never stay in buffer/suppress with
    /// no fingers down.
    fn tick<S: FrameSink>(
        &self,
        st: &mut LoopState,
        recognizer: &mut Recognizer,
        virt: &mut Option<S>,
        now_ms: f64,
    ) {
        let gevs = recognizer.poll(now_ms);
        if let Some(v) = virt.as_mut() {
            let triggered = {
                let cfg = self.shared.cfg.read().unwrap();
                gevs.iter()
                    .any(|g| g.phase == "tap" && is_bound(&cfg, &g.key()))
            };
            self.resolve_lifted_buffer(st, recognizer, v, triggered);
        }
        for gev in &gevs {
            self.handle(st, gev);
        }
        self.maybe_log_diag(recognizer, st);
        if st.mode != FrameMode::Forward
            && recognizer.active_count() == 0
            && now_ms - recognizer.last_frame_ts > STUCK_FRAMES_MS
        {
            if let Some(v) = virt.as_mut() {
                if st.mode == FrameMode::Buffer {
                    self.flush_buffer(st, v);
                    release_all_virtual(v, recognizer.current_slot());
                } else {
                    cancel_virtual_contacts(v, recognizer);
                }
            }
            st.buffer.clear();
            self.set_mode(st, FrameMode::Forward);
            log("frame-mode watchdog: released stuck buffer/suppress");
        }
    }

    /// How long the device loop may sleep before `tick` has work to do.
    fn idle_timeout(&self, st: &LoopState, recognizer: &Recognizer, now_ms: f64) -> Duration {
        let stuck = (st.mode != FrameMode::Forward && recognizer.active_count() == 0)
            .then_some(recognizer.last_frame_ts + STUCK_FRAMES_MS);
        match recognizer
            .next_deadline()
            .into_iter()
            .chain(stuck)
            .reduce(f64::min)
        {
            // `tick` acts strictly after the deadline, so round up past it.
            Some(at) => {
                Duration::from_millis((at - now_ms).max(0.0) as u64 + 1).min(CONFIG_CHECK_INTERVAL)
            }
            None => CONFIG_CHECK_INTERVAL,
        }
    }

    fn process_frame<S: FrameSink>(
        &self,
        st: &mut LoopState,
        recognizer: &mut Recognizer,
        virt: &mut Option<S>,
        frame: &[RawEv],
        ts_ms: f64,
    ) {
        let mut gevs: Vec<GestureEvent> = Vec::new();
        for e in frame {
            gevs.extend(recognizer.feed(e.t, e.c, e.v, e.ts));
        }
        self.maybe_log_diag(recognizer, st);
        self.shared
            .frames
            .store(recognizer.frames, Ordering::Relaxed);

        let Some(v) = virt.as_mut() else {
            for g in &gevs {
                self.handle(st, g);
            }
            return;
        };

        let n = recognizer.active_count();
        let (bound_any, flush_needed, hold_tap) = {
            let cfg = self.shared.cfg.read().unwrap();
            let bound = gevs.iter().any(|g| {
                (g.phase == "start" || g.phase == "tap")
                    && cfg.enabled
                    && resolve_binding(&cfg, g).is_some_and(|b| b.action != "none")
            });
            // Taps are only recognized after the last finger is up, so keep
            // a lifting touch buffered while it can still become one.
            let hold = recognizer
                .possible_tap(ts_ms)
                .is_some_and(|fingers| tap_may_be_claimed(&cfg, fingers));
            (bound, gevs.iter().any(|g| g.phase == "start"), hold)
        };

        match st.mode {
            FrameMode::Forward => {
                if n >= 3 && st.prev_n < 3 {
                    st.mode = FrameMode::Buffer;
                    st.buffer = vec![frame.to_vec()];
                    st.buffer_since = ts_ms;
                } else {
                    write_frame(v, frame);
                }
            }
            FrameMode::Buffer => {
                st.buffer.push(frame.to_vec());
                if n == 0 && !recognizer.has_candidate() {
                    self.resolve_lifted_buffer(st, recognizer, v, bound_any);
                } else if bound_any {
                    self.drop_buffer(st, v);
                    st.mode = FrameMode::Suppress;
                } else if flush_needed || (n < 3 && !hold_tap) || ts_ms - st.buffer_since > 1500.0 {
                    self.flush_buffer(st, v);
                }
            }
            FrameMode::Suppress => {
                forward_button_releases(v, frame);
                if n == 0 {
                    st.mode = FrameMode::Forward;
                    st.buffer.clear();
                    cancel_virtual_contacts(v, recognizer);
                }
            }
        }
        *self.shared.frame_mode.lock().unwrap() = st.mode.as_str().to_string();
        for g in &gevs {
            self.handle(st, g);
        }
        st.prev_n = n;
    }
}

pub fn is_touchpad_candidate(
    name: &str,
    direct: bool,
    pointer_like: bool,
    has_mt_slot: bool,
    has_mt_posx: bool,
) -> bool {
    if direct || name == VIRTUAL_NAME {
        return false; // touchscreens (INPUT_PROP_DIRECT) are not touchpads
    }
    has_mt_slot && has_mt_posx && pointer_like
}

fn find_touchpad(cfg: &Config, forced: Option<&str>) -> Option<(PathBuf, evdev::Device)> {
    if let Some(p) = forced {
        if let Ok(d) = evdev::Device::open(p) {
            return Some((PathBuf::from(p), d));
        }
        return None;
    }
    let mut best: Option<(i32, PathBuf, evdev::Device)> = None;
    for (path, dev) in evdev::enumerate() {
        let name = dev.name().unwrap_or("").to_string();
        if name == VIRTUAL_NAME {
            continue;
        }
        let props = dev.properties();
        let direct = props.contains(evdev::PropType::DIRECT);
        let pointer_like = props.contains(evdev::PropType::POINTER)
            || dev
                .supported_keys()
                .map(|keys| keys.contains(evdev::Key(325))) // BTN_TOOL_FINGER
                .unwrap_or(false);
        let (mt_slot, mt_posx) = dev
            .supported_absolute_axes()
            .map(|axes| {
                (
                    axes.contains(evdev::AbsoluteAxisType::ABS_MT_SLOT),
                    axes.contains(evdev::AbsoluteAxisType::ABS_MT_POSITION_X),
                )
            })
            .unwrap_or((false, false));
        if !is_touchpad_candidate(&name, direct, pointer_like, mt_slot, mt_posx) {
            continue;
        }
        let low = name.to_lowercase();
        let mut score = 0;
        if low.contains("touchpad") || low.contains("trackpad") {
            score += 10;
        }
        if !cfg.device.match_name.is_empty() && low.contains(&cfg.device.match_name.to_lowercase())
        {
            score += 20;
        }
        if best.as_ref().map(|(s, _, _)| score > *s).unwrap_or(true) {
            best = Some((score, path, dev));
        }
    }
    best.map(|(_, p, d)| (p, d))
}

#[derive(Clone, Copy)]
pub struct DeviceDims {
    pub min_x: f64,
    pub max_x: f64,
    pub res_x: f64,
    pub min_y: f64,
    pub max_y: f64,
    pub res_y: f64,
}

impl DeviceDims {
    pub fn fallback() -> Self {
        DeviceDims {
            min_x: 0.0,
            max_x: 3831.0,
            res_x: 32.0,
            min_y: 0.0,
            max_y: 2424.0,
            res_y: 32.0,
        }
    }
    pub fn apply_to(&self, cfg: &mut crate::recognizer::RecCfg) {
        cfg.device_min_x = self.min_x;
        cfg.device_width = self.max_x;
        cfg.device_res_x = self.res_x;
        cfg.device_min_y = self.min_y;
        cfg.device_height = self.max_y;
        cfg.device_res_y = self.res_y;
    }
}

fn device_dims(dev: &evdev::Device) -> DeviceDims {
    let fallback = DeviceDims::fallback();
    let Ok(state) = dev.get_abs_state() else {
        return fallback;
    };
    let axis_vals = |primary: evdev::AbsoluteAxisType, fallback_ax: evdev::AbsoluteAxisType| {
        for ax in [primary, fallback_ax] {
            let idx = ax.0 as usize;
            if idx < state.len() && state[idx].maximum > 0 {
                return (
                    state[idx].minimum as f64,
                    state[idx].maximum as f64,
                    state[idx].resolution as f64,
                );
            }
        }
        (0.0, 0.0, 0.0)
    };
    let (min_x, max_x, res_x) = axis_vals(
        evdev::AbsoluteAxisType::ABS_X,
        evdev::AbsoluteAxisType::ABS_MT_POSITION_X,
    );
    let (min_y, max_y, res_y) = axis_vals(
        evdev::AbsoluteAxisType::ABS_Y,
        evdev::AbsoluteAxisType::ABS_MT_POSITION_Y,
    );
    DeviceDims {
        min_x,
        max_x: if max_x > 0.0 { max_x } else { fallback.max_x },
        res_x,
        min_y,
        max_y: if max_y > 0.0 { max_y } else { fallback.max_y },
        res_y,
    }
}

fn create_virtual(dev: &evdev::Device) -> std::io::Result<evdev::uinput::VirtualDevice> {
    let mut builder = evdev::uinput::VirtualDeviceBuilder::new()?.name(VIRTUAL_NAME);
    let keys = virtual_key_set(dev.supported_keys());
    builder = builder.with_keys(&keys)?;
    {
        let props: evdev::AttributeSet<evdev::PropType> = dev.properties().iter().collect();
        builder = builder.with_properties(&props)?;
    }
    if let Some(axes) = dev.supported_absolute_axes() {
        let abs_state = dev.get_abs_state()?;
        for axis in axes.iter() {
            let idx = axis.0 as usize;
            let ai = &abs_state[idx];
            let setup = evdev::UinputAbsSetup::new(
                axis,
                evdev::AbsInfo::new(
                    ai.value,
                    ai.minimum,
                    ai.maximum,
                    ai.fuzz,
                    ai.flat,
                    ai.resolution,
                ),
            );
            builder = builder.with_absolute_axis(&setup)?;
        }
        // Needed by cancel_virtual_contacts; many touchpads lack it.
        if !axes.contains(evdev::AbsoluteAxisType::ABS_MT_TOOL_TYPE) {
            let info = evdev::AbsInfo::new(TOOL_TYPE_FINGER, 0, TOOL_TYPE_PALM, 0, 0, 0);
            builder = builder.with_absolute_axis(&evdev::UinputAbsSetup::new(
                evdev::AbsoluteAxisType::ABS_MT_TOOL_TYPE,
                info,
            ))?;
        }
    }
    builder.build()
}

fn device_loop(
    mut dev: evdev::Device,
    virt: Option<evdev::uinput::VirtualDevice>,
    want_grab: bool,
    shared: Arc<Shared>,
    actions: ActionQueue,
    sig_tx: tokio::sync::mpsc::Sender<String>,
    dims: DeviceDims,
) {
    use std::os::unix::io::AsRawFd;
    let raw_fd = dev.as_raw_fd();
    let dup_fd = match nix::unistd::dup(raw_fd) {
        Ok(f) => f,
        Err(e) => {
            log(&format!("dup failed: {}", e));
            return;
        }
    };
    // evdev's sync Device does not set O_NONBLOCK (only its tokio stream
    // does); without it reader.read() blocks forever after draining,
    // starving poll()-based tap finalization.
    let _ = nix::fcntl::fcntl(
        dup_fd,
        nix::fcntl::FcntlArg::F_SETFL(nix::fcntl::OFlag::O_NONBLOCK),
    );
    let mut reader = {
        use std::os::unix::io::FromRawFd;
        unsafe { std::fs::File::from_raw_fd(dup_fd) }
    };
    let mut recognizer = {
        let mut rc = shared.cfg.read().unwrap().recognizer;
        dims.apply_to(&mut rc);
        {
            let mut c = shared.cfg.write().unwrap();
            dims.apply_to(&mut c.recognizer);
        }
        Recognizer::new(rc)
    };
    let mut st = LoopState::new();
    let mut virt = virt;
    match read_device_snapshot(&dev) {
        Ok(snapshot) => {
            recognizer.resync(snapshot.current_slot, &snapshot.slots);
            st.prev_n = recognizer.active_count();
            shared
                .physical_active
                .store(st.prev_n > 0, Ordering::Relaxed);
            if let Some(v) = virt.as_mut() {
                write_frame(v, &virtual_snapshot_events(&snapshot));
            }
        }
        Err(e) => log(&format!("initial device-state snapshot unavailable: {e}")),
    }
    let ctx = LoopCtx {
        shared: &shared,
        actions: &actions,
        sig_tx: &sig_tx,
    };
    let mut config_mtime: Option<SystemTime> = std::fs::metadata(&shared.config_path)
        .and_then(|m| m.modified())
        .ok();
    let mut config_checked = Instant::now();
    let mut read_buf = vec![0u8; 65536];
    let mut dropping = false;

    loop {
        // config reload: mtime change or explicit request via D-Bus
        let reload_flag = shared.reload_requested.take();
        let mtime_now = if reload_flag || config_checked.elapsed() >= CONFIG_CHECK_INTERVAL {
            config_checked = Instant::now();
            std::fs::metadata(&shared.config_path)
                .and_then(|m| m.modified())
                .ok()
        } else {
            config_mtime
        };
        if reload_flag || mtime_now != config_mtime {
            config_mtime = mtime_now;
            if let Some(mut nc) = load_config_strict(&shared.config_path) {
                dims.apply_to(&mut nc.recognizer);
                recognizer.update_config(nc.recognizer);
                shared.executor.set_desktop(nc.desktop_preset.clone());
                let grab_now = grab_wanted(&nc);
                // If the reload disables gestures or changes/removes the
                // in-flight gesture's binding, cancel it right away (held
                // keys released, queued stale events generation-gated out)
                // instead of waiting for a next gesture.
                let gesture_broken = !nc.enabled
                    || match (&st.gate.active_key, &st.gate.active_action) {
                        (Some(k), Some(a)) => match nc.bindings.get(k) {
                            Some(b) => &b.action != a || b.action == "none",
                            None => true,
                        },
                        _ => false,
                    };
                *shared.cfg.write().unwrap() = nc;
                shared.executor.reset_cont();
                log("config reloaded");
                if gesture_broken {
                    shared.executor.cancel_active_gesture();
                    shared.physical_active.store(false, Ordering::Relaxed);
                    st.gate.active_key = None;
                    st.gate.active_action = None;
                    log("active gesture cancelled by config reload");
                }
                if grab_changed(want_grab, &shared.cfg.read().unwrap()) {
                    log(&format!(
                        "device.grab changed ({want_grab} -> {grab_now}); restarting device session"
                    ));
                    if st.mode == FrameMode::Buffer {
                        let buf = std::mem::take(&mut st.buffer);
                        if let Some(v) = virt.as_mut() {
                            for f in &buf {
                                write_frame(v, f);
                            }
                        }
                    }
                    if let Some(v) = virt.as_mut() {
                        if st.mode == FrameMode::Suppress {
                            cancel_virtual_contacts(v, &recognizer);
                        } else {
                            release_all_virtual(v, recognizer.current_slot());
                        }
                    }
                    shared.executor.cancel_active_gesture();
                    if virt.is_some() {
                        let _ = dev.ungrab();
                    }
                    return;
                }
            }
        }

        ctx.tick(&mut st, &mut recognizer, &mut virt, epoch_ms());

        let timeout = ctx.idle_timeout(&st, &recognizer, epoch_ms());
        let device = unsafe { BorrowedFd::borrow_raw(raw_fd) };
        let ready = wait_for_events(device, &shared.reload_requested, timeout);
        if ready.intersects(PollFlags::POLLHUP | PollFlags::POLLERR | PollFlags::POLLNVAL) {
            log("device hangup/error; ending session for rescan");
            return;
        }
        if !ready.contains(PollFlags::POLLIN) {
            continue;
        }
        if shared.busy.swap(true, Ordering::Relaxed) {
            continue; // reentrancy guard (should not happen single-threaded)
        }
        // drain available events (fd is O_NONBLOCK via evdev crate)
        use std::io::Read;
        loop {
            match reader.read(&mut read_buf) {
                Ok(0) => break,
                Ok(n) => {
                    shared.io_calls.fetch_add(1, Ordering::Relaxed);
                    let mut off = 0usize;
                    while off + 24 <= n {
                        let sec = i64::from_le_bytes(read_buf[off..off + 8].try_into().unwrap());
                        let usec =
                            i64::from_le_bytes(read_buf[off + 8..off + 16].try_into().unwrap());
                        let t =
                            u16::from_le_bytes(read_buf[off + 16..off + 18].try_into().unwrap());
                        let c =
                            u16::from_le_bytes(read_buf[off + 18..off + 20].try_into().unwrap());
                        let v =
                            i32::from_le_bytes(read_buf[off + 20..off + 24].try_into().unwrap());
                        let ts = sec as f64 * 1000.0 + usec as f64 / 1000.0;
                        if t == EV_SYN && c == SYN_DROPPED {
                            shared.executor.cancel_active_gesture();
                            if let Some(v) = virt.as_mut() {
                                release_all_virtual_with_keys(
                                    v,
                                    recognizer.current_slot(),
                                    &supported_key_codes(&dev),
                                );
                            }
                            recognizer.reset();
                            st.pending.clear();
                            st.buffer.clear();
                            st.mode = FrameMode::Forward;
                            st.prev_n = 0;
                            *shared.frame_mode.lock().unwrap() = "forward".to_string();
                            st.gate.active_key = None;
                            st.gate.active_action = None;
                            shared.physical_active.store(false, Ordering::Relaxed);
                            dropping = true;
                            log("SYN_DROPPED: dropped partial frame, resyncing at next SYN_REPORT");
                            off += 24;
                            continue;
                        }
                        if dropping {
                            if t == EV_SYN && c == SYN_REPORT {
                                dropping = false;
                                match read_device_snapshot(&dev) {
                                    Ok(snapshot) => {
                                        recognizer.resync(snapshot.current_slot, &snapshot.slots);
                                        st.prev_n = recognizer.active_count();
                                        shared
                                            .physical_active
                                            .store(st.prev_n > 0, Ordering::Relaxed);
                                        if let Some(v) = virt.as_mut() {
                                            write_frame(v, &virtual_snapshot_events(&snapshot));
                                        }
                                        log("SYN_DROPPED: device state resynchronized");
                                    }
                                    Err(e) => {
                                        log(&format!(
                                            "SYN_DROPPED: failed to read device state: {e}"
                                        ));
                                    }
                                }
                            }
                            off += 24;
                            continue;
                        }
                        st.pending.push(RawEv { t, c, v, ts });
                        if t == EV_SYN && c == SYN_REPORT {
                            let frame = std::mem::take(&mut st.pending);
                            ctx.process_frame(&mut st, &mut recognizer, &mut virt, &frame, ts);
                        }
                        off += 24;
                    }
                }
                Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => break,
                Err(e) => {
                    shared.busy.store(false, Ordering::Relaxed);
                    log(&format!("device read failed (session ended): {}", e));
                    return;
                }
            }
        }
        shared.busy.store(false, Ordering::Relaxed);
        shared.frames.store(recognizer.frames, Ordering::Relaxed);
        let _ = &mut dev;
    }
}

struct DaemonApi {
    shared: Arc<Shared>,
}

#[zbus::interface(name = "io.github.GestureFlow.Daemon")]
impl DaemonApi {
    async fn reload(&self) -> bool {
        if load_config_strict(&self.shared.config_path).is_some() {
            self.shared.reload_requested.request();
            true
        } else {
            false
        }
    }

    async fn get_status(&self) -> String {
        self.shared.status_json()
    }

    async fn test_gesture(&self, key: String) -> bool {
        let Some((kind, fingers, dir)) = parse_gesture_key(&key) else {
            return false;
        };
        let now = epoch_ms();
        let d = dir.clone().unwrap_or_default();
        let s = if d == "left" || d == "up" { -1.0 } else { 1.0 };
        let mk =
            |kind: &str, fingers: u32, dir: &str, phase: &str, dist: f64, ts: f64| GestureEvent {
                kind: kind.into(),
                fingers,
                direction: dir.into(),
                phase: phase.into(),
                distance: dist,
                timestamp_ms: ts,
            };
        let evs: Vec<GestureEvent> = match kind.as_str() {
            "tap" => vec![mk("tap", fingers, "", "tap", 0.0, now)],
            "cornerdbl" => vec![mk("corner_double", 3, &d, "tap", 0.0, now)],
            "pinch" => {
                let ps = if d == "out" { 1.0 } else { -1.0 };
                vec![
                    mk("pinch", fingers, &d, "start", ps * 0.12, now),
                    mk("pinch", fingers, &d, "repeat", ps * 0.40, now + 350.0),
                    mk("pinch", fingers, &d, "end", ps * 0.40, now + 420.0),
                ]
            }
            "corner" => vec![mk("corner", fingers, &d, "tap", 0.0, now)],
            _ => vec![
                mk(&kind, fingers, &d, "start", s * 160.0, now),
                mk(&kind, fingers, &d, "repeat", s * 620.0, now + 350.0),
                mk(&kind, fingers, &d, "end", s * 620.0, now + 420.0),
            ],
        };
        if self.shared.physical_active.load(Ordering::Relaxed) {
            return false;
        }
        let cfg_snapshot = self.shared.cfg.read().unwrap().clone();
        if !cfg_snapshot.enabled {
            return false;
        }
        let mut gate = GateState::default();
        let mut accepted_any = false;
        let mut failed = false;
        for ev in &evs {
            self.shared.recognized.fetch_add(1, Ordering::Relaxed);
            if let Some(conn) = &self.shared.conn {
                let _ = conn
                    .emit_signal(
                        None::<&str>,
                        DBUS_PATH,
                        DBUS_NAME,
                        "GestureDetected",
                        &format!("{}|{}", ev.key(), ev.phase),
                    )
                    .await;
            }
            let Some(binding) = resolve_binding(&cfg_snapshot, ev) else {
                if ev.phase == "end" {
                    self.shared.executor.release_all();
                }
                failed = true;
                continue;
            };
            if binding.action == "none" {
                if ev.phase == "end" {
                    self.shared.executor.release_all();
                }
                failed = true;
                continue;
            }
            if !gate_decision(true, &binding, ev, &mut gate) {
                continue;
            }
            accepted_any = true;
            *self.shared.last_gesture.lock().unwrap() =
                Some(format_last_gesture(&ev.key(), &binding.action));
            if !self.shared.executor.dispatch(&binding, ev).await {
                failed = true;
            }
        }
        accepted_any && !failed
    }

    async fn set_enabled(&self, enabled: bool) -> bool {
        let mut cfg = self.shared.cfg.read().unwrap().clone();
        cfg.enabled = enabled;
        match cfg.save_enabled(&self.shared.config_path, enabled) {
            Ok(()) => {
                self.shared.reload_requested.request();
                true
            }
            Err(_) => false,
        }
    }
}

fn x_display_from_socket_names(names: impl IntoIterator<Item = String>) -> Option<String> {
    let mut displays = names.into_iter().filter_map(|name| {
        let number = name.strip_prefix('X')?;
        if number.is_empty() || !number.bytes().all(|byte| byte.is_ascii_digit()) {
            return None;
        }
        Some(format!(":{number}"))
    });
    let display = displays.next()?;
    displays.next().is_none().then_some(display)
}

fn ensure_session_env() {
    let uid = unsafe { libc::getuid() };
    if std::env::var("WAYLAND_DISPLAY").is_err() {
        if let Ok(entries) = std::fs::read_dir(format!("/run/user/{}", uid)) {
            for e in entries.flatten() {
                let name = e.file_name().to_string_lossy().to_string();
                if name.starts_with("wayland-") && !name.ends_with(".lock") {
                    std::env::set_var("WAYLAND_DISPLAY", name);
                    break;
                }
            }
        }
    }
    if std::env::var("DISPLAY").is_err() {
        if let Ok(entries) = std::fs::read_dir("/tmp/.X11-unix") {
            let names = entries
                .flatten()
                .map(|entry| entry.file_name().to_string_lossy().into_owned());
            // Socket enumeration order does not identify the current user's
            // graphical session. Only infer DISPLAY when exactly one exists.
            if let Some(display) = x_display_from_socket_names(names) {
                std::env::set_var("DISPLAY", display);
            }
        }
    }
}

#[cfg(test)]
mod session_env_tests {
    use super::x_display_from_socket_names;

    #[test]
    fn x_display_fallback_requires_one_unambiguous_socket() {
        assert_eq!(
            x_display_from_socket_names(vec!["X0".to_string()]),
            Some(":0".to_string())
        );
        assert_eq!(
            x_display_from_socket_names(vec!["X0".to_string(), "X1".to_string()]),
            None
        );
    }

    #[test]
    fn x_display_fallback_ignores_non_socket_names() {
        assert_eq!(
            x_display_from_socket_names(vec!["X0.lock".to_string(), "README".to_string()]),
            None
        );
    }
}

/// Record the running desktop for the "auto" preset. The shell may claim its
/// bus name after this service starts, so keep looking for a short while.
fn detect_desktop(executor: &Arc<Executor>, conn: Option<zbus::Connection>) {
    let xdg = std::env::var("XDG_CURRENT_DESKTOP").unwrap_or_default();
    if !xdg.is_empty() {
        let found = desktop::preset_from_xdg(&xdg);
        log(&format!(
            "desktop: {} (XDG_CURRENT_DESKTOP={xdg})",
            found.unwrap_or("not recognized, using COSMIC shortcuts")
        ));
        executor.set_detected_desktop(found.map(Into::into));
        return;
    }
    let Some(conn) = conn else {
        return;
    };
    let executor = executor.clone();
    tokio::spawn(async move {
        for _ in 0..15 {
            if let Some(found) = desktop::preset_from_bus(&conn).await {
                log(&format!("desktop: {found} (session bus)"));
                executor.set_detected_desktop(Some(found.into()));
                return;
            }
            tokio::time::sleep(std::time::Duration::from_secs(2)).await;
        }
        log("desktop: not detected, using COSMIC shortcuts");
    });
}

#[tokio::main(flavor = "multi_thread", worker_threads = 4)]
async fn main() {
    let mut config_path = config::default_config_path();
    let mut forced_device: Option<String> = None;
    let mut no_dbus = false;
    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "--version" || a == "-V") {
        println!("gestureflow-daemon {}", env!("CARGO_PKG_VERSION"));
        return;
    }
    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--config" if i + 1 < args.len() => {
                config_path = PathBuf::from(&args[i + 1]);
                i += 2;
            }
            "--device" if i + 1 < args.len() => {
                forced_device = Some(args[i + 1].clone());
                i += 2;
            }
            "--no-dbus" => {
                no_dbus = true;
                i += 1;
            }
            _ => i += 1,
        }
    }

    ensure_session_env();

    if !config_path.exists() {
        let cfg = Config::default();
        if cfg.save(&config_path).is_ok() {
            log(&format!(
                "created default config at {}",
                config_path.display()
            ));
        }
    }
    let initial_cfg = load_config(&config_path);
    if forced_device.is_some() {
        // applied below via find override
    }

    let conn = zbus::Connection::session().await.ok();
    let executor = Executor::new(conn.clone()).await;
    executor.set_desktop(initial_cfg.desktop_preset.clone());
    detect_desktop(&executor, conn.clone());
    let shared = Arc::new(Shared {
        cfg: RwLock::new(initial_cfg.clone()),
        config_path: config_path.clone(),
        device_path: Mutex::new(None),
        device_name: Mutex::new(None),
        started: Instant::now(),
        recognized: AtomicU64::new(0),
        frames: AtomicU64::new(0),
        io_calls: AtomicU64::new(0),
        busy: AtomicBool::new(false),
        frame_mode: Mutex::new("forward".into()),
        reload_requested: ReloadSignal::new(),
        physical_active: AtomicBool::new(false),
        last_gesture: Mutex::new(None),
        executor: executor.clone(),
        conn: conn.clone(),
    });

    let (cmd_tx, mut cmd_rx) = tokio::sync::mpsc::channel::<ActionCommand>(64);
    let (repeat_tx, mut repeat_rx) = tokio::sync::watch::channel::<Option<ActionCommand>>(None);
    let (end_tx, mut end_rx) = tokio::sync::mpsc::channel::<ActionCommand>(1);
    let end_pending = Arc::new(AtomicBool::new(false));
    let action_queue = ActionQueue {
        cmd_tx: cmd_tx.clone(),
        repeat_tx: repeat_tx.clone(),
        end_tx: end_tx.clone(),
        end_pending: end_pending.clone(),
    };
    let (sig_tx, mut sig_rx) = tokio::sync::mpsc::channel::<String>(64);
    {
        let ex = executor.clone();
        let end_pending = end_pending.clone();
        tokio::spawn(async move {
            loop {
                tokio::select! {
                    biased;
                    command = end_rx.recv() => {
                        let Some((binding, event, _generation)) = command else {
                            break;
                        };
                        end_pending.store(false, Ordering::Release);
                        ex.dispatch(&binding, &event).await;
                    }
                    command = cmd_rx.recv() => {
                        let Some((binding, event, generation)) = command else {
                            break;
                        };
                        ex.dispatch_gated(&binding, &event, generation).await;
                    }
                    changed = repeat_rx.changed() => {
                        if changed.is_err() {
                            break;
                        }
                        let command = repeat_rx.borrow_and_update().clone();
                        if let Some((binding, event, generation)) = command {
                            ex.dispatch_gated(&binding, &event, generation).await;
                        }
                    }
                }
            }
        });
    }
    if let Some(c) = conn.clone() {
        tokio::spawn(async move {
            while let Some(info) = sig_rx.recv().await {
                let _ = tokio::time::timeout(
                    std::time::Duration::from_secs(2),
                    c.emit_signal(None::<&str>, DBUS_PATH, DBUS_NAME, "GestureDetected", &info),
                )
                .await;
            }
        });
    }

    // Device session thread: find -> grab -> run; on fatal device errors
    // (ENODEV after suspend/resume, disconnect) release and rescan.
    {
        let shared2 = shared.clone();
        let forced0 = forced_device.clone();
        std::thread::spawn(move || loop {
            let (dev_path, mut dev) = loop {
                if shared2.reload_requested.take() {
                    reload_without_device(&shared2);
                }
                let cfg_now = shared2.cfg.read().unwrap().clone();
                let forced = forced0.clone().or_else(|| cfg_now.device.path.clone());
                match find_touchpad(&cfg_now, forced.as_deref()) {
                    Some(x) => break x,
                    None => {
                        log("no touchpad found; retrying in 2s");
                        std::thread::sleep(std::time::Duration::from_secs(2));
                    }
                }
            };
            let dims = device_dims(&dev);
            let dev_name = dev.name().unwrap_or("").to_string();
            *shared2.device_path.lock().unwrap() = Some(dev_path.display().to_string());
            *shared2.device_name.lock().unwrap() = Some(dev_name.clone());
            let want_grab = {
                let c = shared2.cfg.read().unwrap();
                c.device.grab && c.device.virtual_forward
            };
            let mut virt: Option<evdev::uinput::VirtualDevice> = None;
            let mut grabbing = false;
            if want_grab {
                match create_virtual(&dev) {
                    Ok(v) => {
                        virt = Some(v);
                        match dev.grab() {
                            Ok(()) => {
                                grabbing = true;
                                log(&format!(
                                    "grab+virtual forwarding active: {} @ {}",
                                    dev_name,
                                    dev_path.display()
                                ));
                            }
                            Err(e) => {
                                log(&format!("grab failed ({}); continuing passive", e));
                                virt = None;
                            }
                        }
                    }
                    Err(e) => log(&format!("virtual setup failed ({}); continuing passive", e)),
                }
            }
            if !grabbing {
                log(&format!(
                    "listening (passive): {} @ {}",
                    dev_name,
                    dev_path.display()
                ));
            }
            device_loop(
                dev,
                virt,
                want_grab,
                shared2.clone(),
                action_queue.clone(),
                sig_tx.clone(),
                dims,
            );
            shared2.executor.cancel_active_gesture();
            shared2.physical_active.store(false, Ordering::Relaxed);
            *shared2.device_path.lock().unwrap() = None;
            *shared2.device_name.lock().unwrap() = None;
            log("device session ended (suspend/disconnect?); rescanning in 2s");
            std::thread::sleep(std::time::Duration::from_secs(2));
        });
    }

    if !no_dbus {
        match build_dbus_connection(shared.clone()).await {
            Ok(()) => log("D-Bus API ready"),
            Err(e) => log(&format!("D-Bus API unavailable: {}", e)),
        }
    }

    log("running (Ctrl+C / SIGTERM to stop)");
    let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).ok();
    tokio::select! {
        _ = tokio::signal::ctrl_c() => {}
        _ = async { match term.as_mut() { Some(t) => { t.recv().await; }, None => std::future::pending::<()>().await } } => {}
    }
    log("shutting down");
    executor.shutdown();
    std::process::exit(0);
}

async fn build_dbus_connection(
    shared: Arc<Shared>,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let api = DaemonApi { shared };
    let _conn = zbus::connection::Builder::session()?
        .name(DBUS_NAME)?
        .serve_at(DBUS_PATH, api)?
        .build()
        .await?;
    // keep the connection alive for the process lifetime by leaking it
    // into a static (the process runs until signalled).
    Box::leak(Box::new(_conn));
    Ok(())
}

#[cfg(test)]
mod virtual_release_tests {
    use super::{
        virtual_key_set, virtual_release_events, DeviceSnapshot, ABS_MT_POSITION_X,
        ABS_MT_POSITION_Y, ABS_MT_SLOT, ABS_MT_TRACKING_ID,
    };
    use crate::recognizer::SlotSnapshot;

    #[test]
    fn release_frame_releases_tool_keys_and_restores_physical_slot() {
        let physical_slot = 4;
        let events = virtual_release_events(physical_slot);

        for code in [330, 325, 328, 333, 334, 335] {
            assert!(
                events
                    .iter()
                    .any(|event| event.t == 1 && event.c == code && event.v == 0),
                "key code {code} was not released"
            );
        }

        let last_slot = events
            .iter()
            .rev()
            .find(|event| event.t == 3 && event.c == ABS_MT_SLOT)
            .expect("release frame should select an MT slot");
        assert_eq!(last_slot.v, physical_slot);
    }

    #[test]
    fn virtual_device_advertises_releasable_touch_keys() {
        let keys = virtual_key_set(None);
        for code in [330, 325, 328, 333, 334, 335] {
            assert!(keys.contains(evdev::Key(code)));
        }
    }

    #[test]
    fn dropped_frame_release_clears_supported_keys_without_duplicates() {
        let events = super::virtual_release_events_with_keys(2, &[272, 330, 272]);
        let released = events
            .iter()
            .filter(|event| event.t == 1 && event.c == 272 && event.v == 0)
            .count();
        assert_eq!(released, 1);
    }

    #[test]
    fn snapshot_frame_restores_contacts_keys_and_active_slot() {
        let snapshot = DeviceSnapshot {
            current_slot: 2,
            slots: vec![SlotSnapshot {
                slot: 2,
                tracking_id: 17,
                x: 1200,
                y: 800,
                pressure: Some(5),
                tool_type: Some(1),
            }],
            pressed_keys: vec![330],
        };
        let events = super::virtual_snapshot_events(&snapshot);

        for (event_type, code, value) in [
            (3, ABS_MT_SLOT, 2),
            (3, ABS_MT_TRACKING_ID, 17),
            (3, ABS_MT_POSITION_X, 1200),
            (3, ABS_MT_POSITION_Y, 800),
            (1, 330, 1),
        ] {
            assert!(events
                .iter()
                .any(|event| { event.t == event_type && event.c == code && event.v == value }));
        }
        assert_eq!(
            events
                .iter()
                .rev()
                .find(|event| event.t == 3 && event.c == ABS_MT_SLOT)
                .unwrap()
                .v,
            2
        );
    }
}

#[cfg(test)]
mod candidate_tests {
    use super::is_touchpad_candidate;

    #[test]
    fn rejects_touchscreens() {
        assert!(!is_touchpad_candidate(
            "ELAN Touchpad",
            true,
            true,
            true,
            true
        ));
        assert!(!is_touchpad_candidate(
            "Goodix Touchscreen",
            true,
            false,
            true,
            true
        ));
    }

    #[test]
    fn accepts_touchpads() {
        assert!(is_touchpad_candidate(
            "ELAN0787:00 04F3:321A Touchpad",
            false,
            true,
            true,
            true
        ));
        assert!(is_touchpad_candidate(
            "Synaptics TM3276",
            false,
            true,
            true,
            true
        )); // BTN_TOOL_FINGER counts as pointer-like
        assert!(!is_touchpad_candidate(
            "Generic Device",
            false,
            false,
            true,
            true
        ));
        assert!(!is_touchpad_candidate(
            "Some Mouse",
            false,
            true,
            false,
            true
        ));
        assert!(!is_touchpad_candidate(
            "GestureFlow Virtual Touchpad",
            false,
            true,
            true,
            true
        ));
    }
}

#[cfg(test)]
mod status_tests {
    use super::*;

    #[test]
    fn format_last_gesture_text() {
        assert_eq!(
            format_last_gesture("swipe_4_right", "volume_up"),
            "swipe_4_right -> volume_up"
        );
    }

    #[test]
    fn grab_change_detection() {
        let mut cfg = Config::default();
        assert!(grab_wanted(&cfg));
        assert!(!grab_changed(true, &cfg));

        cfg.device.grab = false;
        assert!(!grab_wanted(&cfg));
        assert!(grab_changed(true, &cfg));
        assert!(!grab_changed(false, &cfg));

        cfg.device.grab = true;
        cfg.device.virtual_forward = false;
        assert!(!grab_wanted(&cfg));
        assert!(grab_changed(true, &cfg));
    }

    #[test]
    fn strict_load_rejects_corrupt_and_missing_files() {
        let dir = std::env::temp_dir();
        let bad = dir.join("gestureflow-test-corrupt.json");
        std::fs::write(&bad, "{not json").unwrap();
        assert!(load_config_strict(&bad).is_none());
        let missing = dir.join("gestureflow-test-missing.json");
        assert!(load_config_strict(&missing).is_none());
        let good = dir.join("gestureflow-test-good.json");
        std::fs::write(&good, r#"{"enabled": false}"#).unwrap();
        let cfg = load_config_strict(&good).expect("valid config loads");
        assert!(!cfg.enabled);
        assert_eq!(
            cfg.bindings.get("tap_2").map(|b| b.action.as_str()),
            Some("none")
        );
        let _ = std::fs::remove_file(&bad);
        let _ = std::fs::remove_file(&good);
    }

    #[tokio::test]
    async fn reload_rejects_unreadable_or_invalid_config_and_accepts_valid_config() {
        let config_path = std::env::temp_dir().join(format!(
            "gestureflow-test-reload-missing-{}.json",
            std::process::id()
        ));
        let _ = std::fs::remove_file(&config_path);
        let shared = Arc::new(Shared {
            cfg: RwLock::new(Config::default()),
            config_path: config_path.clone(),
            device_path: Mutex::new(None),
            device_name: Mutex::new(None),
            started: Instant::now(),
            recognized: AtomicU64::new(0),
            frames: AtomicU64::new(0),
            io_calls: AtomicU64::new(0),
            busy: AtomicBool::new(false),
            frame_mode: Mutex::new("forward".into()),
            reload_requested: ReloadSignal::new(),
            physical_active: AtomicBool::new(false),
            last_gesture: Mutex::new(None),
            executor: Executor::new(None).await,
            conn: None,
        });
        let api = DaemonApi {
            shared: shared.clone(),
        };

        assert!(!api.reload().await);
        assert!(!shared.reload_requested.take());
        std::fs::write(&config_path, "{invalid json").unwrap();
        assert!(!api.reload().await);
        assert!(!shared.reload_requested.take());
        std::fs::write(&config_path, r#"{"enabled":false}"#).unwrap();
        assert!(api.reload().await);
        assert!(shared.reload_requested.take());
        let _ = std::fs::remove_file(config_path);
    }

    #[tokio::test]
    async fn reload_without_device_updates_executor_desktop_preset() {
        let config_path = std::env::temp_dir().join(format!(
            "gestureflow-test-no-device-reload-{}.json",
            std::process::id()
        ));
        std::fs::write(&config_path, r#"{"desktop_preset":"gnome"}"#).unwrap();
        let shared = Shared {
            cfg: RwLock::new(Config::default()),
            config_path: config_path.clone(),
            device_path: Mutex::new(None),
            device_name: Mutex::new(None),
            started: Instant::now(),
            recognized: AtomicU64::new(0),
            frames: AtomicU64::new(0),
            io_calls: AtomicU64::new(0),
            busy: AtomicBool::new(false),
            frame_mode: Mutex::new("forward".into()),
            reload_requested: ReloadSignal::new(),
            physical_active: AtomicBool::new(false),
            last_gesture: Mutex::new(None),
            executor: Executor::new(None).await,
            conn: None,
        };

        assert!(reload_without_device(&shared));
        assert_eq!(shared.cfg.read().unwrap().desktop_preset, "gnome");
        assert_eq!(shared.executor.effective_desktop(), "gnome");
        let _ = std::fs::remove_file(config_path);
    }

    #[tokio::test]
    async fn status_json_includes_last_gesture() {
        let executor = Executor::new(None).await;
        let shared = Shared {
            cfg: RwLock::new(Config::default()),
            config_path: PathBuf::from("config.json"),
            device_path: Mutex::new(None),
            device_name: Mutex::new(None),
            started: Instant::now(),
            recognized: AtomicU64::new(0),
            frames: AtomicU64::new(0),
            io_calls: AtomicU64::new(0),
            busy: AtomicBool::new(false),
            frame_mode: Mutex::new("forward".into()),
            reload_requested: ReloadSignal::new(),
            physical_active: AtomicBool::new(false),
            last_gesture: Mutex::new(None),
            executor,
            conn: None,
        };
        let v: serde_json::Value = serde_json::from_str(&shared.status_json()).unwrap();
        assert!(v["last_gesture"].is_null());

        *shared.last_gesture.lock().unwrap() =
            Some(format_last_gesture("swipe_4_right", "volume_up"));
        let v: serde_json::Value = serde_json::from_str(&shared.status_json()).unwrap();
        assert_eq!(v["last_gesture"], "swipe_4_right -> volume_up");
    }
}

#[cfg(test)]
mod gate_tests {
    use super::*;

    fn binding(json: serde_json::Value) -> Binding {
        serde_json::from_value(json).unwrap()
    }

    fn ev(phase: &str, dist: f64, ts: f64) -> GestureEvent {
        GestureEvent {
            kind: "swipe".into(),
            fingers: 5,
            direction: "right".into(),
            phase: phase.into(),
            distance: dist,
            timestamp_ms: ts,
        }
    }

    fn accepted(enabled: bool, b: &Binding, evs: &[GestureEvent]) -> Vec<String> {
        // Run the same sequence through two fresh gate states (physical
        // and synthetic paths) and require identical acceptances.
        let run = |state: &mut GateState| -> Vec<String> {
            evs.iter()
                .filter(|e| gate_decision(enabled, b, e, state))
                .map(|e| e.phase.clone())
                .collect()
        };
        let physical = run(&mut GateState::default());
        let synthetic = run(&mut GateState::default());
        assert_eq!(physical, synthetic);
        physical
    }

    #[test]
    fn non_repeat_swipe_accepts_start_and_end_only() {
        // Default swipe_5_right: workspace_next without repeat.
        let b = binding(serde_json::json!({"action": "workspace_next"}));
        let evs = vec![
            ev("start", 160.0, 0.0),
            ev("repeat", 300.0, 16.0),
            ev("end", 300.0, 32.0),
        ];
        assert_eq!(accepted(true, &b, &evs), ["start", "end"]);
    }

    #[test]
    fn once_mode_rejects_repeats() {
        let b = binding(
            serde_json::json!({"action": "volume_up", "repeat": true, "step_mode": "once"}),
        );
        let evs = vec![
            ev("start", 160.0, 0.0),
            ev("repeat", 300.0, 16.0),
            ev("repeat", 500.0, 32.0),
            ev("end", 500.0, 48.0),
        ];
        assert_eq!(accepted(true, &b, &evs), ["start", "end"]);
    }

    #[test]
    fn step_mode_below_and_above_threshold() {
        let b = binding(serde_json::json!({
            "action": "workspace_next", "repeat": true,
            "step_mode": "step", "step_px": 260
        }));
        let evs = vec![
            ev("start", 160.0, 0.0),
            ev("repeat", 300.0, 16.0),
            ev("repeat", 500.0, 32.0),
            ev("repeat", 600.0, 48.0),
            ev("end", 600.0, 64.0),
        ];
        assert_eq!(accepted(true, &b, &evs), ["start", "repeat", "end"]);
    }

    #[test]
    fn repeat_ms_throttles_repeats() {
        let b =
            binding(serde_json::json!({"action": "volume_up", "repeat": true, "repeat_ms": 100}));
        let evs = vec![
            ev("start", 160.0, 0.0),
            ev("repeat", 300.0, 50.0),
            ev("repeat", 400.0, 150.0),
            ev("end", 400.0, 200.0),
        ];
        assert_eq!(accepted(true, &b, &evs), ["start", "repeat", "end"]);
    }

    #[test]
    fn continuous_actions_repeat_without_repeat_flag() {
        let b = binding(serde_json::json!({"action": "brightness_up"}));
        let evs = vec![
            ev("start", 160.0, 0.0),
            ev("repeat", 300.0, 16.0),
            ev("end", 300.0, 32.0),
        ];
        assert_eq!(accepted(true, &b, &evs), ["start", "repeat", "end"]);
    }

    #[test]
    fn disabled_and_none_reject_everything() {
        let b = binding(serde_json::json!({"action": "volume_up", "repeat": true}));
        let evs = vec![ev("start", 160.0, 0.0), ev("end", 160.0, 16.0)];
        assert!(accepted(false, &b, &evs).is_empty());

        let none = binding(serde_json::json!({"action": "none"}));
        assert!(accepted(true, &none, &evs).is_empty());
    }

    #[test]
    fn saturated_action_queue_coalesces_repeats_and_defers_end() {
        let (tx, _rx) = tokio::sync::mpsc::channel(1);
        let (repeat_tx, repeat_rx) = tokio::sync::watch::channel(None);
        let (end_tx, mut end_rx) = tokio::sync::mpsc::channel(1);
        let end_pending = AtomicBool::new(false);
        let b = binding(serde_json::json!({"action": "volume_up", "repeat": true}));

        assert_eq!(
            try_queue_action(
                &tx,
                &repeat_tx,
                &end_tx,
                &end_pending,
                (b.clone(), ev("start", 100.0, 0.0), 1)
            ),
            EnqueueResult::Queued
        );
        assert_eq!(
            try_queue_action(
                &tx,
                &repeat_tx,
                &end_tx,
                &end_pending,
                (b.clone(), ev("repeat", 200.0, 16.0), 1)
            ),
            EnqueueResult::RepeatCoalesced
        );
        assert_eq!(
            try_queue_action(
                &tx,
                &repeat_tx,
                &end_tx,
                &end_pending,
                (b.clone(), ev("repeat", 300.0, 32.0), 1)
            ),
            EnqueueResult::RepeatCoalesced
        );
        assert_eq!(repeat_rx.borrow().as_ref().unwrap().1.distance, 300.0);

        assert_eq!(
            try_queue_action(
                &tx,
                &repeat_tx,
                &end_tx,
                &end_pending,
                (b.clone(), ev("end", 300.0, 48.0), 1)
            ),
            EnqueueResult::EndDeferred
        );
        assert!(repeat_rx.borrow().is_none());
        assert!(end_pending.load(Ordering::Acquire));
        assert_eq!(
            try_queue_action(
                &tx,
                &repeat_tx,
                &end_tx,
                &end_pending,
                (b, ev("start", 120.0, 64.0), 2)
            ),
            EnqueueResult::DroppedWhileEndPending
        );
        let deferred_end = end_rx.try_recv().unwrap();
        assert_eq!(deferred_end.1.phase, "end");
        end_pending.store(false, Ordering::Release);
    }
}

#[cfg(test)]
mod frame_gate_tests {
    use super::*;

    const BTN_LEFT: u16 = 0x110;
    type Ev = (u16, u16, i32);

    /// Records what the desktop would see, applying the kernel's
    /// "only report changes" filtering for contacts, tool types and keys.
    #[derive(Default)]
    struct Desktop {
        slot: i32,
        contacts: HashMap<i32, i32>,
        palms: HashMap<i32, bool>,
        keys: HashMap<u16, i32>,
        max_contacts: usize,
        presses: usize,
        /// Contacts lifted without being cancelled as a palm first.
        plain_lifts: usize,
    }

    impl FrameSink for Desktop {
        fn emit_events(&mut self, events: &[evdev::InputEvent]) {
            for e in events {
                match (e.event_type().0, e.code(), e.value()) {
                    (EV_ABS, ABS_MT_SLOT, v) => self.slot = v,
                    (EV_ABS, ABS_MT_TOOL_TYPE, v) => {
                        self.palms.insert(self.slot, v == TOOL_TYPE_PALM);
                    }
                    (EV_ABS, ABS_MT_TRACKING_ID, -1) => {
                        if self.contacts.remove(&self.slot).is_some()
                            && !self.palms.get(&self.slot).unwrap_or(&false)
                        {
                            self.plain_lifts += 1;
                        }
                    }
                    (EV_ABS, ABS_MT_TRACKING_ID, id) => {
                        self.contacts.insert(self.slot, id);
                    }
                    (EV_KEY, code, v) => {
                        if v == 1 && MOUSE_BUTTONS.contains(&code) {
                            self.presses += 1;
                        }
                        self.keys.insert(code, v);
                    }
                    _ => {}
                }
            }
            self.max_contacts = self.max_contacts.max(self.contacts.len());
        }
    }

    impl Desktop {
        fn assert_idle(&self) {
            assert!(self.contacts.is_empty(), "contacts left down");
            assert!(self.palms.values().all(|p| !p), "slot left as palm");
            assert!(self.keys.values().all(|v| *v == 0), "key left pressed");
        }
    }

    struct Rig {
        shared: Arc<Shared>,
        actions: ActionQueue,
        cmd_rx: tokio::sync::mpsc::Receiver<ActionCommand>,
        sig_tx: tokio::sync::mpsc::Sender<String>,
        recognizer: Recognizer,
        st: LoopState,
        desktop: Option<Desktop>,
    }

    impl Rig {
        async fn new(edit: impl FnOnce(&mut Config)) -> Self {
            let mut cfg = Config::default();
            edit(&mut cfg);
            let recognizer = Recognizer::new(cfg.recognizer);
            let (cmd_tx, cmd_rx) = tokio::sync::mpsc::channel(64);
            Rig {
                shared: Arc::new(Shared {
                    cfg: RwLock::new(cfg),
                    config_path: PathBuf::from("config.json"),
                    device_path: Mutex::new(None),
                    device_name: Mutex::new(None),
                    started: Instant::now(),
                    recognized: AtomicU64::new(0),
                    frames: AtomicU64::new(0),
                    io_calls: AtomicU64::new(0),
                    busy: AtomicBool::new(false),
                    frame_mode: Mutex::new("forward".into()),
                    reload_requested: ReloadSignal::new(),
                    physical_active: AtomicBool::new(false),
                    last_gesture: Mutex::new(None),
                    executor: Executor::new(None).await,
                    conn: None,
                }),
                actions: ActionQueue {
                    cmd_tx,
                    repeat_tx: tokio::sync::watch::channel(None).0,
                    end_tx: tokio::sync::mpsc::channel(1).0,
                    end_pending: Arc::new(AtomicBool::new(false)),
                },
                cmd_rx,
                sig_tx: tokio::sync::mpsc::channel(64).0,
                recognizer,
                st: LoopState::new(),
                desktop: Some(Desktop::default()),
            }
        }

        fn frame(&mut self, ts: f64, events: &[Ev]) {
            let mut frame: Vec<RawEv> = events
                .iter()
                .map(|&(t, c, v)| RawEv { t, c, v, ts })
                .collect();
            frame.push(RawEv {
                t: EV_SYN,
                c: SYN_REPORT,
                v: 0,
                ts,
            });
            let ctx = LoopCtx {
                shared: &self.shared,
                actions: &self.actions,
                sig_tx: &self.sig_tx,
            };
            ctx.process_frame(
                &mut self.st,
                &mut self.recognizer,
                &mut self.desktop,
                &frame,
                ts,
            );
        }

        fn tick(&mut self, now: f64) {
            let ctx = LoopCtx {
                shared: &self.shared,
                actions: &self.actions,
                sig_tx: &self.sig_tx,
            };
            ctx.tick(&mut self.st, &mut self.recognizer, &mut self.desktop, now);
        }

        fn fired(&mut self) -> Vec<String> {
            let mut out = Vec::new();
            while let Ok((_, ev, _)) = self.cmd_rx.try_recv() {
                out.push(format!("{}|{}", ev.key(), ev.phase));
            }
            out
        }

        fn desktop(&self) -> &Desktop {
            self.desktop.as_ref().unwrap()
        }
    }

    fn at(slot: i32, x: i32, y: i32) -> Vec<Ev> {
        vec![
            (EV_ABS, ABS_MT_SLOT, slot),
            (EV_ABS, ABS_MT_POSITION_X, x),
            (EV_ABS, ABS_MT_POSITION_Y, y),
        ]
    }

    fn down(slots: std::ops::Range<i32>, x: i32, y: i32) -> Vec<Ev> {
        slots
            .flat_map(|s| {
                let mut evs = at(s, x + s * 200, y);
                evs.insert(1, (EV_ABS, ABS_MT_TRACKING_ID, 100 + s));
                evs
            })
            .collect()
    }

    fn up(slots: std::ops::Range<i32>) -> Vec<Ev> {
        slots
            .flat_map(|s| [(EV_ABS, ABS_MT_SLOT, s), (EV_ABS, ABS_MT_TRACKING_ID, -1)])
            .collect()
    }

    fn unbind(cfg: &mut Config, key: &str) {
        cfg.bindings.remove(key);
    }

    #[tokio::test]
    async fn bound_tap_is_not_forwarded() {
        let mut rig = Rig::new(|_| {}).await;
        rig.frame(1000.0, &down(0..3, 1500, 1200));
        rig.frame(1080.0, &up(0..3));
        rig.tick(1110.0);
        assert_eq!(rig.fired(), ["tap_3|tap"]);
        assert_eq!(rig.desktop().max_contacts, 0);
        assert!(rig.st.mode == FrameMode::Forward);
        rig.desktop().assert_idle();
    }

    #[tokio::test]
    async fn bound_tap_finalized_by_second_empty_frame_is_not_forwarded() {
        let mut rig = Rig::new(|_| {}).await;
        rig.frame(1000.0, &down(0..3, 1500, 1200));
        rig.frame(1080.0, &up(0..3));
        rig.frame(1087.0, &[]);
        assert_eq!(rig.fired(), ["tap_3|tap"]);
        assert_eq!(rig.desktop().max_contacts, 0);
        assert!(rig.st.mode == FrameMode::Forward);
    }

    #[tokio::test]
    async fn staggered_bound_tap_cancels_already_forwarded_fingers() {
        let mut rig = Rig::new(|_| {}).await;
        for s in 0..3 {
            rig.frame(1000.0 + s as f64 * 10.0, &down(s..s + 1, 1500, 1200));
        }
        for s in 0..3 {
            rig.frame(1080.0 + s as f64 * 10.0, &up(s..s + 1));
        }
        rig.tick(1130.0);
        assert_eq!(rig.fired(), ["tap_3|tap"]);
        assert_eq!(rig.desktop().max_contacts, 2);
        assert_eq!(rig.desktop().plain_lifts, 0, "would be a 2-finger tap");
        rig.desktop().assert_idle();
    }

    #[tokio::test]
    async fn unbound_tap_still_reaches_the_desktop() {
        let mut rig = Rig::new(|cfg| unbind(cfg, "tap_3")).await;
        rig.frame(1000.0, &down(0..3, 1500, 1200));
        rig.frame(1080.0, &up(0..3));
        rig.tick(1110.0);
        assert!(rig.fired().is_empty());
        assert_eq!(rig.desktop().max_contacts, 3);
        assert_eq!(rig.desktop().plain_lifts, 3);
        rig.desktop().assert_idle();
    }

    #[tokio::test]
    async fn disabled_gestures_forward_taps() {
        let mut rig = Rig::new(|cfg| cfg.enabled = false).await;
        rig.frame(1000.0, &down(0..3, 1500, 1200));
        rig.frame(1080.0, &up(0..3));
        rig.tick(1110.0);
        assert_eq!(rig.desktop().plain_lifts, 3);
    }

    #[tokio::test]
    async fn too_long_touch_is_forwarded() {
        let mut rig = Rig::new(|_| {}).await;
        rig.frame(1000.0, &down(0..3, 1500, 1200));
        rig.frame(1600.0, &up(0..3));
        rig.tick(1630.0);
        assert!(rig.fired().is_empty());
        assert_eq!(rig.desktop().plain_lifts, 3);
        rig.desktop().assert_idle();
    }

    #[tokio::test]
    async fn lifting_to_two_fingers_resumes_forwarding_after_tap_window() {
        let mut rig = Rig::new(|_| {}).await;
        rig.frame(1000.0, &down(0..3, 1500, 1200));
        rig.frame(1100.0, &up(2..3));
        assert_eq!(rig.desktop().contacts.len(), 0);
        rig.frame(1330.0, &at(0, 1501, 1201));
        assert_eq!(rig.desktop().contacts.len(), 2);
        assert!(rig.st.mode == FrameMode::Forward);
    }

    #[tokio::test]
    async fn corner_taps_are_consumed_once() {
        // Both taps of a double-tap, and the single-tap fallback.
        let mut rig = Rig::new(|_| {}).await;
        rig.frame(1000.0, &down(0..3, 50, 100));
        rig.frame(1060.0, &up(0..3));
        rig.tick(1090.0);
        assert!(rig.fired().is_empty());
        rig.frame(1200.0, &down(0..3, 50, 100));
        rig.frame(1260.0, &up(0..3));
        rig.tick(1290.0);
        assert_eq!(rig.fired(), ["cornerdbl_top_left|tap"]);

        rig.frame(3000.0, &down(0..3, 50, 100));
        rig.frame(3060.0, &up(0..3));
        rig.tick(3090.0);
        rig.tick(3500.0);
        assert_eq!(rig.fired(), ["tap_3|tap"]);
        assert_eq!(rig.desktop().max_contacts, 0);
        rig.desktop().assert_idle();
    }

    fn swipe_right(rig: &mut Rig, from: f64) {
        for i in 1..8 {
            let evs: Vec<Ev> = (0..4)
                .flat_map(|s| at(s, 1000 + s * 200 + i * 40, 1200))
                .collect();
            rig.frame(from + i as f64 * 10.0, &evs);
        }
    }

    #[tokio::test]
    async fn button_released_during_swipe_is_released_on_desktop() {
        let mut rig = Rig::new(|_| {}).await;
        let mut first = down(0..1, 1000, 1200);
        first.push((EV_KEY, BTN_LEFT, 1));
        rig.frame(1000.0, &first);
        rig.frame(1020.0, &down(1..4, 1000, 1200));
        swipe_right(&mut rig, 1020.0);
        assert!(rig.st.mode == FrameMode::Suppress);
        assert_eq!(rig.desktop().keys[&BTN_LEFT], 1, "still held physically");
        rig.frame(1100.0, &[(EV_KEY, BTN_LEFT, 0)]);
        assert_eq!(rig.desktop().keys[&BTN_LEFT], 0);
        rig.frame(1110.0, &up(0..4));
        assert_eq!(rig.desktop().plain_lifts, 0);
        rig.desktop().assert_idle();
    }

    #[tokio::test]
    async fn button_released_while_buffering_is_released_on_desktop() {
        let mut rig = Rig::new(|_| {}).await;
        let mut first = down(0..1, 1000, 1200);
        first.push((EV_KEY, BTN_LEFT, 1));
        rig.frame(1000.0, &first);
        rig.frame(1020.0, &down(1..4, 1000, 1200));
        rig.frame(1025.0, &[(EV_KEY, BTN_LEFT, 0)]);
        swipe_right(&mut rig, 1030.0);
        assert!(rig.st.mode == FrameMode::Suppress);
        assert_eq!(rig.desktop().keys[&BTN_LEFT], 0);
    }

    #[tokio::test]
    async fn click_inside_consumed_gesture_is_not_forwarded() {
        let mut rig = Rig::new(|_| {}).await;
        rig.frame(1000.0, &down(0..4, 1000, 1200));
        swipe_right(&mut rig, 1000.0);
        rig.frame(1080.0, &[(EV_KEY, BTN_LEFT, 1)]);
        rig.frame(1090.0, &[(EV_KEY, BTN_LEFT, 0)]);
        rig.frame(1100.0, &up(0..4));
        assert_eq!(rig.desktop().presses, 0);
        rig.desktop().assert_idle();
    }

    impl Rig {
        fn timeout(&self, now: f64) -> Duration {
            let ctx = LoopCtx {
                shared: &self.shared,
                actions: &self.actions,
                sig_tx: &self.sig_tx,
            };
            ctx.idle_timeout(&self.st, &self.recognizer, now)
        }
    }

    #[tokio::test]
    async fn loop_only_wakes_early_for_pending_work() {
        let mut rig = Rig::new(|_| {}).await;
        assert_eq!(rig.timeout(0.0), CONFIG_CHECK_INTERVAL);

        // Resting fingers need no wakeups; a lift is finalized promptly.
        rig.frame(1000.0, &down(0..3, 50, 100));
        assert_eq!(rig.timeout(1010.0), CONFIG_CHECK_INTERVAL);
        rig.frame(1060.0, &up(0..3));
        assert_eq!(rig.timeout(1060.0), Duration::from_millis(21));
        rig.tick(1081.0);

        // The corner tap now waits for its second tap, then goes idle.
        assert!(rig.fired().is_empty());
        assert_eq!(rig.timeout(1081.0), Duration::from_millis(351));
        rig.tick(1432.0);
        assert_eq!(rig.fired(), ["tap_3|tap"]);
        assert_eq!(rig.timeout(1432.0), CONFIG_CHECK_INTERVAL);
    }

    #[tokio::test]
    async fn every_wakeup_deadline_is_resolved_by_one_tick() {
        // Otherwise the loop would spin on an expired deadline.
        for (x, hold) in [(1500, 60.0), (50, 60.0), (1500, 600.0)] {
            let mut rig = Rig::new(|_| {}).await;
            rig.frame(1000.0, &down(0..3, x, 100));
            let mut now = 1000.0 + hold;
            rig.frame(now, &up(0..3));
            let mut wakeups = 0;
            while rig.timeout(now) < CONFIG_CHECK_INTERVAL {
                now += rig.timeout(now).as_millis() as f64;
                rig.tick(now);
                wakeups += 1;
                assert!(wakeups <= 2, "x={x} hold={hold} keeps waking");
            }
            assert!(rig.st.mode == FrameMode::Forward);
            rig.desktop().assert_idle();
        }
    }

    #[test]
    fn reload_request_wakes_the_device_wait() {
        let (device, _writer) = nix::unistd::pipe().unwrap();
        let reload = Arc::new(ReloadSignal::new());
        assert!(!reload.take());
        assert!(wait_for_events(device.as_fd(), &reload, Duration::ZERO).is_empty());

        let other = reload.clone();
        let started = Instant::now();
        let thread = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(20));
            other.request();
        });
        let ready = wait_for_events(device.as_fd(), &reload, Duration::from_secs(10));
        thread.join().unwrap();
        assert!(ready.is_empty(), "the device itself has no events");
        assert!(started.elapsed() < Duration::from_secs(5));
        assert!(reload.take());
        assert!(!reload.take(), "a request is handled once");
    }

    #[tokio::test]
    async fn hardware_palm_state_survives_cancellation() {
        let mut rig = Rig::new(|_| {}).await;
        let mut palm = down(4..5, 1000, 1200);
        palm.push((EV_ABS, ABS_MT_TOOL_TYPE, TOOL_TYPE_PALM));
        rig.frame(1000.0, &palm);
        rig.frame(1010.0, &down(0..3, 1500, 1200));
        rig.frame(1080.0, &up(0..5));
        rig.tick(1110.0);
        assert_eq!(rig.fired(), ["tap_3|tap"]);
        assert!(rig.desktop().palms[&4]);
        assert!(!rig.desktop().palms[&0]);
    }
}
