"""The VIDEO OUT box: a copy of the picture on the video output, at the rate picked
in its drop-down, with no copying at all in between or when it's off.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null,gpu-dumb-mode=yes" \\
        xvfb-run -a -s "-screen 0 1280x1024x24" python -m tests.test_video_preview <white video, 4 s>

Always runs the Mac way of showing video (OPENCUE_VIDEO=embedded).
"""

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-preview-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences
os.environ["OPENCUE_VIDEO"] = "embedded"

from PySide6.QtGui import QColor, QImage, QPainter             # noqa: E402
from PySide6.QtWidgets import QApplication            # noqa: E402

from opencue import video as video_mod               # noqa: E402
from opencue.app import dark_palette                  # noqa: E402
from opencue.ui import MainWindow, Settings           # noqa: E402
from opencue.videoout import LIVE, OFF, RATE_DEFAULT, RATES, SLOW_MAX  # noqa: E402

app = QApplication(sys.argv)
dark_palette(app)
s = Settings()
s.video_windowed = True
w = MainWindow(s)
w.show()
box = w.video_box

# count every piece of copying work: the shrink (snapshot) and the read-back
shots, reads = [], []
View = video_mod._make_view_class()
video_mod._VIEW_CLASS = View
_snap, _read = View.snapshot, View._read_snapshot
View.snapshot = lambda v: (shots.append(time.monotonic()), _snap(v))[1]
View._read_snapshot = lambda v: (reads.append(time.monotonic()), _read(v))[1]
got = []
w.video.previewReady.connect(lambda i, im, ms: got.append((i, im, ms)))


def wait(seconds, until=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.005)
    return until is None


def work(seconds):
    """Copies made in the next so many seconds."""
    a, b = len(shots), len(reads)
    wait(seconds)
    return len(shots) - a, len(reads) - b


# a still image stays up, so the output keeps still while we count
half = TMP / "half.png"                                # red on top, blue below
img = QImage(640, 360, QImage.Format.Format_RGB32)
img.fill(QColor("blue"))
p = QPainter(img)
p.fillRect(0, 0, 640, 180, QColor("red"))
p.end()
img.save(str(half))
w.add_files([str(half), sys.argv[1]], None, 0)
still, clip = w.show_.cues
assert wait(30, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))

assert box.isVisible() and box.rate == RATE_DEFAULT == 2.0
assert work(2.5) == (0, 0), "nothing on the output: nothing to copy"
assert "Nothing" in box.line.text()

w.fire(still, honor_delay=True)
assert wait(10, lambda: box.picture.image is not None), "no picture arrived"
im = box.picture.image
top, low = (im.pixelColor(im.width() // 2, im.height() * k // 4) for k in (1, 3))
assert top.red() > 150 > top.blue() and low.blue() > 150 > low.red(), (top.getRgb(), low.getRgb())
assert im.width() == video_mod.PREVIEW_WIDTH and "Screen 1" in box.line.text()
print("ok  the picture on the output shows in the box, the right way up")

wait(0.6)
box.choose(5.0)
wait(0.6)                                              # the one right after a change
assert work(3.5) == (0, 0), "no work between two copies"
box.choose(1.0)
wait(0.6)
n, r = work(3.2)
assert 3 <= n <= 4 and abs(n - r) <= 1, (n, r)
assert s.preview_rate == 1.0
box.choose(LIVE)
n, r = work(2.0)
assert n > 8, n
print("ok  copies only at the rate picked")

box.choose(OFF)
wait(0.1)
assert work(1.5) == (0, 0) and not w.video._preview_timer.isActive()
assert box.picture.image is None and s.preview_rate == OFF
assert w.video.is_playing(still.id)
print("ok  Off: no copying, the video plays on")

box.choose(LIVE)
assert wait(3, lambda: box.picture.image is not None)
w.a_preview.trigger()                                  # View ▸ Video Output Preview
wait(0.1)
assert not box.isVisible() and work(1.0) == (0, 0)
w.a_preview.trigger()
assert box.isVisible() and wait(3, lambda: box.picture.image is not None)
print("ok  hiding the box stops the copying too")

w.fire(clip, honor_delay=True)                         # white: a new picture, new name
assert wait(8, lambda: box.picture.image is not None and
            box.picture.image.pixelColor(240, 200).green() > 150)
assert clip.name in box.line.text()
w.stop_all()
assert wait(8, lambda: box.picture.image is None and "Nothing" in box.line.text())
print("ok  follows the cue, and clears when the video stops")

# copies that hold the app up turn Live into stills, but don't change the saved choice
w.fire(still, honor_delay=True)
assert wait(5, lambda: box.picture.image is not None)
for _ in range(SLOW_MAX):
    w.video.previewReady.emit(0, box.picture.image, 80.0)
assert box.rate == RATE_DEFAULT and "slowing" in box.line.text() and s.preview_rate == LIVE
w.video.preview_error("test")
assert box.rate == OFF and w.video.is_playing(still.id)
print("ok  slow or failing copies back off, the video plays on")

# a video screen unplugged
s.q.setValue("video/windowed_chosen", False)
clip.screen = 1
w._screens_seen = 2
wait(0.2)
assert w._screens_lost == [1] and "Screen 2 was disconnected" in w.banner.text()
w._screens_seen = 1
wait(0.2)
assert not w._screens_lost and "disconnected" not in w.banner.text()
print("ok  says when a video screen is disconnected")

assert set(RATES) == set(box.rate_acts)
w.stop_all()
w.video.close()
print("ALL OK")
os._exit(0)
