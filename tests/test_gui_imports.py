"""Import tests for the GTK GUI package (skipped when GTK3 is unavailable)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
except Exception:  # noqa: BLE001
    Gtk = None


@unittest.skipUnless(Gtk is not None, "GTK3/pygobject unavailable")
class GuiImportTest(unittest.TestCase):
    def test_gui_modules_import_without_legacy_daemon(self):
        from gestureflow import gui
        from gestureflow.gui import common, editor, window
        from gestureflow.models import ACTION_TYPES, SHORTCUT_KEY_NAMES

        self.assertTrue(hasattr(gui, "MainWindow"))
        self.assertTrue(hasattr(editor, "ActionEditor"))
        self.assertTrue(hasattr(window, "MainWindow"))
        self.assertEqual(set(common.ACTION_LABELS), set(ACTION_TYPES))
        self.assertIn("super", SHORTCUT_KEY_NAMES)

    def test_gui_modules_resolve_formerly_missing_names(self):
        from gi.repository import Gio as GioRepo

        from gestureflow.gui import common, editor, tabs_service, tabs_settings

        self.assertIs(tabs_service.Gio, GioRepo)
        self.assertIs(tabs_settings._service_reason, common._service_reason)
        self.assertIs(editor.os, os)

    def _editor_stub(self, action, command="", shortcut=""):
        from gestureflow.gui.editor import ActionEditor

        class FakeCombo:
            def __init__(self, value):
                self._value = value

            def get_active_id(self):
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

        class FakeLabel:
            def __init__(self):
                self.text = ""

            def set_text(self, text):
                self.text = text

            def set_visible(self, _value):
                pass

        dlg = ActionEditor.__new__(ActionEditor)
        dlg.combo = FakeCombo(action)
        dlg.cmd_entry = FakeEntry(command)
        dlg.sc_entry = FakeEntry(shortcut)
        dlg.rep_spin = FakeToggle()
        dlg.repeat_check = FakeToggle()
        dlg._error = FakeLabel()
        dlg._ok_btn = None
        return dlg

    def test_validate_command_with_slash_no_name_error(self):
        dlg = self._editor_stub("command", command="/bin/true")
        self.assertTrue(dlg._validate())

        missing = self._editor_stub("command", command="/nonexistent/gf-missing-bin")
        self.assertFalse(missing._validate())
        self.assertIn("Command not found", missing._error.text)

    def test_validate_shortcuts_including_plus_minus_keys(self):
        for text in ("Super+T", "Ctrl+Shift+T", "Super+Shift+Left",
                     "Alt+Shift+Tab", "Ctrl+-", "Ctrl++", "Ctrl+minus",
                     "Ctrl+plus", "Ctrl-A"):
            dlg = self._editor_stub("shortcut", shortcut=text)
            self.assertTrue(dlg._validate(), text)

        bad = self._editor_stub("shortcut", shortcut="Ctrl+Boguskey")
        self.assertFalse(bad._validate())


if __name__ == "__main__":
    unittest.main()
