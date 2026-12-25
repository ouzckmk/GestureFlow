"""Action editor dialog (per-gesture binding + fine tuning)."""

import os
import shlex
import shutil

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from ..models import SHORTCUT_KEY_NAMES, parse_gesture_key, split_shortcut
from .common import (
    ACTION_LABELS,
    CONTINUOUS_ACTIONS,
    combo_row,
    gesture_key_label,
    is_single_shot,
    list_apps,
    preserved_extras,
    sentence_case,
    trigger_fields,
    trigger_mode,
)

INVALID_INDEX = 4294967295
UNITS_PER_MM = 32
XKB_KEYCODE_OFFSET = 8

# evdev key code -> shortcut key name. The daemon replays US QWERTY evdev
# positions, so capturing the physical key (not the character it types)
# makes a shortcut work the same on Turkish Q/F and other layouts.
EVDEV_KEY_NAMES = {
    12: "minus", 13: "equal", 14: "Backspace", 15: "Tab",
    26: "bracketleft", 27: "bracketright", 28: "Enter",
    39: "semicolon", 40: "apostrophe", 43: "backslash",
    51: "comma", 52: "period", 53: "slash", 57: "Space",
    87: "F11", 88: "F12", 96: "Enter",
    102: "Home", 103: "Up", 104: "PageUp", 105: "Left", 106: "Right",
    107: "End", 108: "Down", 109: "PageDown", 111: "Delete",
    113: "XF86AudioMute", 114: "XF86AudioLowerVolume",
    115: "XF86AudioRaiseVolume", 163: "XF86AudioNext",
    164: "XF86AudioPlay", 165: "XF86AudioPrev", 166: "XF86AudioStop",
}
EVDEV_KEY_NAMES.update({
    first + i: name
    for first, names in (
        (2, "1234567890"), (16, "QWERTYUIOP"), (30, "ASDFGHJKL"),
        (44, "ZXCVBNM"), (71, "789"), (75, "456"), (79, "123"), (82, "0"))
    for i, name in enumerate(names)})
EVDEV_KEY_NAMES.update({59 + i: f"F{i + 1}" for i in range(10)})

MODIFIER_NAMES = (
    (Gdk.ModifierType.SUPER_MASK, "Super"),
    (Gdk.ModifierType.CONTROL_MASK, "Ctrl"),
    (Gdk.ModifierType.ALT_MASK, "Alt"),
    (Gdk.ModifierType.SHIFT_MASK, "Shift"),
)

TRIGGER_MODES = ("once", "step", "continuous")
TRIGGER_LABELS = ("Once per swipe", "Step by step", "Continuously")
TRIGGER_HELP = {
    "once": "Runs one time. Lift your fingers to run it again.",
    "step": "Runs each time your fingers travel the step distance. "
            "Move back to step the other way.",
    "continuous": "Keeps running while your fingers move.",
}
CONTINUOUS_HELP = "Follows your fingers. Move back to reverse."


def captured_shortcut(keycode, state):
    """Shortcut text for a hardware key press, or None for unusable keys."""
    name = EVDEV_KEY_NAMES.get(keycode - XKB_KEYCODE_OFFSET)
    if name is None:
        return None
    return "+".join([text for mask, text in MODIFIER_NAMES if state & mask]
                    + [name])


def command_problem(command):
    """Why a command cannot run, or None. Mirrors how the daemon runs it."""
    if not command:
        return "Enter the command to run."
    try:
        parts = shlex.split(command)
    except ValueError:
        return "Check the quotation marks in the command."
    if not parts:
        return "Enter the command to run."
    program = parts[0]
    if "/" in program:
        found = os.path.isfile(program) and os.access(program, os.X_OK)
    else:
        found = shutil.which(program)
    if not found:
        return (f"Command not found: {program}. Check the spelling or use "
                "its full path. Shell features such as ~, | and && need "
                "sh -c \"…\".")
    return None


def shortcut_problem(text):
    """Why a shortcut cannot be sent, or None."""
    tokens = split_shortcut(text)
    if not tokens:
        return "Record a shortcut or type one, such as Super+T."
    for token in tokens:
        if token.lower() not in SHORTCUT_KEY_NAMES:
            return (f"“{token}” is not a known key. "
                    "Examples: Super+T, Ctrl+Alt+Left, F5.")
    return None


def _spin_row(title, subtitle, value, lower, upper, step, digits=0):
    row = Adw.SpinRow(
        title=title, subtitle=subtitle, digits=digits,
        adjustment=Gtk.Adjustment(
            value=value, lower=lower, upper=upper,
            step_increment=step, page_increment=step))
    return row


class ActionEditor(Adw.Dialog):
    """Edits one gesture and hands the new binding to ``on_save``.

    Only fields that affect the selected action and gesture are shown.
    A value that cannot work is explained inline and disables Save.
    """

    __gtype_name__ = "GestureFlowActionEditor"

    def __init__(self, parent, key, current, on_save):
        super().__init__(title=sentence_case(gesture_key_label(key)))
        self.set_content_width(480)
        # Taps have no repeat settings, so their dialog is short.
        self.set_content_height(300 if is_single_shot(key) else 480)
        self._key = key
        self._on_save_binding = on_save
        self._action_ids = list(ACTION_LABELS)
        self._orig_binding = dict(current)
        # A new action keeps its details but starts from its own defaults.
        self._tuned_action = None

        header = Adw.HeaderBar()
        header.set_show_start_title_buttons(False)
        header.set_show_end_title_buttons(False)
        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel_btn)
        self._ok_btn = Gtk.Button(label="Save")
        self._ok_btn.add_css_class("suggested-action")
        self._ok_btn.connect("clicked", self._on_save)
        header.pack_end(self._ok_btn)

        self._warn = Adw.Banner()
        page = Adw.PreferencesPage()
        page.add(self._build_action_group(current))
        self._behavior = self._build_behavior_group()
        page.add(self._behavior)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.add_top_bar(self._warn)
        toolbar.set_content(page)
        self.set_child(toolbar)
        self.set_default_widget(self._ok_btn)

        self._on_action_changed()
        parent._dbus_status_async(self._on_daemon_status)

    def _build_action_group(self, current):
        group = Adw.PreferencesGroup()
        action = current.get("action", "none")
        self.combo = combo_row(
            "Action", list(ACTION_LABELS.values()),
            self._action_ids.index(action) if action in self._action_ids else 0)
        self.combo.connect(
            "notify::selected", lambda *_args: self._on_action_changed())
        group.add(self.combo)

        self.app_id = current.get("app_id") or None
        self.app_name = current.get("app_name") or ""
        if self.app_id and not self.app_name:
            self.app_name = next(
                (name for name, app_id, _icon in list_apps()
                 if app_id == self.app_id), "")
        self.app_row = Adw.ActionRow(title="App", activatable=True)
        self.app_row.set_use_markup(False)
        self.app_row.set_subtitle(
            self.app_name or self.app_id or "None chosen")
        self.app_row.add_suffix(
            Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self.app_row.connect("activated", self._pick_app)
        group.add(self.app_row)

        self.sc_entry = Adw.EntryRow(title="Shortcut")
        self.sc_entry.set_text(current.get("shortcut", ""))
        self.sc_entry.set_tooltip_text(
            "Typed letters and punctuation mean US QWERTY evdev positions. "
            "Record finds the right key on any keyboard layout.")
        self.sc_entry.connect("changed", lambda *_args: self._validate())
        self.sc_entry.connect("entry-activated", self._on_save)
        record_btn = Gtk.Button(label="Record")
        record_btn.set_valign(Gtk.Align.CENTER)
        record_btn.connect("clicked", self._capture)
        self.sc_entry.add_suffix(record_btn)
        group.add(self.sc_entry)

        self.cmd_entry = Adw.EntryRow(title="Command")
        self.cmd_entry.set_text(current.get("command", ""))
        self.cmd_entry.set_tooltip_text("For example: playerctl play-pause")
        self.cmd_entry.connect("changed", lambda *_args: self._validate())
        self.cmd_entry.connect("entry-activated", self._on_save)
        group.add(self.cmd_entry)

        self.ws_spin = _spin_row(
            "Workspace number", "", current.get("workspace", 1), 1, 9, 1)
        group.add(self.ws_spin)

        self._error = Gtk.Label(xalign=0, wrap=True)
        self._error.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._error.add_css_class("error")
        self._error.add_css_class("caption")
        self._error.set_margin_top(8)
        self._error.set_margin_start(12)
        self._error.set_margin_end(12)
        group.add(self._error)

        self._field_rows = {
            "command": self.cmd_entry,
            "shortcut": self.sc_entry,
            "launch": self.app_row,
            "workspace_goto": self.ws_spin,
        }
        return group

    def _build_behavior_group(self):
        kind = (parse_gesture_key(self._key) or ("swipe",))[0]
        group = Adw.PreferencesGroup(title=f"While you {kind}")
        self.mode_combo = combo_row(
            "Run the action",
            [label.replace("swipe", kind) for label in TRIGGER_LABELS])
        self.mode_combo.connect(
            "notify::selected", lambda *_args: self._update_behavior())
        group.add(self.mode_combo)

        self.step_spin = _spin_row(
            "Step distance", "Shorter steps react sooner", 240, 30, 1000, 10)
        self.step_spin.connect(
            "notify::value", lambda *_args: self._update_step_subtitle())
        group.add(self.step_spin)

        self.gain_spin = _spin_row(
            "Speed", "How much each finger movement changes the value",
            1.0, 0.25, 3.0, 0.25, digits=2)
        group.add(self.gain_spin)

        self.rep_spin = _spin_row(
            "Minimum time between runs", "In milliseconds. 0 means no limit",
            0, 0, 5000, 10)
        group.add(self.rep_spin)
        return group

    # -- state ----------------------------------------------------------------

    def _selected_action(self):
        idx = self.combo.get_selected()
        if idx == INVALID_INDEX or idx >= len(self._action_ids):
            return "none"
        return self._action_ids[idx]

    def _selected_mode(self):
        idx = self.mode_combo.get_selected()
        return TRIGGER_MODES[idx] if idx < len(TRIGGER_MODES) else "once"

    def _on_daemon_status(self, ok, _reason):
        self._warn.set_title(
            "The service is not running. Changes are saved and apply when "
            "it starts.")
        self._warn.set_revealed(not ok)

    def _on_action_changed(self):
        action = self._selected_action()
        for act, row in self._field_rows.items():
            row.set_visible(act == action)
        if action != self._tuned_action:
            # Shared rule with the quick menu: a different action starts from
            # its own defaults and the original action gets its saved tuning
            # back, so e.g. volume_up's repeat never leaks into window_close.
            self._tuned_action = action
            extras = preserved_extras(self._orig_binding, action)
            mode = trigger_mode({"action": action, **extras})
            self.mode_combo.set_selected(TRIGGER_MODES.index(mode))
            self.step_spin.set_value(extras.get("step_px", 240))
            self.gain_spin.set_value(extras.get("gain", 1.0))
            self.rep_spin.set_value(extras.get("repeat_ms", 0))
        self._behavior.set_visible(
            action != "none" and not is_single_shot(self._key))
        self._update_behavior()
        self._validate()

    def _update_behavior(self):
        mode = self._selected_mode()
        continuous = self._selected_action() in CONTINUOUS_ACTIONS
        self.mode_combo.set_subtitle(
            CONTINUOUS_HELP if continuous and mode == "continuous"
            else TRIGGER_HELP[mode])
        self.step_spin.set_visible(mode == "step")
        self.gain_spin.set_visible(continuous)
        self.rep_spin.set_visible(mode != "once")
        self._update_step_subtitle()

    def _update_step_subtitle(self):
        millimetres = self.step_spin.get_value() / UNITS_PER_MM
        self.step_spin.set_subtitle(
            f"About {millimetres:.0f} mm of finger travel")

    def _validate(self):
        action = self._selected_action()
        reason = None
        if action == "command":
            reason = command_problem(self.cmd_entry.get_text().strip())
        elif action == "shortcut":
            reason = shortcut_problem(self.sc_entry.get_text().strip())
        elif action == "launch" and not self.app_id:
            reason = "Choose the app to open."
        self._error.set_text(reason or "")
        self._error.set_visible(reason is not None)
        self._ok_btn.set_sensitive(reason is None)
        return reason is None

    def _on_save(self, *_args):
        if self._validate():
            self._on_save_binding(self.result_binding())
            self.close()

    def result_binding(self):
        action = self._selected_action()
        binding = {"action": action}
        if action == "command":
            binding["command"] = self.cmd_entry.get_text().strip()
        elif action == "shortcut":
            binding["shortcut"] = self.sc_entry.get_text().strip()
        elif action == "launch":
            binding["app_id"] = self.app_id
            if self.app_name:
                binding["app_name"] = self.app_name
        elif action == "workspace_goto":
            binding["workspace"] = int(self.ws_spin.get_value())
        if action == "none" or is_single_shot(self._key):
            return binding
        mode = self._selected_mode()
        binding.update(trigger_fields(
            action, mode, self.step_spin.get_value()))
        if action in CONTINUOUS_ACTIONS:
            gain = round(self.gain_spin.get_value(), 2)
            if gain != 1.0:
                binding["gain"] = gain
        repeat_ms = int(self.rep_spin.get_value())
        if repeat_ms > 0 and mode != "once":
            binding["repeat_ms"] = repeat_ms
        return binding

    # -- shortcut recording ---------------------------------------------------

    def _capture(self, _btn):
        dlg = Adw.Dialog(title="Record Shortcut")
        dlg.set_content_width(360)
        dlg.set_content_height(300)
        status = Adw.StatusPage(
            icon_name="input-keyboard-symbolic",
            title="Press the keys",
            description="For example Super+T. Esc cancels.")
        status.add_css_class("compact")
        status.set_focusable(True)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        toolbar.set_content(status)
        dlg.set_child(toolbar)
        dlg.set_focus(status)

        # Ask the desktop to let combinations it normally handles itself
        # (Super+…, Alt+Tab) reach this window while recording.
        surface = self.get_native().get_surface()
        inhibit = isinstance(surface, Gdk.Toplevel)

        def on_key(_controller, keyval, keycode, state):
            if keyval == Gdk.KEY_Escape:
                dlg.close()
                return True
            text = captured_shortcut(keycode, state)
            if text is not None:
                self.sc_entry.set_text(text)
                self._ok_btn.grab_focus()
                dlg.close()
            return True

        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", on_key)
        dlg.add_controller(controller)
        if inhibit:
            surface.inhibit_system_shortcuts(None)
            dlg.connect(
                "closed", lambda _d: surface.restore_system_shortcuts())
        dlg.present(self)

    # -- app picker -------------------------------------------------------

    def _select_app(self, app_id, app_name):
        self.app_id = app_id
        self.app_name = app_name or app_id
        self.app_row.set_subtitle(self.app_name)
        self._validate()

    def _pick_app(self, _row):
        dlg = Adw.Dialog(title="Choose App")
        dlg.set_content_width(420)
        dlg.set_content_height(520)

        search = Gtk.SearchEntry(placeholder_text="Search apps")
        search.set_hexpand(True)
        listbox = Gtk.ListBox()
        listbox.add_css_class("boxed-list")
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        listbox.set_valign(Gtk.Align.START)
        for name, app_id, icon in list_apps():
            row = Adw.ActionRow(activatable=True)
            row.set_use_markup(False)
            row.set_title(name)
            image = Gtk.Image(pixel_size=32)
            if icon is not None:
                image.set_from_gicon(icon)
            else:
                image.set_from_icon_name("application-x-executable-symbolic")
            row.add_prefix(image)
            row.gf_app = (app_id, name)
            listbox.append(row)

        def matches(row):
            query = search.get_text().strip().lower()
            return any(query in part.lower() for part in row.gf_app)

        def choose(row):
            self._select_app(*row.gf_app)
            dlg.close()

        def choose_first(_entry):
            row = listbox.get_first_child()
            while row is not None:
                if isinstance(row, Gtk.ListBoxRow) and row.get_child_visible():
                    choose(row)
                    return
                row = row.get_next_sibling()

        listbox.set_filter_func(matches)
        listbox.connect("row-activated", lambda _box, row: choose(row))

        clamp = Adw.Clamp(maximum_size=500, child=listbox)
        clamp.set_margin_top(6)
        clamp.set_margin_bottom(18)
        clamp.set_margin_start(12)
        clamp.set_margin_end(12)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(clamp)
        empty = Adw.StatusPage(
            icon_name="system-search-symbolic", title="No Apps Found")
        empty.add_css_class("compact")
        stack = Gtk.Stack()
        stack.add_named(scroll, "list")
        stack.add_named(empty, "empty")

        def filter_apps(_entry=None):
            listbox.invalidate_filter()
            row = listbox.get_first_child()
            found = False
            while row is not None and not found:
                found = isinstance(row, Gtk.ListBoxRow) and matches(row)
                row = row.get_next_sibling()
            stack.set_visible_child_name("list" if found else "empty")

        search.connect("search-changed", filter_apps)
        search.connect("activate", choose_first)
        search.connect("stop-search", lambda _entry: dlg.close())

        search_box = Gtk.Box()
        search_box.set_margin_start(12)
        search_box.set_margin_end(12)
        search_box.set_margin_bottom(6)
        search_box.append(search)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        toolbar.add_top_bar(search_box)
        toolbar.set_content(stack)
        dlg.set_child(toolbar)
        filter_apps()
        dlg.present(self)
        GLib.idle_add(lambda: (search.grab_focus(), False)[1])
