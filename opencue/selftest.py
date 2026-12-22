"""Self-test: check that every part the player needs is there and works.

    OpenCuePlayer --self-test[=report.txt] [--video]

Prints a short report (and writes it to report.txt if given) and exits with
0 when everything needed is there, 1 when something is missing.  Used by the
GitHub build to check the packaged Mac and Windows apps; also handy when
someone reports that "nothing plays".  With --video it also plays a short
test clip and checks that the picture reaches the screen.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import traceback


def _first_line(cmd) -> str:
    flags = 0x08000000 if sys.platform.startswith("win") else 0
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=30, creationflags=flags)
    return (out.stdout or out.stderr).strip().splitlines()[0]


def run(argv) -> int:
    report_path = next((a.split("=", 1)[1] for a in argv if a.startswith("--self-test=")), None)
    lines: list[str] = []
    failed: list[str] = []

    def check(name, fn, required=True):
        try:
            lines.append(f"ok    {name}: {fn()}")
        except Exception as exc:
            lines.append(f"{'FAIL' if required else 'note'}  {name}: {exc}")
            if required:
                failed.append(name)
                lines.append("      " + traceback.format_exc().strip().splitlines()[-1])

    from opencue import __version__
    lines.append(f"Open Cue Player {__version__} on {platform.platform()}, "
                 f"Python {platform.python_version()} ({platform.machine()})")
    if getattr(sys, "frozen", False):
        lines.append(f"packaged app, files in {getattr(sys, '_MEIPASS', '?')}")

    def qt():
        import PySide6
        from PySide6 import QtCore, QtGui, QtOpenGLWidgets, QtWidgets
        assert QtGui and QtWidgets and QtOpenGLWidgets
        return f"PySide6 {PySide6.__version__}, Qt {QtCore.qVersion()}"

    def numpy():
        import numpy as np
        return np.__version__

    def audio_out():
        import sounddevice as sd
        devs = sd.query_devices()
        outs = sum(1 for d in devs if d["max_output_channels"] > 0)
        return f"{sd.get_portaudio_version()[1]}, {outs} output device(s)"

    def audio_files():
        import soundfile as sf
        import soxr
        return f"libsndfile {sf.__libsndfile_version__}, soxr {soxr.__version__}"

    def video():
        import mpv
        from opencue.video import default_mode
        p = mpv.MPV(vo="null", ao="null")
        try:
            ver = p.mpv_version
        finally:
            p.terminate()
        return f"{ver}, shown the {default_mode()} way"

    def tool(name):
        def fn():
            path = shutil.which(name)
            if not path:
                raise RuntimeError(f"{name} not found")
            return _first_line([path, "-version"])[:60]
        return fn

    def fonts():
        from opencue.theme import FONT_DIR
        found = sorted(f.name for f in FONT_DIR.glob("*.ttf"))
        if not found:
            raise RuntimeError(f"no fonts in {FONT_DIR}")
        return f"{len(found)} Atkinson Hyperlegible files (High contrast look)"

    def qr_code():
        import segno
        return f"segno {segno.__version__} (the web remote's QR code)"

    def midi():
        import rtmidi
        return f"python-rtmidi {rtmidi.version.version}"

    check("Qt", qt)
    check("numpy", numpy)
    check("audio output (PortAudio)", audio_out)
    check("audio files", audio_files)
    check("video (libmpv)", video)
    if not (sys.platform.startswith("linux")
            and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))):
        check("screens", _screens, required=False)
    check("ffmpeg", tool("ffmpeg"))
    check("ffprobe", tool("ffprobe"), required=False)
    check("fonts", fonts, required=False)
    check("QR code", qr_code, required=False)
    if sys.platform.startswith("linux"):
        lines.append("ok    MIDI: ALSA devices, built in")
    else:
        check("MIDI", midi)

    if "--video" in argv:
        check("video on screen", _video_on_screen)

    lines.append("SELF-TEST PASSED" if not failed else f"SELF-TEST FAILED: {', '.join(failed)}")
    text = "\n".join(lines) + "\n"
    if report_path:
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(text)
    if sys.stdout is not None:
        sys.stdout.write(text)
        sys.stdout.flush()
    return 0 if not failed else 1


def _screens() -> str:
    """The screens as the screen menu numbers them (and, on Windows, the
    number mpv gets for each, which can differ: issue #4)."""
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([sys.argv[0]])
    from opencue.video import mpv_screen
    out = []
    for i, sc in enumerate(QApplication.screens()):
        g = sc.geometry()
        text = f"Screen {i + 1} {sc.name()} {g.width()}×{g.height()} at {g.x()},{g.y()}"
        if sys.platform == "win32":
            text += f" (mpv --screen={mpv_screen(i)})"
        out.append(text)
    return "; ".join(out) or "none found"


def _video_on_screen() -> str:
    """Play a white test clip in a window; check the picture really shows."""
    import locale

    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([sys.argv[0]])
    locale.setlocale(locale.LC_NUMERIC, "C")
    from opencue.video import VideoOutput

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("needs ffmpeg to make the test clip")
    clip = os.path.join(tempfile.mkdtemp(), "white.mp4")
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "color=white:s=320x180:d=3:r=25",
                    "-pix_fmt", "yuv420p", clip], check=True, timeout=60,
                   creationflags=0x08000000 if sys.platform.startswith("win") else 0)

    v = VideoOutput()
    v.configure(windowed=True, keep_black=False, screen_count=1)
    errors = []
    v.error.connect(errors.append)

    def wait(sec, until=None):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.01)
        return until is None

    try:
        if not v.play("test", clip, 0, start=0.0, end=None, level_db=0, fade_in=0, fade_out=0):
            raise RuntimeError(errors[-1] if errors else "could not start")
        s = v.screens[0]
        if not wait(10, lambda: "test" in v.status()):
            raise RuntimeError(errors[-1] if errors else "the clip never started")
        wait(1.0)
        if s.view is None:                      # native: mpv's own window
            if not s.player.vo_configured:
                raise RuntimeError("mpv's video window did not open")
            return "mpv's own window opened"
        img = s.view.grabFramebuffer()
        lit = max(max(img.pixelColor(img.width() * i // 4, img.height() * j // 4).getRgb()[:3])
                  for i in (1, 2, 3) for j in (1, 2, 3))
        if lit <= 40:
            raise RuntimeError("the video window stayed black")
        return f"picture drawn in our window (brightness {lit})"
    finally:
        v.close()
