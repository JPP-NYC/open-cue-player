"""The menus on Windows, Linux and a Mac: every item in its place once, no two with
the same shortcut, and the ones that differ on a Mac calling the right thing.

Builds each system's menus on whatever system this runs on. On a Mac it also reads
back the menu bar macOS really shows.

    xvfb-run -a python -m tests.test_menus        (no xvfb-run on Windows or a Mac)
"""

import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-menus-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

from PySide6.QtGui import QAction                              # noqa: E402
from PySide6.QtWidgets import QApplication                     # noqa: E402

from opencue.app import dark_palette, name_mac_settings_item, set_mac_menu_name  # noqa: E402
from opencue.ui import MainWindow, Settings                    # noqa: E402

APP_MENU = "Open Cue Player"
Role = QAction.MenuRole
MENUS = ["File", "Edit", "Cue", "Show", "View", "Help"]
# item -> the menus it must be in, and what a click calls
SAME = {"Settings…": (["File"], "open_settings"),
        "Quit": (["File"], "close"),
        "Check for Updates…": (["Help"], "check_updates"),
        "About": (["Help"], "about"),
        "Keyboard Shortcuts": (["Help"], "show_shortcuts")}
MAC = {"Settings…": ([APP_MENU, "File"], "open_settings"),
       "Quit": (["File"], "close"),
       "Quit Open Cue Player": ([APP_MENU], "close"),
       "Check for Updates…": ([APP_MENU], "check_updates"),
       "About": ([APP_MENU], "about"),
       "Keyboard Shortcuts": (["Help"], "show_shortcuts")}


def walk(menu):
    for a in menu.actions():
        if a.isSeparator():
            continue
        yield a
        if a.menu() is not None:
            yield from walk(a.menu())


def on_mac_goes_to_app_menu(action) -> bool:
    """Qt's own rule for a Mac: by role, or (no role set) by how the name starts."""
    role = action.menuRole()
    if role == Role.TextHeuristicRole:
        return action.text().replace("&", "").lower().startswith(
            ("about", "config", "options", "setting", "setup", "preference", "quit", "exit"))
    return role != Role.NoRole


def check_system(w, system: str):
    calls = []
    names = {name for _, name in MAC.values()}
    with mock.patch.object(sys, "platform", system):
        for name in names:                  # the menu keeps what it finds here
            setattr(w, name, lambda *_, n=name: calls.append(n))
        try:
            w.menuBar().clear()
            w._build_menus()
        finally:
            for name in names:
                delattr(w, name)
    mac = system == "darwin"

    tops = w.menuBar().actions()
    assert [a.text().replace("&", "") for a in tops] == MENUS, (system, [a.text() for a in tops])
    letters = [a.text().split("&")[1][0] for a in tops]
    assert len(set(letters)) == len(letters), (system, letters)     # Alt+letter opens one menu

    where: dict[str, list] = {}
    shortcuts: dict[str, str] = {}
    for top in tops:
        for a in walk(top.menu()):
            text = a.text()
            menu = APP_MENU if mac and on_mac_goes_to_app_menu(a) else top.text().replace("&", "")
            where.setdefault(text, []).append((menu, a))
            for key in a.shortcuts():
                key = key.toString()
                assert key not in shortcuts, f"{system}: {key} is on {shortcuts[key]!r} and {text!r}"
                shortcuts[key] = text

    expected = MAC if mac else SAME
    for text, found in where.items():
        menus = [m for m, _ in found]
        assert len(set(menus)) == len(menus), f"{system}: {text!r} is twice in one menu: {menus}"
        if text in expected:
            assert sorted(menus) == sorted(expected[text][0]), (system, text, menus)
        else:                               # nothing else is repeated, or moved on a Mac
            assert len(menus) == 1 and menus != [APP_MENU], (system, text, menus)
    for text, (_, name) in expected.items():
        for _, a in where[text]:
            calls.clear()
            a.trigger()
            assert calls == [name], (system, text, calls)
    print(f"ok  {system}: {len(where)} items, {len(shortcuts)} shortcuts, none twice")


def native_mac_menus() -> dict[str, list[str]]:
    """The menu bar as macOS has it: menu name -> its items' names."""
    import ctypes
    import ctypes.util
    objc = ctypes.CDLL(ctypes.util.find_library("objc"))
    objc.objc_getClass.restype = objc.sel_registerName.restype = ctypes.c_void_p
    objc.objc_getClass.argtypes = objc.sel_registerName.argtypes = [ctypes.c_char_p]
    address = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value

    def send(obj, selector, *args, returns=ctypes.c_void_p):
        fn = ctypes.CFUNCTYPE(returns, ctypes.c_void_p, ctypes.c_void_p,
                              *[ctypes.c_long] * len(args))(address)
        return fn(obj, objc.sel_registerName(selector), *args)

    def items(menu):
        return [send(menu, b"itemAtIndex:", i)
                for i in range(send(menu, b"numberOfItems", returns=ctypes.c_long))]

    def title(item):
        return (send(send(item, b"title"), b"UTF8String", returns=ctypes.c_char_p) or b"").decode()

    bar = send(send(objc.objc_getClass(b"NSApplication"), b"sharedApplication"), b"mainMenu")
    out = {}
    for n, item in enumerate(items(bar) if bar else []):
        menu = send(item, b"submenu")
        name = "app" if n == 0 else title(item)
        out[name] = [title(i) for i in items(menu)
                     if not send(i, b"isHidden", returns=ctypes.c_bool)] if menu else []
    return out


def check_native_mac(app, w):
    w.activateWindow()
    end = time.monotonic() + 3
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    menus = native_mac_menus()
    print("the real Mac menu bar:", menus)

    def count(menu, start):
        return sum(t.startswith(start) for t in menus[menu])
    for start in ("About", "Check for Updates", "Settings", "Quit"):
        assert count("app", start) == 1, (start, menus["app"])
    assert count("File", "Settings") == 1 and count("File", "Quit") == 1, menus["File"]
    assert count("Help", "About") == 0 and count("Help", "Check for Updates") == 0, menus["Help"]
    assert count("Help", "Keyboard Shortcuts") == 1, menus["Help"]
    print("ok  the real Mac menu bar")


def main():
    set_mac_menu_name(APP_MENU)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    name_mac_settings_item(app)
    dark_palette(app)
    w = MainWindow(Settings())
    w.show()
    if app.platformName() == "cocoa":
        check_native_mac(app, w)
    for system in ("win32", "linux", "darwin"):
        check_system(w, system)
    w.close()
    print("all menu tests passed")


if __name__ == "__main__":
    main()
