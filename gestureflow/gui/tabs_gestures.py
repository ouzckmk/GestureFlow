"""Gestures tab: wide touchpad map, narrow list fallback and corner taps."""

import copy

from gi.repository import Adw, GLib, Gtk, Pango

from ..models import FINGER_COUNTS, parse_gesture_key
from .common import (
    ACTION_GROUPS,
    ACTION_ICONS,
    ACTION_LABELS,
    ALWAYS_REPEATING_ACTIONS,
    APP_SWITCH_ACTIONS,
    APP_SWITCH_STEP_PX,
    CONTINUOUS_ACTIONS,
    DEFAULT_STEP_PX,
    DETAIL_ACTIONS,
    binding_title,
    compact_gesture,
    gesture_key_label,
    gesture_segment,
    icon_button,
    is_single_shot,
    preserved_extras,
    segment_box,
    sentence_case,
    set_accessible_label,
    split_last_gesture,
    trigger_mode,
)
from .editor import ActionEditor
from .touchpad import FingersView

HIGHLIGHT_MS = 1500
DEFAULT_SEGMENT = 3
LIVE_HINT = "Make a gesture on your touchpad to see it here"
LIVE_OFFLINE = "The service is not running, so gestures are not detected"
TWO_FINGER_HINT = (
    "Your desktop already uses two fingers for scrolling, zooming and "
    "right-click. Anything you assign here happens as well.")
CORNER_HINT = "Double-tap a corner with any number of fingers"

# Direction -> (caption, icon) for swipes, pinches and corners.
DIRECTIONS = {
    "up": ("Up", "go-up-symbolic"),
    "down": ("Down", "go-down-symbolic"),
    "left": ("Left", "go-previous-symbolic"),
    "right": ("Right", "go-next-symbolic"),
    "in": ("Pinch in", "view-restore-symbolic"),
    "out": ("Pinch out", "view-fullscreen-symbolic"),
    "top_left": ("Top left", None),
    "top_right": ("Top right", None),
    "bottom_left": ("Bottom left", None),
    "bottom_right": ("Bottom right", None),
}


def gesture_caption(key):
    """(caption, icon name or None) shown on a gesture's card."""
    kind, _fingers, direction = parse_gesture_key(key)
    if kind == "tap":
        return "Tap", "media-record-symbolic"
    return DIRECTIONS[direction]


def segment_gesture_specs(seg):
    """Cards for one wide-map segment: (key, column, row)."""
    if seg == "corners":
        return [
            ("cornerdbl_top_left", 0, 0),
            ("cornerdbl_top_right", 2, 0),
            ("cornerdbl_bottom_left", 0, 2),
            ("cornerdbl_bottom_right", 2, 2),
        ]
    n = int(seg)
    return [
        (f"swipe_{n}_up", 1, 0),
        (f"swipe_{n}_left", 0, 1),
        (f"swipe_{n}_right", 2, 1),
        (f"swipe_{n}_down", 1, 2),
        (f"pinch_{n}_in", 0, 2),
        (f"pinch_{n}_out", 2, 2),
    ]


def segment_gesture_keys(seg):
    """All gesture keys shown for a segment (tap lives in the touchpad)."""
    keys = [item[0] for item in segment_gesture_specs(seg)]
    if seg != "corners":
        keys.append(f"tap_{int(seg)}")
    return keys


def binding_notes(binding, key=None):
    """Show only tuning that differs from the action's defaults."""
    b = binding or {}
    action = b.get("action", "none")
    if action == "none":
        return ""
    parts = []
    if action == "command" and b.get("command"):
        parts.append(b["command"])
    if key is not None and is_single_shot(key):
        return " • ".join(parts)

    mode = trigger_mode(b)
    step_px = b.get("step_px", DEFAULT_STEP_PX)
    if mode == "step":
        if action not in APP_SWITCH_ACTIONS or step_px != APP_SWITCH_STEP_PX:
            parts.append(f"Every {step_px} units")
    elif mode == "once":
        if action in ALWAYS_REPEATING_ACTIONS:
            parts.append("Once per swipe")
    elif action not in CONTINUOUS_ACTIONS:
        parts.append("Repeats while swiping")
    gain = b.get("gain")
    if action in CONTINUOUS_ACTIONS and gain not in (None, 1.0):
        parts.append(f"{gain:g}× speed")
    if b.get("repeat_ms") and mode != "once":
        parts.append(f"at most every {b['repeat_ms']} ms")
    return " • ".join(parts)


def reversed_bindings(bindings, seg):
    """Bindings with opposite directions of one segment swapped."""
    if seg == "corners":
        pairs = [("cornerdbl_top_left", "cornerdbl_top_right"),
                 ("cornerdbl_bottom_left", "cornerdbl_bottom_right")]
    else:
        pairs = [(f"swipe_{seg}_left", f"swipe_{seg}_right"),
                 (f"swipe_{seg}_up", f"swipe_{seg}_down"),
                 (f"pinch_{seg}_in", f"pinch_{seg}_out")]
    swapped = dict(bindings)
    for a, b in pairs:
        first, second = swapped.pop(a, None), swapped.pop(b, None)
        if first is not None:
            swapped[b] = first
        if second is not None:
            swapped[a] = second
    return swapped


class GesturesMixin:
    def _build_matrix_page(self):
        self._cards = {}
        self._rows = {}
        self._pads = {}
        self._segments = {}

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        page.set_margin_top(12)
        page.set_margin_bottom(16)
        page.set_margin_start(24)
        page.set_margin_end(24)
        self._gestures_box = page

        selector_items = [
            (n, f"{n} fingers") for n in FINGER_COUNTS
        ] + [("corners", "Corners")]
        seg_box, self._segments = segment_box(
            selector_items, self._on_segment_toggled)
        page.append(seg_box)

        self._wide_segment_stack = Gtk.Stack()
        self._wide_segment_stack.set_transition_type(
            Gtk.StackTransitionType.CROSSFADE)
        self._wide_segment_stack.set_transition_duration(120)
        self._wide_segment_stack.set_hexpand(True)
        for seg in [*FINGER_COUNTS, "corners"]:
            self._wide_segment_stack.add_named(
                self._build_wide_grid(seg), f"seg-{seg}")

        wide_scroll = Gtk.ScrolledWindow()
        wide_scroll.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        wide_scroll.set_child(self._wide_segment_stack)

        narrow_page = Adw.PreferencesPage()
        self._segment_groups = {}
        for seg in [*FINGER_COUNTS, "corners"]:
            group = self._build_list_group(seg)
            self._segment_groups[seg] = group
            narrow_page.add(group)

        self._gestures_stack = Gtk.Stack()
        self._gestures_stack.set_hhomogeneous(False)
        self._gestures_stack.set_vhomogeneous(False)
        self._gestures_stack.set_hexpand(True)
        self._gestures_stack.set_vexpand(True)
        self._gestures_stack.add_named(wide_scroll, "wide")
        self._gestures_stack.add_named(narrow_page, "narrow")
        page.append(self._gestures_stack)

        self._segment_hint = Gtk.Label(wrap=True)
        self._segment_hint.set_justify(Gtk.Justification.CENTER)
        self._segment_hint.add_css_class("dim-label")
        self._segment_hint.add_css_class("caption")
        page.append(self._segment_hint)

        page.append(self._build_live_bar())

        self._swap_btn = icon_button(
            "object-flip-horizontal-symbolic", "Reverse Directions",
            "Swap left with right, up with down and pinch in with pinch out")
        self._swap_btn.add_css_class("flat")
        self._swap_btn.set_halign(Gtk.Align.CENTER)
        self._swap_btn.connect("clicked", lambda _b: self._on_reverse())
        page.append(self._swap_btn)

        clamp = Adw.Clamp(maximum_size=1000, tightening_threshold=800)
        clamp.set_child(page)

        self._set_segment(DEFAULT_SEGMENT)
        self._refresh_cells()
        return clamp

    def _build_live_bar(self):
        live = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        live.add_css_class("gf-live")
        live.add_css_class("gf-live-idle")
        self._live_banner = live

        icon = Gtk.Image.new_from_icon_name("input-touchpad-symbolic")
        live.append(icon)

        self._live_label = Gtk.Label(label=LIVE_HINT, xalign=0)
        self._live_label.set_hexpand(True)
        self._live_label.set_wrap(True)
        live.append(self._live_label)

        self._live_test_btn = icon_button(
            "media-playback-start-symbolic", "Test",
            "Run the last detected gesture's action")
        self._live_test_btn.connect("clicked", self._on_live_test_clicked)
        self._live_settings_btn = icon_button(
            "emblem-system-symbolic", "Tune",
            "Tune the last detected gesture")
        self._live_settings_btn.connect(
            "clicked", self._on_live_settings_clicked)
        for button in (self._live_test_btn, self._live_settings_btn):
            button.add_css_class("flat")
            button.set_valign(Gtk.Align.CENTER)
            button.set_visible(False)
            live.append(button)
        return live

    # -- wide touchpad map --------------------------------------------------

    def _build_wide_grid(self, seg):
        grid = Gtk.Grid()
        grid.set_column_homogeneous(True)
        grid.set_column_spacing(16)
        grid.set_row_spacing(16)
        grid.set_margin_top(2)
        grid.set_margin_bottom(4)
        specs = segment_gesture_specs(seg)
        if seg == "corners":
            # The pad fills the map and the cards sit in its corners.
            grid.attach(self._make_corner_pad(), 0, 0, 3, 3)
            for key, col, row in specs:
                card = self._make_card(key)
                card.add_css_class("gf-corner-card")
                card.set_valign(Gtk.Align.START if row == 0 else Gtk.Align.END)
                card.set_vexpand(True)
                if row == 0:
                    card.set_margin_top(16)
                else:
                    card.set_margin_bottom(16)
                if col == 0:
                    card.set_margin_start(16)
                else:
                    card.set_margin_end(16)
                grid.attach(card, col, row, 1, 1)
            return grid
        for key, col, row in specs:
            grid.attach(self._make_card(key), col, row, 1, 1)
        grid.attach(self._make_pad(seg), 1, 1, 1, 1)
        return grid

    def _make_card(self, key, height=80):
        caption, icon_name = gesture_caption(key)
        root = Gtk.Overlay()
        root.add_css_class("gf-card")
        root.set_hexpand(True)
        root.set_valign(Gtk.Align.CENTER)
        root.set_size_request(-1, height)

        button = Gtk.Button()
        button.add_css_class("gf-card-main")
        button.connect("clicked", self._on_card_clicked, key)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        content.set_valign(Gtk.Align.CENTER)

        cap = Gtk.Box(spacing=5)
        cap.add_css_class("gf-card-caption")
        cap.set_halign(Gtk.Align.CENTER)
        if icon_name:
            cap.append(Gtk.Image.new_from_icon_name(icon_name))
        cap.append(Gtk.Label(label=caption))
        content.append(cap)

        action = Gtk.Box(spacing=6)
        action.add_css_class("gf-card-action")
        action.set_halign(Gtk.Align.CENTER)
        icon = Gtk.Image()
        action.append(icon)
        label = Gtk.Label()
        label.set_ellipsize(Pango.EllipsizeMode.END)
        action.append(label)
        arrow = Gtk.Image.new_from_icon_name("pan-down-symbolic")
        arrow.add_css_class("gf-card-arrow")
        action.append(arrow)
        content.append(action)

        notes = Gtk.Label()
        notes.add_css_class("gf-card-notes")
        notes.set_ellipsize(Pango.EllipsizeMode.END)
        content.append(notes)

        button.set_child(content)
        root.set_child(button)

        settings = Gtk.Button(icon_name="emblem-system-symbolic")
        settings.add_css_class("flat")
        settings.add_css_class("gf-card-settings")
        settings.set_valign(Gtk.Align.START)
        settings.set_halign(Gtk.Align.END)
        tip = f"Tune {gesture_key_label(key)}"
        settings.set_tooltip_text(tip)
        set_accessible_label(settings, tip)
        settings.connect("clicked", self._on_card_settings_clicked, key)
        root.add_overlay(settings)

        # Pointing at a card, or tabbing to it, plays its gesture on the pad.
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_args: self._preview_gesture(key))
        root.add_controller(motion)
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_args: self._preview_gesture(key))
        button.add_controller(focus)

        self._cards[key] = {
            "root": root,
            "button": button,
            "icon": icon,
            "label": label,
            "notes": notes,
            "settings": settings,
        }
        return root

    def _make_pad(self, fingers):
        pad = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        pad.add_css_class("gf-pad")
        pad.set_vexpand(True)
        pad.set_size_request(-1, 210)
        view = FingersView(fingers)
        self._pads[fingers] = view
        pad.append(view)
        pad.append(self._make_card(f"tap_{fingers}", height=72))
        return pad

    def _make_corner_pad(self):
        pad = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        pad.add_css_class("gf-pad")
        pad.set_vexpand(True)
        pad.set_size_request(-1, 340)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        inner.set_valign(Gtk.Align.CENTER)
        inner.set_vexpand(True)
        inner.add_css_class("dim-label")
        icon = Gtk.Image.new_from_icon_name("input-touchpad-symbolic")
        icon.set_pixel_size(48)
        inner.append(icon)
        inner.append(Gtk.Label(label=CORNER_HINT))
        pad.append(inner)
        return pad

    def _preview_gesture(self, key):
        view = self._pads.get(gesture_segment(key))
        if view is not None:
            view.preview(key)

    # -- narrow list fallback ----------------------------------------------

    def _build_list_group(self, seg):
        group = Adw.PreferencesGroup()
        for key in segment_gesture_keys(seg):
            group.add(self._make_row(key))
        return group

    def _make_row(self, key):
        kind, _fingers, _direction = parse_gesture_key(key)
        caption, icon_name = gesture_caption(key)
        title = f"Swipe {caption.lower()}" if kind == "swipe" else caption
        row = Adw.ActionRow(title=title)
        row.set_use_markup(False)
        row.set_activatable(True)
        if icon_name:
            row.add_prefix(Gtk.Image.new_from_icon_name(icon_name))

        settings = Gtk.Button(icon_name="emblem-system-symbolic")
        settings.add_css_class("flat")
        settings.set_valign(Gtk.Align.CENTER)
        tip = f"Tune {gesture_key_label(key)}"
        settings.set_tooltip_text(tip)
        set_accessible_label(settings, tip)
        settings.connect("clicked", self._on_card_settings_clicked, key)
        row.add_suffix(settings)
        row.add_suffix(Gtk.Image.new_from_icon_name("pan-down-symbolic"))

        row.connect("activated", self._on_card_clicked, key)
        self._rows[key] = {"root": row, "settings": settings}
        return row

    # -- segment selection --------------------------------------------------

    def _on_segment_toggled(self, btn, seg):
        if btn.get_active():
            self._set_segment(seg)

    def _set_segment(self, seg):
        self._current_segment = seg
        btn = self._segments.get(seg)
        if btn is not None and not btn.get_active():
            btn.set_active(True)
        self._wide_segment_stack.set_visible_child_name(f"seg-{seg}")
        for seg_key, group in self._segment_groups.items():
            group.set_visible(seg_key == seg)
        self._update_segment_hint()

    def _update_segment_hint(self):
        hint = getattr(self, "_segment_hint", None)
        if hint is None:
            return
        text = ""
        if self._current_segment == 2:
            text = TWO_FINGER_HINT
        elif self._current_segment == "corners" \
                and self._gestures_stack.get_visible_child_name() == "narrow":
            text = CORNER_HINT
        hint.set_label(text)
        hint.set_visible(bool(text))

    def _set_gestures_narrow(self, narrow):
        """Swap the touchpad map for the list when the window is narrow."""
        self._gestures_stack.set_visible_child_name(
            "narrow" if narrow else "wide")
        margin = 12 if narrow else 24
        self._gestures_box.set_margin_start(margin)
        self._gestures_box.set_margin_end(margin)
        for seg, button in self._segments.items():
            if seg != "corners":
                full = f"{seg} fingers"
                button.set_label(str(seg) if narrow else full)
                set_accessible_label(button, full)
        for button, label in ((self._live_test_btn, "Test"),
                              (self._live_settings_btn, "Tune")):
            button.get_child().set_label("" if narrow else label)
            set_accessible_label(button, label)
        self._update_segment_hint()

    # -- refresh ------------------------------------------------------------

    def _refresh_cells(self):
        bindings = self.cfg.get("bindings") or {}
        for key, widgets in self._cards.items():
            self._refresh_card(key, widgets, bindings.get(key) or {})
        for key, widgets in self._rows.items():
            binding = bindings.get(key) or {}
            unassigned = binding.get("action", "none") == "none"
            notes = binding_notes(binding, key)
            subtitle = "Not assigned" if unassigned else binding_title(binding)
            widgets["root"].set_subtitle(
                f"{subtitle} • {notes}" if notes else subtitle)
            widgets["settings"].set_visible(not unassigned)
            self._toggle_class(
                widgets["root"], "gf-row-unassigned", unassigned)

    @staticmethod
    def _toggle_class(widget, name, enabled):
        if enabled:
            widget.add_css_class(name)
        else:
            widget.remove_css_class(name)

    def _refresh_card(self, key, widgets, binding):
        action = binding.get("action", "none")
        unassigned = action == "none"
        title = binding_title(binding)
        notes = binding_notes(binding, key)
        widgets["icon"].set_from_icon_name(
            "list-add-symbolic" if unassigned
            else ACTION_ICONS.get(action, "system-run-symbolic"))
        widgets["label"].set_text(title)
        widgets["notes"].set_text(notes)
        widgets["notes"].set_visible(bool(notes))
        widgets["settings"].set_visible(not unassigned)
        self._toggle_class(widgets["root"], "gf-card-unassigned", unassigned)

        gesture = sentence_case(gesture_key_label(key))
        state = "not assigned" if unassigned else title
        tip = "\n".join(
            part for part in (gesture, "" if unassigned else title, notes)
            if part)
        widgets["button"].set_tooltip_text(tip)
        set_accessible_label(widgets["button"], f"{gesture}: {state}")

    # -- choosing an action -------------------------------------------------

    def _apply_action_choice(self, key, action):
        existing = (self.cfg.get("bindings") or {}).get(key) or {}
        if action in DETAIL_ACTIONS:
            self._open_editor(key, provisional={**existing, "action": action})
            return
        if action == "none":
            self._save_binding(key, None)
            return
        binding = {"action": action}
        if not is_single_shot(key):
            binding.update(preserved_extras(existing, action))
        self._save_binding(key, binding)

    def _on_card_clicked(self, widget, key):
        self._open_action_popover(widget, key)

    def _on_card_settings_clicked(self, _btn, key):
        self._open_editor(key)

    def _open_action_popover(self, parent, key):
        popover = Gtk.Popover()
        popover.add_css_class("gf-action-popover")
        popover.set_has_arrow(False)
        current = ((self.cfg.get("bindings") or {}).get(key) or {}).get(
            "action", "none")

        listbox = Gtk.ListBox()
        listbox.add_css_class("gf-action-list")
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        headings = {}
        current_row = None
        for heading, actions in ACTION_GROUPS:
            for index, action_id in enumerate(actions):
                row = self._make_action_row(action_id, action_id == current)
                row.gf_action = action_id
                listbox.append(row)
                if index == 0:
                    headings[action_id] = heading
                if action_id == current:
                    current_row = row

        def set_heading(row, _before):
            heading = headings.get(row.gf_action)
            if heading and row.get_header() is None:
                label = Gtk.Label(label=heading, xalign=0)
                label.add_css_class("gf-action-heading")
                row.set_header(label)

        listbox.set_header_func(set_heading)
        listbox.connect(
            "row-activated",
            lambda _box, row: self._on_card_action_clicked(
                popover, key, row.gf_action))

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_max_content_height(400)
        scroll.set_propagate_natural_height(True)
        scroll.set_child(listbox)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.set_size_request(270, -1)
        box.append(scroll)
        if current != "none":
            box.append(self._make_popover_footer(popover, key))
        popover.set_child(box)
        popover.set_parent(parent)
        popover.connect("closed", self._on_action_popover_closed)
        self._action_popover = popover
        popover.popup()
        if current_row is not None:
            current_row.grab_focus()

    @staticmethod
    def _make_action_row(action_id, selected):
        content = Gtk.Box(spacing=12)
        content.append(Gtk.Image.new_from_icon_name(ACTION_ICONS[action_id]))
        text = Gtk.Label(label=ACTION_LABELS[action_id], xalign=0)
        text.set_hexpand(True)
        content.append(text)
        if selected:
            check = Gtk.Image.new_from_icon_name("object-select-symbolic")
            check.add_css_class("accent")
            content.append(check)
        row = Gtk.ListBoxRow()
        row.set_child(content)
        return row

    def _make_popover_footer(self, popover, key):
        footer = Gtk.Box(spacing=6, homogeneous=True)
        footer.add_css_class("gf-action-footer")
        for icon_name, label, callback in (
                ("media-playback-start-symbolic", "Test", self._test_gesture),
                ("emblem-system-symbolic", "Tune", self._open_editor)):
            button = icon_button(icon_name, label)
            button.add_css_class("flat")

            def clicked(_btn, callback=callback):
                popover.popdown()
                callback(key)

            button.connect("clicked", clicked)
            footer.append(button)
        return footer

    def _on_action_popover_closed(self, popover):
        if self._action_popover is popover:
            self._action_popover = None

        # Let the click that closed the popover finish before removing it.
        def remove():
            if popover.get_parent() is not None:
                popover.unparent()
            return False

        GLib.idle_add(remove)

    def _on_card_action_clicked(self, popover, key, action_id):
        popover.popdown()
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

    def _is_choosing_action(self):
        """True while a menu or dialog is open on top of the map."""
        return getattr(self, "_action_popover", None) is not None \
            or self.get_visible_dialog() is not None

    def _show_live_gesture(self, raw):
        self._clear_gesture_highlight()
        self._set_live_label(raw)
        key, _action = split_last_gesture(raw)
        if not key:
            return
        seg = gesture_segment(key)
        if (seg is not None and getattr(self, "view_stack", None) is not None
                and self.view_stack.get_visible_child_name() == "gestures"
                and self._current_segment != seg
                and not self._is_choosing_action()):
            self._set_segment(seg)
        self._highlighted = []
        for widgets, css_class in ((self._cards.get(key), "gf-card-active"),
                                   (self._rows.get(key), "gf-row-active")):
            if widgets is not None:
                widgets["root"].add_css_class(css_class)
                self._highlighted.append((widgets["root"], css_class))
        self._preview_gesture(key)
        self._gesture_highlight_id = GLib.timeout_add(
            HIGHLIGHT_MS, self._clear_gesture_highlight_timeout)

    def _set_live_label(self, raw):
        key = split_last_gesture(raw)[0] if raw else None
        if key:
            text = sentence_case(compact_gesture(raw))
            self._live_label.set_markup(
                f"Detected: <b>{GLib.markup_escape_text(text)}</b>")
        else:
            reachable = getattr(self, "_service_reachable", False)
            self._live_label.set_text(LIVE_HINT if reachable else LIVE_OFFLINE)
        self._last_gesture_key = key
        for button in (self._live_test_btn, self._live_settings_btn):
            button.set_visible(bool(key))
        self._toggle_class(self._live_banner, "gf-live-idle", not key)
        self._toggle_class(self._live_banner, "gf-live-detected", bool(key))

    def _on_live_test_clicked(self, _btn=None):
        if self._last_gesture_key:
            self._test_gesture(self._last_gesture_key)

    def _on_live_settings_clicked(self, _btn=None):
        if self._last_gesture_key:
            self._open_editor(self._last_gesture_key)

    def _clear_gesture_highlight_timeout(self):
        self._gesture_highlight_id = 0
        self._clear_gesture_highlight()
        return False

    def _clear_gesture_highlight(self):
        source_id = getattr(self, "_gesture_highlight_id", 0)
        if source_id:
            GLib.source_remove(source_id)
            self._gesture_highlight_id = 0
        for widget, css_class in getattr(self, "_highlighted", []):
            widget.remove_css_class(css_class)
        self._highlighted = []

    # -- saving -------------------------------------------------------------

    def _save_binding(self, key, binding):
        cfg = copy.deepcopy(self.cfg)
        bindings = cfg.setdefault("bindings", {})
        gesture = sentence_case(gesture_key_label(key))
        if not binding or binding.get("action") in (None, "none"):
            bindings.pop(key, None)
            message = f"{gesture} cleared"
        else:
            bindings[key] = binding
            message = f"{gesture} → {binding_title(binding)}"
        return self._commit_config(cfg, message)

    def _open_editor(self, key, provisional=None):
        saved = (self.cfg.get("bindings") or {}).get(key)
        current = provisional or saved or {"action": "none"}
        ActionEditor(
            self, key, current,
            lambda binding: self._save_binding(key, binding)).present(self)

    def _on_reverse(self):
        seg = self._current_segment
        cfg = copy.deepcopy(self.cfg)
        cfg["bindings"] = reversed_bindings(cfg.get("bindings") or {}, seg)
        if cfg["bindings"] == self.cfg.get("bindings"):
            self._toast("Nothing to reverse here")
            return
        what = "Corners swapped left to right" if seg == "corners" \
            else f"{seg}-finger directions reversed"
        self._commit_config(cfg, what)

    # -- testing ------------------------------------------------------------

    def _test_gesture(self, key):
        binding = (self.cfg.get("bindings") or {}).get(key) or {}
        action = binding.get("action", "none")
        if action in ("window_close", "command"):
            self._confirm_side_effect_test(key, action, binding)
            return
        self._perform_test_gesture(key)

    def _perform_test_gesture(self, key):
        gesture = gesture_key_label(key)

        def finished(result, reason):
            if result is True:
                self._toast(f"Tested {gesture}")
            elif result is False:
                self._toast(
                    f"Could not test {gesture}. Check that it is assigned, "
                    "gestures are on and your fingers are off the touchpad.")
            else:
                self._toast(f"Could not test {gesture}. {reason}")

        self._dbus_test_async(key, finished)

    def _confirm_side_effect_test(self, key, action, binding):
        if action == "window_close":
            detail = "This closes the focused window, which is GestureFlow."
        else:
            detail = f"This runs the command:\n{binding.get('command', '')}"
        dlg = Adw.AlertDialog(
            heading=f"Test {gesture_key_label(key)}?", body=detail)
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
