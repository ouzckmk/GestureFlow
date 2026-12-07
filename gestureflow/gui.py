"""GestureFlow settings GUI -- plain GTK3 (system theme, no custom CSS).

Tabs: Gestures (finger counts + corner double-taps, per-direction actions),
Detection Mode (response-speed presets), Service Status.
Functionality: inline action assignment per direction, per-gesture fine
tuning (gain / repeat interval / trigger mode), direction reversal,
profiles, live service status with failure reasons.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk, Gio, GLib, Gdk, Pango

from . import config as config_mod
from .actions import keymap
from .models import FINGER_COUNTS

APP_NAME = "GestureFlow"
DBUS_NAME = "io.github.GestureFlow.Daemon"
DBUS_PATH = "/io/github/GestureFlow/Daemon"
DBUS_IFACE = "io.github.GestureFlow.Daemon"

ACTION_LABELS = {
    "none": "— Yok —",
    "volume_up": "Volume Up",
    "volume_down": "Volume Down",
    "mute": "Mute / Unmute",
    "brightness_up": "Brightness Up",
    "brightness_down": "Brightness Down",
    "app_next": "Next App (Alt+Tab)",
    "app_prev": "Previous App (Alt+Shift+Tab)",
    "workspace_next": "Next Workspace",
    "workspace_prev": "Previous Workspace",
    "workspace_goto": "Go to Workspace (No)",
    "workspace_overview": "Workspace Overview",
    "app_launcher": "App Launcher (Super)",
    "window_close": "Close Window",
    "window_maximize": "Maximize Window",
    "window_minimize": "Minimize Window",
    "launch": "Launch App…",
    "command": "Run Command…",
    "shortcut": "Assign Shortcut…",
    "media_play_pause": "Play / Pause",
    "media_next": "Next Media",
    "media_prev": "Previous Media",
}

COLUMNS = [
    ("Left", "left"), ("Right", "right"), ("Up", "up"), ("Down", "down"),
    ("Pinch In", "pinch_in"), ("Pinch Out", "pinch_out"), ("Tap", "tap"),
]

# Material 3 default light tokens
PRESETS = {
    "hizli": {
        "label": "Very Fast",
        "desc": "Lowest thresholds; instant response to finger movement.",
        "summary": "threshold 60 • step 8 • 4 ms",
        "values": {"swipe_start_px": 60, "swipe_step_px": 8, "swipe_min_repeat_ms": 4,
                   "tap_max_ms": 260, "tap_max_move_px": 130, "corner_double_ms": 300,
                   "pinch_start_ratio": 0.04, "pinch_step_ratio": 0.015},
    },
    "normal": {
        "label": "Normal",
        "desc": "Balanced detection; fast and reliable triggering.",
        "summary": "threshold 95 • step 12 • 8 ms",
        "values": {"swipe_start_px": 95, "swipe_step_px": 12, "swipe_min_repeat_ms": 8,
                   "tap_max_ms": 320, "tap_max_move_px": 160, "corner_double_ms": 350,
                   "pinch_start_ratio": 0.06, "pinch_step_ratio": 0.02},
    },
    "yavas": {
        "label": "Slow",
        "desc": "Higher thresholds; minimizes accidental triggers.",
        "summary": "threshold 180 • step 28 • 28 ms",
        "values": {"swipe_start_px": 180, "swipe_step_px": 28, "swipe_min_repeat_ms": 28,
                   "tap_max_ms": 380, "tap_max_move_px": 190, "corner_double_ms": 450,
                   "pinch_start_ratio": 0.10, "pinch_step_ratio": 0.04},
    },
}


def gesture_key(fingers, col_id):
    if col_id == "tap":
        return f"tap_{fingers}"
    if col_id == "pinch_in":
        return f"pinch_{fingers}_in"
    if col_id == "pinch_out":
        return f"pinch_{fingers}_out"
    return f"swipe_{fingers}_{col_id}"

def binding_summary(binding):
    if not binding or binding.get("action") in (None, "none"):
        return "Yok"
    label = ACTION_LABELS.get(binding["action"], binding["action"])
    extra = ""
    if binding["action"] == "launch":
        extra = binding.get("app_name") or binding.get("app_id", "")
    elif binding["action"] == "command":
        extra = binding.get("command", "")
    elif binding["action"] == "shortcut":
        extra = binding.get("shortcut", "")
    elif binding["action"] == "workspace_goto":
        extra = str(binding.get("workspace", 1))
    rep = " ⟳" if binding.get("repeat") else ""
    return (label + (f"\n{extra}" if extra else "") + rep)

def list_apps():
    apps = []
    for info in Gio.AppInfo.get_all():
        if not isinstance(info, Gio.DesktopAppInfo):
            continue
        app_id = info.get_id()
        if not app_id:
            continue
        try:
            if info.get_is_hidden() or info.get_is_nodisplay():
                continue
        except Exception:
            pass
        try:
            icon = info.get_icon()
        except Exception:
            icon = None
        apps.append((info.get_display_name() or app_id, app_id, icon))
    apps.sort(key=lambda x: x[0].lower())
    return apps

class ActionEditor(Gtk.Dialog):
    """Compact single-column action editor (Stitch design).

    Only the field relevant to the selected action is shown. Validation
    explains *why* a value is rejected, inline, and disables Kaydet.
    Fine-tuning (gain / repeat interval) lives in an expander.
    """
    CONTINUOUS = ("volume_up", "volume_down", "brightness_up", "brightness_down")

    def __init__(self, parent, key, current):
        super().__init__(title=f"Choose Action — {key}", transient_for=parent, flags=0)
        self.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Save", Gtk.ResponseType.OK)
        btns = [c for c in self.get_action_area().get_children()
                if isinstance(c, Gtk.Button)]
        self._ok_btn = btns[-1] if len(btns) > 1 else None
        self.set_default_size(520, -1)
        current = current or {"action": "none"}

        box = self.get_content_area()
        box.set_spacing(10)
        box.set_border_width(20)

        # daemon-down warning with reason (hidden when healthy)
        self._warn = Gtk.Label(xalign=0, wrap=True)
        self._warn.set_visible(False)
        box.pack_start(self._warn, False, False, 0)

        # Eylem
        eylem_lbl = Gtk.Label(label="Eylem", xalign=0)
        box.pack_start(eylem_lbl, False, False, 0)
        self.combo = Gtk.ComboBoxText()
        for k, label in ACTION_LABELS.items():
            self.combo.append(k, label)
        self.combo.set_active_id(current.get("action", "none"))
        self.combo.connect("changed", self._on_action_changed)
        box.pack_start(self.combo, False, False, 0)
        self._launch_hint = Gtk.Label(
            label="This action only sends the launcher key. To open a specific app, select “Launch App…” above.",
            xalign=0, wrap=True)
        self._launch_hint.set_visible(False)
        box.pack_start(self._launch_hint, False, False, 0)

        # Command (mono)
        self.cmd_row = self._field_row(box, "Command")
        self.cmd_entry = Gtk.Entry()
        self.cmd_entry.set_text(current.get("command", ""))
        self.cmd_entry.set_placeholder_text("e.g. playerctl play-pause")
        self.cmd_entry.connect("changed", lambda *_: self._validate())
        self.cmd_row.pack_start(self.cmd_entry, False, False, 0)

        # Shortcut + Capture Keys (tonal)
        self.sc_row_box = self._field_row(box, "Shortcut")
        sc_h = Gtk.Box(spacing=8)
        self.sc_entry = Gtk.Entry()
        self.sc_entry.set_text(current.get("shortcut", ""))
        self.sc_entry.set_placeholder_text("Key combination (e.g. Super+T)")
        self.sc_entry.connect("changed", lambda *_: self._validate())
        cap_btn = Gtk.Button(label="Capture Keys")
        cap_btn.connect("clicked", self._capture)
        sc_h.pack_start(self.sc_entry, True, True, 0)
        sc_h.pack_start(cap_btn, False, False, 0)
        self.sc_row_box.pack_start(sc_h, False, False, 0)

        # Application (searchable picker instead of a tiny combo popup)
        self.app_row = self._field_row(box, "Application")
        self.app_id = current.get("app_id", "") or None
        self.app_name = current.get("app_name", "") or ""
        if self.app_id and not self.app_name:
            for nm, aid, _ic in list_apps():
                if aid == self.app_id:
                    self.app_name = nm
                    break
        app_h = Gtk.Box(spacing=8)
        self.app_entry = Gtk.Entry()
        self.app_entry.set_editable(False)
        self.app_entry.set_placeholder_text("Select an application…")
        self.app_entry.set_text(self.app_name or self.app_id or "")
        if self.app_id:
            self.app_entry.set_tooltip_text(self.app_id)
        pick_btn = Gtk.Button(label="Select…")
        pick_btn.connect("clicked", self._pick_app)
        app_h.pack_start(self.app_entry, True, True, 0)
        app_h.pack_start(pick_btn, False, False, 0)
        self.app_row.pack_start(app_h, False, False, 0)

        # Workspace No
        self.ws_row = self._field_row(box, "Workspace No")
        self.ws_spin = Gtk.SpinButton()
        self.ws_spin.set_range(1, 9)
        self.ws_spin.set_increments(1, 1)
        self.ws_spin.set_value(current.get("workspace", 1))
        self.ws_row.pack_start(self.ws_spin, False, False, 0)

        # inline validation error (reason)
        self._error = Gtk.Label(xalign=0, wrap=True)
        self._error.set_visible(False)
        box.pack_start(self._error, False, False, 0)

        # repeat
        self.repeat_check = Gtk.CheckButton(label="Repeat while swiping")
        self.repeat_check.set_active(bool(current.get("repeat")))
        self.repeat_check.connect("toggled", lambda *_: (self._validate(), self._update_fine_tip()))
        box.pack_start(self.repeat_check, False, False, 0)

        # fine tuning
        exp = Gtk.Expander(label="Fine tuning")
        exp_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        exp_box.set_margin_top(6)
        self.gain_row = Gtk.Box(spacing=10)
        gl = Gtk.Label(label="Gain (sensitivity multiplier)", xalign=0)
        gl.set_hexpand(True)
        gl.set_tooltip_text("Multiplies finger travel into value change for volume/brightness. 1.00 = default.")
        self.gain_spin = Gtk.SpinButton()
        self.gain_spin.set_range(0.25, 3.0)
        self.gain_spin.set_increments(0.25, 0.5)
        self.gain_spin.set_digits(2)
        self.gain_spin.set_value(float(current.get("gain", 1.0)))
        self.gain_row.pack_start(gl, True, True, 0)
        self.gain_row.pack_start(self.gain_spin, False, False, 0)
        exp_box.pack_start(self.gain_row, False, False, 0)

        self.rep_row = Gtk.Box(spacing=10)
        rl = Gtk.Label(label="Repeat interval (ms, 0 = global)", xalign=0)
        rl.set_hexpand(True)
        rl.set_tooltip_text("Minimum time between repeats for this gesture. 0 = global value from Detection Mode.")
        self.rep_spin = Gtk.SpinButton()
        self.rep_spin.set_range(0, 500)
        self.rep_spin.set_increments(10, 50)
        self.rep_spin.set_value(int(current.get("repeat_ms", 0)))
        self.rep_spin.connect("value-changed", lambda *_: self._update_fine_tip())
        self.rep_row.pack_start(rl, True, True, 0)
        self.rep_row.pack_start(self.rep_spin, False, False, 0)
        exp_box.pack_start(self.rep_row, False, False, 0)

        self.mode_row = Gtk.Box(spacing=10)
        ml = Gtk.Label(label="Trigger mode", xalign=0)
        ml.set_hexpand(True)
        ml.set_tooltip_text(
            "Continuous: repeats throughout the swipe. Step by step: once per step distance. "
            "Once: triggered only once per gesture.")
        self.mode_combo = Gtk.ComboBoxText()
        self.mode_combo.append("continuous", "Continuous repeat")
        self.mode_combo.append("step", "Step by step")
        self.mode_combo.append("once", "Once per gesture")
        self.mode_combo.set_active_id(current.get("step_mode", "continuous"))
        self.mode_combo.connect("changed", lambda *_: (self._update_step_sensitivity(), self._update_fine_tip()))
        self.mode_row.pack_start(ml, True, True, 0)
        self.mode_row.pack_start(self.mode_combo, False, False, 0)
        exp_box.pack_start(self.mode_row, False, False, 0)

        self.step_row = Gtk.Box(spacing=10)
        sl = Gtk.Label(label="Step distance (units)", xalign=0)
        sl.set_hexpand(True)
        sl.set_tooltip_text("Finger travel required per trigger in step mode (ELAN ≈ 31 units = 1 mm).")
        self.step_spin = Gtk.SpinButton()
        self.step_spin.set_range(30, 1000)
        self.step_spin.set_increments(20, 50)
        self.step_spin.set_value(int(current.get("step_px", 240)))
        self.step_spin.connect("value-changed", lambda *_: self._update_fine_tip())
        self.step_row.pack_start(sl, True, True, 0)
        self.step_row.pack_start(self.step_spin, False, False, 0)
        exp_box.pack_start(self.step_row, False, False, 0)
        self._fine_tip = Gtk.Label(xalign=0, wrap=True)
        exp_box.pack_start(self._fine_tip, False, False, 0)
        exp.add(exp_box)
        box.pack_start(exp, False, False, 0)

        self._field_rows = {
            "command": self.cmd_row,
            "shortcut": self.sc_row_box,
            "launch": self.app_row,
            "workspace_goto": self.ws_row,
        }
        # Widgets start invisible; dialog.run() only shows the shell, so we
        # must show_all() ourselves, then re-apply field-row visibility.
        self.show_all()
        self._on_action_changed(self.combo)
        self._check_daemon(parent)
        self._validate()

    def _field_row(self, parent_box, label):
        vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        lbl = Gtk.Label(label=label, xalign=0)
        vb.pack_start(lbl, False, False, 0)
        parent_box.pack_start(vb, False, False, 0)
        return vb

    def _check_daemon(self, parent):
        ok = False
        try:
            proxy = parent._proxy() if hasattr(parent, "_proxy") else None
            if proxy is not None:
                proxy.call_sync("GetStatus", None, Gio.DBusCallFlags.NONE, 400, None)
                ok = True
        except Exception:
            ok = False
        if not ok:
            self._warn.set_text(
                "⚠ Service not responding: changes are saved but won't take effect "
                f"until the service starts. Reason: {_service_reason()}")
            self._warn.set_visible(True)
        else:
            self._warn.set_visible(False)

    def _on_action_changed(self, combo):
        action = combo.get_active_id()
        for act, row in self._field_rows.items():
            row.set_visible(act == action)
        if hasattr(self, "_launch_hint"):
            self._launch_hint.set_visible(action == "app_launcher")
        if action in self.CONTINUOUS:
            self.repeat_check.set_active(True)
        self.gain_spin.set_sensitive(action in self.CONTINUOUS)
        self.rep_spin.set_sensitive(self.repeat_check.get_active())
        self._update_step_sensitivity()
        self._update_fine_tip()
        self._validate()

    def _update_fine_tip(self):
        if not hasattr(self, "_fine_tip"):
            return
        action = self.combo.get_active_id() or "none"
        mode = self.mode_combo.get_active_id() or "continuous"
        tips = []
        if action in self.CONTINUOUS:
            tips.append("Volume/brightness in Continuous mode follows finger position; "
                        "reverse direction without lifting and the value turns back from where it is. "
                        "Gain 2.00× halves the finger travel needed.")
        elif mode == "once":
            tips.append("Once per gesture: the action won't repeat even if you keep swiping; "
                        "lift your fingers and swipe again to trigger it again.")
        elif mode == "step":
            px = int(self.step_spin.get_value())
            tips.append(f"Step by step: one trigger per {px} units (≈{px / 31:.0f} mm) of finger travel; "
                        "changing direction immediately steps the other way. "
                        "Try 400–500 for calmer switching, 150–200 for faster switching.")
        elif action in ("app_next", "app_prev", "workspace_next", "workspace_prev",
                        "workspace_goto", "workspace_overview", "app_launcher"):
            tips.append("For discrete actions, Step by step is recommended: one app/"
                        "workspace change per step, so you can stop precisely. Adjust the step "
                        "distance above to taste.")
        else:
            tips.append("Trigger mode decides how often a swipe becomes an action. "
                        "For discrete actions, Step by step or Once gives more control; "
                        "for continuous actions, Continuous is recommended.")
        if self.repeat_check.get_active() and int(self.rep_spin.get_value()) > 0:
            tips.append(f"Repeat interval {int(self.rep_spin.get_value())} ms: this gesture triggers at most "
                        "this often.")
        self._fine_tip.set_text("Tip: " + " ".join(tips))

    def _update_step_sensitivity(self):
        mode = self.mode_combo.get_active_id() if hasattr(self, "mode_combo") else None
        if hasattr(self, "step_spin"):
            self.step_spin.set_sensitive(mode == "step")

    # -- validation with reasons -----------------------------------------
    def _validate(self):
        action = self.combo.get_active_id() or "none"
        self.rep_spin.set_sensitive(self.repeat_check.get_active())
        reason = None
        if action == "command":
            cmd = self.cmd_entry.get_text().strip()
            if not cmd:
                reason = "Command cannot be empty: type a command to run, or pick a different action."
            else:
                try:
                    parts = shlex.split(cmd)
                except ValueError as exc:
                    parts = []
                    reason = f"Could not parse command ({exc}): check the quoting."
                if parts:
                    tok = parts[0]
                    found = (os.path.isfile(tok) and os.access(tok, os.X_OK)) if "/" in tok \
                        else shutil.which(tok)
                    if not found:
                        reason = (f"Command not found: '{tok}' is not in PATH. "
                                  "Use the full path (e.g. /usr/bin/playerctl) or check the spelling.")
        elif action == "shortcut":
            text = self.sc_entry.get_text().strip()
            if not text:
                reason = "Shortcut cannot be empty: type a combination or use Capture Keys."
            else:
                known = keymap()
                for tok in text.replace("-", "+").split("+"):
                    t = tok.strip().lower()
                    if t and t not in known:
                        reason = (f"Could not parse shortcut: '{tok.strip()}' is not a known key. "
                                  "Examples: Super+T, Ctrl+Alt+Left, F5.")
                        break
        elif action == "launch":
            if not getattr(self, "app_id", None):
                reason = "No application selected: use the Select… button to pick one from the list."
        if reason:
            self._error.set_text("⚠ " + reason)
            self._error.set_visible(True)
        else:
            self._error.set_visible(False)
        if self._ok_btn is not None:
            self._ok_btn.set_sensitive(reason is None)
        return reason is None

    def _capture(self, _btn):
        dlg = Gtk.Dialog(title="Press a key combination", transient_for=self, flags=0)
        dlg.add_buttons("_Cancel", Gtk.ResponseType.CANCEL)
        dlg.set_default_size(360, 80)
        lbl = Gtk.Label(label="Press the combination you want\n(e.g. Super+T)")
        dlg.get_content_area().pack_start(lbl, True, True, 12)
        dlg.show_all()
        result = {}
        def on_key(_w, event):
            mods = []
            state = event.state & Gtk.accelerator_get_default_mod_mask()
            if state & Gdk.ModifierType.CONTROL_MASK:
                mods.append("Ctrl")
            if state & Gdk.ModifierType.MOD1_MASK:
                mods.append("Alt")
            if state & Gdk.ModifierType.SUPER_MASK:
                mods.append("Super")
            if state & Gdk.ModifierType.SHIFT_MASK and len(mods) == 0:
                mods.append("Shift")
            name = Gdk.keyval_name(event.keyval)
            if name and name.lower() not in ("control_l", "control_r", "alt_l", "alt_r",
                                             "super_l", "super_r", "shift_l", "shift_r", "iso_level3_shift"):
                pretty = {"KP_0": "0", "plus": "+", "minus": "-"}
                key_name = pretty.get(name, name)
                if len(key_name) == 1:
                    key_name = key_name.upper()
                elif key_name.startswith("KP_") and len(key_name) == 4:
                    key_name = key_name[3]
                result["combo"] = "+".join(mods + [key_name]) if mods else key_name
                dlg.response(Gtk.ResponseType.OK)
                return True
            return False
        dlg.connect("key-press-event", on_key)
        dlg.run()
        dlg.destroy()
        if result.get("combo"):
            self.sc_entry.set_text(result["combo"])

    # -- searchable app picker -------------------------------------------
    def _select_app(self, app_id, app_name):
        self.app_id = app_id
        self.app_name = app_name or app_id
        self.app_entry.set_text(self.app_name)
        self.app_entry.set_tooltip_text(app_id)
        self._validate()

    def _rebuild_picker_list(self, query):
        lst = self._picker_list
        for c in lst.get_children():
            lst.remove(c)
        self._picker_displayed = []
        q = (query or "").lower()
        for name, app_id, icon in self._picker_apps:
            if q and q not in name.lower() and q not in app_id.lower():
                continue
            row = Gtk.ListBoxRow()
            h = Gtk.Box(spacing=10)
            try:
                img = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DIALOG) \
                    if icon is not None else Gtk.Label(label="•")
            except Exception:
                img = Gtk.Label(label="•")
            img.set_size_request(32, 32)
            h.pack_start(img, False, False, 0)
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            nl = Gtk.Label(label=name, xalign=0)
            il = Gtk.Label(label=app_id, xalign=0)
            vb.pack_start(nl, False, False, 0)
            vb.pack_start(il, False, False, 0)
            h.pack_start(vb, True, True, 0)
            row.add(h)
            lst.add(row)
            self._picker_displayed.append((app_id, name))
        lst.show_all()

    def _build_app_picker(self):
        dlg = Gtk.Dialog(title="Select Application", transient_for=self, flags=0)
        dlg.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Select", Gtk.ResponseType.OK)
        btns = [c for c in dlg.get_action_area().get_children()
                if isinstance(c, Gtk.Button)]
        dlg.set_default_size(520, 520)
        box = dlg.get_content_area()
        box.set_spacing(10)
        box.set_border_width(16)
        self._picker_search = Gtk.Entry()
        self._picker_search.set_placeholder_text("Search applications… (e.g. terminal)")
        self._picker_search.connect(
            "changed", lambda e: self._rebuild_picker_list(e.get_text()))
        box.pack_start(self._picker_search, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        self._picker_list = Gtk.ListBox()
        self._picker_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._picker_apps = list_apps()
        self._rebuild_picker_list("")
        self._picker_list.connect(
            "row-activated", lambda *_: dlg.response(Gtk.ResponseType.OK))
        scroll.add(self._picker_list)
        box.pack_start(scroll, True, True, 0)
        return dlg

    def _pick_app(self, _btn):
        dlg = self._build_app_picker()
        dlg.show_all()
        self._picker_search.grab_focus()
        resp = dlg.run()
        if resp == Gtk.ResponseType.OK:
            row = self._picker_list.get_selected_row()
            if row is not None:
                idx = row.get_index()
                displayed = getattr(self, "_picker_displayed", [])
                if 0 <= idx < len(displayed):
                    app_id, name = displayed[idx]
                    self._select_app(app_id, name)
        dlg.destroy()

    def result_binding(self):
        action = self.combo.get_active_id() or "none"
        binding = {"action": action}
        if action == "command" and self.cmd_entry.get_text().strip():
            binding["command"] = self.cmd_entry.get_text().strip()
        elif action == "shortcut" and self.sc_entry.get_text().strip():
            binding["shortcut"] = self.sc_entry.get_text().strip()
        elif action == "launch":
            if getattr(self, "app_id", None):
                binding["app_id"] = self.app_id
                if self.app_name:
                    binding["app_name"] = self.app_name
        elif action == "workspace_goto":
            binding["workspace"] = int(self.ws_spin.get_value())
        if self.repeat_check.get_active() and action != "none":
            binding["repeat"] = True
        if action in self.CONTINUOUS:
            gain = float(self.gain_spin.get_value())
            if abs(gain - 1.0) > 1e-9:
                binding["gain"] = round(gain, 2)
        rep_ms = int(self.rep_spin.get_value())
        if rep_ms > 0 and self.repeat_check.get_active():
            binding["repeat_ms"] = rep_ms
        mode = self.mode_combo.get_active_id() or "continuous"
        if mode != "continuous":
            binding["step_mode"] = mode
            if mode == "step":
                binding["step_px"] = int(self.step_spin.get_value())
        return binding


def _page_title(title, subtitle):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
    t = Gtk.Label(label=f"<big><b>{title}</b></big>", use_markup=True, xalign=0)
    s = Gtk.Label(label=subtitle, xalign=0, wrap=True)
    box.pack_start(t, False, False, 0)
    box.pack_start(s, False, False, 0)
    return box

def _card(child):
    frame = Gtk.Frame()
    frame.set_shadow_type(Gtk.ShadowType.NONE)
    child.set_margin_start(12); child.set_margin_end(12)
    child.set_margin_top(10); child.set_margin_bottom(10)
    frame.add(child)
    return frame

def _service_reason():
    """Human-readable reason why the daemon is unreachable, with a fix hint."""
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", "gestureflow.service"],
                           capture_output=True, text=True, timeout=3)
        state = (r.stdout or "").strip()
        if state == "active":
            return ("service looks active but D-Bus is not responding "
                    "(mixed version may be running); "
                    "try 'systemctl --user restart gestureflow'")
        if state == "failed":
            res = subprocess.run(["systemctl", "--user", "show", "-p", "Result",
                                  "--value", "gestureflow.service"],
                                 capture_output=True, text=True, timeout=3).stdout.strip()
            return (f"service crashed (Result={res or '?'}); recent log lines: "
                    "journalctl --user -u gestureflow -n 20")
        if state == "inactive":
            return ("service is stopped; start it with: "
                    "'systemctl --user start gestureflow'")
        if "could not be found" in (r.stderr or "") or state == "not-found":
            return "service unit is not installed; run ./install.sh"
        return f"systemctl durumu: {state or 'bilinmiyor'}"
    except Exception as exc:
        return f"could not query status ({exc})"

class MainWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title="GestureFlow — Touchpad Gestures")
        self.set_default_size(1180, 660)
        self.cfg = config_mod.load_config()
        self._row_combos = {}
        self._row_chips = {}
        self._row_tunes = {}
        self._current_finger = FINGER_COUNTS[0]
        self._current_segment = FINGER_COUNTS[0]
        self._segments = {}
        self._preset_radios = {}
        self._refreshing = False
        self._preset_refreshing = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)

        header = Gtk.HeaderBar()
        header.set_title("GestureFlow")
        header.set_subtitle("Touchpad Gestures")
        header.set_show_close_button(True)
        self.set_titlebar(header)

        self.enabled_switch = Gtk.Switch()
        self.enabled_switch.set_active(bool(self.cfg.get("enabled", True)))
        self.enabled_switch.set_tooltip_text("Enable / disable the service")
        self.enabled_switch.connect("notify::active", self._on_enabled_toggled)
        hb = Gtk.Box(spacing=6)
        hb.pack_start(Gtk.Label(label="Enabled"), False, False, 0)
        hb.pack_start(self.enabled_switch, False, False, 0)
        header.pack_end(hb)

        reload_btn = Gtk.Button(label="Reload")
        reload_btn.connect("clicked", lambda *_: self._dbus_call_bool("Reload"))
        header.pack_end(reload_btn)

        notebook = Gtk.Notebook()
        notebook.append_page(self._build_matrix_page(), Gtk.Label(label="Gestures"))
        notebook.append_page(self._build_settings_page(), Gtk.Label(label="Detection Mode"))
        notebook.append_page(self._build_service_page(), Gtk.Label(label="Service Status"))
        root.pack_start(notebook, True, True, 0)

        statusbar = Gtk.Box(spacing=8)
        statusbar.set_margin_start(12); statusbar.set_margin_end(12)
        statusbar.set_margin_top(5); statusbar.set_margin_bottom(5)
        self.status_label = Gtk.Label(label="Ready", xalign=0)
        statusbar.pack_start(self.status_label, True, True, 0)
        test_btn = Gtk.Button(label="Test selected gesture")
        test_btn.connect("clicked", self._on_test_clicked)
        statusbar.pack_start(test_btn, False, False, 0)
        root.pack_start(statusbar, False, False, 0)

        self._selected_key = None
        self._refresh_status()
        GLib.timeout_add(3000, self._refresh_status_cb)

    # -- gestures page -----------------------------------------------------
    def _build_matrix_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.set_margin_start(16); page.set_margin_end(16)
        page.set_margin_top(14); page.set_margin_bottom(14)
        page.pack_start(_page_title(
            "Gestures",
            "Select the finger count and assign an action to each direction directly from the list."), False, False, 0)

        seg_row = Gtk.Box(spacing=8)
        prev = None
        for seg in list(FINGER_COUNTS) + ["corners"]:
            label = f"{seg} Fingers" if isinstance(seg, int) else "Corners"
            if prev is None:
                btn = Gtk.RadioButton.new_with_label(None, label)
            else:
                btn = Gtk.RadioButton.new_with_label_from_widget(prev, label)
            prev = btn
            btn.connect("toggled", self._on_segment_toggled, seg)
            seg_row.pack_start(btn, False, False, 0)
            self._segments[seg] = btn
        spacer = Gtk.Label(label="")
        spacer.set_hexpand(True)
        seg_row.pack_start(spacer, True, True, 0)
        swap_all = Gtk.Button(label="⇄ Reverse Directions")
        swap_all.set_tooltip_text("Reverse directions for the selected section")
        swap_all.connect("clicked", lambda _b: self._on_global_swap())
        seg_row.pack_start(swap_all, False, False, 0)
        page.pack_start(seg_row, False, False, 0)

        self.finger_stack = Gtk.Stack()
        self.finger_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.finger_stack.set_transition_duration(120)
        for n in FINGER_COUNTS:
            self.finger_stack.add_named(self._build_finger_page(n), f"finger{n}")
        self.finger_stack.add_named(self._build_corners_page(), "corners")
        page.pack_start(self.finger_stack, True, True, 0)

        self._set_segment(FINGER_COUNTS[0])
        self._refresh_cells()
        return page

    def _on_segment_toggled(self, btn, seg):
        if btn.get_active():
            self._set_segment(seg)

    def _set_segment(self, seg):
        self._current_segment = seg
        if isinstance(seg, int):
            self._current_finger = seg
        btn = getattr(self, "_segments", {}).get(seg)
        if btn is not None and not btn.get_active():
            btn.set_active(True)
        if hasattr(self, "finger_stack"):
            name = f"finger{seg}" if isinstance(seg, int) else "corners"
            self.finger_stack.set_visible_child_name(name)

    def _on_global_swap(self):
        if getattr(self, "_current_segment", None) == "corners":
            pairs = [("cornerdbl_top_left", "cornerdbl_top_right"),
                     ("cornerdbl_bottom_left", "cornerdbl_bottom_right")]
            self._swap_pairs(pairs, "Corner directions reversed")
        else:
            self._swap_row(self._current_finger)

    def _direction_row(self, key, label, arrow):
        row = Gtk.Box(spacing=8)
        icon = Gtk.Label(label=arrow)
        icon.set_size_request(24, -1)
        row.pack_start(icon, False, False, 0)

        name_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        name_box.set_size_request(150, -1)
        nl = Gtk.Label(label=f"<b>{label}</b>", use_markup=True, xalign=0)
        kl = Gtk.Label(label=key, xalign=0)
        name_box.pack_start(nl, False, False, 0)
        name_box.pack_start(kl, False, False, 0)
        row.pack_start(name_box, False, False, 0)

        combo = Gtk.ComboBoxText()
        combo.set_hexpand(True)
        for k, lab in ACTION_LABELS.items():
            combo.append(k, lab)
        combo.connect("changed", self._on_row_combo_changed, key)
        row.pack_start(combo, True, True, 0)
        self._row_combos[key] = combo

        chip = Gtk.CheckButton(label="Repeat")
        chip.set_tooltip_text("Repeat the action while swiping")
        chip.connect("toggled", self._on_repeat_toggled, key)
        row.pack_start(chip, False, False, 0)
        self._row_chips[key] = chip

        tune = Gtk.Button(label="Fine tuning")
        tune.set_tooltip_text("Fine tuning (command, shortcut, gain…)")
        tune.connect("clicked", self._on_detail_clicked, key)
        row.pack_start(tune, False, False, 0)
        self._row_tunes[key] = tune
        return row

    def _rows_card(self, rows_def):
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        for i, (key, label, arrow) in enumerate(rows_def):
            if i > 0:
                s = Gtk.Separator()
                s.set_margin_start(12); s.set_margin_end(12)
                inner.pack_start(s, False, False, 0)
            inner.pack_start(self._direction_row(key, label, arrow), False, False, 0)
        return _card(inner)

    def _build_finger_page(self, n):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        rows_def = [
            (f"swipe_{n}_left", "Left", "←"),
            (f"swipe_{n}_right", "Right", "→"),
            (f"swipe_{n}_up", "Up", "↑"),
            (f"swipe_{n}_down", "Down", "↓"),
            (f"pinch_{n}_in", "Pinch In", "⤡"),
            (f"pinch_{n}_out", "Pinch Out", "⤢"),
            (f"tap_{n}", "Tap", "☝"),
        ]
        page.pack_start(self._rows_card(rows_def), False, False, 0)
        return page

    def _build_corners_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        hint = Gtk.Label(
            label="Double-tap a corner quickly (finger count doesn't matter). "
                  "A single tap triggers that finger count's normal tap assignment.",
            xalign=0, wrap=True)
        page.pack_start(hint, False, False, 0)
        rows_def = [
            ("cornerdbl_top_left", "Top-Left Corner", "↖"),
            ("cornerdbl_top_right", "Top-Right Corner", "↗"),
            ("cornerdbl_bottom_left", "Bottom-Left Corner", "↙"),
            ("cornerdbl_bottom_right", "Bottom-Right Corner", "↘"),
        ]
        page.pack_start(self._rows_card(rows_def), False, False, 0)
        return page

    # -- settings page (presets) -------------------------------------------
    def _build_settings_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_margin_start(16); page.set_margin_end(16)
        page.set_margin_top(14); page.set_margin_bottom(14)
        page.pack_start(_page_title(
            "Detection Mode",
            "Choose the response speed. Each mode sets detection threshold, update step and repeat rate together."), False, False, 0)

        self._preset_radios = {}
        prev = None
        for name in ("hizli", "normal", "yavas"):
            p = PRESETS[name]
            frame = Gtk.Frame()
            if prev is None:
                radio = Gtk.RadioButton.new(None)
            else:
                radio = Gtk.RadioButton.new_from_widget(prev)
            prev = radio
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            t = Gtk.Label(label=f"<b>{p['label']}</b>", use_markup=True, xalign=0)
            d = Gtk.Label(label=p["desc"], xalign=0, wrap=True)
            s = Gtk.Label(label=p["summary"], xalign=0)
            vb.pack_start(t, False, False, 0)
            vb.pack_start(d, False, False, 0)
            vb.pack_start(s, False, False, 0)
            radio.add(vb)
            radio.connect("toggled", self._on_preset_toggled, name)
            frame.add(radio)
            page.pack_start(frame, False, False, 0)
            self._preset_radios[name] = radio

        desk_row = Gtk.Box(spacing=10)
        desk_row.pack_start(Gtk.Label(label="Desktop environment"), False, False, 0)
        self._desktop_combo = Gtk.ComboBoxText()
        self._desktop_combo.append("cosmic", "COSMIC")
        self._desktop_combo.append("gnome", "GNOME")
        self._desktop_combo.append("kde", "KDE Plasma")
        self._desktop_combo.set_active_id(self.cfg.get("desktop_preset", "cosmic"))
        self._desktop_combo.connect("changed", self._on_desktop_changed)
        self._desktop_combo.set_tooltip_text(
            "Adjusts window/workspace shortcut combinations for your desktop: "
            "maximize (COSMIC Super+M, GNOME Super+Up, KDE Super+PageUp), "
            "minimize and workspace switching keys.")
        desk_row.pack_start(self._desktop_combo, False, False, 0)
        page.pack_start(desk_row, False, False, 0)

        self._preset_custom = Gtk.Label(
            label="Custom thresholds are currently in use (imported profile). Select a mode to return to a preset.",
            xalign=0, wrap=True)
        self._preset_custom.set_visible(False)
        page.pack_start(self._preset_custom, False, False, 0)

        prof = Gtk.Box(spacing=8)
        export_btn = Gtk.Button(label="Export Profile…")
        export_btn.connect("clicked", self._on_export)
        import_btn = Gtk.Button(label="Import Profile…")
        import_btn.connect("clicked", self._on_import)
        prof.pack_start(export_btn, False, False, 0)
        prof.pack_start(import_btn, False, False, 0)
        page.pack_start(prof, False, False, 0)
        self._refresh_presets()
        return page

    def _match_preset(self, rec):
        for name, p in PRESETS.items():
            if all(rec.get(k) == v for k, v in p["values"].items()):
                return name
        return "ozel"

    def _refresh_presets(self):
        if not hasattr(self, "_preset_radios"):
            return
        active = self._match_preset(self.cfg.get("recognizer") or {})
        self._preset_refreshing = True
        try:
            for name, radio in self._preset_radios.items():
                if name == active:
                    radio.set_active(True)
        finally:
            self._preset_refreshing = False
        if hasattr(self, "_preset_custom"):
            self._preset_custom.set_visible(active == "ozel")

    def _on_preset_toggled(self, radio, name):
        if radio.get_active() and not getattr(self, "_preset_refreshing", False):
            self._on_preset_clicked(None, name)

    def _on_desktop_changed(self, combo):
        name = combo.get_active_id() or "cosmic"
        self.cfg["desktop_preset"] = name
        reloaded = self._save()
        labels = {"cosmic": "COSMIC", "gnome": "GNOME", "kde": "KDE Plasma"}
        if reloaded:
            self.status_label.set_text(
                f"Desktop preset applied: {labels.get(name, name)} (sent to service)")
        else:
            self.status_label.set_text(
                f"Desktop preset saved but not sent to the service. Reason: {_service_reason()}")

    def _on_preset_clicked(self, _btn, name):
        p = PRESETS[name]
        rec = dict(self.cfg.get("recognizer") or {})
        rec.update(p["values"])
        self.cfg["recognizer"] = rec
        self.cfg["preset"] = name
        reloaded = self._save()
        self._refresh_presets()
        if reloaded:
            self.status_label.set_text(f"Detection mode applied: {p['label']} (sent to service)")
        else:
            self.status_label.set_text(
                f"Mode saved but not sent to the service. Reason: {_service_reason()}")

    # -- service page --------------------------------------------------------
    def _build_service_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_margin_start(16); page.set_margin_end(16)
        page.set_margin_top(14); page.set_margin_bottom(14)
        page.pack_start(_page_title(
            "Service Status",
            "Arka plan servisi: systemctl --user status gestureflow • "
            "logs: journalctl --user -u gestureflow -f"), False, False, 0)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.service_label = Gtk.Label(label="Querying service status…", xalign=0)
        self.service_label.set_line_wrap(True)
        inner.pack_start(self.service_label, False, False, 0)
        btn = Gtk.Button(label="Refresh Status")
        btn.connect("clicked", lambda *_: self._refresh_status())
        inner.pack_start(btn, False, False, 0)
        page.pack_start(_card(inner), False, False, 0)
        return page

    # -- rows / bindings ----------------------------------------------------
    def _refresh_cells(self):
        bindings = self.cfg.get("bindings") or {}
        self._refreshing = True
        try:
            for key, combo in getattr(self, "_row_combos", {}).items():
                b = bindings.get(key) or {}
                target = b.get("action", "none")
                if combo.get_active_id() != target:
                    combo.set_active_id(target)
                chip = self._row_chips.get(key)
                if chip is not None:
                    continuous = target in ("volume_up", "volume_down",
                                            "brightness_up", "brightness_down")
                    chip.set_active(bool(b.get("repeat")) or continuous)
                    chip.set_sensitive(not continuous)
                    chip.set_tooltip_text(
                        "Repeat is always on for continuous actions" if continuous
                        else "Repeat the action while swiping")
                tune = self._row_tunes.get(key)
                if tune is not None:
                    parts = []
                    if b.get("command"):
                        parts.append(b["command"])
                    if b.get("shortcut"):
                        parts.append(b["shortcut"])
                    if b.get("app_name"):
                        parts.append(b["app_name"])
                    if b.get("workspace"):
                        parts.append(f"Workspace {b['workspace']}")
                    if b.get("gain") not in (None, 1.0):
                        parts.append(f"gain {b['gain']}×")
                    if b.get("repeat_ms"):
                        parts.append(f"tekrar {b['repeat_ms']} ms")
                    if b.get("step_mode") == "step":
                        parts.append(f"step {b.get('step_px', 240)}")
                    elif b.get("step_mode") == "once":
                        parts.append("once")
                    tune.set_tooltip_text(
                        "Fine tuning: " + (" • ".join(parts) if parts else "no details"))
        finally:
            self._refreshing = False

    def _on_repeat_toggled(self, chip, key):
        if getattr(self, "_refreshing", False):
            return
        bindings = dict(self.cfg.get("bindings") or {})
        binding = dict(bindings.get(key) or {})
        if not binding.get("action") or binding.get("action") == "none":
            return
        if chip.get_active():
            binding["repeat"] = True
        else:
            binding.pop("repeat", None)
        bindings[key] = binding
        self.cfg["bindings"] = bindings
        reloaded = self._save()
        self.status_label.set_text(
            f"Saved: {key} repeat={'on' if chip.get_active() else 'off'} "
            f"({'sent to service' if reloaded else 'NOT sent to service: ' + _service_reason()})")

    def _save_binding(self, key, binding):
        bindings = dict(self.cfg.get("bindings") or {})
        if not binding or binding.get("action") in (None, "none"):
            bindings.pop(key, None)
        else:
            bindings[key] = binding
        self.cfg["bindings"] = bindings
        reloaded = self._save()
        self._refresh_cells()
        if reloaded:
            self.status_label.set_text(
                f"Saved: {key} → {binding_summary(binding)} (sent to service)")
        else:
            self.status_label.set_text(
                f"Saved but not sent to the service ({key}). "
                f"Neden: {_service_reason()}")
        return reloaded

    def _open_editor(self, key, provisional=None):
        bindings = self.cfg.get("bindings") or {}
        current = provisional if provisional is not None else \
            dict(bindings.get(key) or {"action": "none"})
        dlg = ActionEditor(self, key, current)
        resp = dlg.run()
        if resp == Gtk.ResponseType.OK:
            binding = dlg.result_binding()
            dlg.destroy()
            self._save_binding(key, binding)
            return True
        dlg.destroy()
        self._refresh_cells()
        return False

    def _on_detail_clicked(self, _btn, key):
        self._open_editor(key)

    def _on_row_combo_changed(self, combo, key):
        if getattr(self, "_refreshing", False):
            return
        action = combo.get_active_id() or "none"
        bindings = self.cfg.get("bindings") or {}
        existing = dict(bindings.get(key) or {})
        if action in ("command", "shortcut", "launch", "workspace_goto"):
            cur = dict(existing)
            cur["action"] = action
            self._open_editor(key, provisional=cur)
            return
        if action == "none":
            self._save_binding(key, None)
            return
        nb = {"action": action}
        if existing.get("repeat") or action in ("volume_up", "volume_down",
                                                "brightness_up", "brightness_down"):
            nb["repeat"] = True
        if action in ("volume_up", "volume_down", "brightness_up", "brightness_down") \
                and existing.get("gain") not in (None, 1.0):
            nb["gain"] = existing["gain"]
        if existing.get("repeat_ms"):
            nb["repeat_ms"] = existing["repeat_ms"]
        if existing.get("step_mode") not in (None, "continuous"):
            nb["step_mode"] = existing["step_mode"]
            if existing.get("step_mode") == "step" and existing.get("step_px"):
                nb["step_px"] = existing["step_px"]
        self._save_binding(key, nb)

    def _swap_pairs(self, pairs, msg="Directions swapped"):
        bindings = dict(self.cfg.get("bindings") or {})
        for a, b in pairs:
            va, vb = bindings.pop(a, None), bindings.pop(b, None)
            if va is not None:
                bindings[b] = va
            if vb is not None:
                bindings[a] = vb
        self.cfg["bindings"] = bindings
        reloaded = self._save()
        self._refresh_cells()
        self.status_label.set_text(
            f"{msg} "
            f"({'sent to service' if reloaded else 'NOT sent to service: ' + _service_reason()})")

    def _swap_pair(self, a, b):
        self._swap_pairs([(a, b)], f"Directions swapped: {a} ↔ {b}")

    def _save(self):
        config_mod.save_config(self.cfg)
        return self._dbus_call_bool("Reload")

    def _on_swap_clicked(self, _btn, fingers):
        self._swap_row(fingers)

    def _swap_row(self, fingers):
        """Swap left<->right, up<->down and pinch in<->out bindings for a finger count."""
        bindings = dict(self.cfg.get("bindings") or {})
        pairs = [
            (f"swipe_{fingers}_left", f"swipe_{fingers}_right"),
            (f"swipe_{fingers}_up", f"swipe_{fingers}_down"),
            (f"pinch_{fingers}_in", f"pinch_{fingers}_out"),
        ]
        for a, b in pairs:
            va, vb = bindings.pop(a, None), bindings.pop(b, None)
            if va is not None:
                bindings[b] = va
            if vb is not None:
                bindings[a] = vb
        self.cfg["bindings"] = bindings
        self._save()
        self._refresh_cells()
        self.status_label.set_text(
            f"{fingers}-finger directions reversed "
            f"(right: {binding_summary(bindings.get(f'swipe_{fingers}_right'))})")

    def _on_enabled_toggled(self, switch, _param):
        self.cfg["enabled"] = bool(switch.get_active())
        config_mod.save_config(self.cfg)
        self._refresh_status()
        self.status_label.set_text("Service " + ("enabled" if self.cfg["enabled"] else "disabled"))

    def _on_test_clicked(self, _btn):
        key = self._selected_key or "swipe_4_right"
        ok = self._dbus_test(key)
        if ok:
            self.status_label.set_text(f"Test gesture sent: {key} (ok)")
        else:
            self.status_label.set_text(
                f"Could not send test gesture ({key}). Reason: {_service_reason()}")

    # -- import / export ---------------------------------------------------
    def _on_export(self, _btn):
        dlg = Gtk.FileChooserDialog(title="Export profile", parent=self,
                                    action=Gtk.FileChooserAction.SAVE,
                                    buttons=("_Cancel", Gtk.ResponseType.CANCEL, "_Save", Gtk.ResponseType.OK))
        dlg.set_current_name("gestureflow-profile.json")
        dlg.set_do_overwrite_confirmation(True)
        if dlg.run() == Gtk.ResponseType.OK:
            path = dlg.get_filename()
            try:
                config_mod.save_config(self.cfg, path)
                self.status_label.set_text(f"Profile exported: {path}")
            except Exception as exc:
                self.status_label.set_text(f"Export failed: {exc}")
        dlg.destroy()

    def _on_import(self, _btn):
        dlg = Gtk.FileChooserDialog(title="Import profile", parent=self,
                                    action=Gtk.FileChooserAction.OPEN,
                                    buttons=("_Cancel", Gtk.ResponseType.CANCEL, "_Open", Gtk.ResponseType.OK))
        filt = Gtk.FileFilter()
        filt.set_name("JSON profile")
        filt.add_mime_type("application/json")
        dlg.add_filter(filt)
        if dlg.run() == Gtk.ResponseType.OK:
            path = dlg.get_filename()
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                self.cfg = config_mod.merge_config(raw)
                self.cfg["preset"] = self._match_preset(self.cfg.get("recognizer") or {})
                self._refresh_presets()
                if hasattr(self, "_desktop_combo"):
                    self._desktop_combo.set_active_id(self.cfg.get("desktop_preset", "cosmic"))
                self._save()
                self.enabled_switch.set_active(bool(self.cfg.get("enabled", True)))
                self._refresh_cells()
                self.status_label.set_text(f"Profile imported: {path}")
            except Exception as exc:
                self.status_label.set_text(f"Import failed: {exc}")
        dlg.destroy()

    # -- D-Bus ---------------------------------------------------------------
    def _proxy(self):
        try:
            return Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
                DBUS_NAME, DBUS_PATH, DBUS_IFACE, None)
        except Exception:
            return None

    def _dbus_call_bool(self, method):
        proxy = self._proxy()
        if proxy is None:
            return False
        try:
            res = proxy.call_sync(method, None, Gio.DBusCallFlags.NONE, 800, None)
            return bool(res.get_child_value(0).get_boolean())
        except Exception:
            return False

    def _dbus_test(self, key):
        proxy = self._proxy()
        if proxy is None:
            return False
        try:
            params = GLib.Variant("(s)", (key,))
            res = proxy.call_sync("TestGesture", params, Gio.DBusCallFlags.NONE, 1500, None)
            return bool(res.get_child_value(0).get_boolean())
        except Exception:
            return False

    def _refresh_status(self):
        proxy = self._proxy()
        text = "Service is not running (start it with: systemctl --user start gestureflow)."
        if proxy is not None:
            try:
                res = proxy.call_sync("GetStatus", None, Gio.DBusCallFlags.NONE, 800, None)
                data = json.loads(res.get_child_value(0).get_string())
                text = (
                    f"Status: {'Enabled' if data.get('enabled') else 'Disabled'}\n"
                    f"Device: {data.get('device_name') or '-'} @ {data.get('device_path') or '-'}\n"
                    f"Uptime: {data.get('uptime_s')} s • RAM: {round((data.get('rss_kb') or 0)/1024, 1)} MB\n"
                    f"Recognized gestures: {data.get('recognized')} • Actions triggered: {data.get('dispatched')}\n"
                    f"Last action latency: {data.get('last_dispatch_ms')} ms (max {data.get('max_dispatch_ms')} ms)\n"
                    f"Assigned gestures: {data.get('bindings')}"
                )
            except Exception:
                pass
            else:
                if not data.get("device_path"):
                    text += ("\nNeden: touchpad not found — connect the device if needed; "
                             "if the problem persists, check your touchpad's "
                             "'input' group membership (groups command).")
        if text.startswith("Service is not running"):
            text += f"\nReason: {_service_reason()}"
        if hasattr(self, "service_label"):
            self.service_label.set_text(text)
        return text

    def _refresh_status_cb(self):
        self._refresh_status()
        return True

def main():
    try:
        Gtk.Window.set_default_icon_name("gestureflow")
    except Exception:
        pass
    win = MainWindow()
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()
    return 0

if __name__ == "__main__":
    sys.exit(main())
