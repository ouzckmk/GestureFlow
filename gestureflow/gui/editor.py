"""Action editor dialog (per-gesture binding + fine tuning)."""
import shlex
import shutil

from gi.repository import Gdk, Gio, Gtk

from ..models import SHORTCUT_KEY_NAMES
from .common import ACTION_LABELS, list_apps, _service_reason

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
                known = SHORTCUT_KEY_NAMES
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


