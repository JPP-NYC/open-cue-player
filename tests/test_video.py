"""Video output test (needs libmpv and a display; runs under xvfb-run).

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_video <video file>

Add OPENCUE_VIDEO=embedded to test the macOS way (mpv draws into our own
OpenGL window) on Linux.  Under xvfb's software OpenGL, also add
gpu-dumb-mode=yes to OPENCUE_MPV_OPTS (Mesa's llvmpipe sometimes draws mpv's
normal pipeline black).  Use a bright video: the test checks the picture.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from opencue.video import VideoOutput               # noqa: E402

app = QApplication(sys.argv)
v = VideoOutput()
print("video mode:", v.mode)
v.configure(windowed=True, keep_black=False, screen_count=1)
errors = []
v.error.connect(errors.append)
path = sys.argv[1]


def wait(seconds, until=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.005)
    return until is None


def _vo(screen):
    p = v.screens[screen].player
    try:
        return bool(p.vo_configured)
    except Exception:
        return False


def window_open(screen=0):
    view = v.screens[screen].view          # embedded mode: our own window
    return _vo(screen) and (view is None or view.isVisible())


def window_closed(screen=0):
    view = v.screens[screen].view
    return not _vo(screen) and (view is None or not view.isVisible())


assert v.available, v.unavailable_reason
assert v.play("c1", path, 0, start=1.0, end=4.0, level_db=-6, fade_in=1.0, fade_out=0.5)


def file_pos(screen=0):
    try:
        return v.screens[screen].player.time_pos
    except Exception:
        return None


def pos_between(lo, hi):
    """The fade follows the position in the file, so sample by position, not by
    the clock: a slow CI runner can take over half a second just to load the file."""
    def check():
        t = file_pos()
        return t is not None and lo <= t <= hi and v._last_g is not None
    return check


assert wait(10, until=pos_between(1.4, 1.8)), ("never reached mid fade-in", file_pos())
assert "c1" in v.status(), v.status()
g_mid_fade = v._last_g[0]
assert wait(10, until=pos_between(2.1, 3.3)), ("never got past the fade-in", file_pos())
wait(0.05)                     # let the next tick apply the gain at this position
g_full = v._last_g[0]
assert 0.0 < g_mid_fade < 1.0, g_mid_fade
assert g_full == 1.0, g_full
elapsed, length, stopping = v.status()["c1"]
assert abs(length - 3.0) < 0.1, length
assert window_open()
print(f"ok  fade-in ({g_mid_fade:.2f} -> {g_full:.2f}), trimmed length {length:.2f}s")

v.stop(fade=0.5)
wait(0.25)
assert v.status()["c1"][2] is True            # stopping
assert wait(2, lambda: not v.status())
assert wait(2, window_closed), "video window still open after stop"
print("ok  stop with fade, then the video window closes")

assert v.play("c2", path, 0, start=0.0, end=1.0, level_db=0, fade_in=0, fade_out=0)
assert wait(1, window_open)
assert wait(3, lambda: not v.status())
assert wait(2, window_closed)
print("ok  end trim: video ends and the window closes")

v.configure(windowed=True, keep_black=True, screen_count=1)
assert v.play("c3", path, 0, start=0.0, end=None, level_db=0, fade_in=0, fade_out=0)
wait(0.5)
v.stop(fade=0.0)
wait(0.6)
assert v.screens[0].black and window_open(), "black screen not held"
print("ok  keep-black option holds a black screen after stop")

v.configure(windowed=True, keep_black=False, screen_count=1)
assert wait(2, window_closed)
v.set_black(True, [0])
assert wait(2, window_open)
v.set_black(False, [0])
assert wait(2, window_closed)
print("ok  black screen on/off from the menu")

ended = []
v.cueEnded.connect(ended.append)

# X on the video window (mpv sends CLOSE_WIN): the video stops and the window closes
assert v.play("x1", path, 0, start=0.0, end=None, level_db=0, fade_in=0, fade_out=0)
assert wait(2, lambda: "x1" in v.status())
assert wait(2, window_open)
v.screens[0].player.command("keypress", "CLOSE_WIN")
assert wait(2, lambda: ended == ["x1"]), ended
assert wait(2, window_closed), "window still open after X"
assert v.status() == {}, v.status()
assert v.play("x2", path, 0, start=0.0, end=None, level_db=0, fade_in=0, fade_out=0)
assert wait(2, lambda: "x2" in v.status()), "video didn't play again after X"
v.stop(0.0)
assert wait(2, window_closed)
print("ok  X on the video window stops the video and closes it; video plays again after")

# Player quits by itself: it's destroyed properly (no frozen window), STOP still fine
assert v.play("x3", path, 0, start=0.0, end=None, level_db=0, fade_in=0, fade_out=0)
assert wait(2, lambda: "x3" in v.status())
assert wait(2, window_open)
old_player = v.screens[0].player
old_player.command("quit")
assert wait(2, lambda: v.screens[0].player is None), "dead player not cleaned up"
assert "x3" in ended and v.status() == {}
v.stop(0.5)
assert v.play("x4", path, 0, start=0.0, end=None, level_db=0, fade_in=0, fade_out=0)
assert wait(3, lambda: "x4" in v.status()), "video didn't play again after the player quit"
v.stop(0.0)
print("ok  a player that quits is destroyed (window gone) and video keeps working")

if v.mode == "embedded":
    # our own OpenGL window: the picture is really drawn, keys and X work
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    keys = []
    v.keyPressed.connect(keys.append)
    ended.clear()
    assert v.play("e1", path, 0, start=0.0, end=None, level_db=0, fade_in=0, fade_out=0)
    assert wait(3, window_open)
    wait(0.8)
    view = v.screens[0].view
    img = view.grabFramebuffer()
    lit = max(max(img.pixelColor(img.width() * i // 4, img.height() * j // 4).getRgb()[:3])
              for i in (1, 2, 3) for j in (1, 2, 3))
    assert lit > 40, "the video window stayed black"
    QTest.keyClick(view, Qt.Key.Key_Space)
    QTest.keyClick(view, Qt.Key.Key_Escape)
    assert wait(1, lambda: keys == ["go", "stop"]), keys
    view.close()                                  # the window's X
    assert wait(2, lambda: ended == ["e1"]), ended
    assert wait(2, window_closed), "embedded window still open after X"
    print("ok  embedded window: picture drawn, Space/Esc reach the app, X stops the video")

assert not errors, errors
v.close()
print("all video tests passed")
