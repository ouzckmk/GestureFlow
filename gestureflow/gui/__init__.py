"""GestureFlow settings GUI (plain GTK3, system theme)."""
import gi as _gi

_gi.require_version("Gtk", "3.0")
_gi.require_version("Gio", "2.0")
from .app import main
from .editor import ActionEditor
from .window import MainWindow

__all__ = ["MainWindow", "ActionEditor", "main"]
