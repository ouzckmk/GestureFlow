"""Application entry point (python -m gestureflow.gui)."""

from gi.repository import Adw, Gio

from .window import MainWindow


class _GestureFlowApp(Adw.Application):
    def do_activate(self):
        win = MainWindow(application=self)
        win.present()


def main():
    app = _GestureFlowApp(
        application_id="io.github.GestureFlow",
        flags=Gio.ApplicationFlags.FLAGS_NONE,
    )
    return app.run([])
