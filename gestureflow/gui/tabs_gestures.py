"""Gestures tab: wide touchpad map, narrow list fallback and corner taps."""

from gi.repository import Adw, GLib, Gtk, Pango

from ..models import FINGER_COUNTS
from .common import (
    ACTION_LABELS,
    CONTINUOUS_ACTIONS,
    binding_summary,
    combo_row,
    compact_gesture,
    gesture_key_label,
    gesture_segment,
    icon_button,
    preserved_extras,
    segment_box,
    short_action_label,
    split_last_gesture,
)
from .editor import ActionEditor

ACTION_KEYS = list(ACTION_LABELS)
INVALID_INDEX = 4294967295
HIGHLIGHT_MS = 1500
REPEAT_DEFAULT_ACTIONS = frozenset(CONTINUOUS_ACTIONS) | {"app_next", "app_prev"}
STEP_DEFAULTS = {"app_next": 260, "app_prev": 260}


def segment_gesture_specs(seg):
    """Cards for one wide-map segment: (key, caption, column, row)."""
    if seg == "corners":
        return [
            ("cornerdbl_top_left", "↖ Sol üst", 0, 0),
            ("cornerdbl_top_right", "↗ Sağ üst", 2, 0),
            ("cornerdbl_bottom_left", "↙ Sol alt", 0, 2),
            ("cornerdbl_bottom_right", "↘ Sağ alt", 2, 2),
        ]
    n = int(seg)
    return [
        (f"swipe_{n}_up", "↑ Yukarı", 1, 0),
        (f"swipe_{n}_left", "← Sola", 0, 1),
        (f"swipe_{n}_right", "→ Sağa", 2, 1),
        (f"swipe_{n}_down", "↓ Aşağı", 1, 2),
        (f"pinch_{n}_in", "⤡ İçe sıkıştır", 0, 2),
        (f"pinch_{n}_out", "⤢ Dışa aç", 2, 2),
    ]


def segment_gesture_keys(seg):
    """All gesture keys shown for a segment (tap lives in the touchpad)."""
    keys = [item[0] for item in segment_gesture_specs(seg)]
    if seg != "corners":
        keys.append(f"tap_{int(seg)}")
    return keys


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
        parts.append(f"Çalışma alanı {b['workspace']}")
    repeat = bool(b.get("repeat"))
    mode = b.get("step_mode") or "continuous"
    if mode == "once":
        parts.append("Bir kez")
    elif repeat and action not in REPEAT_DEFAULT_ACTIONS:
        parts.append("Tekrarla")
    elif not repeat and action in REPEAT_DEFAULT_ACTIONS:
        parts.append("Tekrar kapalı")
    gain = b.get("gain")
    if gain not in (None, 1.0):
        parts.append(f"kazanç {gain}×")
    if b.get("repeat_ms"):
        parts.append(f"tekrar {b['repeat_ms']} ms")
    if mode == "step":
        step_px = b.get("step_px", 240)
        default_step = STEP_DEFAULTS.get(action)
        if default_step is None or step_px != default_step:
            parts.append(f"Adım {step_px}")
    elif mode == "continuous" and action in STEP_DEFAULTS:
        parts.append("Sürekli")
    return " • ".join(parts)


class GesturesMixin:
    def _build_matrix_page(self):
        self._cards = getattr(self, "_cards", None) or {}
        self._row_combos = getattr(self, "_row_combos", None) or {}
        self._row_marks = getattr(self, "_row_marks", None) or {}
        self._segments = getattr(self, "_segments", None) or {}

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        page.set_margin_top(16)
        page.set_margin_bottom(16)
        page.set_margin_start(24)
        page.set_margin_end(24)

        selector_items = [
            (n, f"{n} parmak") for n in FINGER_COUNTS
        ] + [("corners", "Köşeler")]
        seg_box, buttons = segment_box(selector_items, self._on_segment_toggled)
        self._segments.update(buttons)
        self._segment_selector = seg_box
        page.append(seg_box)

        self._wide_segment_stack = Gtk.Stack()
        self._wide_segment_stack.set_transition_type(
            Gtk.StackTransitionType.NONE)
        self._wide_segment_stack.set_hhomogeneous(False)
        self._wide_segment_stack.set_vhomogeneous(False)
        self._wide_segment_stack.set_hexpand(True)
        for seg in list(FINGER_COUNTS) + ["corners"]:
            self._wide_segment_stack.add_named(
                self._build_wide_grid(seg), f"seg-{seg}")

        wide_scroll = Gtk.ScrolledWindow()
        wide_scroll.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        wide_scroll.set_hexpand(True)
        wide_scroll.set_vexpand(True)
        wide_scroll.set_child(self._wide_segment_stack)
        self._gestures_wide = wide_scroll

        narrow_page = Adw.PreferencesPage()
        self._segment_groups = {}
        for n in FINGER_COUNTS:
            group = self._build_finger_group(n)
            self._segment_groups[n] = group
            narrow_page.add(group)
        corners = self._build_corners_group()
        self._segment_groups["corners"] = corners
        narrow_page.add(corners)
        self._gestures_narrow = narrow_page

        self._gestures_stack = Gtk.Stack()
        self._gestures_stack.set_transition_type(
            Gtk.StackTransitionType.NONE)
        self._gestures_stack.set_hhomogeneous(False)
        self._gestures_stack.set_vhomogeneous(False)
        self._gestures_stack.set_hexpand(True)
        self._gestures_stack.set_vexpand(True)
        self._gestures_stack.add_named(wide_scroll, "wide")
        self._gestures_stack.add_named(narrow_page, "narrow")
        page.append(self._gestures_stack)

        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)

        live = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        live.add_css_class("gf-live")
        live.set_valign(Gtk.Align.CENTER)
        live.set_size_request(-1, 64)
        self._live_banner = live

        self._live_label = Gtk.Label(label="Algılandı: —", xalign=0)
        self._live_label.set_hexpand(True)
        self._live_label.set_wrap(True)
        live.append(self._live_label)

        self._live_test_btn = icon_button(
            "media-playback-start-symbolic", "Dene",
            "Son algılanan jesti dene")
        self._live_test_btn.add_css_class("flat")
        self._live_test_btn.connect("clicked", self._on_live_test_clicked)
        live.append(self._live_test_btn)

        self._live_settings_btn = icon_button(
            "emblem-system-symbolic", "Ayarla",
            "Son algılanan jesti ayarla")
        self._live_settings_btn.add_css_class("flat")
        self._live_settings_btn.connect(
            "clicked", self._on_live_settings_clicked)
        live.append(self._live_settings_btn)
        self._set_live_sensitive(False)
        bottom.append(live)

        swap_btn = icon_button(
            "object-flip-horizontal-symbolic", "Yönleri ters çevir",
            "Bu bölümdeki yönleri ters çevir")
        swap_btn.add_css_class("gf-swap")
        swap_btn.set_halign(Gtk.Align.CENTER)
        swap_btn.connect("clicked", lambda _b: self._on_global_swap())
        self._swap_btn = swap_btn
        bottom.append(swap_btn)

        page.append(bottom)

        self._set_segment(FINGER_COUNTS[0])
        self._refresh_cells()
        return page

    # -- wide touchpad map --------------------------------------------------

    def _build_wide_grid(self, seg):
        grid = Gtk.Grid()
        grid.set_column_homogeneous(True)
        grid.set_column_spacing(16)
        grid.set_row_spacing(16)
        grid.set_hexpand(True)
        grid.set_halign(Gtk.Align.FILL)
        for key, caption, col, row in segment_gesture_specs(seg):
            grid.attach(self._make_card(key, caption), col, row, 1, 1)
        grid.attach(self._make_pad(seg), 1, 1, 1, 1)
        return grid

    def _make_card(self, key, caption, height=80, css_extra=None):
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.add_css_class("gf-card")
        if css_extra:
            root.add_css_class(css_extra)
        root.set_hexpand(True)
        root.set_valign(Gtk.Align.CENTER)
        root.set_size_request(-1, height)

        overlay = Gtk.Overlay()
        overlay.set_hexpand(True)
        overlay.set_vexpand(True)

        button = Gtk.Button()
        button.add_css_class("gf-card-main")
        button.set_hexpand(True)
        button.set_vexpand(True)
        button.connect("clicked", self._on_card_clicked, key)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        content.set_hexpand(True)
        content.set_halign(Gtk.Align.FILL)
        content.set_valign(Gtk.Align.CENTER)

        cap = Gtk.Label(label=caption, xalign=0.5)
        cap.add_css_class("gf-card-caption")
        cap.set_halign(Gtk.Align.FILL)
        content.append(cap)

        action = Gtk.Label(label="+ Ata ▾", xalign=0.5)
        action.add_css_class("gf-card-action")
        action.set_halign(Gtk.Align.FILL)
        action.set_ellipsize(Pango.EllipsizeMode.END)
        action.set_max_width_chars(22)
        content.append(action)

        button.set_child(content)
        overlay.set_child(button)

        settings = Gtk.Button(icon_name="emblem-system-symbolic")
        settings.add_css_class("flat")
        settings.add_css_class("gf-card-settings")
        settings.set_valign(Gtk.Align.START)
        settings.set_halign(Gtk.Align.END)
        settings.set_tooltip_text(f"Ayarlar: {gesture_key_label(key)}")
        settings.connect("clicked", self._on_card_settings_clicked, key)
        overlay.add_overlay(settings)

        root.append(overlay)
        self._cards[key] = {
            "root": root,
            "button": button,
            "label": action,
            "caption": cap,
            "settings": settings,
        }
        return root

    def _make_pad(self, seg):
        pad = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        pad.add_css_class("gf-pad")
        pad.set_hexpand(True)
        pad.set_valign(Gtk.Align.FILL)
        pad.set_size_request(-1, 240)

        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        inner.set_hexpand(True)
        inner.set_halign(Gtk.Align.FILL)
        inner.set_valign(Gtk.Align.CENTER)

        if seg == "corners":
            icon = Gtk.Image.new_from_icon_name("input-touchpad-symbolic")
            icon.set_pixel_size(56)
            icon.add_css_class("dim-label")
            icon.set_halign(Gtk.Align.CENTER)
            inner.append(icon)
            hint = Gtk.Label(label="Köşeye çift dokun")
            hint.add_css_class("gf-pad-hint")
            hint.set_halign(Gtk.Align.CENTER)
            hint.set_justify(Gtk.Justification.CENTER)
            inner.append(hint)
        else:
            n = int(seg)
            dots = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            dots.set_halign(Gtk.Align.CENTER)
            dots.add_css_class("gf-dots")
            for _ in range(n):
                dot = Gtk.Box()
                dot.add_css_class("gf-dot")
                dot.set_size_request(30, 30)
                dots.append(dot)
            inner.append(dots)
            tap_card = self._make_card(
                f"tap_{n}", "● Dokun", height=60, css_extra="gf-tap")
            inner.append(tap_card)

        pad.append(inner)
        return pad

    # -- narrow list fallback ----------------------------------------------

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
        self._row_marks[key] = mark

        play = Gtk.Button(icon_name="media-playback-start-symbolic")
        play.add_css_class("flat")
        play.set_valign(Gtk.Align.CENTER)
        play.set_tooltip_text(f"Jest dene: {gesture_key_label(key)}")
        play.connect("clicked", self._on_row_test_clicked, key)
        row.add_suffix(play)

        tune = Gtk.Button(icon_name="emblem-system-symbolic")
        tune.add_css_class("flat")
        tune.set_valign(Gtk.Align.CENTER)
        tune.set_tooltip_text("İnce ayarlar")
        tune.connect("clicked", self._on_detail_clicked, key)
        row.add_suffix(tune)

        row.connect("notify::selected", self._on_row_combo_changed, key)
        self._row_combos[key] = row
        return row

    def _build_finger_group(self, n):
        group = Adw.PreferencesGroup(title=f"{n} Parmak")
        rows_def = [
            (f"swipe_{n}_left", "Sola kaydır", "go-previous-symbolic"),
            (f"swipe_{n}_right", "Sağa kaydır", "go-next-symbolic"),
            (f"swipe_{n}_up", "Yukarı kaydır", "go-up-symbolic"),
            (f"swipe_{n}_down", "Aşağı kaydır", "go-down-symbolic"),
            (f"pinch_{n}_in", "İçe sıkıştır", "zoom-out-symbolic"),
            (f"pinch_{n}_out", "Dışa aç", "zoom-in-symbolic"),
            (f"tap_{n}", "Dokun", None),
        ]
        for key, label, icon_name in rows_def:
            group.add(self._direction_row(key, label, icon_name))
        return group

    def _build_corners_group(self):
        group = Adw.PreferencesGroup(title="Köşeler")
        group.set_description(
            "Bir köşeye hızlıca çift dokunun (parmak sayısı fark etmez). "
            "Tek dokunma, o parmak sayısının normal dokunma atamasını tetikler.")
        rows_def = [
            ("cornerdbl_top_left", "Sol üst köşe"),
            ("cornerdbl_top_right", "Sağ üst köşe"),
            ("cornerdbl_bottom_left", "Sol alt köşe"),
            ("cornerdbl_bottom_right", "Sağ alt köşe"),
        ]
        for key, label in rows_def:
            group.add(self._direction_row(key, label))
        return group

    # -- segment selection --------------------------------------------------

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
        stack = getattr(self, "_wide_segment_stack", None)
        if stack is not None:
            stack.set_visible_child_name(f"seg-{seg}")
        for seg_key, group in getattr(self, "_segment_groups", {}).items():
            group.set_visible(seg_key == seg)
        first_key = f"swipe_{seg}_left" if isinstance(seg, int) \
            else "cornerdbl_top_left"
        self._set_selected_key(first_key)

    def _on_global_swap(self):
        if getattr(self, "_current_segment", None) == "corners":
            pairs = [("cornerdbl_top_left", "cornerdbl_top_right"),
                     ("cornerdbl_bottom_left", "cornerdbl_bottom_right")]
            self._swap_pairs(pairs, "Köşe yönleri ters çevrildi")
        else:
            self._swap_row(self._current_finger)

    # -- rows ---------------------------------------------------------------

    def _row_subtitle(self, binding):
        return binding_notes(binding)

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
            self._refresh_cards(bindings)
        finally:
            self._refreshing = False

    def _refresh_cards(self, bindings):
        for key, widgets in getattr(self, "_cards", {}).items():
            b = bindings.get(key) or {}
            action = b.get("action", "none")
            unassigned = action in (None, "none")
            label = widgets.get("label")
            if label is not None:
                if unassigned:
                    label.set_text("+ Ata ▾")
                else:
                    label.set_text(f"{short_action_label(action)} ▾")
            root = widgets.get("root")
            if root is not None:
                if unassigned:
                    root.add_css_class("gf-card-unassigned")
                else:
                    root.remove_css_class("gf-card-unassigned")
            button = widgets.get("button")
            if button is not None:
                if unassigned:
                    tip = (f"{gesture_key_label(key)}\n"
                           "Atanmamış — eylem seçmek için tıklayın")
                else:
                    summary = binding_summary(b)
                    notes = binding_notes(b)
                    tip = f"{gesture_key_label(key)}\n{summary}"
                    if notes:
                        tip += f"\n{notes}"
                button.set_tooltip_text(tip)

    # -- card interactions --------------------------------------------------

    def _apply_action_choice(self, key, action):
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

    def _on_card_clicked(self, button, key):
        self._set_selected_key(key)
        self._open_action_popover(button, key)

    def _on_card_settings_clicked(self, _btn, key):
        self._set_selected_key(key)
        self._open_editor(key)

    def _open_action_popover(self, button, key):
        popover = Gtk.Popover()
        popover.add_css_class("gf-action-popover")
        popover.set_has_arrow(False)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.set_size_request(260, -1)
        current = ((self.cfg.get("bindings") or {}).get(key) or {}).get(
            "action", "none")
        for action_id, label in ACTION_LABELS.items():
            row = Gtk.Button()
            row.add_css_class("flat")
            row.add_css_class("gf-menu-item")
            content = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            text = Gtk.Label(label=label, xalign=0)
            text.set_hexpand(True)
            content.append(text)
            if action_id == current:
                check = Gtk.Image.new_from_icon_name("object-select-symbolic")
                check.add_css_class("accent")
                content.append(check)
            row.set_child(content)
            row.connect(
                "clicked", self._on_card_action_clicked,
                popover, key, action_id)
            box.append(row)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_max_content_height(420)
        scroll.set_propagate_natural_height(True)
        scroll.set_child(box)
        popover.set_child(scroll)
        popover.set_parent(button)
        popover.connect("closed", self._on_action_popover_closed)
        popover.popup()

    def _on_action_popover_closed(self, popover):
        if popover.get_parent() is not None:
            popover.unparent()

    def _on_card_action_clicked(self, _btn, popover, key, action_id):
        popover.popdown()
        self._set_selected_key(key)
        self._apply_action_choice(key, action_id)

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
        card = getattr(self, "_cards", {}).get(key)
        if card is not None:
            root = card.get("root")
            if root is not None:
                root.add_css_class("gf-card-active")
                self._highlighted_card = root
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
        key = None
        if raw:
            key, _action = split_last_gesture(raw)
            text = compact_gesture(raw)
            if label is not None:
                markup = (
                    "Algılandı: <b>"
                    f"{GLib.markup_escape_text(text)}"
                    "</b>"
                )
                if hasattr(label, "set_markup"):
                    label.set_markup(markup)
                else:
                    label.set_text(f"Algılandı: {text}")
        else:
            if label is not None:
                label.set_text("Algılandı: —")
        self._last_gesture_key = key
        self._set_live_sensitive(bool(key))

    def _set_live_sensitive(self, enabled):
        for attr in ("_live_test_btn", "_live_settings_btn"):
            btn = getattr(self, attr, None)
            if btn is not None and hasattr(btn, "set_sensitive"):
                btn.set_sensitive(enabled)

    def _on_live_test_clicked(self, _btn=None):
        key = getattr(self, "_last_gesture_key", None)
        if key:
            self._on_row_test_clicked(None, key)

    def _on_live_settings_clicked(self, _btn=None):
        key = getattr(self, "_last_gesture_key", None)
        if key:
            self._on_detail_clicked(None, key)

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
        card = getattr(self, "_highlighted_card", None)
        if card is not None:
            card.remove_css_class("gf-card-active")
            self._highlighted_card = None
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

    # -- binding save / editor ---------------------------------------------

    def _save_binding(self, key, binding):
        bindings = dict(self.cfg.get("bindings") or {})
        if not binding or binding.get("action") in (None, "none"):
            bindings.pop(key, None)
        else:
            bindings[key] = binding
        self.cfg["bindings"] = bindings

        def reload_finished(reloaded, reason):
            if reloaded:
                self._toast(
                    f"Kaydedildi: {gesture_key_label(key)} → "
                    f"{binding_summary(binding)} (servise gönderildi)")
            else:
                self._toast(
                    f"Kaydedildi ancak servise gönderilemedi "
                    f"({gesture_key_label(key)}). Neden: {reason}")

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
                self._toast(
                    f"Test jesti gönderildi: {gesture_key_label(key)}")
            elif result is False:
                self._toast(
                    f"Test reddedildi ({gesture_key_label(key)}): servis "
                    "kabul etmedi (jestler kapalı, atanmamış veya başka bir "
                    "jest sürüyor olabilir)")
            else:
                self._toast(
                    f"Test jesti gönderilemedi ({gesture_key_label(key)}). "
                    f"Neden: {reason}")

        self._dbus_test_async(key, finished)

    def _confirm_side_effect_test(self, key, action, binding):
        if action == "window_close":
            detail = "odaktaki pencereyi kapatacak"
        else:
            detail = (
                "şu komutu çalıştıracak: "
                f"{binding.get('command', '')}")
        dlg = Adw.AlertDialog(
            heading="Test jesti çalıştırılsın mı?",
            body=f"Bu test {detail} ({gesture_key_label(key)}).",
        )
        dlg.add_response("cancel", "İptal")
        dlg.add_response("run", "Testi Çalıştır")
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
        self._apply_action_choice(key, action)

    def _swap_pairs(self, pairs, msg="Yönler ters çevrildi"):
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
                "servise gönderildi" if reloaded
                else f"servise gönderilemedi: {reason}"
            )
            self._toast(f"{msg} ({status})")

        saved = self._save(reload_finished)
        self._refresh_cells()
        if not saved:
            return

    def _swap_pair(self, a, b):
        self._swap_pairs([(a, b)], f"Yönler ters çevrildi: {a} ↔ {b}")

    def _on_swap_clicked(self, _btn, fingers):
        self._swap_row(fingers)

    def _swap_row(self, fingers):
        """Swap left<->right, up<->down and pinch in<->out bindings."""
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
            status = (
                "servise gönderildi" if reloaded
                else f"servise gönderilemedi: {reason}")
            right = binding_summary(bindings.get(f"swipe_{fingers}_right"))
            self._toast(
                f"{fingers} parmak yönleri ters çevrildi "
                f"(sağ: {right}) ({status})")

        if not self._save(reload_finished):
            self._refresh_cells()
            return
        self._refresh_cells()
