"""Gestures tab: finger-count pages, directions and corner double-taps."""

from gi.repository import Adw, GLib, Gtk

from ..models import FINGER_COUNTS
from .common import (
    ACTION_LABELS,
    CONTINUOUS_ACTIONS,
    binding_summary,
    combo_row,
    compact_gesture,
    gesture_segment,
    preserved_extras,
    split_last_gesture,
)
from .editor import ActionEditor

ACTION_KEYS = list(ACTION_LABELS)
INVALID_INDEX = 4294967295
HIGHLIGHT_MS = 1500
REPEAT_DEFAULT_ACTIONS = frozenset(CONTINUOUS_ACTIONS) | {"app_next", "app_prev"}
STEP_DEFAULTS = {"app_next": 260, "app_prev": 260}


def binding_notes(binding):
    """Show only binding details and fine-tuning that differ from defaults."""
    b = binding or {}
    action = b.get("action", "none")
    parts = []
    if b.get("command"):
        parts.append(b["command"])
    if b.get("shortcut"):
        parts.append(b["shortcut"])
    if b.get("app_name") or b.get("app_id"):
        parts.append(b.get("app_name") or b.get("app_id"))
    if b.get("workspace"):
        parts.append(f"Workspace {b['workspace']}")
    repeat = bool(b.get("repeat"))
    mode = b.get("step_mode") or "continuous"
    if mode == "once":
        parts.append("Once")
    elif repeat and action not in REPEAT_DEFAULT_ACTIONS:
        parts.append("Repeat")
    elif not repeat and action in REPEAT_DEFAULT_ACTIONS:
        parts.append("Repeat off")
    gain = b.get("gain")
    if gain not in (None, 1.0):
        parts.append(f"gain {gain}×")
    if b.get("repeat_ms"):
        parts.append(f"repeat {b['repeat_ms']} ms")
    if mode == "step":
        step_px = b.get("step_px", 240)
        default_step = STEP_DEFAULTS.get(action)
        if default_step is None or step_px != default_step:
            parts.append(f"Step {step_px}")
    elif mode == "continuous" and action in STEP_DEFAULTS:
        parts.append("Continuous")
    return " • ".join(parts)


class GesturesMixin:
    def _build_matrix_page(self):
        page = Adw.PreferencesPage()

        seg_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        seg_box.add_css_class("linked")
        seg_box.set_halign(Gtk.Align.CENTER)
        prev = None
        for seg in list(FINGER_COUNTS) + ["corners"]:
            label = f"{seg}F" if isinstance(seg, int) else "Corners"
            if prev is None:
                btn = Gtk.ToggleButton(label=label)
            else:
                btn = Gtk.ToggleButton(label=label, group=prev)
            prev = btn
            btn.connect("toggled", self._on_segment_toggled, seg)
            seg_box.append(btn)
            self._segments[seg] = btn

        swap_btn = Gtk.Button(icon_name="object-flip-horizontal-symbolic")
        swap_btn.set_tooltip_text("Reverse directions for this section")
        swap_btn.add_css_class("flat")
        swap_btn.set_valign(Gtk.Align.CENTER)
        swap_btn.connect("clicked", lambda _b: self._on_global_swap())

        top_group = Adw.PreferencesGroup()
        top_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        top_box.set_margin_top(12)
        top_box.set_margin_bottom(12)
        top_box.set_margin_start(16)
        top_box.set_margin_end(16)

        self._live_label = Gtk.Label(label="Last gesture: —", xalign=0.5)
        self._live_label.set_halign(Gtk.Align.CENTER)
        self._live_label.set_justify(Gtk.Justification.CENTER)
        self._live_label.set_wrap(True)
        self._live_label.add_css_class("dim-label")
        top_box.append(self._live_label)

        selector_bar = Gtk.CenterBox()
        selector_bar.set_hexpand(True)
        selector_bar.set_center_widget(seg_box)
        swap_btn.set_halign(Gtk.Align.END)
        selector_bar.set_end_widget(swap_btn)
        top_box.append(selector_bar)

        top_group.add(top_box)
        page.add(top_group)

        self._segment_groups = {}
        for n in FINGER_COUNTS:
            group = self._build_finger_group(n)
            self._segment_groups[n] = group
            page.add(group)
        corners = self._build_corners_group()
        self._segment_groups["corners"] = corners
        page.add(corners)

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
        for seg_key, group in getattr(self, "_segment_groups", {}).items():
            group.set_visible(seg_key == seg)
        first_key = f"swipe_{seg}_left" if isinstance(seg, int) else "cornerdbl_top_left"
        self._set_selected_key(first_key)

    def _on_global_swap(self):
        if getattr(self, "_current_segment", None) == "corners":
            pairs = [("cornerdbl_top_left", "cornerdbl_top_right"),
                     ("cornerdbl_bottom_left", "cornerdbl_bottom_right")]
            self._swap_pairs(pairs, "Corner directions reversed")
        else:
            self._swap_row(self._current_finger)

    # -- rows ---------------------------------------------------------------

    def _row_subtitle(self, binding):
        return binding_notes(binding)

    def _direction_row(self, key, label, icon_name=None):
        row = combo_row(
            label, list(ACTION_LABELS.values()), tooltip_text=key)
        if icon_name:
            icon = Gtk.Image.new_from_icon_name(icon_name)
            icon.set_valign(Gtk.Align.CENTER)
            row.add_prefix(icon)

        mark = Gtk.Image.new_from_icon_name("object-select-symbolic")
        mark.add_css_class("accent")
        mark.set_valign(Gtk.Align.CENTER)
        mark.set_visible(False)
        row.add_suffix(mark)
        marks = getattr(self, "_row_marks", None)
        if marks is None:
            marks = self._row_marks = {}
        marks[key] = mark

        play = Gtk.Button(icon_name="media-playback-start-symbolic")
        play.add_css_class("flat")
        play.set_valign(Gtk.Align.CENTER)
        play.set_tooltip_text(f"Test {key}")
        play.connect("clicked", self._on_row_test_clicked, key)
        row.add_suffix(play)

        tune = Gtk.Button(icon_name="emblem-system-symbolic")
        tune.add_css_class("flat")
        tune.set_valign(Gtk.Align.CENTER)
        tune.set_tooltip_text("Fine tuning")
        tune.connect("clicked", self._on_detail_clicked, key)
        row.add_suffix(tune)

        row.connect("notify::selected", self._on_row_combo_changed, key)
        self._row_combos[key] = row
        return row

    def _build_finger_group(self, n):
        group = Adw.PreferencesGroup(title=f"{n} Fingers")
        rows_def = [
            (f"swipe_{n}_left", "Swipe Left", "go-previous-symbolic"),
            (f"swipe_{n}_right", "Swipe Right", "go-next-symbolic"),
            (f"swipe_{n}_up", "Swipe Up", "go-up-symbolic"),
            (f"swipe_{n}_down", "Swipe Down", "go-down-symbolic"),
            (f"pinch_{n}_in", "Pinch In", "zoom-out-symbolic"),
            (f"pinch_{n}_out", "Pinch Out", "zoom-in-symbolic"),
            (f"tap_{n}", "Tap", None),
        ]
        for key, label, icon_name in rows_def:
            group.add(self._direction_row(key, label, icon_name))
        return group

    def _build_corners_group(self):
        group = Adw.PreferencesGroup(title="Corners")
        group.set_description(
            "Double-tap a corner quickly (finger count doesn't matter). "
            "A single tap triggers that finger count's normal tap assignment.")
        rows_def = [
            ("cornerdbl_top_left", "Top-Left Corner"),
            ("cornerdbl_top_right", "Top-Right Corner"),
            ("cornerdbl_bottom_left", "Bottom-Left Corner"),
            ("cornerdbl_bottom_right", "Bottom-Right Corner"),
        ]
        for key, label in rows_def:
            group.add(self._direction_row(key, label))
        return group

    # -- refresh / save -----------------------------------------------------

    def _refresh_cells(self):
        bindings = self.cfg.get("bindings") or {}
        self._refreshing = True
        try:
            for key, row in getattr(self, "_row_combos", {}).items():
                b = bindings.get(key) or {}
                target = b.get("action", "none")
                idx = ACTION_KEYS.index(target) if target in ACTION_KEYS else 0
                if row.get_selected() != idx:
                    row.set_selected(idx)
                row.set_subtitle(self._row_subtitle(b))
                row.set_opacity(0.55 if target in (None, "none") else 1.0)
        finally:
            self._refreshing = False

    # -- live gesture feedback ---------------------------------------------

    def _handle_live_gesture_status(self, data):
        if not isinstance(data, dict):
            return
        raw = data.get("last_gesture")
        dispatched = data.get("dispatched")
        if not getattr(self, "_live_gesture_initialized", False):
            self._live_gesture_initialized = True
            self._live_gesture_raw = raw
            self._live_dispatched = dispatched
            if raw:
                self._set_live_label(raw)
            return
        if raw is None:
            if getattr(self, "_live_gesture_raw", None) is not None:
                self._live_gesture_raw = None
                self._live_dispatched = dispatched
                self._clear_gesture_highlight()
                self._set_live_label(None)
            return
        if raw == getattr(self, "_live_gesture_raw", None) \
                and dispatched == getattr(self, "_live_dispatched", None):
            return
        self._live_gesture_raw = raw
        self._live_dispatched = dispatched
        self._show_live_gesture(raw)

    def _show_live_gesture(self, raw):
        self._clear_gesture_highlight()
        self._set_live_label(raw, active=True)
        key, _action = split_last_gesture(raw)
        if not key:
            return
        seg = gesture_segment(key)
        if (seg is not None and getattr(self, "view_stack", None) is not None
                and self.view_stack.get_visible_child_name() == "gestures"
                and getattr(self, "_current_segment", None) != seg):
            self._set_segment(seg)
        row = getattr(self, "_row_combos", {}).get(key)
        if row is not None:
            row.add_css_class("accent")
            self._highlighted_row = row
        mark = getattr(self, "_row_marks", {}).get(key)
        if mark is not None:
            mark.set_visible(True)
        self._highlighted_key = key
        self._gesture_highlight_id = GLib.timeout_add(
            HIGHLIGHT_MS, self._clear_gesture_highlight_timeout)

    def _set_live_label(self, raw, active=False):
        label = getattr(self, "_live_label", None)
        if label is None:
            return
        if raw:
            label.set_text(f"Last gesture: {compact_gesture(raw)}")
        else:
            label.set_text("Last gesture: —")
        label.remove_css_class("dim-label")
        label.remove_css_class("accent")
        if active:
            label.add_css_class("accent")
        elif not raw:
            label.add_css_class("dim-label")

    def _clear_gesture_highlight_timeout(self):
        self._gesture_highlight_id = 0
        self._clear_gesture_highlight(remove_timeout=False)
        return False

    def _clear_gesture_highlight(self, remove_timeout=True):
        if remove_timeout:
            hid = getattr(self, "_gesture_highlight_id", 0)
            if hid:
                GLib.source_remove(hid)
                self._gesture_highlight_id = 0
        row = getattr(self, "_highlighted_row", None)
        if row is not None:
            row.remove_css_class("accent")
            self._highlighted_row = None
        key = getattr(self, "_highlighted_key", None)
        if key:
            mark = getattr(self, "_row_marks", {}).get(key)
            if mark is not None:
                mark.set_visible(False)
            self._highlighted_key = None
        label = getattr(self, "_live_label", None)
        if label is not None:
            label.remove_css_class("accent")
        return False

    def _save_binding(self, key, binding):
        bindings = dict(self.cfg.get("bindings") or {})
        if not binding or binding.get("action") in (None, "none"):
            bindings.pop(key, None)
        else:
            bindings[key] = binding
        self.cfg["bindings"] = bindings

        def reload_finished(reloaded, reason):
            if reloaded:
                self._toast(f"Saved: {key} → {binding_summary(binding)} (sent to service)")
            else:
                self._toast(
                    f"Saved but not sent to the service ({key}). Reason: {reason}")

        saved = self._save(reload_finished)
        self._refresh_cells()
        return saved

    def _open_editor(self, key, provisional=None):
        self._set_selected_key(key)
        bindings = self.cfg.get("bindings") or {}
        current = provisional if provisional is not None else \
            dict(bindings.get(key) or {"action": "none"})
        dlg = ActionEditor(self, key, current)
        if dlg.run():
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

    def _on_row_test_clicked(self, _btn, key):
        self._set_selected_key(key)
        binding = (self.cfg.get("bindings") or {}).get(key) or {}
        action = binding.get("action", "none")
        if action in ("window_close", "command"):
            self._confirm_side_effect_test(key, action, binding)
            return
        self._perform_test_gesture(key)

    def _perform_test_gesture(self, key):
        self._set_selected_key(key)

        def finished(result, reason):
            if result is True:
                self._toast(f"Test gesture sent: {key}")
            elif result is False:
                self._toast(
                    f"Test rejected for {key}: the daemon did not accept it "
                    "(disabled, unbound, or a gesture is in progress)")
            else:
                self._toast(f"Could not send test gesture ({key}). Reason: {reason}")

        self._dbus_test_async(key, finished)

    def _confirm_side_effect_test(self, key, action, binding):
        if action == "window_close":
            detail = "close the focused window"
        else:
            detail = f"run command: {binding.get('command', '')}"
        dlg = Adw.AlertDialog(
            heading="Run test gesture?",
            body=f"This test will {detail} ({key}).",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("run", "Run Test")
        dlg.set_response_appearance("run", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def on_response(_dialog, response):
            if response == "run":
                self._perform_test_gesture(key)

        dlg.connect("response", on_response)
        dlg.present(self)

    def _on_row_combo_changed(self, row, _param, key):
        if getattr(self, "_refreshing", False):
            return
        self._set_selected_key(key)
        idx = row.get_selected()
        if idx == INVALID_INDEX or idx >= len(ACTION_KEYS):
            return
        action = ACTION_KEYS[idx]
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
        nb.update(preserved_extras(existing, action))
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

        def reload_finished(reloaded, reason):
            status = (
                "sent to service" if reloaded
                else f"NOT sent to service: {reason}"
            )
            self._toast(f"{msg} ({status})")

        saved = self._save(reload_finished)
        self._refresh_cells()
        if not saved:
            return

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

        def reload_finished(reloaded, reason):
            status = "sent to service" if reloaded else f"NOT sent to service: {reason}"
            self._toast(
                f"{fingers}-finger directions reversed "
                f"(right: {binding_summary(bindings.get(f'swipe_{fingers}_right'))}) "
                f"({status})")

        if not self._save(reload_finished):
            self._refresh_cells()
            return
        self._refresh_cells()
