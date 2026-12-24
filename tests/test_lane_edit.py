"""Edit a cue in a group's timeline like in its own waveform (0.18.7): the fade
squares (snapping to the other cues, never crossing), Ctrl+drag to slide the
sound inside the bar, and the right-click level and fade shape; Show Mode
locks them; Undo takes them back.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_lane_edit
"""

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-lane-edit-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtCore import QPoint, Qt                 # noqa: E402
from PySide6.QtTest import QTest                      # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QSlider, QWidgetAction  # noqa: E402

from opencue.app import dark_palette                  # noqa: E402
from opencue.timeline import shape_gain               # noqa: E402
from opencue.ui import KeyFilter, MainWindow, Settings  # noqa: E402

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))
L, NONE, CTRL = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier


def make_wav(name, seconds, freq):
    t = np.arange(int(seconds * 44100)) / 44100
    x = (0.3 * np.sin(2 * np.pi * freq * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * t))).astype(np.float32)
    p = TMP / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(p, np.stack([x, x], axis=1), 44100)
    return str(p)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)
    for shape in ("linear", "smooth", "scurve", "equal"):
        assert shape_gain(0.0, shape) == 0.0 and abs(shape_gain(1.0, shape) - 1.0) < 1e-9

    def wait(seconds, until=None):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.01)
        return until is None

    w = MainWindow(Settings())
    app.installEventFilter(KeyFilter(w))
    w.resize(1300, 900)
    w.show()
    w.activateWindow()
    wait(1.5, lambda: w.isActiveWindow())
    w.add_files([make_wav("Song.wav", 6.0, 220), make_wav("Bed.wav", 8.0, 330)], None, 0)
    assert wait(15, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    song, bed = w.show_.cues
    bed.end, bed.delay = 6.0, 4.0                    # 6 s of an 8 s file, starting 4 s after GO
    w.tree.clearSelection()
    w.items[song.id].setSelected(True)
    w.items[bed.id].setSelected(True)
    g = w.group_selected()
    wait(0.2)
    w.select_cue(song.id)                             # the song's own panel shows its fades
    w.open_timeline()
    tw = w.timeline_win
    tw.resize(1200, 420)
    wait(0.6)
    tl = tw.timeline
    pps = tl._px_per_s()

    def lane(cue):
        return next(x for x in tl.lanes if x.cue_id == cue.id)

    def bar(cue):
        x = lane(cue)
        return tl._bar(tl.lanes.index(x), x)

    def handle(cue, side):
        c = tl._fade_handles(lane(cue), bar(cue))[side]
        return QPoint(int(round(c.x())), int(round(c.y())))

    def drag(p0, p1, mods=NONE):
        QTest.mousePress(tl, L, mods, p0)
        QTest.mouseMove(tl, QPoint((p0.x() + p1.x()) // 2, p0.y()))
        QTest.mouseMove(tl, p1)
        wait(0.05)
        QTest.mouseRelease(tl, L, mods, p1)
        wait(0.3)

    # ------------------------------------------------------------ the squares show on the bar under the mouse
    assert tl._fade_handles(lane(song), bar(song)) is not None
    QTest.mouseMove(tl, bar(song).center().toPoint())
    wait(0.1)
    assert tl._hover == song.id
    assert tl._fade_at(handle(song, "in")) == (lane(song), "in")
    assert tl._fade_at(handle(song, "out")) == (lane(song), "out")
    tw.grab().save(str(SHOTS / "lane-edit-1-squares.png"))

    # ------------------------------------------------------------ fade in
    w._commit_undo()
    p0 = handle(song, "in")
    drag(p0, QPoint(int(tl._x(1.5)), p0.y()))
    assert abs(song.fade_in - 1.5) < 0.03, song.fade_in
    assert song.delay == 0.0 and song.start == 0.0 and song.end is None   # nothing else moved
    assert abs(w.inspector.fade_in.value() - song.fade_in) < 1e-6          # the panel follows
    print("ok  drag the fade-in square: the fade in, and the cue's panel follows")

    # ------------------------------------------------------------ fade out snaps to the bed coming in
    p0 = handle(song, "out")
    drag(p0, QPoint(int(tl._x(4.0)) + 3, p0.y()))
    assert song.fade_out == 2.0, song.fade_out          # snapped: the fade starts where the bed does
    print("ok  drag the fade-out square: it snaps to the cue coming in (a crossfade)")

    # ------------------------------------------------------------ the fades never cross
    p0 = handle(song, "in")
    drag(p0, QPoint(int(tl._x(5.8)), p0.y()))
    assert abs(song.fade_in + song.fade_out - 6.0) < 1e-6 and song.fade_out == 2.0, \
        (song.fade_in, song.fade_out)
    w.undo()                                            # all three drags: one step back
    wait(0.3)
    song = w.show_.find(song.id)
    bed = w.show_.find(bed.id)
    g = w.show_.find(g.id)
    assert song.fade_in == 0.0 and song.fade_out == 0.0, (song.fade_in, song.fade_out)
    print("ok  the fade in stops where the fade out starts; Undo takes the fades back")

    # ------------------------------------------------------------ Ctrl+drag: the sound slides inside the bar
    w.select_cue(g.id)
    wait(0.3)
    r = bar(bed)
    p0 = QPoint(int(r.center().x()), int(r.center().y()) + 6)
    drag(p0, p0 - QPoint(int(round(1.0 * pps)), 0), CTRL)    # drag left: later sound comes in
    assert abs(bed.start - 1.0) < 0.03 and abs(bed.end - (bed.start + 6.0)) < 1e-6, (bed.start, bed.end)
    assert bed.delay == 4.0                             # the bar didn't move
    r = bar(bed)
    p0 = QPoint(int(r.center().x()), int(r.center().y()) + 6)
    drag(p0, p0 - QPoint(int(round(5.0 * pps)), 0), CTRL)    # far: stops at the file's end
    assert bed.start == 2.0 and bed.end is None, (bed.start, bed.end)
    drag(p0, p0 + QPoint(int(round(9.0 * pps)), 0), CTRL)    # the other way: the file's start
    assert bed.start == 0.0 and bed.end == 6.0 and bed.delay == 4.0, (bed.start, bed.end)
    print("ok  Ctrl+drag slides the sound inside the bar, not past either end of the file")

    # ------------------------------------------------------------ right-click: level and fade shape
    m = QMenu(w)
    w._level_action(m, bed)
    act = next(a for a in m.actions() if isinstance(a, QWidgetAction))
    slider = act.defaultWidget().findChild(QSlider)
    slider.setValue(-12)                                # −6 dB
    wait(0.1)
    assert bed.level_db == -6.0 and lane(bed).level_db == -6.0, bed.level_db
    w.set_lane_shape(bed, "equal")
    wait(0.2)
    assert bed.fade_shape == "equal" and lane(bed).fade_shape == "equal"
    p0 = handle(bed, "in")
    drag(p0, QPoint(int(tl._x(5.0)), p0.y()))
    tw.grab().save(str(SHOTS / "lane-edit-2-level-shape.png"))
    print("ok  right-click a lane: level (heard at once) and fade shape, said and drawn on the bar")

    # ------------------------------------------------------------ Show Mode locks it all
    w.set_show_mode(True)
    wait(0.2)
    assert tl.locked
    fi, start = bed.fade_in, bed.start
    p0 = handle(bed, "in")
    drag(p0, QPoint(int(tl._x(6.5)), p0.y()))
    r = bar(bed)
    p0 = QPoint(int(r.center().x()), int(r.center().y()) + 6)
    drag(p0, p0 - QPoint(int(round(1.0 * pps)), 0), CTRL)
    assert bed.fade_in == fi and bed.start == start and bed.delay == 4.0
    w.set_show_mode(False, ask=False)
    print("ok  Show Mode locks the fade squares and Ctrl+drag")

    print("all lane edit tests passed")
    os._exit(0)                       # no "save changes?" question at the end


if __name__ == "__main__":
    main()
