"""Gestures tab: finger-count pages, directions and corner double-taps."""

from gi.repository import Gtk

from ..models import FINGER_COUNTS
from .common import ACTION_LABELS, _card, _page_title, _service_reason, binding_summary
from .editor import ActionEditor


class GesturesMixin:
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
        first_key = f"swipe_{seg}_left" if isinstance(seg, int) else "cornerdbl_top_left"
        self._set_selected_key(first_key)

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
                        parts.append(f"repeat {b['repeat_ms']} ms")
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
        self._set_selected_key(key)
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
                f"Reason: {_service_reason()}")
        return reloaded

    def _open_editor(self, key, provisional=None):
        self._set_selected_key(key)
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
        self._set_selected_key(key)
        self._open_editor(key)

    def _on_row_combo_changed(self, combo, key):
        if getattr(self, "_refreshing", False):
            return
        self._set_selected_key(key)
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

