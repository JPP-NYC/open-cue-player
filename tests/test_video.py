"""Video output test (needs libmpv and a display; runs under xvfb-run).

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_video <video file>
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QCoreApplication  # noqa: E402

from opencue.video import VideoOutput               # noqa: E402

app = QCoreApplication(sys.argv)
v = VideoOutput()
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


def window_open(screen=0):
    p = v.screens[screen].player
    try:
        return bool(p.vo_configured)
    except Exception:
        return False


assert v.available, v.unavailable_reason
assert v.play("c1", path, 0, start=1.0, end=4.0, level_db=-6, fade_in=1.0, fade_out=0.5)
wait(0.5)
assert "c1" in v.status(), v.status()
g_mid_fade = v._last_g[0]
wait(1.0)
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
assert wait(2, lambda: not window_open()), "video window still open after stop"
print("ok  stop with fade, then the video window closes")

assert v.play("c2", path, 0, start=0.0, end=1.0, level_db=0, fade_in=0, fade_out=0)
assert wait(1, window_open)
assert wait(3, lambda: not v.status())
assert wait(2, lambda: not window_open())
print("ok  end trim: video ends and the window closes")

v.configure(windowed=True, keep_black=True, screen_count=1)
assert v.play("c3", path, 0, start=0.0, end=None, level_db=0, fade_in=0, fade_out=0)
wait(0.5)
v.stop(fade=0.0)
wait(0.6)
assert v.screens[0].black and window_open(), "black screen not held"
print("ok  keep-black option holds a black screen after stop")

v.configure(windowed=True, keep_black=False, screen_count=1)
assert wait(2, lambda: not window_open())
v.set_black(True, [0])
assert wait(2, window_open)
v.set_black(False, [0])
assert wait(2, lambda: not window_open())
print("ok  black screen on/off from the menu")

ended = []
v.cueEnded.connect(ended.append)

# X on the video window (mpv sends CLOSE_WIN): the video stops and the window closes
assert v.play("x1", path, 0, start=0.0, end=None, level_db=0, fade_in=0, fade_out=0)
assert wait(2, lambda: "x1" in v.status())
assert wait(2, window_open)
v.screens[0].player.command("keypress", "CLOSE_WIN")
assert wait(2, lambda: ended == ["x1"]), ended
assert wait(2, lambda: not window_open()), "window still open after X"
assert v.status() == {}, v.status()
assert v.play("x2", path, 0, start=0.0, end=None, level_db=0, fade_in=0, fade_out=0)
assert wait(2, lambda: "x2" in v.status()), "video didn't play again after X"
v.stop(0.0)
assert wait(2, lambda: not window_open())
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

assert not errors, errors
v.close()
print("all video tests passed")
