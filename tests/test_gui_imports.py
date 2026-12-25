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

    def test_shortcut_editor_documents_keyboard_layout_mapping(self):
        editor = self._read("gestureflow/gui/editor.py")
        guide = self._read("docs/GUIDE.md")

        self.assertIn("US QWERTY evdev positions", editor)
        self.assertIn("US QWERTY physical", guide)
        self.assertIn("active XKB keyboard layout", guide)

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
        self.assertIn("_dbus_status_async", editor)
        for source in (gestures, settings, editor):
            self.assertNotIn("_service_reason()", source)

    def test_guide_test_command_includes_systemd_unit_regressions(self):
        guide = self._read("docs/GUIDE.md")

        self.assertIn("tests.test_config_models tests.test_gui_imports tests.test_systemd_units", guide)

    def test_theme_aware_css_only_uses_libadwaita_named_colors(self):
        import re

        common_src = self._read("gestureflow/gui/common.py")
        match = re.search(r'GF_CSS = b?"""(.*?)"""', common_src, re.DOTALL)
        self.assertIsNotNone(match)
        css = match.group(1)
        for token in ("@window_fg_color", "@card_bg_color", "@card_fg_color",
                      "@accent_bg_color", "@accent_color"):
            self.assertIn(token, css)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b", css))
        self.assertIsNone(re.search(r"\b(?:rgb|rgba|hsl|hsla)\(", css))

        gui_dir = os.path.join(os.path.dirname(__file__), "..", "gestureflow", "gui")
        providers = []
        for name in sorted(os.listdir(gui_dir)):
            if name.endswith(".py"):
                with open(os.path.join(gui_dir, name), encoding="utf-8") as f:
                    if "CssProvider" in f.read():
                        providers.append(name)
        self.assertEqual(providers, ["common.py"])
        window_src = self._read("gestureflow/gui/window.py")
        self.assertIn("Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION", common_src)
        self.assertIn("def install_theme_css", common_src)
        self.assertIn("install_theme_css()", window_src)

    def test_ci_runs_gui_imports_with_system_gtk_runtime(self):
        workflow = self._read(".github/workflows/ci.yml")

        self.assertIn(
            "sudo apt-get install -y python3-gi gir1.2-gtk-4.0 gir1.2-adw-1",
            workflow,
        )
        self.assertIn("/usr/bin/python3 -c \"import gi;", workflow)
        self.assertIn("/usr/bin/python3 -m unittest tests.test_gui_imports", workflow)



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
            short_action_label,
            split_last_gesture,
        )

        self.assertEqual(split_last_gesture(None), (None, None))
        self.assertEqual(
            split_last_gesture("swipe_4_right -> volume_up"),
            ("swipe_4_right", "volume_up"))
        self.assertEqual(gesture_key_label("swipe_4_right"), "4-finger swipe right")
        self.assertEqual(
            gesture_key_label("pinch_3_in"), "3-finger pinch in")
        self.assertEqual(gesture_key_label("tap_2"), "2-finger tap")
        self.assertEqual(
            gesture_key_label("cornerdbl_top_left"),
            "top-left corner double-tap")
        self.assertEqual(
            gesture_key_label("corner_2_top_left"),
            "2-finger top-left corner")
        self.assertEqual(gesture_segment("swipe_4_right"), 4)
        self.assertEqual(gesture_segment("pinch_3_in"), 3)
        self.assertEqual(gesture_segment("tap_5"), 5)
        self.assertEqual(gesture_segment("cornerdbl_top_left"), "corners")
        self.assertIsNone(gesture_segment("bogus"))
        self.assertEqual(
            compact_gesture("swipe_4_right -> volume_up"),
            "4-finger swipe right → Volume up")
        self.assertEqual(
            compact_gesture("tap_2 -> none"),
            "2-finger tap → Unassigned")
        self.assertEqual(compact_gesture(None), "-")
        self.assertEqual(short_action_label("none"), "Assign")
        self.assertEqual(short_action_label("volume_up"), "Volume up")
        self.assertEqual(
            short_action_label("app_launcher"), "App launcher")
        self.assertEqual(
            short_action_label("app_next"), "Next app")

    def test_gesture_map_specs_cover_only_supported_gestures(self):
        from gestureflow.gui.common import gesture_segment
        from gestureflow.gui.tabs_gestures import (
            segment_gesture_keys,
            segment_gesture_specs,
        )

        for n in (2, 3, 4, 5):
            specs = segment_gesture_specs(n)
            keys = segment_gesture_keys(n)
            self.assertEqual(len(specs), 6)
            self.assertEqual(len(keys), 7)
            self.assertEqual(keys[-1], f"tap_{n}")
            positions = {key: (col, row) for key, col, row in specs}
            self.assertEqual(positions[f"swipe_{n}_up"], (1, 0))
            self.assertEqual(positions[f"swipe_{n}_left"], (0, 1))
            self.assertEqual(positions[f"swipe_{n}_right"], (2, 1))
            self.assertEqual(positions[f"swipe_{n}_down"], (1, 2))
            self.assertEqual(positions[f"pinch_{n}_in"], (0, 2))
            self.assertEqual(positions[f"pinch_{n}_out"], (2, 2))
            for key in keys:
                self.assertEqual(gesture_segment(key), n)
                self.assertIn(f"_{n}", key)

        corner_specs = segment_gesture_specs("corners")
        corner_keys = segment_gesture_keys("corners")
        self.assertEqual(len(corner_specs), 4)
        self.assertEqual(len(corner_keys), 4)
        positions = {
            key: (col, row) for key, col, row in corner_specs}
        self.assertEqual(positions["cornerdbl_top_left"], (0, 0))
        self.assertEqual(positions["cornerdbl_top_right"], (2, 0))
        self.assertEqual(positions["cornerdbl_bottom_left"], (0, 2))
        self.assertEqual(positions["cornerdbl_bottom_right"], (2, 2))
        for key in corner_keys:
            self.assertEqual(gesture_segment(key), "corners")

    def test_udev_fix_command_installs_rule_and_restarts_service(self):
        from gestureflow.gui.health import packaged_udev_rule, udev_fix_command

        rule = packaged_udev_rule()
        self.assertIsNotNone(rule)
        self.assertTrue(rule.endswith("99-gestureflow.rules"))
        cmd = udev_fix_command(rule)
        self.assertIn("sudo install -m 644", cmd)
        self.assertIn("/etc/udev/rules.d/99-gestureflow.rules", cmd)
        self.assertIn("/etc/modules-load.d/gestureflow.conf", cmd)
        self.assertIn("udevadm control --reload-rules", cmd)
        self.assertIn("modprobe uinput", cmd)
        self.assertIn("udevadm trigger", cmd)
        self.assertIn("systemctl --user restart gestureflow.service", cmd)

        spaced = udev_fix_command("/tmp/rule with space")
        self.assertIn("'/tmp/rule with space'", spaced)
        fallback = udev_fix_command(None)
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
        self.assertIn("Removes 1: 2-finger tap", summary)
        self.assertIn("Adds 1: 4-finger tap", summary)
        self.assertIn("Changes 1: 3-finger tap", summary)
        self.assertIn("3-finger tap: rm -rf /tmp/x", summary)

        plain = {"bindings": {"tap_2": {"action": "none"}}}
        needs, summary = _import_plan(plain, plain)
        self.assertFalse(needs)
        self.assertEqual(summary, "This profile changes nothing.")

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
        # App switching starts step by step, like the default bindings.
        self.assertEqual(
            preserved_extras({"action": "mute"}, "app_next"),
            {"repeat": True, "step_mode": "step", "step_px": 260})
        # Changed to another continuous action: repeat only, no gain/step.
        self.assertEqual(
            preserved_extras(old, "brightness_down"), {"repeat": True})

    def test_every_action_is_in_the_menu_once_with_an_icon(self):
        from gestureflow.gui.common import (
            ACTION_GROUPS,
            ACTION_ICONS,
            ACTION_LABELS,
        )

        listed = [a for _heading, actions in ACTION_GROUPS for a in actions]
        self.assertEqual(sorted(listed), sorted(ACTION_LABELS))
        self.assertEqual(set(ACTION_ICONS), set(ACTION_LABELS))

    def test_binding_titles_name_the_target(self):
        from gestureflow.gui.common import binding_title

        self.assertEqual(binding_title(None), "Assign")
        self.assertEqual(
            binding_title({"action": "launch", "app_id": "x.desktop",
                           "app_name": "Files"}), "Open Files")
        self.assertEqual(
            binding_title({"action": "shortcut", "shortcut": "Super+T"}),
            "Super+T")
        self.assertEqual(
            binding_title({"action": "workspace_goto", "workspace": 3}),
            "Go to workspace 3")

    def test_trigger_mode_matches_daemon_gate(self):
        """Mirrors gate_decision() in rust-daemon/src/main.rs."""
        from gestureflow.gui.common import trigger_fields, trigger_mode

        cases = (
            ({"action": "workspace_next"}, "once"),
            ({"action": "workspace_next", "step_mode": "step"}, "once"),
            ({"action": "workspace_next", "repeat": True}, "continuous"),
            ({"action": "volume_up"}, "continuous"),
            ({"action": "app_next"}, "continuous"),
            ({"action": "volume_up", "repeat": True, "step_mode": "once"},
             "once"),
            ({"action": "app_next", "step_mode": "step"}, "step"),
        )
        for binding, mode in cases:
            self.assertEqual(trigger_mode(binding), mode, binding)
        for action in ("volume_up", "app_next", "window_close"):
            for mode in ("once", "step", "continuous"):
                binding = {"action": action, **trigger_fields(action, mode)}
                self.assertEqual(trigger_mode(binding), mode, binding)

    def test_binding_notes_show_only_non_default_tuning(self):
        from gestureflow.gui.tabs_gestures import binding_notes

        for binding, expected in (
                (None, ""),
                ({"action": "volume_up", "repeat": True}, ""),
                ({"action": "volume_up"}, ""),
                ({"action": "window_close"}, ""),
                ({"action": "window_close", "repeat": True},
                 "Repeats while swiping"),
                ({"action": "volume_up", "repeat": True, "gain": 2.0},
                 "2× speed"),
                ({"action": "app_next", "repeat": True,
                  "step_mode": "step", "step_px": 260}, ""),
                ({"action": "app_next", "repeat": True, "step_mode": "once"},
                 "Once per swipe"),
                ({"action": "command", "command": "notify-send hi"},
                 "notify-send hi"),
                ({"action": "volume_up", "repeat": True, "repeat_ms": 80,
                  "step_mode": "step", "step_px": 240},
                 "Every 240 units • at most every 80 ms")):
            self.assertEqual(binding_notes(binding), expected, binding)
        # Repeat settings never apply to a tap.
        self.assertEqual(
            binding_notes({"action": "mute", "repeat": True}, "tap_3"), "")

    def test_reversed_bindings_is_its_own_inverse(self):
        from gestureflow.gui.tabs_gestures import reversed_bindings

        bindings = {"swipe_3_left": {"action": "mute"},
                    "pinch_3_in": {"action": "volume_down"},
                    "tap_3": {"action": "app_launcher"},
                    "swipe_4_left": {"action": "volume_up"},
                    "cornerdbl_top_left": {"action": "window_close"}}
        swapped = reversed_bindings(bindings, 3)
        self.assertEqual(swapped["swipe_3_right"], {"action": "mute"})
        self.assertNotIn("swipe_3_left", swapped)
        self.assertEqual(swapped["pinch_3_out"], {"action": "volume_down"})
        self.assertEqual(swapped["swipe_4_left"], {"action": "volume_up"})
        self.assertEqual(reversed_bindings(swapped, 3), bindings)
        self.assertIn(
            "cornerdbl_top_right", reversed_bindings(bindings, "corners"))

    def test_captured_shortcut_uses_physical_us_positions(self):
        from gi.repository import Gdk

        from gestureflow.gui.editor import EVDEV_KEY_NAMES, captured_shortcut
        from gestureflow.models import SHORTCUT_KEY_NAMES

        mods = Gdk.ModifierType
        self.assertEqual(
            captured_shortcut(20 + 8, mods.SUPER_MASK), "Super+T")
        # Shift+1 and AltGr symbols name the key, not the character.
        self.assertEqual(captured_shortcut(2 + 8, mods.SHIFT_MASK), "Shift+1")
        self.assertEqual(captured_shortcut(39 + 8, mods(0)), "semicolon")
        self.assertEqual(
            captured_shortcut(104 + 8, mods.CONTROL_MASK | mods.ALT_MASK),
            "Ctrl+Alt+PageUp")
        # A modifier on its own keeps waiting.
        self.assertIsNone(captured_shortcut(125 + 8, mods.SUPER_MASK))
        for name in EVDEV_KEY_NAMES.values():
            self.assertIn(name.lower(), SHORTCUT_KEY_NAMES)

    def test_command_and_shortcut_problems(self):
        from gestureflow.gui.editor import command_problem, shortcut_problem

        self.assertIsNone(command_problem("/bin/true --flag"))
        self.assertIn("Command not found",
                      command_problem("/nonexistent/gf-missing-bin"))
        self.assertIn("quotation", command_problem("echo 'oops"))
        self.assertIsNotNone(command_problem(""))
        for text in ("Super+T", "Ctrl+Shift+T", "Super+Shift+Left",
                     "Alt+Shift+Tab", "Ctrl+-", "Ctrl++", "Ctrl+minus",
                     "Ctrl+plus", "Ctrl-A", "Ctrl + -", "Ctrl + +",
                     "Ctrl + Shift + Left"):
            self.assertIsNone(shortcut_problem(text), text)
        self.assertIn("Boguskey", shortcut_problem("Ctrl+Boguskey"))
        self.assertIsNotNone(shortcut_problem(""))

    def test_finger_preview_starts_and_ends_at_rest(self):
        from gestureflow.gui.touchpad import finger_layout

        for fingers in (2, 3, 4, 5):
            rest = finger_layout(fingers)
            self.assertEqual(len(rest), fingers)
            for key in (f"swipe_{fingers}_left", f"pinch_{fingers}_in",
                        f"pinch_{fingers}_out", f"tap_{fingers}"):
                self.assertEqual(finger_layout(fingers, key, 0.0), rest)
                self.assertEqual(finger_layout(fingers, key, 1.0), rest)
                self.assertNotEqual(finger_layout(fingers, key, 0.3), rest)
        left = finger_layout(3, "swipe_3_left", 0.5)
        self.assertLess(left[0][0], finger_layout(3)[0][0])

    def test_status_details_and_duration(self):
        from gestureflow.gui.tabs_service import human_duration, status_details

        self.assertEqual(human_duration(35.1), "35 s")
        self.assertEqual(human_duration(4980), "1 h 23 min")
        self.assertEqual(human_duration(200000), "2 d 7 h")
        details = status_details({
            "device_name": "Pad", "rss_kb": 5632,
            "last_gesture": "cornerdbl_top_left -> window_close"})
        self.assertEqual(details["Memory"], "5.5 MB")
        self.assertEqual(details["Last gesture"],
                         "Top-left corner double-tap → Close window")
        self.assertEqual(status_details({})["Last gesture"], "–")

    def test_unit_problems_are_explained(self):
        from gestureflow.gui.common import describe_unit_problem

        self.assertIn("not installed",
                      describe_unit_problem({"LoadState": "not-found"}))
        self.assertIn("exit-code", describe_unit_problem(
            {"ActiveState": "failed", "Result": "exit-code"}))
        self.assertIn("stopped",
                      describe_unit_problem({"ActiveState": "inactive"}))
        self.assertIn("systemd", describe_unit_problem({}))

    def test_presets_and_desktop_subtitle(self):
        from gestureflow.gui.common import PRESETS
        from gestureflow.gui.tabs_settings import (
            ADVANCED_FIELDS,
            desktop_subtitle,
            match_preset,
        )

        for name, preset in PRESETS.items():
            self.assertEqual(match_preset(preset["values"]), name)
            for field, _t, _s, lower, upper, _step, digits in ADVANCED_FIELDS:
                value = preset["values"][field]
                self.assertTrue(lower <= value <= upper, (name, field))
                self.assertEqual(round(value, digits), value)
        self.assertEqual(match_preset({"tap_max_ms": 1}), "ozel")
        self.assertEqual(desktop_subtitle("auto", "kde"),
                         "Using KDE Plasma shortcuts")
        self.assertNotIn("Using", desktop_subtitle("gnome", "gnome"))


if __name__ == "__main__":
    unittest.main()
