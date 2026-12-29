"""Volume points on an audio cue's volume line (0.18.8): saved and cleaned, played by
the engine (straight lines between points, held before the first and after the
last, fades on top, live while playing), and edited in the waveform: double-click
the line to add one, drag it, double-click it to type a level, right-click to add
or delete; Show Mode locks them, Undo takes them back, Reverse mirrors them, and a
group's timeline draws them.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_volume_points
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-volume-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QContextMenuEvent, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest                      # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QDoubleSpinBox, QMenu  # noqa: E402

import opencue.ui as ui_mod                           # noqa: E402
from opencue import history                           # noqa: E402
from opencue.app import dark_palette                  # noqa: E402
from opencue.engine import AudioEngine, Voice, envelope  # noqa: E402
from opencue.model import (Cue, Show, clean_volume_points, gain_db, volume_at,  # noqa: E402
                           volume_gain)
from opencue.ui import KeyFilter, MainWindow, Settings  # noqa: E402

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))
L, NONE, SHIFT = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier
RATE = 48000


class Flat:
    """A sound at 0.5 all the way (easy to read a gain off), without a file."""
    rate = RATE
    frames = RATE * 4
    data = np.full((RATE * 4, 2), 0.5, dtype=np.float32)

    def pretouch(self, *_a, **_k):
        pass


def test_model():
    pts = clean_volume_points([{"t": 3.0, "db": -6.04}, {"t": 1.00049, "db": 3.0},
                               {"t": 2, "db": -99}, {"t": "x", "db": 0}, {"db": -3},
                               {"t": 3.0, "db": -12.0}])
    assert pts == [{"t": 1.0, "db": 0.0}, {"t": 2.0, "db": -60.0}, {"t": 3.0, "db": -12.0}], pts
    assert volume_at([], 5.0) == 1.0
    assert volume_at(pts, 0.0) == 1.0 and volume_at(pts, 1.5) == 0.5      # straight, in gain
    assert volume_at(pts, 2.0) == 0.0 and abs(volume_at(pts, 9.0) - volume_gain(-12.0)) < 1e-12
    assert gain_db(0.5) == -6.0 and gain_db(0.0) == -60.0 and gain_db(1.0) == 0.0
    assert volume_gain(-60.0) == 0.0 and volume_gain(0.0) == 1.0

    # saved and read back; a video cue (or junk) has none
    a = Cue("audio", path="/x/a.wav", volume_points=[{"t": 2.0, "db": -6.0}, {"t": 1.0, "db": 0.0}])
    v = Cue("video", path="/x/v.mp4", volume_points=[{"t": 1.0, "db": -6.0}])
    s = Show(cues=[a, v])
    text = s.to_json(None)
    back = Show.from_data(json.loads(text), Path("/"), None)
    assert back.cues[0].volume_points == [{"t": 1.0, "db": 0.0}, {"t": 2.0, "db": -6.0}]
    assert back.cues[1].volume_points == [] and back.cues[1].volume_line() == []
    data = json.loads(text)
    data["cues"][0]["volume_points"] = "junk"
    assert Show.from_data(data, Path("/"), None).cues[0].volume_points == []
    del data["cues"][0]["volume_points"]                       # a show saved before 0.18.8
    assert Show.from_data(data, Path("/"), None).cues[0].volume_points == []
    after = json.loads(text)
    after["cues"][0]["volume_points"] = [{"t": 1.0, "db": -3.0}]
    assert "volume points" in history.describe(text, json.dumps(after))
    print("ok  volume points: cleaned, held before the first and after the last, saved and read back")


def test_engine():
    assert envelope([], RATE) == (None, None)
    assert envelope([(1.0, 1.0), (2.0, 1.0)], RATE) == (None, None)    # changes nothing: skipped
    # 0 dB at 1 s down to -6 dB (gain 0.5) at 2 s, then held
    line = [(1.0, 1.0), (2.0, 0.5)]
    v = Voice("a", Flat(), 0.0, None, 0.0, 0.0, 0.0, volume=line)
    out = np.zeros((3 * RATE, 2), dtype=np.float32)
    v.render(out, 3 * RATE)
    x = out[:, 0]
    assert abs(x[int(0.5 * RATE)] - 0.5) < 1e-6                 # before the first point: held
    assert abs(x[int(1.5 * RATE)] - 0.375) < 1e-4               # halfway between: straight
    assert abs(x[int(2.5 * RATE)] - 0.25) < 1e-6                # after the last point: held
    assert np.all(np.diff(x[RATE:2 * RATE]) <= 1e-7)            # smooth, no steps up

    # the fades still work on top, and the level; from the middle of the file too
    v = Voice("b", Flat(), 0.0, 3.0, -6.0, 0.5, 0.5, volume=[(0.0, 0.5)], from_s=1.0)
    out = np.zeros((RATE, 2), dtype=np.float32)
    v.render(out, RATE)
    g = 10 ** (-6 / 20)
    assert abs(out[RATE // 2, 0] - 0.5 * 0.5 * g) < 1e-4, out[RATE // 2, 0]
    out[:] = 0
    v.render(out, RATE)                                          # 2 s .. 3 s: the fade out
    assert out[-1, 0] < 1e-3 and out[0, 0] > 0.1

    # a vamp loop keeps following the line by place in the file
    v = Voice("c", Flat(), 0.0, None, 0.0, 0.0, 0.0, vamp=(1.0, 1.5), volume=[(1.0, 1.0), (1.5, 0.0)])
    out = np.zeros((2 * RATE, 2), dtype=np.float32)
    v.render(out, 2 * RATE)                                      # 0..1.5, then 1.0..1.5 again
    assert abs(out[int(1.25 * RATE), 0] - 0.25) < 1e-3 and abs(out[int(1.75 * RATE), 0] - 0.25) < 1e-3

    # live: a playing cue follows an edited line at once (and back to none)
    e = AudioEngine(rate=RATE, blocksize=480)
    e.play("d", Flat(), 0.0, None, 0.0, 0.0, 0.0)
    buf = np.zeros((480, 2), dtype=np.float32)
    e._callback(buf, 480, None, None)
    assert abs(buf[-1, 0] - 0.5) < 1e-6
    e.set_volume("d", [(0.0, 0.5)])
    e._callback(buf, 480, None, None)
    assert abs(buf[-1, 0] - 0.25) < 1e-6
    e.set_volume("d", [])
    e._callback(buf, 480, None, None)
    assert abs(buf[-1, 0] - 0.5) < 1e-6
    e.play("e", Flat(), 0.0, None, 0.0, 0.0, 0.0, volume=[(0.0, 0.0)])     # silent all the way
    e.set_volume("d", [(0.0, 0.0)])
    e._callback(buf, 480, None, None)
    assert np.all(buf == 0.0)
    print("ok  engine: plays the volume line (with fades, level, vamp), follows edits while playing")


def make_wav(name, seconds):
    t = np.arange(int(seconds * 44100)) / 44100
    x = (0.3 * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * t))).astype(np.float32)
    p = TMP / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(p, np.stack([x, x], axis=1), 44100)
    return str(p)


def test_window():
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)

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
    w.add_files([make_wav("Song.wav", 10.0), make_wav("Bed.wav", 6.0)], None, 0)
    assert wait(15, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    song, bed = w.show_.cues
    song.start, song.end, song.fade_in, song.fade_out = 1.0, 9.0, 1.0, 1.0
    w._commit_undo()
    w.select_cue(song.id)
    wv = w.inspector.wave
    assert wait(3, lambda: wv.loaded and wv.points_on)
    wait(0.3)
    live = []
    real_live = w.volume_live
    w.volume_live = lambda c: (live.append([dict(p) for p in c.volume_points]), real_live(c))

    def at(t, gain=None):
        g = wv.env(t) if gain is None else gain
        return QPoint(int(round(wv._x(t))), int(round(wv._vy(g))))

    def drag(p0, p1, mods=NONE):
        QTest.mousePress(wv, L, mods, p0)
        for k in range(1, 9):                       # (QTest.mouseMove can't hold Shift)
            q = QPointF(p0 + (p1 - p0) * (k / 8))
            QApplication.sendEvent(wv, QMouseEvent(QEvent.Type.MouseMove, q, wv.mapToGlobal(q),
                                                   Qt.MouseButton.NoButton, L, mods))
            wait(0.01)
        QTest.mouseRelease(wv, L, mods, p1)
        wait(0.1)

    # ------------------------------------------------------------ double-click the line
    QTest.mouseDClick(wv, L, NONE, at(4.0))
    wait(0.1)
    assert len(song.volume_points) == 1, song.volume_points
    pt = song.volume_points[0]
    assert abs(pt["t"] - 4.0) < 0.05 and pt["db"] == 0.0, pt
    assert live and live[-1] == song.volume_points
    QTest.mouseDClick(wv, L, NONE, at(6.0))
    wait(0.1)
    assert len(song.volume_points) == 2 and w.inspector.wave.points == song.volume_points
    # a double-click away from the line still plays from there (and adds nothing)
    played = []
    real_fire = w.fire
    w.fire = lambda c, **k: played.append(k.get("from_pos"))
    QTest.mouseDClick(wv, L, NONE, at(5.0, 0.3))
    wait(0.1)
    w.fire = real_fire
    assert len(song.volume_points) == 2 and played and abs(played[0] - 5.0) < 0.05, played
    print("ok  double-click the volume line adds a point on it (heard at once); elsewhere still plays")

    # ------------------------------------------------------------ drag a point
    w._commit_undo()
    t1 = song.volume_points[1]["t"]
    drag(wv.point_pos(1).toPoint(), at(t1, 0.5))
    p1 = song.volume_points[1]
    assert abs(p1["db"] - (-6.0)) <= 0.3 and abs(p1["t"] - t1) < 0.05, p1
    assert abs(wv.env(t1) - 0.5) < 0.02 and abs(wv.env(9.5) - wv.env(t1)) < 1e-9   # held after it
    assert live[-1] == song.volume_points
    # down to the bottom = silent; never past the point before it
    drag(wv.point_pos(1).toPoint(), at(2.0, 0.0) + QPoint(0, 20))
    p1 = song.volume_points[1]
    assert p1["db"] == -60.0 and abs(p1["t"] - (song.volume_points[0]["t"] + 0.01)) < 0.002, \
        song.volume_points
    drag(wv.point_pos(1).toPoint(), at(6.0, 0.5))
    # Shift: a tenth as far
    before = dict(song.volume_points[1])
    p0 = wv.point_pos(1).toPoint()
    drag(p0, p0 + QPoint(0, -30), SHIFT)
    gained = volume_gain(song.volume_points[1]["db"]) - volume_gain(before["db"])
    full = 30 / (wv._area().bottom() - wv._vol_top())          # what 30 px would be without Shift
    assert 0.05 * full < gained < 0.2 * full, (gained, full)
    shot = SHOTS / "volume-points-1-waveform.png"
    wv._hover_point = 1
    wv.update()
    wait(0.1)
    w.inspector.grab().save(str(shot))
    print("ok  drag a point: up / down = level (bottom = silent), left / right never past "
          "its neighbors, Shift fine")

    # ------------------------------------------------------------ the fade squares sit on the line
    h = wv._handles()
    assert abs(h["fade_out"].y() - wv._vy(wv.env(song.end - song.fade_out))) < 0.01
    assert wv._hit(h["fade_out"]) == "fade_out"

    # ------------------------------------------------------------ right-click, dialog
    shown = []

    class NoWaitMenu(QMenu):
        def exec(self, *a, **k):
            shown.append({x.text().split("\t")[0]: x for x in self.actions() if x.text()})

    def right_click(point):
        QApplication.sendEvent(wv, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point,
                                                     wv.mapToGlobal(point)))
        wait(0.2)
        return shown[-1]

    real_menu, ui_mod.QMenu = ui_mod.QMenu, NoWaitMenu
    menu = right_click(at(8.0, 0.2))
    add = next(k for k in menu if k.startswith("Add volume point here"))
    menu[add].trigger()
    wait(0.1)
    assert len(song.volume_points) == 3 and abs(song.volume_points[2]["t"] - 8.0) < 0.05
    menu = right_click(wv.point_pos(2).toPoint())
    assert "Delete this volume point" in menu and not any(k.startswith("Add volume") for k in menu)
    assert not any(k.startswith("Rename / move marker") for k in menu)
    menu["Delete this volume point"].trigger()
    wait(0.1)
    assert len(song.volume_points) == 2
    ui_mod.QMenu = real_menu

    def answer(level=None, delete=False):
        def go():
            dlg = next(x for x in app.topLevelWidgets() if isinstance(x, QDialog) and x.isVisible())
            if delete:
                dlg.done(2)
                return
            dlg.findChildren(QDoubleSpinBox)[0].setValue(level)
            dlg.accept()
        QTimer.singleShot(200, go)

    answer(-12.0)
    QTest.mouseDClick(wv, L, NONE, wv.point_pos(0).toPoint())
    wait(0.3)
    assert song.volume_points[0]["db"] == -12.0, song.volume_points
    answer(delete=True)
    w.inspector.edit_volume_point(0)
    wait(0.3)
    assert len(song.volume_points) == 1
    print("ok  right-click: add / delete a point; double-click a point to type its level or delete it")

    # ------------------------------------------------------------ undo, Show Mode
    w._commit_undo()
    keep = [dict(p) for p in song.volume_points]
    w.inspector.delete_all_volume_points()
    assert song.volume_points == [] and wv.points == []
    w._commit_undo()
    w.undo()
    wait(0.3)
    song = w.show_.find(song.id)
    assert song.volume_points == keep, (song.volume_points, keep)
    wait(0.3, lambda: w.inspector.wave.points == keep)
    assert w.inspector.wave.points == keep
    w.set_show_mode(True)
    wait(0.2)
    QTest.mouseDClick(wv, L, NONE, at(3.0))
    drag(wv.point_pos(0).toPoint(), at(3.0, 0.9))
    assert song.volume_points == keep and not w.inspector.add_volume_point(2.0)
    w.set_show_mode(False, ask=False)
    print("ok  Undo brings points back; Show Mode locks them")

    # ------------------------------------------------------------ a region (4 points), as in Mixbus
    w.inspector.delete_all_volume_points()
    shown.clear()
    ui_mod.QMenu = NoWaitMenu
    menu = right_click(at(4.0))
    add = next(k for k in menu if k.startswith("Add a volume region here"))
    assert "Add a volume region between the markers around here" not in menu     # (no markers)
    menu[add].trigger()
    wait(0.1)
    vp = song.volume_points
    assert [p["db"] for p in vp] == [0.0] * 4, vp                 # on the line: nothing changes yet
    assert abs(vp[0]["t"] - 4.0) < 0.05 and vp[3]["t"] - vp[0]["t"] == 2.0, vp   # a fifth of the view
    assert abs((vp[1]["t"] - vp[0]["t"]) - 0.2) < 0.002, vp
    # drag the line between the middle two: both go down together, the ends stay
    mid = (vp[1]["t"] + vp[2]["t"]) / 2
    assert wv._hit(QPointF(at(mid))) == "s:1"
    drag(at(mid), at(mid, 0.25))
    vp = song.volume_points
    assert vp[0]["db"] == 0.0 and vp[3]["db"] == 0.0 and vp[1]["db"] == vp[2]["db"], vp
    assert abs(vp[1]["db"] - (-12.0)) <= 0.5, vp
    assert abs(wv.env(mid) - 0.25) < 0.02 and live[-1] == vp
    times = [p["t"] for p in vp]
    drag(at(mid), at(mid, 0.0) + QPoint(0, 30))                 # down to silent, not past it
    assert [p["t"] for p in song.volume_points] == times
    assert song.volume_points[1]["db"] == -60.0 == song.volume_points[2]["db"]
    drag(at(mid), at(mid, 0.5))
    # a sloped stretch keeps its slope; a click on the line (no move) sets the green point
    drag(wv.point_pos(2).toPoint(), at(vp[2]["t"], 0.3))
    g1, g2 = volume_gain(song.volume_points[1]["db"]), volume_gain(song.volume_points[2]["db"])
    drag(at(mid), at(mid) + QPoint(0, -10))
    n1, n2 = volume_gain(song.volume_points[1]["db"]), volume_gain(song.volume_points[2]["db"])
    assert abs((n1 - g1) - (n2 - g2)) < 0.01 and n1 > g1, (g1, g2, n1, n2)
    QTest.mouseClick(wv, L, NONE, at(mid))
    wait(0.1)
    assert abs(wv.cursor - mid) < 0.05
    # double-click on the line between two points still adds a point there
    QTest.mouseDClick(wv, L, NONE, at(vp[0]["t"] + 0.1))
    wait(0.1)
    assert len(song.volume_points) == 5
    # no room: a region over other points is refused
    assert not w.inspector.add_volume_region(4.5)
    assert len(song.volume_points) == 5
    w.inspector.delete_all_volume_points()
    # between two markers: the region fits between them
    song.markers = [{"t": 2.0, "name": ""}, {"t": 7.0, "name": "announcement over"}]
    wv.set_markers(song.markers)
    menu = right_click(at(3.0))
    menu["Add a volume region between the markers around here"].trigger()
    wait(0.1)
    assert [p["t"] for p in song.volume_points] == [2.0, 3.0, 6.0, 7.0], song.volume_points
    ui_mod.QMenu = real_menu
    drag(at(4.5), at(4.5, 0.25))
    wv._hover_seg = 1
    wv.update()
    wait(0.1)
    w.inspector.grab().save(str(SHOTS / "volume-points-3-region.png"))
    w.set_show_mode(True)
    wait(0.2)
    before = [dict(p) for p in song.volume_points]
    drag(at(4.5), at(4.5, 0.9))
    assert song.volume_points == before and wv._hit(QPointF(at(4.5))) is None
    w.set_show_mode(False, ask=False)
    print("ok  a region: 4 points (from the click, or between markers); drag the line between "
          "the middle two to move both; refused over other points; locked in Show Mode")

    # ------------------------------------------------------------ a group's timeline draws them
    song.volume_points = [{"t": 3.0, "db": 0.0}, {"t": 5.0, "db": -6.0}]
    w.tree.clearSelection()
    w.items[song.id].setSelected(True)
    w.items[bed.id].setSelected(True)
    g = w.group_selected()
    wait(0.3)
    lanes = w.group_lanes(g)
    ln = next(x for x in lanes if x.cue_id == song.id)
    assert ln.volume == [{"t": 2.0, "db": 0.0}, {"t": 4.0, "db": -6.0}], ln.volume   # from the bar's start
    assert next(x for x in lanes if x.cue_id == bed.id).volume == []
    w.select_cue(g.id)
    wait(0.5)
    w.inspector.grab().save(str(SHOTS / "volume-points-2-group.png"))
    print("ok  a group's timeline draws each cue's volume line")

    # ------------------------------------------------------------ Reverse mirrors them
    song.volume_points = [{"t": 0.5, "db": -20.0}, {"t": 3.0, "db": 0.0}, {"t": 5.0, "db": -6.0}]
    old_at = {t: volume_at(song.volume_points, t) for t in (1.0, 3.0, 5.0, 9.0)}
    assert wait(5, lambda: w.media.state(song) == "ready")
    assert w.reverse_cue(song)
    vp = song.volume_points                         # new file: 8 s, t' = 9 - t
    for t, gain in old_at.items():
        assert abs(volume_at(vp, 9.0 - t) - gain) < 0.002, (t, gain, vp)
    print("ok  Reverse mirrors the volume points (what a point past a trim held is kept)")
    print("all volume point tests passed")
    os._exit(0)                       # no "save changes?" question at the end


if __name__ == "__main__":
    test_model()
    test_engine()
    test_window()
