"""Drive the real settings window (skipped without GTK or a display).

Run it on a private display and session bus, so that it neither shows a
window nor talks to an installed service:

    dbus-run-session -- xvfb-run -a python3 -m unittest tests.test_gui_window
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk
    HAVE_DISPLAY = Gtk.init_check()
except Exception:  # noqa: BLE001
    HAVE_DISPLAY = False


@unittest.skipUnless(HAVE_DISPLAY, "GTK4/Adw or a display is unavailable")
class MainWindowTest(unittest.TestCase):
    def setUp(self):
        from gestureflow import config
        from gestureflow.gui import tabs_service, window

        Adw.init()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "config.json")

        # Saves go to the temporary file and nothing reaches a real service.
        real_save, real_load = config.save_config, config.load_config
        for target, name, replacement in (
                (config, "save_config", lambda cfg, path=None, **kw:
                    real_save(cfg, path or self.path, **kw)),
                (config, "load_config", lambda path=None:
                    real_load(path or self.path)),
                (tabs_service, "query_service_unit", dict),
                (window, "_service_reason", lambda: "stopped"),
                (window.MainWindow, "_proxy", lambda _self: None)):
            patcher = mock.patch.object(target, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.win = window.MainWindow()
        self.addCleanup(self.win.close)

    def pump(self, milliseconds=50):
        loop = GLib.MainLoop()
        GLib.timeout_add(milliseconds, loop.quit)
        loop.run()

    def saved(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_choose_action_save_and_undo(self):
        win = self.win
        win._apply_action_choice("swipe_4_right", "window_close")
        # No repeat leaks from volume_up, so one swipe closes one window.
        self.assertEqual(self.saved()["bindings"]["swipe_4_right"],
                         {"action": "window_close"})
        self.assertEqual(
            win._cards["swipe_4_right"]["label"].get_text(), "Close window")
        self.assertEqual(
            win._rows["swipe_4_right"]["root"].get_subtitle(), "Close window")

        win._undo()
        self.assertEqual(self.saved()["bindings"]["swipe_4_right"],
                         {"action": "volume_up", "repeat": True})
        self.assertFalse(win.lookup_action("undo").get_enabled())

    def test_failed_save_restores_the_controls(self):
        from gestureflow import config

        win = self.win
        with mock.patch.object(
                config, "save_config", side_effect=OSError("disk full")):
            win.enabled_switch.set_active(False)
            win._apply_action_choice("tap_3", "mute")
        self.assertTrue(win.enabled_switch.get_active())
        self.assertTrue(win.cfg["enabled"])
        self.assertEqual(
            win.cfg["bindings"]["tap_3"]["action"], "workspace_overview")
        self.assertFalse(os.path.exists(self.path))

    def test_clearing_and_reversing(self):
        win = self.win
        win._apply_action_choice("tap_3", "none")
        self.assertNotIn("tap_3", self.saved()["bindings"])
        self.assertFalse(win._cards["tap_3"]["settings"].get_visible())
        win._set_segment(4)
        win._on_reverse()
        self.assertEqual(
            self.saved()["bindings"]["swipe_4_left"]["action"], "volume_up")

    def test_editor_round_trips_default_bindings(self):
        from gestureflow.gui.editor import ActionEditor

        for key, binding in self.win.cfg["bindings"].items():
            editor = ActionEditor(self.win, key, binding, lambda _b: None)
            self.assertEqual(editor.result_binding(), binding, key)

    def test_editor_resets_and_restores_tuning(self):
        from gestureflow.gui.editor import ActionEditor

        original = {"action": "volume_up", "repeat": True, "gain": 2.0,
                    "repeat_ms": 80, "step_mode": "step", "step_px": 260}
        saved = []
        editor = ActionEditor(self.win, "swipe_4_right", original, saved.append)
        editor.combo.set_selected(editor._action_ids.index("window_close"))
        self.assertEqual(editor.result_binding(), {"action": "window_close"})
        editor.combo.set_selected(editor._action_ids.index("volume_up"))
        self.assertEqual(editor.result_binding(), original)

        editor.combo.set_selected(editor._action_ids.index("launch"))
        self.assertFalse(editor._ok_btn.get_sensitive())
        editor._select_app("org.example.App.desktop", "Example")
        self.assertTrue(editor._ok_btn.get_sensitive())
        editor._on_save()
        self.assertEqual(saved, [{
            "action": "launch", "app_id": "org.example.App.desktop",
            "app_name": "Example"}])

    def test_live_gesture_highlights_card_and_detects_repeats(self):
        win = self.win
        card = win._cards["swipe_4_right"]["root"]
        status = {"last_gesture": "swipe_4_right -> volume_up", "dispatched": 1}
        win._service_reachable = True
        win._live_gesture_initialized = False
        # The gesture from before the window opened is shown, not played.
        win._handle_live_gesture_status(status)
        self.assertEqual(win._live_label.get_text(),
                         "Detected: 4-finger swipe right → Volume up")
        self.assertFalse(card.has_css_class("gf-card-active"))

        # The same gesture again only changes the counter.
        win._handle_live_gesture_status({**status, "dispatched": 2})
        self.assertTrue(card.has_css_class("gf-card-active"))
        self.assertEqual(win._current_segment, 4)
        self.assertTrue(win._live_test_btn.get_visible())
        timer = win._gesture_highlight_id
        win._handle_live_gesture_status({**status, "dispatched": 2})
        self.assertEqual(win._gesture_highlight_id, timer)

        win._service_reachable = False
        win._handle_live_gesture_status(
            {"last_gesture": None, "dispatched": None})
        self.assertFalse(card.has_css_class("gf-card-active"))
        self.assertFalse(win._live_test_btn.get_visible())
        self.assertIn("not running", win._live_label.get_text())

    def test_thresholds_save_once_settled(self):
        win = self.win
        win._advanced_spins["tap_max_ms"].set_value(400)
        self.assertFalse(os.path.exists(self.path))
        win._flush_pending_settings()
        self.assertEqual(self.saved()["recognizer"]["tap_max_ms"], 400)
        self.assertEqual(self.saved()["preset"], "ozel")
        self.assertFalse(
            any(r.get_active() for r in win._preset_radios.values()))
        win._preset_radios["normal"].set_active(True)
        self.assertEqual(self.saved()["recognizer"]["tap_max_ms"], 320)
        self.assertEqual(self.saved()["preset"], "normal")

    def test_setup_problem_banner_leads_to_service_tab(self):
        win = self.win
        win._update_health_banner(True, "ok", "ok")
        self.assertFalse(win.health_banner.get_revealed())
        win._update_health_banner(True, "ok", "denied")
        self.assertTrue(win.health_banner.get_revealed())
        win.health_banner.emit("button-clicked")
        self.assertEqual(win.view_stack.get_visible_child_name(), "service")
        self.assertFalse(win.health_banner.get_revealed())

    def test_service_states(self):
        win = self.win
        title = win._svc_status_title
        win._apply_service_status((None, "The service is stopped."))
        self.assertEqual(title.get_text(), "Not Running")
        base = {"device_path": "/dev/input/event6", "enabled": True}
        win._apply_service_status((base, None))
        self.assertEqual(title.get_text(), "Running")
        win._apply_service_status(({**base, "enabled": False}, None))
        self.assertEqual(title.get_text(), "Paused")
        win._apply_service_status(({"enabled": True}, None))
        self.assertEqual(title.get_text(), "No Touchpad Found")

    def test_narrow_window_switches_to_the_list(self):
        win = self.win
        win.set_default_size(380, 700)
        win.present()
        self.pump(600)
        self.assertEqual(
            win._gestures_stack.get_visible_child_name(), "narrow")
        self.assertTrue(win._bottom_nav.get_visible())

    def test_profile_that_is_not_ours_is_refused(self):
        with open(self.path + ".txt", "w", encoding="utf-8") as f:
            f.write('{"name": "something else"}')
        before = self.win.cfg
        self.win._load_profile(self.path + ".txt")
        self.assertIs(self.win.cfg, before)

    def test_dialogs_build(self):
        from gestureflow.gui.window import shortcuts_window_xml

        self.assertIsNotNone(Gtk.Builder.new_from_string(
            shortcuts_window_xml(), -1).get_object("window"))
        self.win.present()
        self.win._show_about()
        self.win._confirm_reset()
        self.win._open_editor("swipe_3_left")
        self.pump()


if __name__ == "__main__":
    unittest.main()
