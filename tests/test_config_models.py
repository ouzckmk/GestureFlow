"""Focused tests for the Python config/models used by the GTK GUI."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gestureflow import config as config_mod
from gestureflow.models import (
    ACTION_TYPES,
    SHORTCUT_KEY_NAMES,
    all_gesture_keys,
    parse_gesture_key,
    split_shortcut,
)

ROOT = os.path.join(os.path.dirname(__file__), "..")


class ConfigTest(unittest.TestCase):
    def test_desktop_preset_defaults_to_auto_and_keeps_explicit_choice(self):
        with open(os.path.join(ROOT, "config", "default.json"),
                  encoding="utf-8") as f:
            self.assertEqual(json.load(f)["desktop_preset"], "auto")
        self.assertEqual(config_mod.merge_config({})["desktop_preset"], "auto")
        for name in ("auto", "cosmic", "gnome", "kde"):
            cfg = config_mod.merge_config({"desktop_preset": name})
            self.assertEqual(cfg["desktop_preset"], name)
        cfg = config_mod.merge_config({"desktop_preset": "bogus"})
        self.assertEqual(cfg["desktop_preset"], "auto")

    def test_default_config_returns_independent_copies(self):
        cfg = config_mod.default_config()
        cfg["recognizer"]["swipe_start_px"] = 123
        cfg["bindings"]["tap_2"] = {"action": "mute"}

        fresh = config_mod.default_config()
        self.assertEqual(fresh["recognizer"]["swipe_start_px"],
                         config_mod.DEFAULT_RECOGNIZER["swipe_start_px"])
        self.assertEqual(fresh["bindings"]["tap_2"]["action"], "none")

    def test_tap2_defaults_to_none_but_preserves_user_override(self):
        self.assertEqual(
            config_mod.default_config()["bindings"]["tap_2"]["action"], "none")
        cfg = config_mod.merge_config({
            "bindings": {"tap_2": {"action": "media_play_pause"}}
        })
        self.assertEqual(cfg["bindings"]["tap_2"]["action"], "media_play_pause")

    def test_missing_bindings_key_preserves_defaults_explicit_empty_clears(self):
        cfg = config_mod.merge_config({"enabled": False})
        self.assertEqual(cfg["bindings"],
                         config_mod.default_config()["bindings"])
        cfg = config_mod.merge_config({"bindings": {}})
        self.assertEqual(cfg["bindings"], {})

    def test_repeat_requires_strict_true(self):
        cfg = config_mod.merge_config({"bindings": {
            "tap_2": {"action": "media_play_pause", "repeat": "false"},
            "tap_3": {"action": "workspace_overview", "repeat": True},
        }})
        self.assertNotIn("repeat", cfg["bindings"]["tap_2"])
        self.assertTrue(cfg["bindings"]["tap_3"]["repeat"])

    def test_merge_config_rejects_non_dict_and_invalid_recognizer_values(self):
        self.assertEqual(config_mod.merge_config(None), config_mod.default_config())
        cfg = config_mod.merge_config({
            "recognizer": {
                "swipe_start_px": 42,
                "tap_max_ms": True,
                "unknown_key": 1,
                "pinch_step_ratio": "fast",
            }
        })
        self.assertEqual(cfg["recognizer"]["swipe_start_px"], 42)
        self.assertEqual(cfg["recognizer"]["tap_max_ms"],
                         config_mod.DEFAULT_RECOGNIZER["tap_max_ms"])
        self.assertNotIn("unknown_key", cfg["recognizer"])
        self.assertEqual(cfg["recognizer"]["pinch_step_ratio"],
                         config_mod.DEFAULT_RECOGNIZER["pinch_step_ratio"])

    def test_merge_config_ignores_removed_dead_recognizer_fields(self):
        cfg = config_mod.merge_config({
            "recognizer": {"edge_px": 99, "exact_finger_count": False}
        })
        self.assertNotIn("edge_px", cfg["recognizer"])
        self.assertNotIn("exact_finger_count", cfg["recognizer"])
        self.assertNotIn("edge_px", config_mod.DEFAULT_RECOGNIZER)
        self.assertNotIn("exact_finger_count", config_mod.DEFAULT_RECOGNIZER)

    def test_merge_config_validates_bindings(self):
        cfg = config_mod.merge_config({
            "bindings": {
                "tap_2": {"action": "command", "command": "true"},
                "bogus_key": {"action": "mute"},
                "tap_3": {"action": "not_an_action"},
                "swipe_3_left": {
                    "action": "workspace_goto",
                    "workspace": 99,
                    "step_px": 5000,
                    "gain": 99,
                    "repeat_ms": -1,
                },
            }
        })
        self.assertEqual(cfg["bindings"]["tap_2"],
                         {"action": "command", "command": "true"})
        self.assertNotIn("bogus_key", cfg["bindings"])
        self.assertNotIn("tap_3", cfg["bindings"])
        goto = cfg["bindings"]["swipe_3_left"]
        self.assertEqual(goto["workspace"], 9)
        self.assertEqual(goto["step_px"], 1000)
        self.assertEqual(goto["gain"], 5.0)
        self.assertNotIn("repeat_ms", goto)

    def test_save_and_load_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            cfg = config_mod.default_config()
            cfg["enabled"] = False
            cfg["bindings"]["tap_2"] = {"action": "command", "command": "true"}
            config_mod.save_config(cfg, path)
            loaded = config_mod.load_config(path)
        self.assertFalse(loaded["enabled"])
        self.assertEqual(loaded["bindings"]["tap_2"]["command"], "true")

    def test_load_corrupt_config_reports_error_instead_of_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"bindings": {},')

            with self.assertRaises(config_mod.ConfigError):
                config_mod.load_config(path)

    def test_save_requires_explicit_backup_to_replace_corrupt_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            backup_path = path + ".bak"
            corrupt = '{"bindings": {},'
            with open(path, "w", encoding="utf-8") as f:
                f.write(corrupt)

            with self.assertRaises(config_mod.ConfigError):
                config_mod.save_config(config_mod.default_config(), path)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), corrupt)

            config_mod.save_config(
                config_mod.default_config(), path, backup_corrupt=True)
            with open(backup_path, encoding="utf-8") as f:
                self.assertEqual(f.read(), corrupt)
            self.assertEqual(config_mod.load_config(path),
                             config_mod.default_config())


class ModelsTest(unittest.TestCase):
    def test_all_gesture_keys_are_unique_and_complete(self):
        keys = all_gesture_keys()
        self.assertEqual(len(keys), len(set(keys)))
        self.assertIn("swipe_5_down", keys)
        self.assertIn("pinch_2_in", keys)
        self.assertIn("tap_4", keys)
        self.assertIn("corner_3_bottom_right", keys)
        self.assertIn("cornerdbl_top_left", keys)

    def test_parse_gesture_key(self):
        self.assertEqual(parse_gesture_key("swipe_3_left"), ("swipe", 3, "left"))
        self.assertEqual(parse_gesture_key("pinch_4_out"), ("pinch", 4, "out"))
        self.assertEqual(parse_gesture_key("tap_2"), ("tap", 2, None))
        self.assertEqual(parse_gesture_key("corner_5_top_right"),
                         ("corner", 5, "top_right"))
        self.assertEqual(parse_gesture_key("cornerdbl_bottom_left"),
                         ("cornerdbl", 0, "bottom_left"))
        self.assertIsNone(parse_gesture_key("swipe_1_left"))
        self.assertIsNone(parse_gesture_key("swipe_3_sideways"))
        self.assertIsNone(parse_gesture_key("cornerdbl_middle"))
        self.assertIsNone(parse_gesture_key("tap_2_extra"))

    def test_shortcut_key_names_cover_rust_daemon_names(self):
        for name in ("super", "ctrl", "alt", "shift", "t", "7", "f12",
                     "xf86audioplay", "=", "pageup", "+", "-", "plus",
                     "minus", "equal"):
            self.assertIn(name, SHORTCUT_KEY_NAMES)
        self.assertNotIn("boguskey", SHORTCUT_KEY_NAMES)

    def test_split_shortcut_preserves_plus_minus_keys(self):
        self.assertEqual(split_shortcut("Super+T"), ["Super", "T"])
        self.assertEqual(split_shortcut("Ctrl+Shift+Left"),
                         ["Ctrl", "Shift", "Left"])
        self.assertEqual(split_shortcut("Ctrl+minus"), ["Ctrl", "minus"])
        self.assertEqual(split_shortcut("Ctrl+plus"), ["Ctrl", "plus"])
        self.assertEqual(split_shortcut("Ctrl+-"), ["Ctrl", "-"])
        self.assertEqual(split_shortcut("Ctrl++"), ["Ctrl", "+"])
        self.assertEqual(split_shortcut("Ctrl+="), ["Ctrl", "="])
        self.assertEqual(split_shortcut("Ctrl-A"), ["Ctrl", "A"])
        self.assertEqual(split_shortcut("Ctrl + -"), ["Ctrl", "-"])
        self.assertEqual(split_shortcut("Ctrl + +"), ["Ctrl", "+"])
        self.assertEqual(split_shortcut("Ctrl + Shift + Left"),
                         ["Ctrl", "Shift", "Left"])
        self.assertEqual(split_shortcut("-"), ["-"])
        self.assertEqual(split_shortcut("+"), ["+"])
        self.assertEqual(split_shortcut(""), [])

    def test_action_types_include_gui_actions(self):
        for action in ("none", "volume_up", "workspace_goto", "shortcut",
                       "media_play_pause"):
            self.assertIn(action, ACTION_TYPES)


if __name__ == "__main__":
    unittest.main()
