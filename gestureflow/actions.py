"""Action executor: persistent COSMIC D-Bus proxy + one persistent UInput.

Volume/brightness go through com.system76.CosmicSettingsDaemon (measured
6-8 ms via gdbus; persistent Gio proxy is faster). Key-based actions use a
single virtual keyboard created at startup -- no per-action device churn,
no subprocess for the common paths.
"""
import glob
import math
import shutil
import os
import re
import shlex
import subprocess
import threading
import time

try:
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
except Exception:  # pragma: no cover
    Gio = GLib = None

from .models import GestureEvent

COSMIC_DAEMON_NAME = "com.system76.CosmicSettingsDaemon"
COSMIC_DAEMON_PATH = "/com/system76/CosmicSettingsDaemon"
COSMIC_DAEMON_IFACE = "com.system76.CosmicSettingsDaemon"

DRY_RUN = bool(os.environ.get("GESTUREFLOW_DRY_RUN"))

def _keymap():
    from evdev import ecodes as e
    m = {
        "super": e.KEY_LEFTMETA, "win": e.KEY_LEFTMETA, "meta": e.KEY_LEFTMETA,
        "ctrl": e.KEY_LEFTCTRL, "control": e.KEY_LEFTCTRL,
        "alt": e.KEY_LEFTALT, "shift": e.KEY_LEFTSHIFT,
        "tab": e.KEY_TAB, "space": e.KEY_SPACE, "esc": e.KEY_ESC,
        "escape": e.KEY_ESC, "enter": e.KEY_ENTER, "return": e.KEY_ENTER,
        "backspace": e.KEY_BACKSPACE, "delete": e.KEY_DELETE, "del": e.KEY_DELETE,
        "home": e.KEY_HOME, "end": e.KEY_END,
        "pageup": e.KEY_PAGEUP, "pgup": e.KEY_PAGEUP,
        "pagedown": e.KEY_PAGEDOWN, "pgdn": e.KEY_PAGEDOWN,
        "left": e.KEY_LEFT, "right": e.KEY_RIGHT, "up": e.KEY_UP, "down": e.KEY_DOWN,
        "xf86audiomute": e.KEY_MUTE, "xf86audioraisevolume": e.KEY_VOLUMEUP,
        "xf86audiolowervolume": e.KEY_VOLUMEDOWN,
        "xf86audioprev": e.KEY_PREVIOUSSONG, "xf86audionext": e.KEY_NEXTSONG,
        "xf86audioplay": e.KEY_PLAYPAUSE, "xf86audiopause": e.KEY_PLAYPAUSE,
        "xf86audiostop": e.KEY_STOPCD,
    }
    for i in range(26):
        m[chr(ord("a") + i)] = getattr(e, f"KEY_{chr(65+i)}")
    for i in range(10):
        m[str(i)] = getattr(e, f"KEY_{i}")
    for i in range(1, 13):
        m[f"f{i}"] = getattr(e, f"KEY_F{i}")
    for name, code in (("plus", e.KEY_EQUAL), ("minus", e.KEY_MINUS),
                       ("comma", e.KEY_COMMA), ("period", e.KEY_DOT),
                       ("slash", e.KEY_SLASH), ("backslash", e.KEY_BACKSLASH),
                       ("semicolon", e.KEY_SEMICOLON), ("apostrophe", e.KEY_APOSTROPHE),
                       ("bracketleft", e.KEY_LEFTBRACE), ("bracketright", e.KEY_RIGHTBRACE)):
        m[name] = code
    m["="] = e.KEY_EQUAL
    m["-"] = e.KEY_MINUS
    return m

_KEYMAP = None
def keymap():
    global _KEYMAP
    if _KEYMAP is None:
        _KEYMAP = _keymap()
    return _KEYMAP

def parse_shortcut(text):
    """'Super+Ctrl+Right' -> [KEY_LEFTMETA, KEY_LEFTCTRL, KEY_RIGHT] or None."""
    if not text:
        return None
    km = keymap()
    codes = []
    for tok in text.replace("-", "+").split("+"):
        tok = tok.strip().lower()
        if not tok:
            continue
        code = km.get(tok)
        if code is None:
            return None
        codes.append(code)
    return codes or None

class ActionExecutor:
    def __init__(self, uinput=None):
        self._uinput = uinput
        self._uinput_tried = uinput is not None
        self._proxy = None
        self._proxy_tried = False
        self._alt_held = False
        self._alt_shift_held = False
        self._alt_since = 0.0
        self.dispatched = 0
        self.desktop = "cosmic"
        self.errors = 0
        self._cont = None        # continuous (fluid) volume/brightness state
        self._bri_max = None
        self._vol_thread = None
        self._vol_lock = threading.Lock()
        self._vol_event = threading.Event()
        self._vol_pending = None
        self._bri_pending = None
        self._vol_stop = threading.Event()
        self._inertia = None
        self._inertia_source = 0

    # -- lazy singletons -------------------------------------------------
    def _get_uinput(self):
        if DRY_RUN:
            return None
        if self._uinput is None and not self._uinput_tried:
            self._uinput_tried = True
            try:
                from evdev import UInput, ecodes as e
                codes = list(keymap().values())
                media = [e.KEY_VOLUMEUP, e.KEY_VOLUMEDOWN, e.KEY_MUTE,
                         e.KEY_PLAYPAUSE, e.KEY_PREVIOUSSONG, e.KEY_NEXTSONG]
                self._uinput = UInput(
                    {e.EV_KEY: sorted(set(codes + media))},
                    name="gestureflow-keys", version=1)
            except Exception as exc:
                print(f"[gestureflow] UInput unavailable: {exc}", flush=True)
                self._uinput = None
        return self._uinput

    def _get_proxy(self):
        if DRY_RUN or Gio is None:
            return None
        if self._proxy is None and not self._proxy_tried:
            self._proxy_tried = True
            try:
                self._proxy = Gio.DBusProxy.new_for_bus_sync(
                    Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
                    COSMIC_DAEMON_NAME, COSMIC_DAEMON_PATH, COSMIC_DAEMON_IFACE, None)
            except Exception as exc:
                print(f"[gestureflow] COSMIC daemon proxy failed: {exc}", flush=True)
                self._proxy = None
        return self._proxy

    def reset_proxy(self):
        self._proxy = None
        self._proxy_tried = False

    def warmup(self):
        """Create D-Bus proxy + UInput now so the first real gesture is fast."""
        try:
            self._get_proxy()
        except Exception:
            pass
        try:
            self._get_uinput()
        except Exception:
            pass

    # -- low level key sending -------------------------------------------
    def _write(self, code, value):
        ui = self._get_uinput()
        if ui is None:
            return
        from evdev import ecodes as e
        ui.write(e.EV_KEY, code, value)
        ui.syn()

    def _press(self, code):
        self._write(code, 1)

    def _release(self, code):
        self._write(code, 0)

    def _tap(self, code):
        self._press(code)
        self._release(code)

    def _combo_tap(self, codes):
        for c in codes[:-1]:
            self._press(c)
        self._tap(codes[-1])
        for c in reversed(codes[:-1]):
            self._release(c)

    def release_all(self):
        from evdev import ecodes as e
        if self._alt_shift_held:
            self._release(e.KEY_LEFTSHIFT)
            self._alt_shift_held = False
        if self._alt_held:
            self._release(e.KEY_LEFTALT)
            self._alt_held = False

    def _maybe_release_stale_alt(self):
        if self._alt_held and time.monotonic() - self._alt_since > 5.0:
            self.release_all()

    # -- D-Bus helpers -----------------------------------------------------
    def _call_daemon(self, method):
        proxy = self._get_proxy()
        if proxy is not None:
            try:
                proxy.call_sync(method, None, Gio.DBusCallFlags.NONE, 2000, None)
                return True
            except Exception:
                self.reset_proxy()
        # fallback: pactl for volume (brightness has no safe non-root fallback here)
        if method in ("VolumeUp", "VolumeDown"):
            arg = "+5%" if method == "VolumeUp" else "-5%"
            subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", arg],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if method == "VolumeMuteToggle":
            subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        return False

    # -- continuous (fluid) volume / brightness --------------------------
    # Instead of fixed 5% steps, the value follows finger travel: baseline is
    # read at gesture start, then the absolute target is set from the total
    # distance travelled. Updates follow the recognizer repeat cadence
    # (~20 ms), so the OSD scrubs smoothly like a slider.
    def _read_volume_raw(self):
        """Raw sink volume (0..65536) -- full precision, no 1% quantization."""
        try:
            out = subprocess.run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
                                 capture_output=True, text=True, timeout=2).stdout
            m = re.search(r"front-left:\s*(\d+)", out)
            if m:
                return float(m.group(1))
        except Exception:
            pass
        return None

    def _ensure_vol_worker(self):
        if self._vol_thread is not None and self._vol_thread.is_alive():
            return
        self._vol_stop.clear()
        self._vol_thread = threading.Thread(target=self._vol_worker_loop,
                                            name="gestureflow-vol", daemon=True)
        self._vol_thread.start()

    def _vol_worker_loop(self):
        # pactl spawns (~6 ms) and D-Bus brightness sets run off the input
        # loop, latest value wins. Never call_sync from the GLib io callback:
        # it pumps a nested loop and can re-enter frame processing.
        bri_proxy = None
        bri_max = self._bri_max
        while not self._vol_stop.is_set():
            if not self._vol_event.wait(0.5):
                continue
            with self._vol_lock:
                raw = self._vol_pending
                self._vol_pending = None
                bri = getattr(self, "_bri_pending", None)
                self._bri_pending = None
            self._vol_event.clear()
            if self._vol_stop.is_set():
                continue
            if raw is not None:
                subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", str(int(round(raw)))],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if bri is not None:
                try:
                    if bri_proxy is None:
                        bri_proxy = Gio.DBusProxy.new_for_bus_sync(
                            Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
                            COSMIC_DAEMON_NAME, COSMIC_DAEMON_PATH, COSMIC_DAEMON_IFACE, None)
                    if bri_max is None:
                        r = bri_proxy.call_sync(
                            "org.freedesktop.DBus.Properties.Get",
                            GLib.Variant("(ss)", (COSMIC_DAEMON_IFACE, "MaxDisplayBrightness")),
                            Gio.DBusCallFlags.NONE, 2000, None)
                        bri_max = r.get_child_value(0).get_variant().get_int32() or 65535
                    raw_bri = max(0, min(bri_max, int(round(bri / 100.0 * bri_max))))
                    bri_proxy.call_sync(
                        "org.freedesktop.DBus.Properties.Set",
                        GLib.Variant("(ssv)", (COSMIC_DAEMON_IFACE, "DisplayBrightness",
                                                GLib.Variant("i", raw_bri))),
                        Gio.DBusCallFlags.NONE, 2000, None)
                except Exception:
                    bri_proxy = None

    def _submit_volume_raw(self, raw):
        self._ensure_vol_worker()
        with self._vol_lock:
            self._vol_pending = float(raw)
        self._vol_event.set()
        return True

    def _submit_brightness_pct(self, pct):
        self._ensure_vol_worker()
        with self._vol_lock:
            self._bri_pending = float(pct)
        self._vol_event.set()
        return True

    @staticmethod
    def _rubber_clamp(value, max_u):
        """Niri-style rubber band beyond bounds: excess travel is compressed
        (limit 6% of range), so reversing feels immediate, with no dead zone."""
        limit = max_u * 0.06
        stiffness = 0.6
        def band(x):
            return (1.0 - (1.0 / (x * stiffness / limit + 1.0))) * limit
        if value < 0:
            return -band(-value)
        if value > max_u:
            return max_u + band(value - max_u)
        return value

    def _set_units(self, family, units):
        if family == "volume":
            return self._submit_volume_raw(units)
        return self._submit_brightness_pct(units)

    def _cancel_inertia(self):
        if self._inertia_source and GLib is not None:
            try:
                GLib.source_remove(self._inertia_source)
            except Exception:
                pass
        self._inertia_source = 0
        self._inertia = None

    def _maybe_start_inertia(self, family):
        """Flick inertia on release (niri/macOS style): velocity is estimated
        from the last 150 ms of travel; a fast flick keeps gliding with
        exponential decay (tau ~120 ms) instead of stopping dead."""
        st = self._cont
        if st is None or st["family"] != family or GLib is None:
            return
        hist = st.get("hist") or []
        if len(hist) < 2:
            return
        t0, d0 = hist[0]
        t1, d1 = hist[-1]
        if t1 <= t0:
            return
        vel_units = st.get("vel_units") or \
            (d1 - d0) / ((t1 - t0) / 1000.0) * st["scale"] * st.get("sign", 1)
        if abs(vel_units) < st["max_u"] * 1.2:  # below ~120%/s: no fling
            return
        self._cancel_inertia()
        self._inertia = {"family": family, "cur": st["last_units"],
                         "vel": vel_units, "max_u": st["max_u"],
                         "t_last": time.monotonic(), "t_start": time.monotonic()}
        self._inertia_source = GLib.timeout_add(12, self._inertia_tick)

    def _inertia_tick(self):
        st = self._inertia
        if st is None:
            return False
        now = time.monotonic()
        dt = min(0.05, max(0.0, now - st["t_last"]))
        st["t_last"] = now
        st["cur"] += st["vel"] * dt
        st["vel"] *= math.exp(-dt / 0.12)
        cur = max(0.0, min(st["max_u"], st["cur"]))
        self._set_units(st["family"], cur)
        if (cur <= 0.0 or cur >= st["max_u"] or now - st["t_start"] > 0.6
                or abs(st["vel"]) < st["max_u"] * 0.03):
            self._inertia = None
            self._inertia_source = 0
            return False
        return True

    def _prop_get(self, name):
        proxy = self._get_proxy()
        if proxy is None:
            return None
        r = proxy.call_sync("org.freedesktop.DBus.Properties.Get",
                            GLib.Variant("(ss)", (COSMIC_DAEMON_IFACE, name)),
                            Gio.DBusCallFlags.NONE, 2000, None)
        return r.get_child_value(0).get_variant().get_int32()

    def _read_brightness_pct(self):
        try:
            raw = self._prop_get("DisplayBrightness")
            if raw is not None:
                if self._bri_max is None:
                    self._bri_max = self._prop_get("MaxDisplayBrightness") or 65535
                return raw * 100.0 / self._bri_max
        except Exception:
            pass
        return _sysfs_read_pct()

    def _set_brightness_pct(self, pct):
        proxy = self._get_proxy()
        if proxy is not None and self._bri_max is not None:
            try:
                raw = int(round(pct / 100.0 * self._bri_max))
                raw = max(0, min(self._bri_max, raw))
                proxy.call_sync("org.freedesktop.DBus.Properties.Set",
                                GLib.Variant("(ssv)", (COSMIC_DAEMON_IFACE, "DisplayBrightness",
                                                        GLib.Variant("i", raw))),
                                Gio.DBusCallFlags.NONE, 2000, None)
                return True
            except Exception:
                self.reset_proxy()
        if shutil.which("brightnessctl"):
            r = subprocess.run(["brightnessctl", "set", f"{pct:.0f}%"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode == 0:
                return True
        try:
            bf, mf = _sysfs_backlight_files()
            if bf:
                mx = int(open(mf).read().strip())
                raw = int(round(pct / 100.0 * mx))
                lp = Gio.DBusProxy.new_for_bus_sync(
                    Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None,
                    "org.freedesktop.login1",
                    "/org/freedesktop/login1/session/auto",
                    "org.freedesktop.login1.Session", None)
                lp.call_sync("SetBrightness", GLib.Variant("(su)", ("backlight", raw)),
                             Gio.DBusCallFlags.NONE, 2000, None)
                return True
        except Exception:
            pass
        return _sysfs_write_pct(pct)

    def _continuous(self, family, sign, event, gain=1.0):
        # Units domain: volume = raw 0..65536, brightness = percent.
        # Direction semantics: the *binding's* action sign decides whether
        # travelling in the gesture direction raises or lowers the value,
        # so swapped bindings (e.g. right swipe = volume_down) behave as
        # labelled. On reversal the opposite binding takes over as a new
        # segment anchored at the current value.
        #   delta = action_sign * move_sign * (dist - segment_first) * scale
        # where move_sign is the direction of travel in signed-distance
        # space (right/down/out = +). Rubber band compresses overshoot.
        if family == "volume":
            max_u = 65536.0
            scale = (65536.0 / 0.45) if event.kind == "pinch" else (65536.0 / 1800.0)
        else:
            max_u = 100.0
            scale = (100.0 / 0.45) if event.kind == "pinch" else (100.0 / 1800.0)
        try:
            scale *= max(0.1, min(5.0, float(gain)))
        except (TypeError, ValueError):
            pass
        dist = float(event.distance or 0.0)
        st = self._cont
        if st is None or st["family"] != family or st.get("sign") != sign:
            if st is not None and st["family"] == family:
                baseline = st["last_units"]  # reversal: continue from here
            else:
                baseline = self._read_volume_raw() if family == "volume" else self._read_brightness_pct()
                if baseline is None:
                    method = {"volume_up": "VolumeUp", "volume_down": "VolumeDown",
                              "brightness_up": "IncreaseDisplayBrightness",
                              "brightness_down": "DecreaseDisplayBrightness"}[
                                  (family + ("_up" if sign > 0 else "_down"))]
                    return self._call_daemon(method)
                self._cancel_inertia()
            st = {"family": family, "sign": sign, "baseline": baseline,
                  "seg_first": dist, "last_units": baseline,
                  "hist": (st["hist"] if st and st["family"] == family else []),
                  "max_u": max_u, "scale": scale, "vel_units": 0.0}
            self._cont = st
        ts = event.timestamp_ms if event.timestamp_ms is not None else (time.monotonic() * 1000.0)
        hist = st["hist"]
        hist.append((ts, dist))
        while hist and ts - hist[0][0] > 150:
            hist.pop(0)
        st["scale"] = scale
        move_sign = 1.0 if dist >= st["seg_first"] else -1.0
        if len(hist) >= 2 and hist[-1][0] > hist[0][0]:
            vel_dist = (hist[-1][1] - hist[0][1]) / ((hist[-1][0] - hist[0][0]) / 1000.0)
            st["vel_units"] = sign * move_sign * vel_dist * scale
        target = st["baseline"] + sign * move_sign * (dist - st["seg_first"]) * scale
        target = max(0.0, min(st["max_u"], self._rubber_clamp(target, st["max_u"])))
        if round(target) != round(st["last_units"]):
            if self._set_units(family, target):
                st["last_units"] = target
        return True

    # -- dispatch ----------------------------------------------------------
    def dispatch(self, binding, event: GestureEvent):
        self._maybe_release_stale_alt()
        action = (binding or {}).get("action", "none")
        try:
            if DRY_RUN:
                print(f"[dry-run] action={action} gesture={event.key} phase={event.phase}", flush=True)
                self.dispatched += 1
                return True
            ok = self._run(action, binding or {}, event)
            if ok:
                self.dispatched += 1
            return ok
        except Exception as exc:
            self.errors += 1
            print(f"[gestureflow] action {action} failed: {exc}", flush=True)
            return False

    def _desktop_combo(self, action, event):
        if event.phase == "end":
            return True
        text = DESKTOP_COMBOS.get(action, {}).get(getattr(self, "desktop", "cosmic"), "")
        codes = parse_shortcut(text) if text else None
        if codes:
            self._combo_tap(codes)
            return True
        return False

    def _run(self, action, binding, event):
        from evdev import ecodes as e
        if action == "none":
            return True
        if event.phase == "end" and action not in ("app_next", "app_prev"):
            fam = {"volume_up": "volume", "volume_down": "volume",
                   "brightness_up": "brightness", "brightness_down": "brightness"}.get(action)
            if fam:
                self._maybe_start_inertia(fam)
            self._cont = None
            return True  # end only releases held modifiers (app switch)
        if action == "volume_up":
            return self._continuous("volume", +1, event, binding.get("gain", 1.0))
        if action == "volume_down":
            return self._continuous("volume", -1, event, binding.get("gain", 1.0))
        if action == "mute":
            self._cont = None
            return self._call_daemon("VolumeMuteToggle")
        if action == "brightness_up":
            return self._continuous("brightness", +1, event, binding.get("gain", 1.0))
        if action == "brightness_down":
            return self._continuous("brightness", -1, event, binding.get("gain", 1.0))
        if action in ("app_next", "app_prev"):
            return self._app_switch(action, event)
        if action == "workspace_next":
            return self._desktop_combo("workspace_next", event)
        if action == "workspace_prev":
            return self._desktop_combo("workspace_prev", event)
        if action == "workspace_goto":
            if event.phase == "end":
                return True
            n = int(binding.get("workspace", 1))
            code = getattr(e, f"KEY_{n}")
            self._combo_tap([e.KEY_LEFTMETA, code])
            return True
        if action == "workspace_overview":
            return self._desktop_combo("workspace_overview", event)
        if action == "app_launcher":
            if event.phase == "end":
                return True
            self._tap(e.KEY_LEFTMETA)
            return True
        if action in ("window_close", "window_maximize", "window_minimize"):
            return self._desktop_combo(action, event)
        if action == "media_play_pause":
            if event.phase != "end":
                self._tap(e.KEY_PLAYPAUSE)
            return True
        if action == "media_next":
            if event.phase != "end":
                self._tap(e.KEY_NEXTSONG)
            return True
        if action == "media_prev":
            if event.phase != "end":
                self._tap(e.KEY_PREVIOUSSONG)
            return True
        if action == "shortcut":
            if event.phase == "end":
                return True
            codes = parse_shortcut(binding.get("shortcut", ""))
            if codes:
                self._combo_tap(codes)
                return True
            return False
        if action == "launch":
            if event.phase == "end":
                return True
            app_id = binding.get("app_id", "")
            if Gio is not None and app_id:
                try:
                    info = Gio.DesktopAppInfo.new(app_id)
                    if info is not None and info.launch([], None):
                        return True
                except Exception:
                    pass  # fall through to gtk-launch
                r = subprocess.run(["gtk-launch", app_id],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return r.returncode == 0
            return False
        if action == "command":
            if event.phase == "end":
                return True
            cmd = binding.get("command", "")
            if cmd:
                subprocess.Popen(shlex.split(cmd), stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True, close_fds=True)
                return True
            return False
        return False

    def _app_switch(self, action, event):
        from evdev import ecodes as e
        if event.phase == "end":
            self.release_all()
            return True
        if not self._alt_held:
            self._press(e.KEY_LEFTALT)
            self._alt_held = True
            self._alt_since = time.monotonic()
            if action == "app_prev":
                self._press(e.KEY_LEFTSHIFT)
                self._alt_shift_held = True
        elif action == "app_prev" and not self._alt_shift_held:
            self._press(e.KEY_LEFTSHIFT)   # reversed direction mid-gesture
            self._alt_shift_held = True
        elif action == "app_next" and self._alt_shift_held:
            self._release(e.KEY_LEFTSHIFT)
            self._alt_shift_held = False
        self._tap(e.KEY_TAB)
        return True

    def shutdown(self):
        self._cancel_inertia()
        self._vol_stop.set()
        self._vol_event.set()
        self.release_all()
        if self._uinput is not None:
            try:
                self._uinput.close()
            except Exception:
                pass
            self._uinput = None
