//! Volume/brightness backends with fallbacks:
//! COSMIC D-Bus -> GNOME/KDE D-Bus -> brightnessctl -> sysfs
//! (volume uses pactl when the COSMIC daemon is unavailable).

use super::Executor;

pub(super) const COSMIC_NAME: &str = "com.system76.CosmicSettingsDaemon";
pub(super) const COSMIC_PATH: &str = "/com/system76/CosmicSettingsDaemon";
pub(super) const COSMIC_IFACE: &str = "com.system76.CosmicSettingsDaemon";
pub(super) const GNOME_NAME: &str = "org.gnome.SettingsDaemon.Power";
pub(super) const GNOME_PATH: &str = "/org/gnome/SettingsDaemon/Power";
pub(super) const GNOME_IFACE: &str = "org.gnome.SettingsDaemon.Power.Screen";
pub(super) const KDE_NAME: &str = "org.kde.Solid.PowerManagement";
pub(super) const KDE_PATH: &str = "/org/kde/Solid/PowerManagement/Actions/BrightnessControl";
pub(super) const KDE_IFACE: &str = "org.kde.Solid.PowerManagement.Actions.BrightnessControl";

impl Executor {
    async fn dbus_proxy(
        &self,
        name: &'static str,
        path: &'static str,
        iface: &'static str,
    ) -> Option<zbus::Proxy<'static>> {
        let c = self.conn.clone()?;
        zbus::Proxy::new(&c, name, path, iface).await.ok()
    }
    async fn cosmic_proxy(&self) -> Option<zbus::Proxy<'static>> {
        self.dbus_proxy(COSMIC_NAME, COSMIC_PATH, COSMIC_IFACE)
            .await
    }
    pub(super) async fn gnome_proxy(&self) -> Option<zbus::Proxy<'static>> {
        self.dbus_proxy(GNOME_NAME, GNOME_PATH, GNOME_IFACE).await
    }
    pub(super) async fn kde_proxy(&self) -> Option<zbus::Proxy<'static>> {
        self.dbus_proxy(KDE_NAME, KDE_PATH, KDE_IFACE).await
    }
    pub(super) async fn call_i32(proxy: &zbus::Proxy<'_>, method: &str) -> Option<i32> {
        let reply = proxy.call_method(method, &()).await.ok()?;
        reply.body().deserialize::<i32>().ok()
    }
    async fn kde_read_pct(&self, p: &zbus::Proxy<'_>) -> Option<f64> {
        let cur = Self::call_i32(p, "brightness").await? as f64;
        let max = Self::call_i32(p, "brightnessMax").await? as f64;
        if max > 0.0 {
            Some((cur * 100.0 / max).clamp(0.0, 100.0))
        } else {
            None
        }
    }
    pub(super) async fn kde_step(&self, up: bool) -> bool {
        let Some(p) = self.kde_proxy().await else {
            return false;
        };
        let (Some(cur), Some(max)) = (
            Self::call_i32(&p, "brightness").await,
            Self::call_i32(&p, "brightnessMax").await,
        ) else {
            return false;
        };
        if max <= 0 {
            return false;
        }
        let delta = (max / 20).max(1);
        let target = if up { cur + delta } else { cur - delta }.clamp(0, max);
        p.call_method("setBrightnessSilent", &(target,))
            .await
            .is_ok()
    }
    pub(super) async fn gnome_step(&self, up: bool) -> bool {
        let Some(p) = self.gnome_proxy().await else {
            return false;
        };
        let method = if up { "StepUp" } else { "StepDown" };
        p.call_method(method, &()).await.is_ok()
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
            "IncreaseDisplayBrightness" => {
                if self.gnome_step(true).await || self.kde_step(true).await {
                    return true;
                }
                Self::brightnessctl_step("5%+").await
            }
            "DecreaseDisplayBrightness" => {
                if self.gnome_step(false).await || self.kde_step(false).await {
                    return true;
                }
                Self::brightnessctl_step("5%-").await
            }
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
        parse_volume_raw(&text)
    }
    pub(super) async fn brightnessctl_read_pct() -> Option<f64> {
        if let (Some(cur), Some(max)) = (
            brightnessctl_capture(&["g"])
                .await
                .and_then(|t| parse_first_f64(&t)),
            brightnessctl_capture(&["m"])
                .await
                .and_then(|t| parse_first_f64(&t)),
        ) {
            if max > 0.0 {
                return Some(cur * 100.0 / max);
            }
        }
        // `brightnessctl -m` CSV: device,class,current,<pct>%,max
        if let Some(m) = brightnessctl_capture(&["-m"]).await {
            for part in m.split(',') {
                if let Some(pct) = part.trim().strip_suffix('%') {
                    if let Ok(v) = pct.parse::<f64>() {
                        return Some(v);
                    }
                }
            }
        }
        None
    }
    pub(super) async fn brightnessctl_set_pct(pct: f64) -> bool {
        let arg = format!("{:.0}%", pct.clamp(0.0, 100.0));
        Self::brightnessctl_step(&arg).await
    }
    pub(super) async fn brightnessctl_step(arg: &str) -> bool {
        tokio::process::Command::new("brightnessctl")
            .args(["set", arg])
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status()
            .await
            .map(|s| s.success())
            .unwrap_or(false)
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
        if let Some(p) = self.cosmic_proxy().await {
            if let Ok(raw) = Self::prop_get_i32(&p, "DisplayBrightness").await {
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
                return Some(raw as f64 * 100.0 / maxv as f64);
            }
        }
        if let Some(p) = self.gnome_proxy().await {
            if let Ok(raw) = Self::prop_get_i32(&p, "Brightness").await {
                return Some((raw as f64).clamp(0.0, 100.0));
            }
        }
        if let Some(p) = self.kde_proxy().await {
            if let Some(pct) = self.kde_read_pct(&p).await {
                return Some(pct);
            }
        }
        if let Some(pct) = Self::brightnessctl_read_pct().await {
            return Some(pct);
        }
        Self::sysfs_read_pct()
    }
}

fn parse_volume_raw(text: &str) -> Option<f64> {
    for label in ["front-left:", "mono:"] {
        if let Some(idx) = text.find(label) {
            let rest = &text[idx + label.len()..];
            let num: String = rest
                .trim_start()
                .chars()
                .take_while(|c| c.is_ascii_digit())
                .collect();
            if let Ok(v) = num.parse::<f64>() {
                return Some(v);
            }
        }
    }
    // Generic first channel: first "<raw> /" entry (e.g. a lone front-right).
    let bytes = text.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i].is_ascii_digit() {
            let start = i;
            while i < bytes.len() && bytes[i].is_ascii_digit() {
                i += 1;
            }
            if text[i..].trim_start().starts_with('/') {
                if let Ok(v) = text[start..i].parse::<f64>() {
                    return Some(v);
                }
            }
        } else {
            i += 1;
        }
    }
    None
}

async fn brightnessctl_capture(args: &[&str]) -> Option<String> {
    let out = tokio::process::Command::new("brightnessctl")
        .args(args)
        .output()
        .await
        .ok()?;
    if !out.status.success() {
        return None;
    }
    Some(String::from_utf8_lossy(&out.stdout).to_string())
}

fn parse_first_f64(text: &str) -> Option<f64> {
    text.split_whitespace().next()?.parse::<f64>().ok()
}

#[cfg(test)]
mod tests {
    use super::parse_volume_raw;

    #[test]
    fn volume_raw_front_left() {
        let text =
            "Volume: front-left: 32768 / 50% / -18.06 dB,   front-right: 32768 / 50% / -18.06 dB";
        assert_eq!(parse_volume_raw(text), Some(32768.0));
    }

    #[test]
    fn volume_raw_mono_sink() {
        let text = "Volume: mono: 16384 / 25% / -36.12 dB";
        assert_eq!(parse_volume_raw(text), Some(16384.0));
    }

    #[test]
    fn volume_raw_first_channel_fallback() {
        let text = "Volume: front-right: 49152 / 75% / -7.50 dB";
        assert_eq!(parse_volume_raw(text), Some(49152.0));
    }

    #[test]
    fn volume_raw_missing() {
        assert_eq!(parse_volume_raw("no volume here"), None);
    }
}
