//! Config loading/merging mirroring the Python implementation:
//! user JSON is validated and merged over defaults. Unknown fields are
//! retained in the raw document when changed values are saved.

use crate::recognizer::RecCfg;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

pub fn default_config_path() -> PathBuf {
    let home = std::env::var("HOME").unwrap_or_else(|_| "/root".into());
    PathBuf::from(home).join(".config/gestureflow/config.json")
}

#[derive(Clone, Debug)]
pub struct DeviceCfg {
    pub match_name: String,
    pub path: Option<String>,
    pub grab: bool,
    pub virtual_forward: bool,
}

impl Default for DeviceCfg {
    fn default() -> Self {
        DeviceCfg {
            match_name: String::new(),
            path: None,
            grab: true,
            virtual_forward: true,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Binding {
    pub action: String,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub repeat: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gain: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub repeat_ms: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub step_mode: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub step_px: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub command: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub shortcut: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub app_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub app_name: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub workspace: Option<i64>,
}

#[derive(Clone, Debug)]
pub struct Config {
    pub enabled: bool,
    pub desktop_preset: String,
    pub debug_tap: bool,
    pub preset: String,
    pub device: DeviceCfg,
    pub recognizer: RecCfg,
    pub bindings: HashMap<String, Binding>,
}

const ACTIONS: &[&str] = &[
    "none",
    "volume_up",
    "volume_down",
    "mute",
    "brightness_up",
    "brightness_down",
    "app_next",
    "app_prev",
    "workspace_next",
    "workspace_prev",
    "workspace_goto",
    "workspace_overview",
    "app_launcher",
    "window_close",
    "window_maximize",
    "window_minimize",
    "launch",
    "command",
    "shortcut",
    "media_play_pause",
    "media_next",
    "media_prev",
];

pub fn parse_gesture_key(key: &str) -> Option<(String, u32, Option<String>)> {
    let parts: Vec<&str> = key.split('_').collect();
    if parts.len() < 2 {
        return None;
    }
    let kind = parts[0];
    if kind == "cornerdbl" {
        let dir = parts[1..].join("_");
        if ["top_left", "top_right", "bottom_left", "bottom_right"].contains(&dir.as_str()) {
            return Some((kind.into(), 0, Some(dir)));
        }
        return None;
    }
    let fingers: u32 = parts[1].parse().ok()?;
    if !(2..=5).contains(&fingers) {
        return None;
    }
    match kind {
        "tap" => {
            if parts.len() == 2 {
                Some((kind.into(), fingers, None))
            } else {
                None
            }
        }
        "corner" => {
            if parts.len() != 4 {
                return None;
            }
            let dir = format!("{}_{}", parts[2], parts[3]);
            if ["top_left", "top_right", "bottom_left", "bottom_right"].contains(&dir.as_str()) {
                Some((kind.into(), fingers, Some(dir)))
            } else {
                None
            }
        }
        "swipe" | "pinch" => {
            if parts.len() != 3 {
                return None;
            }
            let valid: &[&str] = if kind == "swipe" {
                &["left", "right", "up", "down"]
            } else {
                &["in", "out"]
            };
            if valid.contains(&parts[2]) {
                Some((kind.into(), fingers, Some(parts[2].into())))
            } else {
                None
            }
        }
        _ => None,
    }
}

fn b(action: &str, repeat: bool) -> Binding {
    Binding {
        action: action.into(),
        repeat,
        gain: None,
        repeat_ms: None,
        step_mode: None,
        step_px: None,
        command: None,
        shortcut: None,
        app_id: None,
        app_name: None,
        workspace: None,
    }
}

impl Default for Config {
    fn default() -> Self {
        let mut bindings: HashMap<String, Binding> = HashMap::new();
        let mut add = |k: &str, v: Binding| {
            bindings.insert(k.into(), v);
        };
        add(
            "swipe_3_left",
            Binding {
                step_mode: Some("step".into()),
                step_px: Some(260),
                ..b("app_next", true)
            },
        );
        add(
            "swipe_3_right",
            Binding {
                step_mode: Some("step".into()),
                step_px: Some(260),
                ..b("app_prev", true)
            },
        );
        add("swipe_4_right", b("volume_up", true));
        add("swipe_4_left", b("volume_down", true));
        add("swipe_4_up", b("brightness_up", true));
        add("swipe_4_down", b("brightness_down", true));
        add("swipe_5_right", b("workspace_next", false));
        add("swipe_5_left", b("workspace_prev", false));
        add("swipe_5_up", b("workspace_overview", false));
        add("pinch_3_out", b("brightness_up", true));
        add("pinch_3_in", b("brightness_down", true));
        add("pinch_4_out", b("volume_up", true));
        add("pinch_4_in", b("volume_down", true));
        add("tap_3", b("workspace_overview", false));
        add("tap_4", b("app_launcher", false));
        add("tap_5", b("mute", false));
        add("tap_2", b("none", false));
        add("cornerdbl_top_left", b("window_close", false));
        add("cornerdbl_top_right", b("window_maximize", false));
        add("cornerdbl_bottom_left", b("window_minimize", false));
        Config {
            enabled: true,
            desktop_preset: "auto".into(),
            debug_tap: false,
            preset: "normal".into(),
            device: DeviceCfg::default(),
            recognizer: RecCfg::default(),
            bindings,
        }
    }
}

fn fnum(v: &serde_json::Value) -> Option<f64> {
    v.as_f64().filter(|x| x.is_finite())
}

/// Apply binding changes while retaining raw fields and future gesture keys.
fn merge_changed_bindings(
    existing: Option<&serde_json::Value>,
    baseline: &serde_json::Value,
    updated: &serde_json::Value,
) -> serde_json::Value {
    let (Some(baseline_map), Some(updated_map)) = (baseline.as_object(), updated.as_object())
    else {
        return updated.clone();
    };
    let Some(existing_map) = existing.and_then(serde_json::Value::as_object) else {
        return updated.clone();
    };
    let mut merged = existing_map.clone();
    for (key, old_binding) in baseline_map {
        let new_binding = updated_map.get(key);
        if Some(old_binding) == new_binding {
            continue;
        }
        match new_binding {
            None => {
                merged.remove(key);
            }
            Some(new_binding) => {
                let raw_binding = merged.get(key).cloned().unwrap_or(serde_json::Value::Null);
                merged.insert(
                    key.clone(),
                    merge_changed_fields(&raw_binding, old_binding, new_binding),
                );
            }
        }
    }
    for (key, new_binding) in updated_map {
        if !baseline_map.contains_key(key) {
            merged.insert(key.clone(), new_binding.clone());
        }
    }
    serde_json::Value::Object(merged)
}

/// Patch only serialized values changed from the validated raw baseline.
fn merge_changed_fields(
    existing: &serde_json::Value,
    baseline: &serde_json::Value,
    updated: &serde_json::Value,
) -> serde_json::Value {
    let (Some(baseline_map), Some(updated_map)) = (baseline.as_object(), updated.as_object())
    else {
        return updated.clone();
    };
    let existing_map = existing.as_object();
    let mut merged = existing_map.cloned().unwrap_or_default();
    for (key, new_value) in updated_map {
        let old_value = baseline_map.get(key);
        if old_value == Some(new_value) {
            continue;
        }
        let merged_value = if key == "bindings" {
            if let Some(old_value) = old_value {
                merge_changed_bindings(
                    existing_map.and_then(|map| map.get(key)),
                    old_value,
                    new_value,
                )
            } else {
                new_value.clone()
            }
        } else if let Some(old_value) = old_value.filter(|value| value.is_object()) {
            merge_changed_fields(
                existing_map
                    .and_then(|map| map.get(key))
                    .unwrap_or(&serde_json::Value::Null),
                old_value,
                new_value,
            )
        } else {
            new_value.clone()
        };
        merged.insert(key.clone(), merged_value);
    }
    for key in baseline_map.keys() {
        if !updated_map.contains_key(key) {
            merged.remove(key);
        }
    }
    serde_json::Value::Object(merged)
}

pub fn merge_config(raw: &serde_json::Value) -> Config {
    let mut cfg = Config::default();
    let obj = match raw.as_object() {
        Some(o) => o,
        None => return cfg,
    };
    if let Some(v) = obj.get("enabled").and_then(|x| x.as_bool()) {
        cfg.enabled = v;
    }
    if let Some(v) = obj.get("debug_tap").and_then(|x| x.as_bool()) {
        cfg.debug_tap = v;
    }
    if let Some(p) = obj.get("desktop_preset").and_then(|x| x.as_str()) {
        if ["auto", "cosmic", "gnome", "kde"].contains(&p) {
            cfg.desktop_preset = p.into();
        }
    }
    if let Some(p) = obj.get("preset").and_then(|x| x.as_str()) {
        if ["hizli", "normal", "yavas", "ozel"].contains(&p) {
            cfg.preset = p.into();
        }
    }
    if let Some(dev) = obj.get("device").and_then(|x| x.as_object()) {
        if let Some(s) = dev.get("match_name").and_then(|x| x.as_str()) {
            cfg.device.match_name = s.into();
        }
        match dev.get("path") {
            Some(serde_json::Value::String(s)) => cfg.device.path = Some(s.clone()),
            Some(serde_json::Value::Null) | None => {}
            _ => {}
        }
        if let Some(v) = dev.get("grab").and_then(|x| x.as_bool()) {
            cfg.device.grab = v;
        }
        if let Some(v) = dev.get("virtual_forward").and_then(|x| x.as_bool()) {
            cfg.device.virtual_forward = v;
        }
    }
    if let Some(rec) = obj.get("recognizer").and_then(|x| x.as_object()) {
        let set = |key: &str, dst: &mut f64| {
            if let Some(v) = rec.get(key).and_then(fnum) {
                *dst = v;
            }
        };
        set("swipe_start_px", &mut cfg.recognizer.swipe_start_px);
        set("swipe_step_px", &mut cfg.recognizer.swipe_step_px);
        set(
            "swipe_min_repeat_ms",
            &mut cfg.recognizer.swipe_min_repeat_ms,
        );
        set("swipe_dir_ratio", &mut cfg.recognizer.swipe_dir_ratio);
        set("pinch_start_ratio", &mut cfg.recognizer.pinch_start_ratio);
        set("pinch_step_ratio", &mut cfg.recognizer.pinch_step_ratio);
        set("tap_max_ms", &mut cfg.recognizer.tap_max_ms);
        set("tap_max_move_px", &mut cfg.recognizer.tap_max_move_px);
        set("settle_ms", &mut cfg.recognizer.settle_ms);
        set("gesture_timeout_ms", &mut cfg.recognizer.gesture_timeout_ms);
        set("min_pressure", &mut cfg.recognizer.min_pressure);
        set("corner_frac", &mut cfg.recognizer.corner_frac);
        set("corner_double_ms", &mut cfg.recognizer.corner_double_ms);
        set("device_width", &mut cfg.recognizer.device_width);
        set("device_height", &mut cfg.recognizer.device_height);
        set("device_res_y", &mut cfg.recognizer.device_res_y);
        set("device_res_x", &mut cfg.recognizer.device_res_x);
        set("device_min_y", &mut cfg.recognizer.device_min_y);
        set("device_min_x", &mut cfg.recognizer.device_min_x);
    }
    if let Some(binds) = obj.get("bindings").and_then(|x| x.as_object()) {
        let mut out: HashMap<String, Binding> = HashMap::new();
        for (key, val) in binds {
            if parse_gesture_key(key).is_none() {
                continue;
            }
            let vobj = match val.as_object() {
                Some(o) => o,
                None => continue,
            };
            let action = match vobj.get("action").and_then(|x| x.as_str()) {
                Some(a) if ACTIONS.contains(&a) => a.to_string(),
                _ => continue,
            };
            let mut entry = b(&action, false);
            entry.repeat = vobj
                .get("repeat")
                .and_then(|x| x.as_bool())
                .unwrap_or(false);
            for (json_key, slot) in [
                ("command", &mut entry.command),
                ("shortcut", &mut entry.shortcut),
                ("app_id", &mut entry.app_id),
                ("app_name", &mut entry.app_name),
            ] {
                if let Some(s) = vobj.get(json_key).and_then(|x| x.as_str()) {
                    if !s.is_empty() {
                        *slot = Some(s.into());
                    }
                }
            }
            if action == "workspace_goto" {
                let n = vobj.get("workspace").and_then(|x| x.as_i64()).unwrap_or(1);
                entry.workspace = Some(n.clamp(1, 9));
            }
            if let Some(g) = vobj.get("gain").and_then(fnum) {
                entry.gain = Some(g.clamp(0.1, 5.0));
            }
            if let Some(r) = vobj.get("repeat_ms").and_then(|x| x.as_i64()) {
                if r > 0 {
                    entry.repeat_ms = Some(r.clamp(0, 5000));
                }
            }
            if let Some(m) = vobj.get("step_mode").and_then(|x| x.as_str()) {
                if ["continuous", "step", "once"].contains(&m) {
                    entry.step_mode = Some(m.into());
                }
            }
            if let Some(sp) = vobj.get("step_px").and_then(|x| x.as_i64()) {
                entry.step_px = Some(sp.clamp(30, 1000));
            }
            out.insert(key.clone(), entry);
        }
        cfg.bindings = out;
    }
    cfg
}

pub fn load_config(path: &Path) -> Config {
    match std::fs::read_to_string(path) {
        Ok(text) => match serde_json::from_str::<serde_json::Value>(&text) {
            Ok(v) => merge_config(&v),
            Err(_) => Config::default(),
        },
        Err(_) => Config::default(),
    }
}

static TEMP_FILE_SEQUENCE: AtomicU64 = AtomicU64::new(0);

fn create_unique_temp_file(
    dir: &Path,
    target_name: &str,
) -> std::io::Result<(PathBuf, std::fs::File)> {
    for _ in 0..128 {
        let sequence = TEMP_FILE_SEQUENCE.fetch_add(1, Ordering::Relaxed);
        let temp_path = dir.join(format!(
            ".{target_name}.{}.{}.tmp",
            std::process::id(),
            sequence
        ));
        match std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temp_path)
        {
            Ok(file) => return Ok((temp_path, file)),
            Err(err) if err.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(err) => return Err(err),
        }
    }
    Err(std::io::Error::new(
        std::io::ErrorKind::AlreadyExists,
        "could not reserve a unique config temp file",
    ))
}

fn read_existing_config(path: &Path) -> std::io::Result<Option<serde_json::Value>> {
    match std::fs::read_to_string(path) {
        Ok(text) => serde_json::from_str::<serde_json::Value>(&text)
            .map(Some)
            .map_err(|err| {
                std::io::Error::new(
                    std::io::ErrorKind::InvalidData,
                    format!(
                        "refusing to overwrite corrupt config {}: {err}",
                        path.display()
                    ),
                )
            }),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(err) => Err(err),
    }
}

fn write_json_atomic(path: &Path, updated: &serde_json::Value) -> std::io::Result<()> {
    let dir = path
        .parent()
        .filter(|dir| !dir.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    std::fs::create_dir_all(dir)?;
    let text = serde_json::to_string_pretty(updated)
        .map_err(|err| std::io::Error::new(std::io::ErrorKind::InvalidData, err))?
        + "\n";
    let target_name = path
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("config");
    let (tmp, mut file) = create_unique_temp_file(dir, target_name)?;
    let write_result = std::io::Write::write_all(&mut file, text.as_bytes())
        .and_then(|()| std::io::Write::flush(&mut file))
        .and_then(|()| file.sync_all());
    drop(file);
    if let Err(err) = write_result {
        let _ = std::fs::remove_file(&tmp);
        return Err(err);
    }
    if let Err(err) = std::fs::rename(&tmp, path) {
        let _ = std::fs::remove_file(&tmp);
        return Err(err);
    }
    std::fs::File::open(dir)?.sync_all()?;
    Ok(())
}

impl Config {
    pub fn to_json_value(&self) -> serde_json::Value {
        let mut rec = serde_json::Map::new();
        let r = &self.recognizer;
        let num = |k: &str, v: f64, rec: &mut serde_json::Map<String, serde_json::Value>| {
            if v.fract() == 0.0 && v.abs() < 1e15 {
                rec.insert(k.into(), serde_json::json!(v as i64));
            } else {
                rec.insert(k.into(), serde_json::json!(v));
            }
        };
        num("swipe_start_px", r.swipe_start_px, &mut rec);
        num("swipe_step_px", r.swipe_step_px, &mut rec);
        num("swipe_min_repeat_ms", r.swipe_min_repeat_ms, &mut rec);
        num("swipe_dir_ratio", r.swipe_dir_ratio, &mut rec);
        num("pinch_start_ratio", r.pinch_start_ratio, &mut rec);
        num("pinch_step_ratio", r.pinch_step_ratio, &mut rec);
        num("tap_max_ms", r.tap_max_ms, &mut rec);
        num("tap_max_move_px", r.tap_max_move_px, &mut rec);
        num("settle_ms", r.settle_ms, &mut rec);
        num("gesture_timeout_ms", r.gesture_timeout_ms, &mut rec);
        num("min_pressure", r.min_pressure, &mut rec);
        num("corner_frac", r.corner_frac, &mut rec);
        num("corner_double_ms", r.corner_double_ms, &mut rec);
        num("device_width", r.device_width, &mut rec);
        num("device_height", r.device_height, &mut rec);
        num("device_min_x", r.device_min_x, &mut rec);
        num("device_min_y", r.device_min_y, &mut rec);
        num("device_res_x", r.device_res_x, &mut rec);
        num("device_res_y", r.device_res_y, &mut rec);

        let mut binds = serde_json::Map::new();
        for (k, v) in &self.bindings {
            binds.insert(
                k.clone(),
                serde_json::to_value(v).unwrap_or(serde_json::Value::Null),
            );
        }
        serde_json::json!({
            "version": 1,
            "enabled": self.enabled,
            "debug_tap": self.debug_tap,
            "desktop_preset": self.desktop_preset,
            "preset": self.preset,
            "device": {
                "match_name": self.device.match_name,
                "path": self.device.path,
                "grab": self.device.grab,
                "virtual_forward": self.device.virtual_forward,
            },
            "recognizer": rec,
            "bindings": binds,
        })
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        let existing = read_existing_config(path)?;
        let generated = self.to_json_value();
        let updated = match existing.as_ref() {
            Some(raw) if raw.is_object() => {
                let baseline = merge_config(raw).to_json_value();
                merge_changed_fields(raw, &baseline, &generated)
            }
            Some(_) | None => generated,
        };
        write_json_atomic(path, &updated)
    }

    pub fn save_enabled(&self, path: &Path, enabled: bool) -> std::io::Result<()> {
        let existing = read_existing_config(path)?;
        let mut updated = match existing {
            Some(raw) if raw.is_object() => raw,
            Some(_) | None => self.to_json_value(),
        };
        let Some(object) = updated.as_object_mut() else {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                "generated config must be a JSON object",
            ));
        };
        object.insert("enabled".into(), serde_json::Value::Bool(enabled));
        write_json_atomic(path, &updated)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_gesture_key_valid() {
        assert_eq!(
            parse_gesture_key("swipe_3_left"),
            Some(("swipe".into(), 3, Some("left".into())))
        );
        assert_eq!(
            parse_gesture_key("pinch_4_out"),
            Some(("pinch".into(), 4, Some("out".into())))
        );
        assert_eq!(parse_gesture_key("tap_2"), Some(("tap".into(), 2, None)));
        assert_eq!(
            parse_gesture_key("corner_5_top_right"),
            Some(("corner".into(), 5, Some("top_right".into())))
        );
        assert_eq!(
            parse_gesture_key("cornerdbl_bottom_left"),
            Some(("cornerdbl".into(), 0, Some("bottom_left".into())))
        );
    }

    #[test]
    fn parse_gesture_key_invalid() {
        assert_eq!(parse_gesture_key(""), None);
        assert_eq!(parse_gesture_key("swipe_1_left"), None);
        assert_eq!(parse_gesture_key("swipe_6_left"), None);
        assert_eq!(parse_gesture_key("swipe_3_sideways"), None);
        assert_eq!(parse_gesture_key("pinch_3_left"), None);
        assert_eq!(parse_gesture_key("tap_2_extra"), None);
        assert_eq!(parse_gesture_key("cornerdbl_middle"), None);
    }

    #[test]
    fn merge_config_non_object_defaults() {
        for raw in [
            serde_json::Value::Null,
            serde_json::json!("x"),
            serde_json::json!([1]),
        ] {
            let cfg = merge_config(&raw);
            assert!(cfg.enabled);
            assert_eq!(
                cfg.bindings.get("tap_2").map(|b| b.action.as_str()),
                Some("none")
            );
        }
    }

    #[test]
    fn save_refuses_to_overwrite_corrupt_config() {
        let path = std::env::temp_dir().join(format!(
            "gestureflow-test-corrupt-save-{}.json",
            std::process::id()
        ));
        let corrupt = r#"{"bindings": {},"#;
        std::fs::write(&path, corrupt).unwrap();

        let err = Config::default().save(&path).unwrap_err();
        assert_eq!(err.kind(), std::io::ErrorKind::InvalidData);
        assert_eq!(std::fs::read_to_string(&path).unwrap(), corrupt);

        let err = Config::default().save_enabled(&path, false).unwrap_err();
        assert_eq!(err.kind(), std::io::ErrorKind::InvalidData);
        assert_eq!(std::fs::read_to_string(&path).unwrap(), corrupt);
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn save_preserves_unknown_fields_at_every_config_level() {
        let path = std::env::temp_dir().join(format!(
            "gestureflow-test-future-config-{}.json",
            std::process::id()
        ));
        let raw = serde_json::json!({
            "enabled": true,
            "future_root": {"mode": "future"},
            "device": {"grab": "future-mode", "future_device": 42},
            "recognizer": {
                "swipe_start_px": "future-value",
                "future_recognizer": [1, 2, 3]
            },
            "bindings": {
                "tap_2": {
                    "action": "media_play_pause",
                    "repeat": "future-mode",
                    "future_binding": {"flag": true}
                },
                "future_gesture_6": {"action": "future_action"}
            }
        });
        std::fs::write(&path, serde_json::to_vec(&raw).unwrap()).unwrap();

        let mut cfg = merge_config(&raw);
        cfg.enabled = false;
        cfg.save(&path).unwrap();
        let saved: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();

        assert_eq!(saved["enabled"], false);
        assert_eq!(saved["future_root"]["mode"], "future");
        assert_eq!(saved["device"]["grab"], "future-mode");
        assert_eq!(saved["device"]["future_device"], 42);
        assert_eq!(saved["recognizer"]["swipe_start_px"], "future-value");
        assert_eq!(
            saved["recognizer"]["future_recognizer"],
            serde_json::json!([1, 2, 3])
        );
        assert_eq!(saved["bindings"]["tap_2"]["repeat"], "future-mode");
        assert_eq!(saved["bindings"]["tap_2"]["future_binding"]["flag"], true);
        assert_eq!(
            saved["bindings"]["future_gesture_6"]["action"],
            "future_action"
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn atomic_temp_files_are_unique() {
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "gestureflow-test-atomic-temp-{}-{nonce}",
            std::process::id()
        ));
        std::fs::create_dir_all(&dir).unwrap();

        let (first, first_file) = create_unique_temp_file(&dir, "config.json").unwrap();
        let (second, second_file) = create_unique_temp_file(&dir, "config.json").unwrap();

        assert_ne!(first, second);
        drop(first_file);
        drop(second_file);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn save_removes_deleted_supported_binding_but_keeps_future_binding() {
        let path = std::env::temp_dir().join(format!(
            "gestureflow-test-delete-binding-{}.json",
            std::process::id()
        ));
        let raw = serde_json::json!({
            "bindings": {
                "tap_2": {"action": "media_play_pause"},
                "future_gesture_6": {"action": "future_action"}
            }
        });
        std::fs::write(&path, serde_json::to_vec(&raw).unwrap()).unwrap();

        let mut cfg = merge_config(&raw);
        cfg.bindings.remove("tap_2");
        cfg.save(&path).unwrap();
        let saved: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();

        assert!(saved["bindings"].get("tap_2").is_none());
        assert_eq!(
            saved["bindings"]["future_gesture_6"]["action"],
            "future_action"
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn save_updates_bindings_from_defaults_when_object_was_missing() {
        let path = std::env::temp_dir().join(format!(
            "gestureflow-test-missing-bindings-{}.json",
            std::process::id()
        ));
        let raw = serde_json::json!({"enabled": true});
        std::fs::write(&path, serde_json::to_vec(&raw).unwrap()).unwrap();

        let mut cfg = merge_config(&raw);
        cfg.bindings.remove("tap_2");
        cfg.save(&path).unwrap();
        let saved: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();

        assert!(saved["bindings"].get("tap_2").is_none());
        assert_eq!(saved["bindings"]["swipe_4_right"]["action"], "volume_up");
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn save_changes_known_nested_values_without_dropping_siblings() {
        let path = std::env::temp_dir().join(format!(
            "gestureflow-test-nested-update-{}.json",
            std::process::id()
        ));
        let raw = serde_json::json!({
            "device": {"grab": true, "future_device": "keep"},
            "recognizer": {
                "swipe_start_px": 160,
                "future_recognizer": {"keep": true}
            },
            "bindings": {
                "tap_2": {
                    "action": "media_play_pause",
                    "future_binding": ["keep"]
                }
            }
        });
        std::fs::write(&path, serde_json::to_vec(&raw).unwrap()).unwrap();

        let mut cfg = merge_config(&raw);
        cfg.device.grab = false;
        cfg.recognizer.swipe_start_px = 123.0;
        cfg.bindings.get_mut("tap_2").unwrap().action = "window_close".into();
        cfg.save(&path).unwrap();
        let saved: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();

        assert_eq!(saved["device"]["grab"], false);
        assert_eq!(saved["device"]["future_device"], "keep");
        assert_eq!(saved["recognizer"]["swipe_start_px"], 123);
        assert_eq!(saved["recognizer"]["future_recognizer"]["keep"], true);
        assert_eq!(saved["bindings"]["tap_2"]["action"], "window_close");
        assert_eq!(
            saved["bindings"]["tap_2"]["future_binding"],
            serde_json::json!(["keep"])
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn save_enabled_updates_only_enabled_in_raw_document() {
        let path = std::env::temp_dir().join(format!(
            "gestureflow-test-enabled-only-{}.json",
            std::process::id()
        ));
        let raw = serde_json::json!({
            "enabled": true,
            "future_root": {"keep": 1},
            "device": {"grab": "future-mode", "future_device": 2},
            "recognizer": {
                "device_width": 14,
                "future_recognizer": "keep"
            },
            "bindings": {
                "tap_2": {
                    "action": "media_play_pause",
                    "future_binding": "keep"
                }
            }
        });
        std::fs::write(&path, serde_json::to_vec(&raw).unwrap()).unwrap();

        let mut cfg = merge_config(&raw);
        cfg.enabled = false;
        cfg.device.grab = false;
        cfg.recognizer.device_width = 999.0;
        cfg.save_enabled(&path, false).unwrap();
        let saved: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();

        let mut expected = raw;
        expected["enabled"] = serde_json::json!(false);
        assert_eq!(saved, expected);
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn merge_config_preserves_explicit_tap2_override() {
        let cfg = merge_config(&serde_json::json!({
            "bindings": {"tap_2": {"action": "media_play_pause"}}
        }));
        assert_eq!(
            cfg.bindings.get("tap_2").map(|b| b.action.as_str()),
            Some("media_play_pause")
        );
    }

    #[test]
    fn merge_config_validates_and_clamps() {
        let cfg = merge_config(&serde_json::json!({
            "enabled": false,
            "desktop_preset": "gnome",
            "preset": "bogus",
            "recognizer": {
                "swipe_start_px": 42,
                "tap_max_ms": "fast",
                "edge_px": 24,
                "exact_finger_count": true,
                "pinch_step_ratio": 0.02
            },
            "bindings": {
                "tap_2": {"action": "command", "command": "/bin/true"},
                "bogus_key": {"action": "mute"},
                "tap_3": {"action": "not_an_action"},
                "swipe_3_left": {
                    "action": "workspace_goto",
                    "workspace": 99,
                    "step_px": 5000,
                    "gain": 99.0,
                    "repeat_ms": -1
                }
            }
        }));
        assert!(!cfg.enabled);
        assert_eq!(cfg.desktop_preset, "gnome");
        assert_eq!(cfg.preset, "normal");
        assert_eq!(cfg.recognizer.swipe_start_px, 42.0);
        assert_eq!(cfg.recognizer.tap_max_ms, RecCfg::default().tap_max_ms);
        let tap2 = cfg.bindings.get("tap_2").expect("tap_2 kept");
        assert_eq!(tap2.action, "command");
        assert_eq!(tap2.command.as_deref(), Some("/bin/true"));
        assert!(!cfg.bindings.contains_key("bogus_key"));
        assert!(!cfg.bindings.contains_key("tap_3"));
        let goto = cfg.bindings.get("swipe_3_left").expect("goto kept");
        assert_eq!(goto.workspace, Some(9));
        assert_eq!(goto.step_px, Some(1000));
        assert_eq!(goto.gain, Some(5.0));
        assert_eq!(goto.repeat_ms, None);
    }
}
