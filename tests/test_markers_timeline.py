"""Markers (issue #9), the playing strip (issue #10) and the Timeline window.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_markers_timeline
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-markers-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtCore import QPoint, Qt, QTimer         # noqa: E402
from PySide6.QtTest import QTest                      # noqa: E402
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QLineEdit  # noqa: E402

from opencue.app import dark_palette                  # noqa: E402
from opencue.model import Show                        # noqa: E402
from opencue.ui import KeyFilter, MainWindow, Settings  # noqa: E402

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))


def make_wav(name, seconds, freq):
    t = np.arange(int(seconds * 44100)) / 44100
    env = np.minimum(1, np.minimum(t / 0.05, (seconds - t) / 0.05))
    x = (0.4 * np.sin(2 * np.pi * freq * t) * env * (0.55 + 0.45 * np.sin(2 * np.pi * 0.6 * t))
         ).astype(np.float32)
    p = TMP / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(p, np.stack([x, x * 0.8], axis=1), 44100)
    return str(p)


def main():
    app = QApplication(sys.argv)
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

    s = Settings()
    s.edit_go_stays = False      # these tests check GO moving the marker on
    s.channels = 8
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.show()
    w.activateWindow()
    wait(2, lambda: w.isActiveWindow())

    song = make_wav("Walk-in music.wav", 8.0, 220)
    hit = make_wav("Thunder.wav", 2.0, 110)
    pad = make_wav("Pad.wav", 6.0, 330)
    w.add_files([song, hit, pad], None, 0)
    assert wait(15, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    c_song, c_hit, c_pad = w.show_.cues
    insp, wave = w.inspector, w.inspector.wave

    # ------------------------------------------------------------ markers (#9)
    w.select_cue(c_song.id)
    wait(0.2)
    assert insp.marker_btn.isVisible() and insp.pin_box.isVisible()
    assert not insp.add_marker()                       # no green point, not playing: nothing
    assert c_song.markers == []
    wave.set_cursor(2.0)
    assert insp.add_marker()
    assert c_song.markers == [{"t": 2.0, "name": ""}]
    assert not insp.add_marker()                       # already one there
    insp.add_marker(6.0)
    insp.add_marker(4.0)
    assert [m["t"] for m in c_song.markers] == [2.0, 4.0, 6.0]
    assert [m["t"] for m in wave.markers] == [2.0, 4.0, 6.0]
    print("ok  markers: added at the green point or a given time, kept in time order, no doubles")

    # M while the cue plays: a marker where the playhead is
    w.tree.setFocus()
    w.fire(c_song, audition=True)
    wait(0.7)
    QTest.keyClick(w.tree, Qt.Key.Key_M)
    wait(0.1)
    ts = [m["t"] for m in c_song.markers]
    assert len(ts) == 4 and any(0.3 < t < 1.6 for t in ts), ts
    w.stop_cue(c_song, 0.0)
    wait(0.3)
    print("ok  M while it plays drops a marker at the playhead")

    # drag a marker with the mouse
    w._commit_undo()
    mid_y = int(wave._area().center().y())
    x4 = int(wave._x(4.0))
    QTest.mousePress(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x4, mid_y))
    QTest.mouseMove(wave, QPoint(x4 + 10, mid_y))
    QTest.mouseMove(wave, QPoint(int(wave._x(5.0)), mid_y))
    QTest.mouseRelease(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                       QPoint(int(wave._x(5.0)), mid_y))
    wait(0.6)                                           # the undo step is committed after a pause
    ts = [m["t"] for m in c_song.markers]
    assert any(abs(t - 5.0) < 0.05 for t in ts) and not any(abs(t - 4.0) < 0.01 for t in ts), ts
    assert ts == sorted(ts)
    assert "markers" in w.history.undo_label(), w.history.undo_label()
    # a click on a marker listens from it
    x2 = int(wave._x(2.0))
    QTest.mouseClick(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x2 + 2, mid_y))
    wait(0.1)
    assert wave.cursor == 2.0, wave.cursor
    print("ok  drag a marker to move it (one Undo step); click a marker to listen from it")

    # double-click (here: edit_marker) to type its time and name
    i2 = next(i for i, m in enumerate(wave.markers) if m["t"] == 2.0)

    def fill():
        dlg = QApplication.activeModalWidget()
        name = [e for e in dlg.findChildren(QLineEdit) if not isinstance(e.parent(), QAbstractSpinBox)][0]
        name.setText("Lights: blackout")
        dlg.findChild(QAbstractSpinBox).setValue(2.25)
        dlg.accept()
    QTimer.singleShot(150, fill)
    insp.edit_marker(i2)
    wait(0.1)
    assert {"t": 2.25, "name": "Lights: blackout"} in c_song.markers, c_song.markers
    n = len(c_song.markers)
    insp.delete_marker(next(i for i, m in enumerate(wave.markers) if m["t"] == 6.0))
    assert len(c_song.markers) == n - 1 and all(m["t"] != 6.0 for m in c_song.markers)
    w._commit_undo()
    insp.delete_all_markers()
    assert c_song.markers == []
    w.undo()                                            # Undo rebuilds the show: find the cues again
    c_song, c_hit, c_pad = (w.show_.find(c.id) for c in (c_song, c_hit, c_pad))
    assert len(c_song.markers) == n - 1, c_song.markers
    wait(0.2)
    assert len(w.inspector.wave.markers) == n - 1
    print("ok  name and retime a marker, delete one, delete all, Undo brings them back")

    # saved with the show
    f = TMP / "Show" / "Show.ocshow"
    w.show_.write(str(f))
    assert Show.read(str(f)).cues[0].markers == c_song.markers
    print("ok  markers are saved in the show file")

    # Show Mode: look, listen, but no new markers
    w.set_show_mode(True, ask=False)
    wave.set_cursor(7.0)
    assert not insp.add_marker()
    QTest.keyClick(w.tree, Qt.Key.Key_M)
    assert len(c_song.markers) == n - 1
    assert not insp.marker_btn.isEnabled()
    w.set_show_mode(False, ask=False)
    print("ok  Show Mode: markers can't be added or moved")
    w.select_cue(c_song.id)
    wait(0.3)
    w.grab().save(str(SHOTS / "markers-1-waveform.png"))

    # ------------------------------------------------------------ playing strip (#10)
    strip = w.playing_strip
    assert strip.cue_id is None
    w.tree.setCurrentItem(w.items[c_song.id])
    w.go()
    wait(0.45)
    assert strip.cue_id == c_song.id, strip.cue_id
    assert w._selected() is c_hit                      # the list moved on…
    w.go()
    wait(0.45)
    assert w.engine.is_playing(c_hit.id) and w.engine.is_playing(c_song.id)
    assert strip.cue_id == c_song.id and strip.more == 1   # …the strip stays on the earliest
    assert strip.markers == c_song.marker_times()
    w.grab().save(str(SHOTS / "markers-2-playing-strip.png"))
    w.select_cue(c_hit.id)
    wait(0.1)
    insp.pin_box.click()                                # Pin at top
    assert c_hit.pin
    wait(0.15)
    assert strip.cue_id == c_hit.id and strip.pinned
    insp.pin_box.click()
    assert not c_hit.pin
    wait(0.15)
    assert strip.cue_id == c_song.id
    w.panic()
    wait(0.3)
    assert strip.cue_id is None
    print("ok  playing strip: the earliest cue still playing stays in view after GO; a pinned cue wins")

    # ------------------------------------------------------------ group timeline + window
    w.tree.clearSelection()
    w.items[c_song.id].setSelected(True)
    w.items[c_hit.id].setSelected(True)
    g = w.group_selected()
    wait(0.2)
    w.show_.network = [{"name": "Eos", "type": "eos", "host": "127.0.0.1", "port": 8000}]
    w.select_cue(c_pad.id)
    w.add_network_cue()
    net = w._selected()
    assert net.kind == "network"
    w.show_.cues.remove(net)                           # into the group (as a drag in the list would)
    g.children.append(net)
    net.number = f"{g.number}.3"
    w._populate(select_id=g.id)
    w._changed()
    wait(0.2)
    c_song = w.show_.find(c_song.id)
    lanes = w.group_lanes(g)
    assert [ln.is_event for ln in lanes] == [False, False, True]
    assert [round(off, 3) for off, _ in lanes[0].markers] == [m["t"] for m in c_song.markers]
    assert [ln.is_event for ln in insp.timeline.lanes] == [False, False, True]
    print("ok  group timeline: Network cues are moments (where they fire), markers show on the bars")

    w.a_timeline.trigger()
    wait(0.5)
    tw = w.timeline_win
    tl = tw.timeline
    assert tw.isVisible() and tw.group() is g
    assert len(tl.lanes) == 3 and tl.lanes[0].peaks is not None
    # drag the network cue onto the song's first marker: it snaps there
    mark = tl.lanes[0].markers[0][0]
    y = int(tl._bar(2, tl.lanes[2]).center().y())
    x0 = int(tl._x(0.0)) + 4
    tx = int(tl._x(mark)) + 3
    QTest.mousePress(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x0, y))
    QTest.mouseMove(tl, QPoint(x0 + 20, y))
    QTest.mouseMove(tl, QPoint(tx, y))
    QTest.mouseRelease(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(tx, y))
    wait(0.6)
    assert abs(net.delay - mark) < 1e-6, (net.delay, mark)
    assert abs(insp.timeline.lanes[2].delay - mark) < 1e-6     # the panel's timeline follows
    print("ok  Timeline window: a dragged cue snaps to another cue's marker")
    w.undo()
    wait(0.2)
    g = w.show_.find(g.id)
    assert tw.group() is g and tl.lanes[2].delay == 0.0
    w.redo()
    wait(0.2)
    g = w.show_.find(g.id)
    net = w.show_.find(net.id)
    assert abs(tl.lanes[2].delay - mark) < 1e-6
    print("ok  Undo / Redo of a timeline drag, the window keeps up")

    # it follows the list, and keeps its group when a cue outside any group is picked
    child = g.children[1]
    w.select_cue(child.id)
    wait(0.1)
    assert tw.group() is g and tl.selected == child.id
    c_pad = w.show_.find(c_pad.id)
    w.select_cue(c_pad.id)
    wait(0.1)
    assert tw.group() is g
    print("ok  the window follows the cue list, and keeps its group for cues outside groups")

    # zoom
    tw.set_zoom(4.0)
    wait(0.2)
    assert tl.width() >= tw.scroll.viewport().width() * 3.5, (tl.width(), tw.scroll.viewport().width())
    tw.set_zoom(1.0)
    wait(0.2)
    assert tl.width() <= tw.scroll.viewport().width() + 2
    print("ok  zoom in and back to Fit")

    # playing: the red line moves, and GO works from the Timeline window
    w.play_group_from(g, 0.0, audition=True)
    wait(0.6)
    assert tl.play_pos is not None and tl.play_pos > 0.2, tl.play_pos
    tw.grab().save(str(SHOTS / "markers-3-timeline-window.png"))
    w.panic()
    wait(0.3)
    tw.activateWindow()
    if wait(2, lambda: tw.isActiveWindow()):
        assert w.keys_here()
        w.select_cue(c_pad.id)
        wait(0.4)
        tw.activateWindow()
        wait(1, lambda: tw.isActiveWindow())
        QTest.keyClick(tl, Qt.Key.Key_Space)
        wait(0.2)
        assert w.engine.is_playing(c_pad.id), w.engine.status()
        QTest.keyClick(tl, Qt.Key.Key_Escape)
        QTest.keyClick(tl, Qt.Key.Key_Escape)
        wait(0.2)
        assert not w.engine.status()
        print("ok  Space (GO) and Esc work while the Timeline window has focus")
    else:
        print("--  (no window manager focus here: GO from the Timeline window not tested)")

    # Show Mode: the window's bars can't be dragged
    w.set_show_mode(True, ask=False)
    wait(0.1)
    assert tl.locked
    before = net.delay
    y = int(tl._bar(2, tl.lanes[2]).center().y())
    x0 = int(tl._x(before)) + 4
    QTest.mousePress(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x0, y))
    QTest.mouseMove(tl, QPoint(x0 + 60, y))
    QTest.mouseRelease(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x0 + 60, y))
    wait(0.1)
    assert w.show_.find(net.id).delay == before
    w.set_show_mode(False, ask=False)
    print("ok  Show Mode locks the Timeline window too")

    w.show_.file = str(f)
    tw.close()
    w._running.clear()
    w.close()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all marker / strip / timeline tests passed")
    os._exit(0)


if __name__ == "__main__":
    main()
