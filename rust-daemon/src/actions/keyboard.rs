//! Virtual keyboard (uinput): keymap, shortcut parsing, key emission.

use evdev::uinput::VirtualDeviceBuilder;
use evdev::{AttributeSet, EventType, InputEvent, Key};
use std::collections::HashMap;
use std::time::Instant;

use super::Executor;
use crate::recognizer::GestureEvent;

#[derive(Default)]
pub(super) struct AltState {
    held: bool,
    shift: bool,
    since: Option<Instant>,
}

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
        add("equal", Key::KEY_EQUAL);
        add("+", Key::KEY_EQUAL);
        add("-", Key::KEY_MINUS);
        for i in 0..26u8 {
            let ch = (b'a' + i) as char;
            let key = match i {
                0 => Key::KEY_A,
                1 => Key::KEY_B,
                2 => Key::KEY_C,
                3 => Key::KEY_D,
                4 => Key::KEY_E,
                5 => Key::KEY_F,
                6 => Key::KEY_G,
                7 => Key::KEY_H,
                8 => Key::KEY_I,
                9 => Key::KEY_J,
                10 => Key::KEY_K,
                11 => Key::KEY_L,
                12 => Key::KEY_M,
                13 => Key::KEY_N,
                14 => Key::KEY_O,
                15 => Key::KEY_P,
                16 => Key::KEY_Q,
                17 => Key::KEY_R,
                18 => Key::KEY_S,
                19 => Key::KEY_T,
                20 => Key::KEY_U,
                21 => Key::KEY_V,
                22 => Key::KEY_W,
                23 => Key::KEY_X,
                24 => Key::KEY_Y,
                _ => Key::KEY_Z,
            };
            m.insert(ch.to_string(), key);
        }
        let digits = [
            Key::KEY_0,
            Key::KEY_1,
            Key::KEY_2,
            Key::KEY_3,
            Key::KEY_4,
            Key::KEY_5,
            Key::KEY_6,
            Key::KEY_7,
            Key::KEY_8,
            Key::KEY_9,
        ];
        for (i, k) in digits.iter().enumerate() {
            m.insert(i.to_string(), *k);
        }
        let fkeys = [
            Key::KEY_F1,
            Key::KEY_F2,
            Key::KEY_F3,
            Key::KEY_F4,
            Key::KEY_F5,
            Key::KEY_F6,
            Key::KEY_F7,
            Key::KEY_F8,
            Key::KEY_F9,
            Key::KEY_F10,
            Key::KEY_F11,
            Key::KEY_F12,
        ];
        for (i, k) in fkeys.iter().enumerate() {
            m.insert(format!("f{}", i + 1), *k);
        }
        m
    })
}

fn split_shortcut_tokens(text: &str) -> Vec<String> {
    // Mirrors gestureflow.models.split_shortcut: '+' (and '-' for hyphen-
    // separated combos) delimit tokens, except a trailing '+' after a '+'
    // delimiter or a trailing '-' after a '+'/'-' delimiter is the '+'/'-'
    // key itself, keeping Ctrl+-, Ctrl++, "Ctrl + -", "Ctrl + +" and Ctrl-A
    // intact. Whitespace around delimiters is ignored for that check.
    fn prev_non_ws(chars: &[char], i: usize) -> Option<char> {
        let mut j = i;
        while j > 0 {
            j -= 1;
            if !chars[j].is_whitespace() {
                return Some(chars[j]);
            }
        }
        None
    }
    let text = text.trim();
    let chars: Vec<char> = text.chars().collect();
    let mut tokens = Vec::new();
    let mut current = String::new();
    for (i, &ch) in chars.iter().enumerate() {
        let is_last = i + 1 == chars.len();
        if ch == '+' {
            let is_plus_key = is_last && (i == 0 || prev_non_ws(&chars, i) == Some('+'));
            if !current.trim().is_empty() {
                tokens.push(current.trim().to_string());
            }
            current.clear();
            if is_plus_key {
                tokens.push("+".to_string());
            }
        } else if ch == '-' {
            let is_minus_key =
                is_last && (i == 0 || matches!(prev_non_ws(&chars, i), Some('+' | '-')));
            if !current.trim().is_empty() {
                tokens.push(current.trim().to_string());
            }
            current.clear();
            if is_minus_key {
                tokens.push("-".to_string());
            }
        } else {
            current.push(ch);
        }
    }
    if !current.trim().is_empty() {
        tokens.push(current.trim().to_string());
    }
    tokens
}

pub fn parse_shortcut(text: &str) -> Option<Vec<Key>> {
    if text.is_empty() {
        return None;
    }
    let map = keymap();
    let mut out = Vec::new();
    for tok in split_shortcut_tokens(text) {
        let t = tok.to_lowercase();
        out.push(*map.get(&t)?);
    }
    if out.is_empty() {
        None
    } else {
        Some(out)
    }
}

impl Executor {
    pub(super) fn ensure_uinput(&self) {
        if self.dry_run || self.has_key_sink() {
            return;
        }
        let mut guard = self.uinput.lock().unwrap();
        if guard.is_some() {
            return;
        }
        let mut keys: Vec<Key> = keymap().values().cloned().collect();
        // Sent for GNOME; not offered as custom shortcut keys.
        keys.extend([Key::KEY_BRIGHTNESSUP, Key::KEY_BRIGHTNESSDOWN]);
        let attr: AttributeSet<Key> = keys.into_iter().collect();
        match VirtualDeviceBuilder::new()
            .and_then(|b| b.name("gestureflow-keys").with_keys(&attr))
            .and_then(|b| b.build())
        {
            Ok(dev) => *guard = Some(dev),
            Err(e) => eprintln!("[gestureflow] UInput unavailable: {}", e),
        }
    }
    pub(super) fn emit_keys(&self, events: &[(Key, i32)]) {
        if self.dry_run {
            return;
        }
        if let Some(sink) = self.key_sink.lock().unwrap().clone() {
            sink.lock().unwrap().extend_from_slice(events);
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
    /// GNOME only shows its volume/brightness popup for its own media keys
    /// (Shell rejects ShowOSD from other apps), and GNOME 49 removed the
    /// D-Bus brightness interface, so gestures press those keys instead.
    pub(super) fn uses_media_keys(&self) -> bool {
        if self.effective_desktop() != "gnome" {
            return false;
        }
        self.ensure_uinput();
        self.has_key_sink() || self.uinput.lock().unwrap().is_some()
    }
    pub(super) fn tap_key(&self, k: Key) {
        self.emit_keys(&[(k, 1), (k, 0)]);
    }
    pub(super) fn combo_tap(&self, codes: &[Key]) {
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
    pub(super) fn maybe_release_stale_alt(&self) {
        let stale = {
            let alt = self.alt.lock().unwrap();
            alt.held
                && alt
                    .since
                    .map(|t| t.elapsed().as_secs_f64() > 5.0)
                    .unwrap_or(false)
        };
        if stale {
            self.release_all();
        }
    }
    pub(super) fn app_switch(&self, prev: bool, event: &GestureEvent) -> bool {
        if event.phase == "tap" {
            // A tap produces no following end event: press and release
            // everything within this one dispatch so Alt/Shift never stick.
            let mut evs = vec![(Key::KEY_LEFTALT, 1)];
            if prev {
                evs.push((Key::KEY_LEFTSHIFT, 1));
            }
            evs.push((Key::KEY_TAB, 1));
            evs.push((Key::KEY_TAB, 0));
            if prev {
                evs.push((Key::KEY_LEFTSHIFT, 0));
            }
            evs.push((Key::KEY_LEFTALT, 0));
            self.emit_keys(&evs);
            return true;
        }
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
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_shortcut_basic_combos() {
        assert_eq!(
            parse_shortcut("Super+T"),
            Some(vec![Key::KEY_LEFTMETA, Key::KEY_T])
        );
        assert_eq!(
            parse_shortcut("Ctrl+Shift+Left"),
            Some(vec![Key::KEY_LEFTCTRL, Key::KEY_LEFTSHIFT, Key::KEY_LEFT])
        );
        assert_eq!(parse_shortcut("T"), Some(vec![Key::KEY_T]));
    }

    #[test]
    fn parse_shortcut_plus_minus_keys() {
        assert_eq!(
            parse_shortcut("Ctrl+minus"),
            Some(vec![Key::KEY_LEFTCTRL, Key::KEY_MINUS])
        );
        assert_eq!(
            parse_shortcut("Ctrl+plus"),
            Some(vec![Key::KEY_LEFTCTRL, Key::KEY_EQUAL])
        );
        assert_eq!(
            parse_shortcut("Ctrl+-"),
            Some(vec![Key::KEY_LEFTCTRL, Key::KEY_MINUS])
        );
        assert_eq!(
            parse_shortcut("Ctrl++"),
            Some(vec![Key::KEY_LEFTCTRL, Key::KEY_EQUAL])
        );
        assert_eq!(
            parse_shortcut("Ctrl+="),
            Some(vec![Key::KEY_LEFTCTRL, Key::KEY_EQUAL])
        );
        assert_eq!(parse_shortcut("-"), Some(vec![Key::KEY_MINUS]));
        assert_eq!(parse_shortcut("+"), Some(vec![Key::KEY_EQUAL]));
        assert_eq!(parse_shortcut("="), Some(vec![Key::KEY_EQUAL]));
    }

    #[test]
    fn parse_shortcut_spaced() {
        assert_eq!(
            parse_shortcut("Ctrl + -"),
            Some(vec![Key::KEY_LEFTCTRL, Key::KEY_MINUS])
        );
        assert_eq!(
            parse_shortcut("Ctrl + +"),
            Some(vec![Key::KEY_LEFTCTRL, Key::KEY_EQUAL])
        );
        assert_eq!(
            parse_shortcut("Ctrl + Shift + Left"),
            Some(vec![Key::KEY_LEFTCTRL, Key::KEY_LEFTSHIFT, Key::KEY_LEFT])
        );
    }

    #[test]
    fn parse_shortcut_hyphen_separated() {
        assert_eq!(
            parse_shortcut("Ctrl-A"),
            Some(vec![Key::KEY_LEFTCTRL, Key::KEY_A])
        );
    }

    #[test]
    fn parse_shortcut_invalid() {
        assert_eq!(parse_shortcut(""), None);
        assert_eq!(parse_shortcut("   "), None);
        assert_eq!(parse_shortcut("Ctrl+Boguskey"), None);
    }
}
