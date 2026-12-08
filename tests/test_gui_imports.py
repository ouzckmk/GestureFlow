"""Import tests for the GTK GUI package (skipped when GTK3 is unavailable)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk  # noqa: F401
except Exception:
    Gtk = None


@unittest.skipUnless(Gtk is not None, "GTK3/pygobject unavailable")
class GuiImportTest(unittest.TestCase):
    def test_gui_modules_import_without_legacy_daemon(self):
        import gestureflow.gui as gui
        from gestureflow.gui import common, editor, window
        from gestureflow.models import ACTION_TYPES, SHORTCUT_KEY_NAMES

        self.assertTrue(hasattr(gui, "MainWindow"))
        self.assertTrue(hasattr(editor, "ActionEditor"))
        self.assertTrue(hasattr(window, "MainWindow"))
        self.assertEqual(set(common.ACTION_LABELS), set(ACTION_TYPES))
        self.assertIn("super", SHORTCUT_KEY_NAMES)


if __name__ == "__main__":
    unittest.main()
