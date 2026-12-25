//! Desktop environment detection for the "auto" desktop preset.

use crate::actions::cosmic::{with_external_timeout, EXTERNAL_IO_TIMEOUT};

/// Session-bus names owned by each desktop's shell, used when the service
/// environment carries no XDG_CURRENT_DESKTOP.
const SHELL_BUS_NAMES: &[(&str, &str)] = &[
    ("com.system76.CosmicSettingsDaemon", "cosmic"),
    ("org.gnome.Shell", "gnome"),
    ("org.kde.KWin", "kde"),
];

/// Map an XDG_CURRENT_DESKTOP value (a colon-separated list such as
/// "ubuntu:GNOME") to a preset name.
pub fn preset_from_xdg(value: &str) -> Option<&'static str> {
    value
        .split(':')
        .find_map(|part| match part.trim().to_ascii_lowercase().as_str() {
            "cosmic" => Some("cosmic"),
            "gnome" | "gnome-classic" => Some("gnome"),
            "kde" => Some("kde"),
            _ => None,
        })
}

pub async fn preset_from_bus(conn: &zbus::Connection) -> Option<&'static str> {
    let proxy = with_external_timeout(EXTERNAL_IO_TIMEOUT, zbus::fdo::DBusProxy::new(conn))
        .await?
        .ok()?;
    for (bus_name, preset) in SHELL_BUS_NAMES {
        let Ok(name) = zbus::names::BusName::try_from(*bus_name) else {
            continue;
        };
        let owned = with_external_timeout(EXTERNAL_IO_TIMEOUT, proxy.name_has_owner(name)).await;
        if matches!(owned, Some(Ok(true))) {
            return Some(preset);
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::preset_from_xdg;

    #[test]
    fn maps_known_desktops() {
        assert_eq!(preset_from_xdg("COSMIC"), Some("cosmic"));
        assert_eq!(preset_from_xdg("GNOME"), Some("gnome"));
        assert_eq!(preset_from_xdg("ubuntu:GNOME"), Some("gnome"));
        assert_eq!(preset_from_xdg("GNOME-Classic:GNOME"), Some("gnome"));
        assert_eq!(preset_from_xdg("KDE"), Some("kde"));
    }

    #[test]
    fn unknown_desktops_are_not_guessed() {
        assert_eq!(preset_from_xdg(""), None);
        assert_eq!(preset_from_xdg("sway"), None);
        assert_eq!(preset_from_xdg("X-Cinnamon"), None);
    }
}
