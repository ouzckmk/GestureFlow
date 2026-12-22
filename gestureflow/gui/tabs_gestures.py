"""Gestures tab: finger-count pages, directions and corner double-taps."""

from gi.repository import Adw, Gtk

from ..models import FINGER_COUNTS
from .common import (
    ACTION_LABELS,
    binding_summary,
    combo_row,
    preserved_extras,
)
from .editor import ActionEditor

ACTION_KEYS = list(ACTION_LABELS)
INVALID_INDEX = 4294967295


class GesturesMixin:
    def _build_matrix_page(self):
        page = Adw.PreferencesPage()

        seg_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        seg_box.add_css_class("linked")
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

        top_row = Adw.ActionRow(title="")
        top_row.add_prefix(seg_box)
        swap_btn = Gtk.Button(icon_name="object-flip-horizontal-symbolic")
        swap_btn.set_tooltip_text("Reverse directions for this section")
        swap_btn.add_css_class("flat")
        swap_btn.set_valign(Gtk.Align.CENTER)
        swap_btn.connect("clicked", lambda _b: self._on_global_swap())
        top_row.add_suffix(swap_btn)
        top_group = Adw.PreferencesGroup(title="Gestures")
        top_group.add(top_row)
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
        b = binding or {}
        parts = []
        if b.get("command"):
            parts.append(b["command"])
        if b.get("shortcut"):
            parts.append(b["shortcut"])
        if b.get("app_name") or b.get("app_id"):
            parts.append(b.get("app_name") or b.get("app_id"))
        if b.get("workspace"):
            parts.append(f"Workspace {b['workspace']}")
        if b.get("gain") not in (None, 1.0):
            parts.append(f"gain {b['gain']}×")
        if b.get("repeat_ms"):
            parts.append(f"repeat {b['repeat_ms']} ms")
        if b.get("step_mode") == "step":
            parts.append(f"Step {b.get('step_px', 240)}")
        elif b.get("step_mode") == "once":
            parts.append("Once")
        if b.get("repeat"):
            parts.append("Repeat")
        return " • ".join(parts)

    def _direction_row(self, key, label):
        row = combo_row(
            label, list(ACTION_LABELS.values()), tooltip_text=key)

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
            (f"swipe_{n}_left", "Swipe Left"),
            (f"swipe_{n}_right", "Swipe Right"),
            (f"swipe_{n}_up", "Swipe Up"),
            (f"swipe_{n}_down", "Swipe Down"),
            (f"pinch_{n}_in", "Pinch In"),
            (f"pinch_{n}_out", "Pinch Out"),
            (f"tap_{n}", "Tap"),
        ]
        for key, label in rows_def:
            group.add(self._direction_row(key, label))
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
                subtitle = self._row_subtitle(b)
                row.set_subtitle(subtitle)
        finally:
            self._refreshing = False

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
