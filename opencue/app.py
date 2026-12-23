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


ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)


def icon_files() -> list[str]:
    """The app icon's PNG files, smallest first (the small ones have thicker lines)."""
    if sys.platform == "darwin":
        # Apple's margins, so it sits right in the Dock next to other apps
        names = ["open-cue-player-macos-512.png"]
    else:
        names = [f"open-cue-player-{n}.png" for n in ICON_SIZES]
    return [p for p in (os.path.join(ICON_DIR, n) for n in names) if os.path.isfile(p)]


def set_app_icon(app) -> None:
    """Window, taskbar and Dock icon.

    The packaged Mac app already has its icon (OpenCuePlayer.icns), so it is
    left alone there.  On Linux the desktop file name lets the taskbar match the
    window to the menu entry that ./run.sh --install-launcher makes.
    """
    if sys.platform.startswith("linux"):
        app.setDesktopFileName("open-cue-player")
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        return
    from PySide6.QtGui import QIcon
    icon = QIcon()
    for path in icon_files():
        icon.addFile(path)
    if not icon.isNull():
        app.setWindowIcon(icon)


def set_mac_menu_name(name: str) -> None:
    """Name the Mac application menu (and its About, Hide and Quit items).

    macOS takes that name from the running program's bundle, which is Python's own
    when started with ./run.sh. Changes it in memory only, and must run before
    QApplication starts. The packaged app has its own name already.
    """
    if sys.platform != "darwin" or getattr(sys, "frozen", False):
        return
    import ctypes
    try:
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ptr = ctypes.c_void_p
        cf.CFBundleGetMainBundle.restype = ptr
        cf.CFBundleGetInfoDictionary.restype = ptr
        cf.CFBundleGetInfoDictionary.argtypes = [ptr]
        cf.CFStringCreateWithCString.restype = ptr
        cf.CFStringCreateWithCString.argtypes = [ptr, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFDictionarySetValue.restype = None
        cf.CFDictionarySetValue.argtypes = [ptr, ptr, ptr]
        cf.CFRelease.restype = None
        cf.CFRelease.argtypes = [ptr]
        bundle = cf.CFBundleGetMainBundle()
        info = cf.CFBundleGetInfoDictionary(bundle) if bundle else None
        if not info:
            return
        utf8 = 0x08000100
        key = cf.CFStringCreateWithCString(None, b"CFBundleName", utf8)
        value = cf.CFStringCreateWithCString(None, name.encode("utf-8"), utf8)
        cf.CFDictionarySetValue(info, key, value)       # (keeps its own references)
        cf.CFRelease(key)
        cf.CFRelease(value)
    except (OSError, AttributeError) as e:              # only a name: never stop the app
        print(f"Could not name the application menu: {e}", file=sys.stderr)


def name_mac_settings_item(app) -> None:
    """Qt calls the application menu's settings item "Preferences...". macOS has said
    "Settings…" since version 13, as this app does everywhere. Qt takes the name from
    its translations, so translate just that one."""
    if sys.platform != "darwin":
        return
    from PySide6.QtCore import QTranslator

    class MacMenuNames(QTranslator):
        def translate(self, context, text, disambiguation=None, n=-1):
            if context == "MAC_APPLICATION_MENU" and text.startswith("Preferences"):
                return "Settings…"
            return None                 # everything else: as Qt has it

    app.mac_menu_names = MacMenuNames(app)
    app.installTranslator(app.mac_menu_names)


def main(argv=None) -> int:
    argv = sys.argv if argv is None else argv
    if any(a == "--self-test" or a.startswith("--self-test=") for a in argv[1:]):
        from opencue.selftest import run
        return run(argv[1:])
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    _opengl_setup()
    set_mac_menu_name("Open Cue Player")
    app = QApplication(argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setApplicationDisplayName("Open Cue Player")
    app.setStyle("Fusion")
    name_mac_settings_item(app)
    set_app_icon(app)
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
    _quit_on_ctrl_c(win)
    return app.exec()


def _opengl_setup() -> None:
    """Mac video windows are Qt OpenGL windows asking for a "core" context. Make
    that the app-wide default, before Qt starts, so their context can share with
    Qt's own; otherwise macOS logs "Could not create NSOpenGLContext with shared
    context" and each window gets a separate one."""
    from opencue.video import default_mode
    if default_mode() != "embedded":
        return                      # Linux / Windows: mpv opens its own windows
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtGui import QSurfaceFormat
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 2)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)


def _quit_on_ctrl_c(win) -> None:
    """Ctrl+C in the terminal closes the window the normal way (asking first if
    cues are playing or the show is unsaved). Without this, Python raises
    KeyboardInterrupt inside whatever Qt callback runs next and prints a traceback."""
    import signal
    from PySide6.QtCore import QTimer

    busy = []

    def on_sigint(*_):
        if busy:                    # already asking "Quit anyway?"
            return
        busy.append(True)
        try:
            if win.isVisible():
                win.close()
        finally:
            busy.clear()
        if not win.isVisible():     # (still visible: the user chose to keep going)
            from PySide6.QtWidgets import QApplication
            QApplication.quit()

    signal.signal(signal.SIGINT, on_sigint)
    # Python only runs signal handlers between bytecodes, and Qt's event loop is C++:
    # wake the interpreter now and then so Ctrl+C is noticed.
    tick = QTimer(win)
    tick.timeout.connect(lambda: None)
    tick.start(250)


if __name__ == "__main__":
    raise SystemExit(main())
