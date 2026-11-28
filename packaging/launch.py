"""Entry point of the packaged app (the Mac .app and the Windows .exe).

PyInstaller puts the program and its helpers (libmpv, ffmpeg, ffprobe) in one
folder.  Before the player starts, make sure it finds them there and nowhere
else, and give the app somewhere to write its messages: a packaged app has
no terminal.
"""

import os
import sys

HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))

# ffmpeg and ffprobe (and libmpv-2.dll on Windows) are found through PATH
os.environ["PATH"] = HERE + os.pathsep + os.environ.get("PATH", "")

if sys.platform == "darwin":
    import ctypes.util
    import glob

    # libs looked up by name (and those ffmpeg needs) come from the app first
    os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = HERE + ":" + os.environ.get(
        "DYLD_FALLBACK_LIBRARY_PATH", "/usr/local/lib:/usr/lib")
    _mpv = sorted(glob.glob(os.path.join(HERE, "libmpv*.dylib")))
    if _mpv:
        _find = ctypes.util.find_library
        ctypes.util.find_library = lambda name: _mpv[0] if name == "mpv" else _find(name)

if sys.stderr is None or sys.stdout is None:
    # no terminal: keep the messages in a log file the user can send us
    if sys.platform.startswith("win"):
        _logdir = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "OpenCuePlayer")
    elif sys.platform == "darwin":
        _logdir = os.path.expanduser("~/Library/Logs/OpenCuePlayer")
    else:
        _logdir = os.path.expanduser("~/.cache/opencue")
    try:
        os.makedirs(_logdir, exist_ok=True)
        _log = open(os.path.join(_logdir, "OpenCuePlayer.log"), "w", encoding="utf-8", buffering=1)
    except OSError:
        _log = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = _log
    if sys.stdout is None and not any(a.startswith("--self-test") for a in sys.argv):
        sys.stdout = _log

from opencue.app import main  # noqa: E402

raise SystemExit(main())
