"""Application entry point (python -m gestureflow.gui)."""

from gi.repository import Gtk

from .window import MainWindow


def main():
    try:
        Gtk.Window.set_default_icon_name("gestureflow")
    except Exception:
        pass
    win = MainWindow()
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()
    return 0
