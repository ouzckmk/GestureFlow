"""Import tests for the GTK4/Libadwaita GUI (skipped when unavailable)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("Gio", "2.0")
    from gi.repository import Gtk
except Exception:  # noqa: BLE001
    Gtk = None


class Gtk4SourceRegressionTest(unittest.TestCase):
    """Source-level GTK4 regression tests (no display server required)."""

    def _read(self, relpath):
        root = os.path.join(os.path.dirname(__file__), "..")
        with open(os.path.join(root, relpath), encoding="utf-8") as f:
            return f.read()

    def test_file_chooser_uses_accept_and_gfile_with_held_reference(self):
        src = self._read("gestureflow/gui/window.py")
        self.assertIn("Gtk.ResponseType.ACCEPT", src)
        self.assertIn("dialog.get_file()", src)
        self.assertIn("gfile.get_path() if gfile else None", src)
        self.assertIn("self._file_dialog = dlg", src)
        self.assertIn("self._file_dialog = None", src)
        self.assertNotIn("Gtk.ResponseType.OK", src)
        self.assertNotIn("get_filename", src)

    def test_single_instance_activation_reuses_window(self):
        src = self._read("gestureflow/gui/app.py")
        self.assertIn("self.props.active_window", src)

    def test_capture_window_held_and_prompt_in_content(self):
        src = self._read("gestureflow/gui/editor.py")
        self.assertIn("self._capture_window = dlg", src)
        self.assertIn("self._capture_window = None", src)
        self.assertIn("Capture Shortcut", src)
        self.assertIn("toolbar.set_content(prompt)", src)
        self.assertNotIn("lst.show()", src)

    def test_shortcut_editor_documents_keyboard_layout_mapping(self):
        editor = self._read("gestureflow/gui/editor.py")
        readme = self._read("README.md")

        self.assertIn("US QWERTY evdev positions", editor)
        self.assertIn("US QWERTY physical", readme)
        self.assertIn("active XKB keyboard layout", readme)

    def test_dbus_and_service_diagnostics_are_dispatched_off_gui_thread(self):
        common = self._read("gestureflow/gui/common.py")
        window = self._read("gestureflow/gui/window.py")
        service = self._read("gestureflow/gui/tabs_service.py")
        editor = self._read("gestureflow/gui/editor.py")
        gestures = self._read("gestureflow/gui/tabs_gestures.py")
        settings = self._read("gestureflow/gui/tabs_settings.py")

        self.assertIn("threading.Thread", common)
        self.assertIn("GLib.idle_add", common)
        self.assertIn("_dbus_call_bool_async", window)
        self.assertIn("_dbus_test_async", window)
        self.assertIn("run_in_background(self._fetch_service_status", service)
        self.assertIn("self._dispatch_background_pair(check_status", window)
        self.assertIn("self._dispatch_background_pair(call", window)
        self.assertIn("_check_daemon_async", editor)
        for source in (gestures, settings, editor):
            self.assertNotIn("_service_reason()", source)

    def test_readme_test_command_includes_systemd_unit_regressions(self):
        readme = self._read("README.md")

        self.assertIn("tests.test_config_models tests.test_gui_imports tests.test_systemd_units", readme)

    def test_header_bar_has_no_enabled_label_and_no_custom_css(self):
        window_src = self._read("gestureflow/gui/window.py")
        self.assertNotIn('label="Enabled"', window_src)
        self.assertIn('set_tooltip_text("Enable or disable gestures")', window_src)
        gui_dir = os.path.join(os.path.dirname(__file__), "..", "gestureflow", "gui")
        for name in os.listdir(gui_dir):
            if name.endswith(".py"):
                with open(os.path.join(gui_dir, name), encoding="utf-8") as f:
                    self.assertNotIn("CssProvider", f.read(), name)

    def test_health_banner_and_grab_switch_wiring(self):
        window_src = self._read("gestureflow/gui/window.py")
        self.assertIn("Adw.Banner", window_src)
        self.assertIn("set_revealed(False)", window_src)
        self.assertIn('grp.getgrnam("input")', window_src)
        self.assertIn("/dev/uinput", window_src)
        self.assertIn("Copy Command", window_src)
        self.assertIn("Start Service", window_src)
        self.assertIn("usermod -aG input", window_src)
        self.assertIn("get_clipboard().set(", window_src)
        self.assertNotIn(".set_text(", window_src)
        self.assertIn("Gio.Subprocess.new", window_src)

        settings_src = self._read("gestureflow/gui/tabs_settings.py")
        self.assertIn("Exclusive Touchpad Grab", settings_src)
        self.assertIn('device["grab"]', settings_src)
        self.assertIn("Adw.SwitchRow", settings_src)

        service_src = self._read("gestureflow/gui/tabs_service.py")
        self.assertIn("Last Gesture", service_src)
        self.assertIn("last_gesture", service_src)

        self.assertIn("_udev_fix_command", window_src)
        self.assertIn("_packaged_udev_rule", window_src)

        gestures_src = self._read("gestureflow/gui/tabs_gestures.py")
        self.assertIn("Adw.AlertDialog", gestures_src)
        self.assertIn('heading="Run test gesture?"', gestures_src)
        self.assertNotIn('title="Run test gesture?"', gestures_src)
        self.assertIn("Run Test", gestures_src)
        self.assertIn("result is False", gestures_src)
        self.assertIn("preserved_extras", gestures_src)

    def test_ci_runs_gui_imports_with_system_gtk_runtime(self):
        workflow = self._read(".github/workflows/ci.yml")

        self.assertIn(
            "sudo apt-get install -y python3-gi gir1.2-gtk-4.0 gir1.2-adw-1",
            workflow,
        )
        self.assertIn("/usr/bin/python3 -c \"import gi;", workflow)
        self.assertIn("/usr/bin/python3 -m unittest tests.test_gui_imports", workflow)

    def test_live_gesture_feedback_and_fast_polling_wiring(self):
        window_src = self._read("gestureflow/gui/window.py")
        service_src = self._read("gestureflow/gui/tabs_service.py")
        gestures_src = self._read("gestureflow/gui/tabs_gestures.py")

        self.assertIn("LIVE_POLL_MS", window_src)
        self.assertIn("_poll_live_gesture", window_src)
        self.assertIn("_live_poll_cb", window_src)
        self.assertIn("_fetch_live_status", window_src)
        self.assertIn("_handle_live_gesture_status", service_src)
        self.assertIn("_handle_live_gesture_status", gestures_src)
        self.assertIn("Last gesture:", gestures_src)
        self.assertIn("set_opacity(0.55", gestures_src)
        for icon in ("go-previous-symbolic", "go-next-symbolic", "go-up-symbolic",
                     "go-down-symbolic", "zoom-in-symbolic", "zoom-out-symbolic"):
            self.assertIn(icon, gestures_src)

    def test_detection_advanced_collapsible_and_service_actions(self):
        settings_src = self._read("gestureflow/gui/tabs_settings.py")
        service_src = self._read("gestureflow/gui/tabs_service.py")

        self.assertIn("Adw.ExpanderRow", settings_src)
        self.assertIn('title="Advanced"', settings_src)
        self.assertIn("_refresh_advanced", settings_src)

        self.assertIn("Adw.ExpanderRow", service_src)
        self.assertIn('"Running"', service_src)
        self.assertIn('"Problem"', service_src)
        self.assertIn('label="Restart"', service_src)
        self.assertIn('label="Copy Logs"', service_src)
        self.assertIn('"systemctl", "--user", "restart"', service_src)
        self.assertIn('"journalctl", "--user", "-u"', service_src)
        self.assertIn("run_in_background(restart", service_src)
        self.assertIn("run_in_background(read_logs", service_src)
        self.assertIn("get_clipboard().set(text)", service_src)


@unittest.skipUnless(Gtk is not None, "GTK4/Adw/pygobject unavailable")
class GuiImportTest(unittest.TestCase):
    def test_background_service_work_returns_on_main_thread(self):
        import threading

        from gi.repository import GLib

        from gestureflow.gui.common import run_in_background

        main_thread = threading.get_ident()
        result = {}
        loop = GLib.MainLoop()
        timed_out = []

        def finished(worker_thread):
            result["worker_thread"] = worker_thread
            result["callback_thread"] = threading.get_ident()
            loop.quit()
            return GLib.SOURCE_REMOVE

        def timeout():
            timed_out.append(True)
            loop.quit()
            return GLib.SOURCE_REMOVE

        timeout_id = GLib.timeout_add(2000, timeout)
        run_in_background(threading.get_ident, finished)
        loop.run()
        if not timed_out:
            GLib.source_remove(timeout_id)

        self.assertFalse(timed_out, "background callback did not arrive")
        self.assertNotEqual(result["worker_thread"], main_thread)
        self.assertEqual(result["callback_thread"], main_thread)

    def test_gui_modules_import_without_legacy_daemon(self):
        from gestureflow import gui
        from gestureflow.gui import common, editor, window
        from gestureflow.models import ACTION_TYPES, SHORTCUT_KEY_NAMES

        self.assertTrue(hasattr(gui, "MainWindow"))
        self.assertTrue(hasattr(editor, "ActionEditor"))
        self.assertTrue(hasattr(window, "MainWindow"))
        self.assertEqual(set(common.ACTION_LABELS), set(ACTION_TYPES))
        self.assertIn("super", SHORTCUT_KEY_NAMES)

    def test_gui_modules_resolve_required_names(self):
        from gi.repository import Gio as GioRepo

        from gestureflow.gui import common, editor, tabs_service, tabs_settings

        self.assertIs(tabs_service.Gio, GioRepo)
        self.assertTrue(callable(common.run_in_background))
        self.assertTrue(hasattr(tabs_settings, "SettingsMixin"))
        self.assertIs(editor.os, os)

    def test_compact_gesture_helpers(self):
        from gestureflow.gui.common import (
            compact_gesture,
            gesture_key_label,
            gesture_segment,
            split_last_gesture,
        )

        self.assertEqual(split_last_gesture(None), (None, None))
        self.assertEqual(
            split_last_gesture("swipe_4_right -> volume_up"),
            ("swipe_4_right", "volume_up"))
        self.assertEqual(gesture_key_label("swipe_4_right"), "4F Right")
        self.assertEqual(gesture_key_label("pinch_3_in"), "3F Pinch In")
        self.assertEqual(gesture_key_label("tap_2"), "2F Tap")
        self.assertEqual(
            gesture_key_label("cornerdbl_top_left"),
            "Corner Double-Tap Top-Left")
        self.assertEqual(gesture_segment("swipe_4_right"), 4)
        self.assertEqual(gesture_segment("pinch_3_in"), 3)
        self.assertEqual(gesture_segment("tap_5"), 5)
        self.assertEqual(gesture_segment("cornerdbl_top_left"), "corners")
        self.assertIsNone(gesture_segment("bogus"))
        self.assertEqual(
            compact_gesture("swipe_4_right -> volume_up"),
            "4F Right → Volume Up")
        self.assertEqual(
            compact_gesture("tap_2 -> none"), "2F Tap → Unassigned")
        self.assertEqual(compact_gesture(None), "-")

    def test_binding_notes_show_only_non_default_tuning(self):
        from gestureflow.gui.tabs_gestures import binding_notes

        self.assertEqual(binding_notes({"action": "volume_up", "repeat": True}), "")
        self.assertEqual(binding_notes({"action": "window_close"}), "")
        self.assertEqual(
            binding_notes({"action": "window_close", "repeat": True}),
            "Repeat")
        self.assertEqual(
            binding_notes({"action": "volume_up", "repeat": True, "gain": 2.0}),
            "gain 2.0×")
        self.assertEqual(
            binding_notes({"action": "volume_up", "repeat": False}),
            "Repeat off")
        self.assertEqual(
            binding_notes({"action": "app_next", "repeat": True,
                           "step_mode": "step", "step_px": 260}),
            "")
        self.assertEqual(
            binding_notes({"action": "app_next", "repeat": True,
                           "step_mode": "once"}),
            "Once")
        self.assertEqual(
            binding_notes({"action": "command", "command": "notify-send hi"}),
            "notify-send hi")
        self.assertEqual(
            binding_notes({"action": "volume_up", "repeat": True,
                           "repeat_ms": 80, "step_mode": "step", "step_px": 240}),
            "repeat 80 ms • Step 240")

    def test_live_gesture_status_highlights_and_detects_repeats(self):
        from gestureflow.gui.tabs_gestures import GesturesMixin

        class FakeLabel:
            def __init__(self):
                self.text = ""
                self.classes = set()

            def set_text(self, text):
                self.text = text

            def add_css_class(self, name):
                self.classes.add(name)

            def remove_css_class(self, name):
                self.classes.discard(name)

        class FakeRow:
            def __init__(self):
                self.classes = set()

            def add_css_class(self, name):
                self.classes.add(name)

            def remove_css_class(self, name):
                self.classes.discard(name)

        class FakeMark:
            def __init__(self):
                self.visible = False

            def set_visible(self, visible):
                self.visible = visible

        win = GesturesMixin.__new__(GesturesMixin)
        win._live_label = FakeLabel()
        row = FakeRow()
        mark = FakeMark()
        win._row_combos = {"swipe_4_right": row}
        win._row_marks = {"swipe_4_right": mark}

        win._handle_live_gesture_status(
            {"last_gesture": "swipe_4_right -> volume_up", "dispatched": 1})
        self.assertEqual(
            win._live_label.text, "Last gesture: 4F Right → Volume Up")
        self.assertNotIn("accent", win._live_label.classes)
        self.assertNotIn("accent", row.classes)
        self.assertFalse(mark.visible)

        # Same gesture again: dispatched changed, so highlight again.
        win._handle_live_gesture_status(
            {"last_gesture": "swipe_4_right -> volume_up", "dispatched": 2})
        self.assertIn("accent", win._live_label.classes)
        self.assertIn("accent", row.classes)
        self.assertTrue(mark.visible)
        timer_id = win._gesture_highlight_id
        self.assertTrue(timer_id)

        # Repeated status with no change must not schedule another timer.
        win._handle_live_gesture_status(
            {"last_gesture": "swipe_4_right -> volume_up", "dispatched": 2})
        self.assertEqual(win._gesture_highlight_id, timer_id)
        self.assertIn("accent", row.classes)

        # Service loss clears the highlight, label and pending timeout.
        win._handle_live_gesture_status(
            {"last_gesture": None, "dispatched": None})
        self.assertEqual(win._live_label.text, "Last gesture: —")
        self.assertNotIn("accent", row.classes)
        self.assertFalse(mark.visible)
        self.assertFalse(win._gesture_highlight_id)

    def test_detection_advanced_helpers(self):
        from gestureflow.gui.common import PRESETS
        from gestureflow.gui.tabs_settings import _format_threshold, preset_subtitle

        self.assertEqual(
            preset_subtitle(PRESETS["normal"]), PRESETS["normal"]["desc"])
        self.assertNotIn("threshold", preset_subtitle(PRESETS["normal"]))
        self.assertEqual(_format_threshold(95, "px"), "95 px")
        self.assertEqual(_format_threshold(8, "ms"), "8 ms")
        self.assertEqual(_format_threshold(0.06, ""), "0.06")
        self.assertEqual(_format_threshold(None, "px"), "-")

    def test_human_gesture_format(self):
        from gestureflow.gui.tabs_service import _human_gesture

        self.assertEqual(_human_gesture(None), "-")
        self.assertEqual(_human_gesture(""), "-")
        self.assertEqual(
            _human_gesture("swipe_4_right -> volume_up"),
            "4F Swipe Right → Volume Up")
        self.assertEqual(
            _human_gesture("pinch_3_in -> brightness_down"),
            "3F Pinch In → Brightness Down")
        self.assertEqual(
            _human_gesture("tap_2 -> none"), "2F Tap → — None —")
        self.assertEqual(
            _human_gesture("cornerdbl_top_left -> window_close"),
            "Corner Double-Tap Top-Left → Close Window")

    def test_udev_fix_command_installs_rule_and_restarts_service(self):
        from gestureflow.gui.window import _packaged_udev_rule, _udev_fix_command

        rule = _packaged_udev_rule()
        self.assertIsNotNone(rule)
        self.assertTrue(rule.endswith("99-gestureflow.rules"))
        cmd = _udev_fix_command(rule)
        self.assertIn("sudo install -m 644", cmd)
        self.assertIn("/etc/udev/rules.d/99-gestureflow.rules", cmd)
        self.assertIn("/etc/modules-load.d/gestureflow.conf", cmd)
        self.assertIn("udevadm control --reload-rules", cmd)
        self.assertIn("modprobe uinput", cmd)
        self.assertIn("udevadm trigger", cmd)
        self.assertIn("systemctl --user restart gestureflow.service", cmd)

        spaced = _udev_fix_command("/tmp/rule with space")
        self.assertIn("'/tmp/rule with space'", spaced)
        fallback = _udev_fix_command(None)
        self.assertNotIn("install -m 644", fallback)
        self.assertIn("/etc/modules-load.d/gestureflow.conf", fallback)
        self.assertIn("udevadm control --reload-rules", fallback)

    def test_import_plan_summary_and_confirmation(self):
        from gestureflow.gui.window import _import_plan

        current = {"bindings": {
            "tap_2": {"action": "none"},
            "tap_3": {"action": "command", "command": "old-cmd"}}}
        new = {"bindings": {
            "tap_3": {"action": "command", "command": "rm -rf /tmp/x"},
            "tap_4": {"action": "mute"}}}
        needs, summary = _import_plan(current, new)
        self.assertTrue(needs)
        self.assertIn("Remove 1 binding(s): tap_2", summary)
        self.assertIn("Add 1 binding(s): tap_4", summary)
        self.assertIn("Change 1 binding(s): tap_3", summary)
        self.assertIn("rm -rf /tmp/x", summary)

        plain = {"bindings": {"tap_2": {"action": "none"}}}
        needs, summary = _import_plan(plain, plain)
        self.assertFalse(needs)
        self.assertEqual(summary, "No binding changes.")

    def test_preserved_extras_rules(self):
        from gestureflow.gui.common import preserved_extras

        old = {"action": "volume_up", "repeat": True, "gain": 2.0,
               "repeat_ms": 80, "step_mode": "step", "step_px": 260}
        # Same action: preferences preserved.
        same = preserved_extras(old, "volume_up")
        self.assertEqual(same["gain"], 2.0)
        self.assertEqual(same["repeat_ms"], 80)
        self.assertEqual(same["step_mode"], "step")
        self.assertEqual(same["step_px"], 260)
        # Changed to a discrete action: clean one-shot, nothing carried.
        self.assertEqual(preserved_extras(old, "window_close"), {})
        # Changed to another continuous action: repeat only, no gain/step.
        self.assertEqual(
            preserved_extras(old, "brightness_down"), {"repeat": True})

    def test_quick_combo_change_to_window_close_is_one_shot(self):
        from gestureflow.gui.tabs_gestures import ACTION_KEYS, GesturesMixin

        win = GesturesMixin.__new__(GesturesMixin)
        win.cfg = {"bindings": {"swipe_4_right": {
            "action": "volume_up", "repeat": True, "gain": 2.0,
            "repeat_ms": 80, "step_mode": "step", "step_px": 260}}}
        win._save = lambda _callback=None: True
        win._refresh_cells = lambda: None
        win._set_selected_key = lambda _key: None
        win._toast = lambda _msg: None

        class FakeRow:
            def __init__(self, action):
                self._idx = ACTION_KEYS.index(action)

            def get_selected(self):
                return self._idx

        win._on_row_combo_changed(
            FakeRow("window_close"), None, "swipe_4_right")
        self.assertEqual(
            win.cfg["bindings"]["swipe_4_right"], {"action": "window_close"})

        win.cfg["bindings"]["swipe_4_right"] = {
            "action": "volume_up", "repeat": True, "gain": 2.0}
        win._on_row_combo_changed(
            FakeRow("volume_down"), None, "swipe_4_right")
        self.assertEqual(
            win.cfg["bindings"]["swipe_4_right"],
            {"action": "volume_down", "repeat": True})

    def test_editor_action_change_resets_fine_tuning(self):
        from gestureflow.gui.common import ACTION_LABELS
        from gestureflow.gui.editor import ActionEditor

        class FakeCombo:
            def __init__(self, action):
                self._idx = list(ACTION_LABELS).index(action)

            def get_selected(self):
                return self._idx

        class FakeWidget:
            def __init__(self, value=0.0):
                self.value = value
                self.active = bool(value)
                self.subtitle = ""

            def set_visible(self, _v):
                pass

            def set_subtitle(self, text):
                self.subtitle = text

            def set_sensitive(self, _v):
                pass

            def set_active(self, v):
                self.active = bool(v)

            def get_active(self):
                return self.active

            def set_value(self, v):
                self.value = float(v)

            def get_value(self):
                return self.value

            def set_selected(self, idx):
                self.value = idx

            def get_selected(self):
                return int(self.value)

            def get_text(self):
                return ""

        dlg = ActionEditor.__new__(ActionEditor)
        dlg._action_ids = list(ACTION_LABELS)
        dlg._mode_ids = ["continuous", "step", "once"]
        dlg._orig_action = "volume_up"
        dlg._orig_binding = {
            "action": "volume_up", "repeat": True, "gain": 2.0,
            "repeat_ms": 80, "step_mode": "step", "step_px": 260}
        dlg.combo = FakeCombo("window_close")
        dlg._field_rows = {}
        dlg._launch_hint = FakeWidget()
        dlg.repeat_switch = FakeWidget(1)
        dlg.gain_spin = FakeWidget(2.0)
        dlg.rep_spin = FakeWidget(80)
        dlg.step_spin = FakeWidget(260)
        dlg.mode_combo = FakeWidget(1)
        dlg._fine_tip_row = FakeWidget()
        dlg._error = FakeWidget()
        dlg._ok_btn = None
        dlg.cmd_entry = FakeWidget()
        dlg.sc_entry = FakeWidget()
        dlg.app_id = None

        dlg._on_action_changed(None)
        self.assertFalse(dlg.repeat_switch.get_active())
        self.assertEqual(dlg.gain_spin.get_value(), 1.0)
        self.assertEqual(dlg.rep_spin.get_value(), 0)
        self.assertEqual(dlg.mode_combo.get_selected(), 0)
        self.assertEqual(dlg.step_spin.get_value(), 240)

        # Returning to the original action restores its preferences.
        dlg.combo = FakeCombo("volume_up")
        dlg._on_action_changed(None)
        self.assertTrue(dlg.repeat_switch.get_active())
        self.assertEqual(dlg.gain_spin.get_value(), 2.0)
        self.assertEqual(dlg.rep_spin.get_value(), 80)
        self.assertEqual(dlg.mode_combo.get_selected(), 1)
        self.assertEqual(dlg.step_spin.get_value(), 260)

    def _editor_stub(self, action, command="", shortcut=""):
        from gestureflow.gui.common import ACTION_LABELS
        from gestureflow.gui.editor import ActionEditor

        class FakeCombo:
            def __init__(self, value):
                self._value = list(ACTION_LABELS).index(value)

            def get_selected(self):
                return self._value

        class FakeEntry:
            def __init__(self, text=""):
                self._text = text

            def get_text(self):
                return self._text

        class FakeToggle:
            def set_sensitive(self, _value):
                pass

            def get_active(self):
                return False

        class FakeRow:
            def __init__(self):
                self.subtitle = ""

            def set_subtitle(self, text):
                self.subtitle = text

            def set_visible(self, _value):
                pass

        dlg = ActionEditor.__new__(ActionEditor)
        dlg.combo = FakeCombo(action)
        dlg.cmd_entry = FakeEntry(command)
        dlg.sc_entry = FakeEntry(shortcut)
        dlg.rep_spin = FakeToggle()
        dlg.repeat_switch = FakeToggle()
        dlg._error = FakeRow()
        dlg._ok_btn = None
        return dlg

    def test_validate_command_with_slash_no_name_error(self):
        dlg = self._editor_stub("command", command="/bin/true")
        self.assertTrue(dlg._validate())

        missing = self._editor_stub("command", command="/nonexistent/gf-missing-bin")
        self.assertFalse(missing._validate())
        self.assertIn("Command not found", missing._error.subtitle)

    def test_validate_shortcuts_including_plus_minus_keys(self):
        for text in ("Super+T", "Ctrl+Shift+T", "Super+Shift+Left",
                     "Alt+Shift+Tab", "Ctrl+-", "Ctrl++", "Ctrl+minus",
                     "Ctrl+plus", "Ctrl-A", "Ctrl + -", "Ctrl + +",
                     "Ctrl + Shift + Left"):
            dlg = self._editor_stub("shortcut", shortcut=text)
            self.assertTrue(dlg._validate(), text)

        bad = self._editor_stub("shortcut", shortcut="Ctrl+Boguskey")
        self.assertFalse(bad._validate())


if __name__ == "__main__":
    unittest.main()
