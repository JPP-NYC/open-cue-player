"""Start the app:  python -m opencue  [path/to/show.ocshow]"""

from __future__ import annotations

import locale
import os
import sys
import time

_T0 = time.perf_counter()


def apply_look(app, settings=None):
    """Colors, text size and fonts for the whole app, from the saved look."""
    from opencue import theme
    if settings is None:
        theme.apply(app, "dark", 100)
    else:
        theme.apply(app, settings.look, settings.text_scale)


def dark_palette(app):
    """The Dark look at the normal text size (kept for the tests and older scripts)."""
    apply_look(app)


def main(argv=None) -> int:
    argv = sys.argv if argv is None else argv
    if any(a == "--self-test" or a.startswith("--self-test=") for a in argv[1:]):
        from opencue.selftest import run
        return run(argv[1:])
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication(argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setApplicationDisplayName("Open Cue Player")
    app.setStyle("Fusion")
    # libmpv needs the C numeric locale (Qt changes it on start-up).
    locale.setlocale(locale.LC_NUMERIC, "C")

    t_qt = time.perf_counter()

    from opencue import __version__
    from opencue.ui import KeyFilter, MainWindow, Settings

    settings = Settings()
    apply_look(app, settings)
    win = MainWindow(settings)
    app.installEventFilter(KeyFilter(win))
    win.show()
    t_win = time.perf_counter()

    show_arg = next((a for a in argv[1:] if a.endswith(".ocshow")), None)
    if show_arg and os.path.isfile(show_arg):
        win.open_show(show_arg)
    elif not win.restore_untitled():
        last = settings.last_show
        if last and os.path.isfile(last):
            win.open_show(last)
    win.tree.setFocus()
    t_show = time.perf_counter()

    def report():
        # The window opens first; the sound card is opened right after (see MainWindow).
        total = time.perf_counter() - _T0
        win.startup_report = (
            f"ready in {total:.1f} s (Qt {t_qt - _T0:.1f} s, window {t_win - t_qt:.1f} s, "
            f"show {t_show - t_win:.1f} s, audio {win.audio_seconds:.1f} s)")
        print(f"Open Cue Player {__version__} {win.startup_report}", file=sys.stderr)
    QTimer.singleShot(0, report)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
