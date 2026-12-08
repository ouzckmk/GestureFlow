//! COSMIC D-Bus backend (volume/brightness) with fallbacks:
//! brightnessctl -> systemd-logind -> sysfs.

use super::Executor;

pub(super) const COSMIC_NAME: &str = "com.system76.CosmicSettingsDaemon";
pub(super) const COSMIC_PATH: &str = "/com/system76/CosmicSettingsDaemon";
pub(super) const COSMIC_IFACE: &str = "com.system76.CosmicSettingsDaemon";

impl Executor {
    async fn cosmic_proxy(&self) -> Option<zbus::Proxy<'static>> {
        let c = self.conn.clone()?;
        zbus::Proxy::new(&c, COSMIC_NAME, COSMIC_PATH, COSMIC_IFACE)
            .await
            .ok()
    }
    pub(super) async fn prop_get_i32(
        proxy: &zbus::Proxy<'_>,
        name: &str,
    ) -> Result<i32, Box<dyn std::error::Error + Send + Sync>> {
        Ok(proxy.get_property::<i32>(name).await?)
    }
    pub(super) async fn call_daemon(&self, method: &str) -> bool {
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
            "VolumeMuteToggle" => tokio::process::Command::new("pactl")
                .args(["set-sink-mute", "@DEFAULT_SINK@", "toggle"])
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null())
                .status()
                .await
                .map(|s| s.success())
                .unwrap_or(false),
            _ => false,
        }
    }
    pub(super) async fn read_volume_raw(&self) -> Option<f64> {
        let out = tokio::process::Command::new("pactl")
            .args(["get-sink-volume", "@DEFAULT_SINK@"])
            .output()
            .await
            .ok()?;
        let text = String::from_utf8_lossy(&out.stdout);
        let idx = text.find("front-left:")?;
        let rest = &text[idx + "front-left:".len()..];
        let num: String = rest
            .trim_start()
            .chars()
            .take_while(|c| c.is_ascii_digit())
            .collect();
        num.parse::<f64>().ok()
    }
    pub(super) fn sysfs_backlight_files() -> Option<(std::path::PathBuf, std::path::PathBuf)> {
        for entry in std::fs::read_dir("/sys/class/backlight").ok()? {
            let entry = entry.ok()?;
            let b = entry.path().join("brightness");
            if b.exists() {
                return Some((b, entry.path().join("max_brightness")));
            }
        }
        None
    }
    pub(super) fn sysfs_read_pct() -> Option<f64> {
        let (b, m) = Self::sysfs_backlight_files()?;
        let cur: f64 = std::fs::read_to_string(&b).ok()?.trim().parse().ok()?;
        let max: f64 = std::fs::read_to_string(&m).ok()?.trim().parse().ok()?;
        if max > 0.0 {
            Some(cur * 100.0 / max)
        } else {
            None
        }
    }
    pub(super) fn sysfs_write_pct(pct: f64) -> bool {
        let Some((b, m)) = Self::sysfs_backlight_files() else {
            return false;
        };
        let Ok(max) = std::fs::read_to_string(&m) else {
            return false;
        };
        let Ok(max) = max.trim().parse::<f64>() else {
            return false;
        };
        if max <= 0.0 {
            return false;
        }
        let raw = (pct / 100.0 * max).round().clamp(0.0, max) as i64;
        std::fs::write(&b, raw.to_string()).is_ok()
    }
    pub(super) async fn read_brightness_pct(&self) -> Option<f64> {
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
}
