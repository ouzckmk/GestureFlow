"""GestureFlow daemon: passive evdev reader + GLib loop + D-Bus control API.

Never grabs the device (EVIOCGRAB off) so the pointer keeps working.
Blocked in the GLib poll loop when idle -> near-zero CPU.
"""
# NOTE: Python fallback daemon. The primary daemon is the Rust binary in
# rust-daemon/ (see systemd/gestureflow.service); this module is kept for
# systems without Cargo, for the .deb wrapper fallback, and for
# tests/test_e2e.py. Do not delete without updating those consumers.
import argparse
import ctypes
import json
import os
import signal
import sys
import time
import warnings

warnings.filterwarnings("ignore", category=DeprecationWarning)

import gi
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib

from . import config as config_mod
from .actions import ActionExecutor
from .models import is_touchpad_candidate, GestureEvent, parse_gesture_key, EV_SYN, EV_ABS, EV_KEY, SYN_REPORT
from .recognizer import Recognizer

VIRTUAL_NAME = "GestureFlow Virtual Touchpad"

DBUS_NAME = "io.github.GestureFlow.Daemon"
DBUS_PATH = "/io/github/GestureFlow/Daemon"
DBUS_IFACE = "io.github.GestureFlow.Daemon"

DBUS_XML = f"""
<node>
  <interface name="{DBUS_IFACE}">
    <method name="Reload"><arg type="b" direction="out" name="ok"/></method>
    <method name="GetStatus"><arg type="s" direction="out" name="json"/></method>
    <method name="TestGesture">
      <arg type="s" direction="in" name="gesture_key"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
    <method name="SetEnabled">
      <arg type="b" direction="in" name="enabled"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
    <signal name="GestureDetected"><arg type="s" name="info"/></signal>
  </interface>
</node>
"""

def log(msg):
    print(f"[gestureflow] {msg}", flush=True)

def _sysfs_props(devnode):
    """INPUT_PROP bitmask from sysfs properties file (0 on failure)."""
    try:
        ev = os.path.basename(devnode)
        with open(f"/sys/class/input/{ev}/device/properties") as f:
            return int(f.read().strip(), 16)
    except Exception:
        return 0

def _device_dims(dev):
    try:
        from evdev import ecodes as _e
        ax = dev.absinfo(_e.ABS_X)
        ay = dev.absinfo(_e.ABS_Y)
        return {
            "device_min_x": ax.min, "device_width": ax.max, "device_res_x": ax.resolution,
            "device_min_y": ay.min, "device_height": ay.max, "device_res_y": ay.resolution,
        }
    except Exception:
        return None

def find_touchpad(match_name=None, forced_path=None):
    """Return (path, name) of the best MT touchpad, or (None, None)."""
    try:
        import evdev
    except Exception:
        return None, None
    if forced_path:
        try:
            d = evdev.InputDevice(forced_path)
            name = d.name
            d.close()
            return forced_path, name
        except Exception:
            return None, None
    best = None
    for path in evdev.list_devices():
        try:
            d = evdev.InputDevice(path)
        except Exception:
            continue
        try:
            if (d.name or "") == VIRTUAL_NAME:
                continue  # never pick our own virtual device
            caps = d.capabilities()
            abs_caps = caps.get(3, [])  # EV_ABS codes (ints or tuples)
            codes = set()
            for entry in abs_caps:
                codes.add(entry[0] if isinstance(entry, tuple) else entry)
            props = _sysfs_props(path)
            direct = bool(props & (1 << 1))          # INPUT_PROP_DIRECT
            key_codes = set(caps.get(1, []))
            pointer_like = bool(props & 1) or 325 in key_codes  # POINTER or BTN_TOOL_FINGER
            if not is_touchpad_candidate(d.name or "", direct, pointer_like, 47 in codes, 53 in codes):
                continue
            name = d.name or ""
            score = 0
            low = name.lower()
            if "touchpad" in low or "trackpad" in low:
                score += 10
            if match_name and match_name.lower() in low:
                score += 20
            if best is None or score > best[0]:
                best = (score, path, name)
        finally:
            d.close()
    if best:
        return best[1], best[2]
    return None, None

class Daemon:
    def __init__(self, config_path=None, device_path=None, no_dbus=False):
        self.config_path = config_path or config_mod.CONFIG_PATH
        self.cfg = config_mod.load_config(self.config_path)
        if device_path:
            self.cfg["device"]["path"] = device_path
        self.recognizer = Recognizer(self.cfg.get("recognizer"))
        self.executor = ActionExecutor()
        self.no_dbus = no_dbus
        self.device_path = None
        self.device_name = None
        self._dev = None
        self._watch_id = 0
        self._conn = None
        self._obj_path = None
        self.started_at = time.monotonic()
        self.recognized = 0
        self.dispatched = 0
        self.last_dispatch_ms = 0.0
        self.max_dispatch_ms = 0.0
        self._reload_source = 0
        self._iface_info = None
        self._last_dispatch = {}  # per-gesture repeat_ms override tracking
        self._dev_dims = None
        self._step_last = None    # (key, signed distance) for step trigger mode
        self._busy = False
        self._virt = None            # virtual forwarding device (grab mode)
        self._grabbing = False
        self._frame_mode = "forward"  # forward | buffer | suppress
        self._buffer = []
        self._buffer_since = 0.0
        self._pending = []
        self._prev_n = 0

    # ----- config ------------------------------------------------------
    def reload_config(self):
        try:
            cfg = config_mod.load_config(self.config_path)
            if self.cfg.get("device", {}).get("path") and not cfg["device"].get("path"):
                cfg["device"]["path"] = self.cfg["device"]["path"]
            self.cfg = cfg
            if getattr(self, "_dev_dims", None):
                rec = dict(cfg.get("recognizer") or {})
                rec.update(self._dev_dims)
                cfg["recognizer"] = rec
            if hasattr(self, "executor"):
                self.executor.desktop = cfg.get("desktop_preset", "cosmic")
            self.recognizer.update_config(cfg.get("recognizer"))
            self.executor.reset_proxy()
            log("config reloaded")
            return True
        except Exception as exc:
            log(f"config reload failed (keeping current): {exc}")
            return False

    def _watch_config_dir(self):
        directory = os.path.dirname(self.config_path) or "."
        os.makedirs(directory, exist_ok=True)
        f = Gio.File.new_for_path(directory)
        monitor = f.monitor_directory(Gio.FileQueryInfoFlags.NONE, None)
        _events = tuple(
            getattr(Gio.FileMonitorEvent, n) for n in
            ("CHANGES_DONE_HINT", "CREATED", "DELETED", "MOVED_IN", "MOVED_TO")
            if hasattr(Gio.FileMonitorEvent, n))
        def on_changed(_mon, _file, _other, event):
            if event in _events:
                if self._reload_source:
                    GLib.source_remove(self._reload_source)
                self._reload_source = GLib.timeout_add(60, self._reload_cb)
        monitor.connect("changed", on_changed)
        self._monitor = monitor

    def _reload_cb(self):
        self._reload_source = 0
        self.reload_config()
        return False

    # ----- device --------------------------------------------------------
    def _open_device(self):
        import evdev
        match = (self.cfg.get("device") or {}).get("match_name")
        forced = (self.cfg.get("device") or {}).get("path")
        path, name = find_touchpad(match, forced)
        if path is None:
            log("no touchpad found; retrying in 2s")
            GLib.timeout_add(2000, self._open_device_cb)
            return False
        try:
            dev = evdev.InputDevice(path)
        except Exception as exc:
            log(f"cannot open {path}: {exc}; retrying in 2s")
            GLib.timeout_add(2000, self._open_device_cb)
            return False
        self._dev = dev
        self.device_path, self.device_name = path, name
        self._dev_dims = _device_dims(dev)
        if self._dev_dims:
            _rec = dict(self.cfg.get("recognizer") or {})
            _rec.update(self._dev_dims)
            self.recognizer.update_config(_rec)
        dev_cfg = self.cfg.get("device") or {}
        grab = bool(dev_cfg.get("grab")) and bool(dev_cfg.get("virtual_forward", True))
        if grab:
            # Grab the real device and forward events to a virtual touchpad.
            # COSMIC then only sees gestures we let through: frames of bound
            # 3+ finger gestures are buffered and discarded, so the native
            # 4-finger workspace swipe stays silent while our action runs.
            try:
                self._virt = self._create_virtual(dev)
                dev.grab()
                self._grabbing = True
                log(f"grab+virtual forwarding active: {name} @ {path}")
            except Exception as exc:
                self._close_virtual()
                grab = False
                log(f"grab/virtual setup failed ({exc}); continuing passive")
        if not grab:
            log(f"listening (passive): {name} @ {path}")
        self._watch_id = GLib.io_add_watch(
            dev.fileno(), GLib.PRIORITY_HIGH, GLib.IO_IN, self._on_readable)
        return True

    def _open_device_cb(self):
        self._open_device()
        return False

    def _create_virtual(self, dev):
        from evdev import UInput
        caps = dev.capabilities()
        mirrored = {t: caps[t] for t in (EV_KEY, EV_ABS) if t in caps}
        bits = _sysfs_props(dev.path)
        prop_list = [p for p in range(8) if bits & (1 << p)]
        return UInput(mirrored, name=VIRTUAL_NAME, version=1,
                      input_props=prop_list or None)

    def _close_virtual(self):
        if self._virt is not None:
            try:
                self._virt.close()
            except Exception:
                pass
            self._virt = None

    def _write_frame(self, frame):
        ui = self._virt
        if ui is None:
            return
        for (t, c, v, _ts) in frame:
            if t == EV_SYN:
                continue
            ui.write(t, c, v)
        ui.syn()

    def _flush_buffer(self):
        for f in self._buffer:
            self._write_frame(f)
        self._buffer = []

    def _release_all_virtual(self):
        """Send an all-slots-up frame to the virtual device.

        When a bound gesture is suppressed, frames before the buffer
        started (1-2 fingers landing) were already forwarded, so the
        virtual touchpad still believes those slots are down. Without
        this, libinput leaves the pointer frozen until the next touch.
        """
        ui = self._virt
        if ui is None:
            return
        try:
            from .models import ABS_MT_SLOT, ABS_MT_TRACKING_ID
            for slot in range(10):
                ui.write(EV_ABS, ABS_MT_SLOT, slot)
                ui.write(EV_ABS, ABS_MT_TRACKING_ID, -1)
            ui.write(EV_KEY, 330, 0)  # BTN_TOUCH
            ui.syn()
        except Exception as exc:
            log(f"virtual release-all failed: {exc!r}")

    def _close_device(self):
        if self._watch_id:
            GLib.source_remove(self._watch_id)
            self._watch_id = 0
        if self._dev is not None:
            try:
                if self._grabbing:
                    self._dev.ungrab()
            except Exception:
                pass
            self._grabbing = False
            try:
                self._dev.close()
            except Exception:
                pass
            self._dev = None
        self._close_virtual()
        self._frame_mode = "forward"
        self._buffer = []
        self._pending = []
        self._prev_n = 0

    def _on_readable(self, fd, condition):
        if condition & (GLib.IO_ERR | GLib.IO_HUP):
            log("device disconnected; rescanning")
            self._close_device()
            GLib.timeout_add(1000, self._open_device_cb)
            return False
        # Reentrancy guard: a nested GLib loop (e.g. sync D-Bus call) must
        # not re-enter frame processing and corrupt buffer state. Deferred
        # events stay in the kernel buffer and are handled on the outer pass.
        if getattr(self, "_busy", False):
            return True
        self._busy = True
        self._io_calls = getattr(self, "_io_calls", 0) + 1
        if self.cfg.get("debug_tap") and self._io_calls <= 5:
            log(f"io callback #{self._io_calls} cond={condition}")
        try:
            try:
                events = self._dev.read()
            except BlockingIOError:
                return True
            except OSError as exc:
                log(f"device read failed: {exc}; rescanning")
                self._close_device()
                GLib.timeout_add(1000, self._open_device_cb)
                return False
            for ev in events:
                ts_ms = ev.timestamp() * 1000.0 if hasattr(ev, "timestamp") else time.monotonic() * 1000.0
                self._pending.append((ev.type, ev.code, ev.value, ts_ms))
                if ev.type == EV_SYN and ev.code == SYN_REPORT:
                    frame, self._pending = self._pending, []
                    self._process_frame(frame, ts_ms)
            return True
        except Exception as exc:
            # Never let one bad frame kill the watch (pointer would freeze
            # while the device stays grabbed). Log and keep listening.
            log(f"frame processing error (continuing): {exc!r}")
            return True
        finally:
            self._busy = False

    def _maybe_log_diag(self):
        if self.cfg.get("debug_tap") and self.recognizer.diag_seq != getattr(self, "_diag_seen", 0):
            self._diag_seen = self.recognizer.diag_seq
            log(f"tap-diag: {self.recognizer._diag}")

    def _poll_cb(self):
        # Finalize candidates whose fingers lifted into device silence.
        try:
            for gev in self.recognizer.poll(time.time() * 1000.0):
                self._handle(gev)
            self._maybe_log_diag()
            # Watchdog: never stay in buffer/suppress with no fingers down
            # and a silent device -- that would freeze the virtual pointer.
            now_ms = time.time() * 1000.0
            if self._frame_mode in ("buffer", "suppress") \
                    and self.recognizer.active_count() == 0 \
                    and now_ms - self.recognizer.last_frame_ts > 100:
                if self._frame_mode == "buffer":
                    self._flush_buffer()
                self._frame_mode = "forward"
                self._buffer = []
                self._release_all_virtual()
                log("frame-mode watchdog: released stuck buffer/suppress")
        except Exception as exc:
            log(f"poll error (continuing): {exc!r}")
        return True

    def _process_frame(self, frame, ts_ms):
        gevs = []
        for (t, c, v, ets) in frame:
            gevs.extend(self.recognizer.feed(t, c, v, ets))
        self._maybe_log_diag()

        if self._virt is None:  # passive legacy mode: recognise only
            for g in gevs:
                self._handle(g)
            return

        n = self.recognizer.active_count()
        bindings = self.cfg.get("bindings") or {}
        enabled = bool(self.cfg.get("enabled", True))

        def _bound(g):
            b = bindings.get(g.key)
            if g.kind == "corner" and not b:
                b = bindings.get(f"tap_{g.fingers}")  # plain-tap fallback
            return enabled and bool(b) and b.get("action") not in (None, "none")

        if self._frame_mode == "forward":
            if n >= 3 and self._prev_n < 3:
                # 3rd finger landed: hold frames until we know whether this
                # gesture is one of ours (then COSMIC never sees it)
                self._frame_mode = "buffer"
                self._buffer = [frame]
                self._buffer_since = ts_ms
            else:
                self._write_frame(frame)
        elif self._frame_mode == "buffer":
            self._buffer.append(frame)
            if any(_bound(g) and g.phase in ("start", "tap") for g in gevs):
                self._buffer = []          # suppress: discard everything held
                self._frame_mode = "suppress"
            elif (any(g.phase == "start" for g in gevs) or n == 0
                    or 0 < n < 3 or ts_ms - self._buffer_since > 1500):
                self._flush_buffer()       # not ours: let COSMIC/libinput have it
                self._frame_mode = "forward"
        elif self._frame_mode == "suppress":
            if n == 0:
                self._frame_mode = "forward"
                self._buffer = []
                self._release_all_virtual()

        for g in gevs:
            self._handle(g)
        self._prev_n = n

    # ----- gesture handling ----------------------------------------------
    def _handle(self, gev: GestureEvent):
        self.recognized += 1
        self._emit_signal(f"{gev.key}|{gev.phase}")
        if not self.cfg.get("enabled", True):
            return
        binding = (self.cfg.get("bindings") or {}).get(gev.key)
        if gev.kind == "corner" and not binding:
            # no corner-specific assignment: fall back to the plain tap binding
            binding = (self.cfg.get("bindings") or {}).get(f"tap_{gev.fingers}")
        if not binding or binding.get("action") in (None, "none"):
            if gev.phase == "end":
                # release any held modifiers from a previous binding
                self.executor.release_all()
            return
        # repeats only for bindings that opt in (except hold-style app switch).
        # Continuous actions (volume/brightness scrubbing) always accept
        # repeats -- without them a fresh binding would do nothing at all.
        if gev.phase == "repeat" and not binding.get("repeat") \
                and binding.get("action") not in ("app_next", "app_prev",
                                                  "volume_up", "volume_down",
                                                  "brightness_up", "brightness_down"):
            return
        # trigger mode: continuous (default) | step (one trigger per step_px
        # of travel, direction reversal resets) | once (start only)
        mode = binding.get("step_mode", "continuous")
        if gev.phase == "start":
            self._step_last = (gev.key, gev.distance or 0.0)
        elif gev.phase == "repeat" and mode == "once":
            return
        elif gev.phase == "repeat" and mode == "step":
            step_px = binding.get("step_px") or 240
            last_key, last_dist = self._step_last or (None, 0.0)
            d = gev.distance or 0.0
            if gev.key == last_key and abs(d - last_dist) < step_px:
                return
            self._step_last = (gev.key, d)
        # per-binding fine tuning: minimum interval between repeats (ms)
        now_ms = gev.timestamp_ms if gev.timestamp_ms is not None else (time.monotonic() * 1000.0)
        rep_ms = binding.get("repeat_ms") or 0
        if gev.phase == "repeat" and rep_ms:
            if now_ms - self._last_dispatch.get(gev.key, -1e18) < rep_ms:
                return
        if gev.phase in ("start", "repeat", "tap"):
            self._last_dispatch[gev.key] = now_ms
        t0 = time.perf_counter()
        self.executor.dispatch(binding, gev)
        ms = (time.perf_counter() - t0) * 1000.0
        self.last_dispatch_ms = ms
        self.max_dispatch_ms = max(self.max_dispatch_ms, ms)
        self.dispatched += 1
        if ms > 15.0:
            log(f"slow dispatch {gev.key} {gev.phase}: {ms:.1f} ms")

    def test_gesture(self, key):
        parsed = parse_gesture_key(key)
        if parsed is None:
            return False
        kind, fingers, direction = parsed
        now = time.monotonic() * 1000.0
        if kind == "cornerdbl":
            evs = [GestureEvent("corner_double", 3, direction, "tap", 0.0, now)]
        elif kind == "tap":
            evs = [GestureEvent("tap", fingers, "", "tap", 0.0, now)]
        elif kind == "pinch":
            s = 1.0 if direction == "out" else -1.0
            evs = [GestureEvent(kind, fingers, direction, "start", s * 0.12, now),
                   GestureEvent(kind, fingers, direction, "repeat", s * 0.40, now + 350),
                   GestureEvent(kind, fingers, direction, "end", s * 0.40, now + 420)]
        else:
            s = -1.0 if direction in ("left", "up") else 1.0
            evs = [GestureEvent(kind, fingers, direction, "start", s * 160.0, now),
                   GestureEvent(kind, fingers, direction, "repeat", s * 620.0, now + 350),
                   GestureEvent(kind, fingers, direction, "end", s * 620.0, now + 420)]
        for ev in evs:
            self._handle(ev)
        return True

    # ----- D-Bus -----------------------------------------------------------
    def _emit_signal(self, info):
        if self._conn is None or self._iface_info is None:
            return
        try:
            self._conn.emit_signal(None, DBUS_PATH, DBUS_IFACE, "GestureDetected",
                                   GLib.Variant("(s)", (info,)))
        except Exception:
            pass

    def _on_bus_acquired(self, conn, name):
        self._conn = conn
        node_info = Gio.DBusNodeInfo.new_for_xml(DBUS_XML)
        self._iface_info = node_info.interfaces[0]
        self._obj_path = conn.register_object(
            DBUS_PATH, self._iface_info, self._on_method, None, None)
        log("D-Bus API ready")

    def _on_method(self, conn, sender, path, iface, method, params, invocation):
        try:
            if method == "Reload":
                ok = self.reload_config()
                invocation.return_value(GLib.Variant("(b)", (ok,)))
            elif method == "GetStatus":
                invocation.return_value(GLib.Variant("(s)", (json.dumps(self._status()),)))
            elif method == "TestGesture":
                key = params.get_child_value(0).get_string()
                invocation.return_value(GLib.Variant("(b)", (self.test_gesture(key),)))
            elif method == "SetEnabled":
                enabled = params.get_child_value(0).get_boolean()
                self.cfg["enabled"] = enabled
                config_mod.save_config(self.cfg, self.config_path)
                invocation.return_value(GLib.Variant("(b)", (True,)))
            else:
                invocation.return_error_literal(Gio.IOErrorEnum.NOT_SUPPORTED,
                                                f"unknown method {method}")
        except Exception as exc:
            invocation.return_error_literal(Gio.IOErrorEnum.FAILED, str(exc))

    def _status(self):
        rss_kb = 0
        try:
            with open(f"/proc/{os.getpid()}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        rss_kb = int(line.split()[1])
                        break
        except Exception:
            pass
        return {
            "enabled": bool(self.cfg.get("enabled", True)),
            "device_path": self.device_path,
            "device_name": self.device_name,
            "uptime_s": round(time.monotonic() - self.started_at, 1),
            "rss_kb": rss_kb,
            "recognized": self.recognized,
            "dispatched": self.dispatched + self.executor.dispatched,
            "last_dispatch_ms": round(self.last_dispatch_ms, 2),
            "max_dispatch_ms": round(self.max_dispatch_ms, 2),
            "bindings": len(self.cfg.get("bindings") or {}),
            "frames": self.recognizer.frames,
            "busy": getattr(self, "_busy", False),
            "io_calls": getattr(self, "_io_calls", 0),
            "frame_mode": self._frame_mode,
            "debug_tap": bool(self.cfg.get("debug_tap")),
        }

    # ----- main ------------------------------------------------------------
    def _ensure_session_env(self):
        """Launched apps need DISPLAY/WAYLAND_DISPLAY; user services usually
        inherit them, but fill gaps from the session sockets when missing."""
        import glob
        uid = os.getuid()
        if not os.environ.get("WAYLAND_DISPLAY"):
            for sock in sorted(glob.glob(f"/run/user/{uid}/wayland-[0-9]*")):
                if not sock.endswith(".lock"):
                    os.environ["WAYLAND_DISPLAY"] = os.path.basename(sock)
                    break
        if not os.environ.get("DISPLAY"):
            socks = sorted(glob.glob("/tmp/.X11-unix/X*"))
            if socks:
                os.environ["DISPLAY"] = ":" + os.path.basename(socks[0])[1:]

    def run(self):
        self._ensure_session_env()
        if not os.path.exists(self.config_path):
            config_mod.save_config(self.cfg, self.config_path)
            log(f"created default config at {self.config_path}")
        self._watch_config_dir()
        self.executor.warmup()
        self._open_device()
        try:  # return warmup scratch pages to the OS; trims idle RSS by several MB
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass
        if not self.no_dbus:
            Gio.bus_own_name(Gio.BusType.SESSION, DBUS_NAME, Gio.BusNameOwnerFlags.NONE,
                             self._on_bus_acquired, lambda *_: None,
                             lambda *_: log("D-Bus name lost"))
        GLib.timeout_add(25, self._poll_cb)
        loop = GLib.MainLoop()
        def on_signal(*_):
            log("shutting down")
            self._close_device()
            self.executor.shutdown()
            loop.quit()
            return False
        try:
            signal.signal(signal.SIGTERM, lambda *_: on_signal())
            signal.signal(signal.SIGINT, lambda *_: on_signal())
        except Exception:
            pass
        log("running (Ctrl+C / SIGTERM to stop)")
        try:
            loop.run()
        except KeyboardInterrupt:
            pass
        finally:
            self._close_device()
            self.executor.shutdown()
        return 0

def run_diag(config_path):
    cfg = config_mod.load_config(config_path)
    print("GestureFlow diagnostics")
    print(f"config: {config_path} (exists={os.path.exists(config_path)})")
    print(f"enabled: {cfg.get('enabled')}  desktop_preset: {cfg.get('desktop_preset', 'cosmic')}")
    dev_cfg = cfg.get("device") or {}
    path, name = find_touchpad(dev_cfg.get("match_name"), dev_cfg.get("path"))
    print(f"touchpad: {name} @ {path}" if path else "touchpad: NOT FOUND (check 'input' group / hardware)")
    if path:
        try:
            import evdev as _ev
            d = _ev.InputDevice(path)
            dims = _device_dims(d)
            print(f"axis X: min={dims['device_min_x']} max={dims['device_width']} res={dims['device_res_x']}")
            print(f"axis Y: min={dims['device_min_y']} max={dims['device_height']} res={dims['device_res_y']}")
            print(f"input props bits: {_sysfs_props(path):#x}")
            d.close()
        except Exception as exc:
            print(f"device probe failed: {exc}")
    try:
        import grp
        groups = [grp.getgrgid(g).gr_name for g in os.getgids()]
    except Exception:
        groups = []
    print(f"input group: {'yes' if 'input' in groups else 'NO (sudo usermod -aG input $USER)'}")
    print(f"/dev/uinput writable: {os.access('/dev/uinput', os.W_OK)}")
    print(f"WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY')} DISPLAY={os.environ.get('DISPLAY')}")
    try:
        Gio.bus_get_sync(Gio.BusType.SESSION, None)
        print("D-Bus session: OK")
    except Exception as exc:
        print(f"D-Bus session: FAILED ({exc})")
    return 0

def main(argv=None):
    ap = argparse.ArgumentParser(prog="gestureflow-daemon")
    ap.add_argument("--config", default=None)
    ap.add_argument("--device", default=None, help="force evdev path")
    ap.add_argument("--no-dbus", action="store_true")
    ap.add_argument("--diag", action="store_true", help="print diagnostics and exit")
    ap.add_argument("--version", action="store_true", help="print version and exit")
    args = ap.parse_args(argv)
    if args.version:
        from . import __version__
        print(f"gestureflow-daemon {__version__}")
        return 0
    if args.diag:
        return run_diag(args.config or config_mod.CONFIG_PATH)
    d = Daemon(config_path=args.config, device_path=args.device, no_dbus=args.no_dbus)
    return d.run()

if __name__ == "__main__":
    sys.exit(main())
