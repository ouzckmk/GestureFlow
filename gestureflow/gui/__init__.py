"""GestureFlow settings GUI (GTK4 + Libadwaita)."""
import gi as _gi

_gi.require_version("Gtk", "4.0")
_gi.require_version("Adw", "1")
_gi.require_version("Gio", "2.0")
from .app import main
from .editor import ActionEditor
from .window import MainWindow

__all__ = ["ActionEditor", "MainWindow", "main"]
