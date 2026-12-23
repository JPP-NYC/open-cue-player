"""Slide a track to sync it (0.16.2): past GO in the Timeline window, ← / → nudges,
and sliding the bright part of the waveform in the cue panel.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_slide
"""

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-slide-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtCore import QPoint, Qt                 # noqa: E402
from PySide6.QtTest import QTest                      # noqa: E402
from PySide6.QtWidgets import QApplication            # noqa: E402

from opencue.app import dark_palette                  # noqa: E402
from opencue.timeline import MIN_KEEP                 # noqa: E402
from opencue.ui import KeyFilter, MainWindow, Settings  # noqa: E402

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))


def make_wav(name, seconds, freq):
    t = np.arange(int(seconds * 44100)) / 44100
    x = (0.3 * np.sin(2 * np.pi * freq * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 1.5 * t))).astype(np.float32)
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
    w.add_files([make_wav("Band.wav", 8.0, 220), make_wav("Vocal.wav", 4.0, 330)], None, 0)
    assert wait(15, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    band, vocal = w.show_.cues
    w.tree.clearSelection()
    w.items[band.id].setSelected(True)
    w.items[vocal.id].setSelected(True)
    g = w.group_selected()
    wait(0.2)
    w.select_cue(g.id)
    w.open_timeline()
    tw = w.timeline_win
    tw.resize(1100, 420)
    wait(0.6)
    tl = tw.timeline

    def lane(cue):
        return next(x for x in tl.lanes if x.cue_id == cue.id)

    def bar_center(cue):
        i = next(k for k, x in enumerate(tl.lanes) if x.cue_id == cue.id)
        r = tl._bar(i, tl.lanes[i])
        return QPoint(int(r.left() + 40), int(r.center().y()))

    # ------------------------------------------------------------ drag past GO cuts the start
    ln = lane(vocal)
    assert ln.delay == 0 and ln.start == 0 and abs(ln.cut_room - (4.0 - MIN_KEEP)) < 1e-6
    QTest.mouseClick(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, bar_center(vocal))
    wait(0.3)                                                  # a click selects the track
    assert w._selected() is vocal and tl.selected == vocal.id
    pps = tl._px_per_s()
    p0 = bar_center(vocal)
    QTest.mousePress(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p0)
    QTest.mouseMove(tl, p0 - QPoint(int(0.5 * pps), 0))
    wait(0.1)
    assert abs(vocal.start - 0.5) < 0.051 and vocal.delay == 0, (vocal.start, vocal.delay)
    assert abs(lane(vocal).length - (4.0 - vocal.start)) < 1e-6
    tw.grab().save(str(SHOTS / "slide-1-past-go.png"))
    QTest.mouseMove(tl, p0 - QPoint(int(0.2 * pps), 0))      # back right, same drag: given back
    wait(0.1)
    assert abs(vocal.start - 0.2) < 0.051 and vocal.delay == 0, (vocal.start, vocal.delay)
    QTest.mouseMove(tl, p0 + QPoint(int(1.0 * pps), 0))      # right of GO: a delay, nothing cut
    wait(0.1)
    assert vocal.start == 0 and abs(vocal.delay - 1.0) < 0.051, (vocal.start, vocal.delay)
    QTest.mouseMove(tl, p0 - QPoint(int(30 * pps), 0))       # far left: stops before the end
    wait(0.1)
    assert abs(vocal.start - (4.0 - MIN_KEEP)) < 1e-6 and vocal.delay == 0, vocal.start
    QTest.mouseMove(tl, p0 - QPoint(int(0.5 * pps), 0))
    QTest.mouseRelease(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                       p0 - QPoint(int(0.5 * pps), 0))
    wait(0.2)
    start_after_drag = vocal.start
    assert abs(start_after_drag - 0.5) < 0.051 and vocal.end is None
    assert band.start == 0 and band.delay == 0                 # the other track didn't move
    assert abs(w.inspector.start.value() - vocal.start) < 1e-6  # the panel shows the new Start
    print("ok  drag a track past GO: its start is cut (given back while still dragging), "
          "never all of it")

    # ------------------------------------------------------------ ← / → nudges
    tl.setFocus()
    tl.selected = vocal.id
    QTest.keyClick(tl, Qt.Key.Key_Left)
    wait(0.1)
    assert abs(vocal.start - (start_after_drag + 0.01)) < 1e-6 and vocal.delay == 0, vocal.start
    QTest.keyClick(tl, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    wait(0.1)
    assert abs(vocal.start - (start_after_drag + 0.011)) < 1e-6, vocal.start
    QTest.keyClick(tl, Qt.Key.Key_Right)                       # right: a delay (the cut stays)
    wait(0.6)                                                  # quick nudges share one Undo step
    assert abs(vocal.delay - 0.01) < 1e-6 and abs(vocal.start - (start_after_drag + 0.011)) < 1e-6
    QTest.keyClick(tl, Qt.Key.Key_Left)
    wait(0.6)
    assert vocal.delay == 0 and abs(vocal.start - (start_after_drag + 0.011)) < 1e-6
    w.undo()                                                   # one step back
    wait(0.2)
    vocal = w.show_.find(vocal.id)
    assert abs(vocal.delay - 0.01) < 1e-6, vocal.delay
    print("ok  ← / → nudge 10 ms, Shift 1 ms; left past GO cuts, right adds a delay; Undo")

    # ------------------------------------------------------------ Show Mode: no sliding
    w.set_show_mode(True, ask=False)
    wait(0.2)
    before = (vocal.delay, vocal.start)
    tl.selected = vocal.id
    QTest.keyClick(tl, Qt.Key.Key_Left)
    wait(0.1)
    assert (vocal.delay, vocal.start) == before
    w.set_show_mode(False, ask=False)
    wait(0.2)
    print("ok  Show Mode: no nudging")

    # ------------------------------------------------------------ trim with the edges (0.16.3)
    def edge(cue, side):
        i = next(k for k, x in enumerate(tl.lanes) if x.cue_id == cue.id)
        r = tl._bar(i, tl.lanes[i])
        return QPoint(int(r.right()) - 2 if side == "r" else int(r.left()) + 2, int(r.center().y()))

    def drag(p_from, p_to, mods=Qt.KeyboardModifier.NoModifier):
        QTest.mousePress(tl, Qt.MouseButton.LeftButton, mods, p_from)
        QTest.mouseMove(tl, (p_from + p_to) / 2)
        QTest.mouseMove(tl, p_to)
        QTest.mouseRelease(tl, Qt.MouseButton.LeftButton, mods, p_to)
        wait(0.6)

    band = w.show_.find(band.id)
    assert band.start == 0 and band.end is None and band.delay == 0
    band.fade_out = 1.0
    w._refresh_with_group(band)
    wait(0.3)
    pps = tl._px_per_s()
    assert tl._edge_at(edge(band, "r")) == (lane(band), "r")
    p = edge(band, "r")
    drag(p, p - QPoint(int(2.0 * pps), 0))                     # right edge: 8 s -> about 6 s
    band = w.show_.find(band.id)
    assert band.end is not None and abs(band.end - 6.0) < 0.06, band.end
    assert band.start == 0 and band.delay == 0 and band.fade_out == 1.0
    assert abs(lane(band).length - band.end) < 1e-6
    p = edge(band, "r")
    drag(p, p + QPoint(int(5.0 * pps), 0))                     # past the file's end: back to its end
    band = w.show_.find(band.id)
    assert band.end is None, band.end
    p = edge(band, "l")
    drag(p, p + QPoint(int(1.0 * pps), 0))                     # left edge: cut 1 s, sound stays put
    band = w.show_.find(band.id)
    assert abs(band.start - 1.0) < 0.06 and abs(band.delay - band.start) < 1e-6, (band.start, band.delay)
    p = edge(band, "l")
    drag(p, p - QPoint(int(3.0 * pps), 0))                     # back left: not before the file starts
    band = w.show_.find(band.id)
    assert band.start == 0 and band.delay == 0, (band.start, band.delay)
    p = edge(band, "r")
    drag(p, p - QPoint(int(30 * pps), 0))                      # never shorter than the fades
    band = w.show_.find(band.id)
    assert abs((band.end - band.start) - max(MIN_KEEP, band.fade_in + band.fade_out)) < 1e-6, band.end
    tw.grab().save(str(SHOTS / "slide-3-trim.png"))
    w.set_show_mode(True, ask=False)
    wait(0.2)
    before = (band.start, band.end, band.delay)
    p = edge(band, "r")
    drag(p, p + QPoint(int(2 * pps), 0))
    assert (band.start, band.end, band.delay) == before           # Show Mode: no trimming
    w.set_show_mode(False, ask=False)
    wait(0.2)
    print("ok  trim with the edges: right edge = End, left edge = Start with the sound in place; "
          "limits; Show Mode")

    # ------------------------------------------------------------ cue panel: slide the excerpt
    tw.close()
    w.select_cue(band.id)
    wait(0.3)
    band.start, band.end, band.fade_in, band.fade_out = 2.0, 4.0, 0.3, 0.5
    w.inspector.set_cue(band)
    wait(0.3)
    wave = w.inspector.wave
    y = int(wave._area().center().y())
    x = int(wave._x(3.0))
    dx = int(wave._x(4.5)) - int(wave._x(3.0))                 # 1.5 s to the right
    QTest.mousePress(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y))
    QTest.mouseMove(wave, QPoint(x + dx // 2, y))
    QTest.mouseMove(wave, QPoint(x + dx, y))
    QTest.mouseRelease(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x + dx, y))
    wait(0.2)
    assert abs(band.start - 3.5) < 0.03 and abs(band.end - 5.5) < 0.03, (band.start, band.end)
    assert abs((band.end - band.start) - 2.0) < 1e-6 and (band.fade_in, band.fade_out) == (0.3, 0.5)
    assert wave.cursor is None or abs(wave.cursor - 3.0) > 0.01   # a slide, not a click
    QTest.mousePress(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(int(wave._x(4.0)), y))
    QTest.mouseMove(wave, QPoint(int(wave._x(4.0)) + int(30 * dx), y))   # stops at the file's end
    QTest.mouseRelease(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                       QPoint(int(wave._x(4.0)) + int(30 * dx), y))
    wait(0.2)
    assert band.end is None and abs(band.start - 6.0) < 0.01, (band.start, band.end)  # end = end of file
    QTest.mouseClick(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(int(wave._x(7.0)), y))
    wait(0.1)
    assert abs(wave.cursor - 7.0) < 0.05 and abs(band.start - 6.0) < 0.01   # a click still listens
    w.grab().save(str(SHOTS / "slide-2-cue-panel.png"))
    print("ok  cue panel: drag the bright part to slide the excerpt (same length, same fades)")

    # ------------------------------------------------------------ cue panel: the group, zoomed
    w.select_cue(g.id)
    wait(0.4)
    insp = w.inspector
    ptl, z = insp.timeline, insp.tl_zoom
    assert insp.view_stack.currentWidget() is insp.tl_scroll
    assert z.zoom == 1.0 and z.label.text() == "100 %" and not z.out_btn.isEnabled()
    assert len(ptl.lanes) == 2 and all(x.peaks is not None for x in ptl.lanes), "waveforms"
    assert ptl.lane_h >= 36, ptl.lane_h              # tall enough to draw them
    vw = insp.tl_scroll.viewport().width()
    z.step(1)
    z.step(1)
    wait(0.3)
    assert z.zoom == 2.0 and z.label.text() == "200 %" and z.out_btn.isEnabled()
    assert ptl.minimumWidth() >= 2 * insp.tl_scroll.viewport().width() - 2, (ptl.minimumWidth(), vw)
    ptl.zoomRequested.emit(1, 200.0)                 # Ctrl+wheel over the timeline
    wait(0.3)
    assert z.zoom == 3.0
    insp.tl_scroll.horizontalScrollBar().setValue(0)  # (the names column floats over the left)
    wait(0.2)
    pps = ptl._px_per_s()
    i = next(k for k, x in enumerate(ptl.lanes) if x.cue_id == vocal.id)
    r = ptl._bar(i, ptl.lanes[i])
    p0 = QPoint(int(r.left() + 40), int(r.center().y()))
    before = vocal.delay
    shift = Qt.KeyboardModifier.ShiftModifier        # fine steps, no snapping
    QTest.mousePress(ptl, Qt.MouseButton.LeftButton, shift, p0)
    QTest.mouseMove(ptl, p0 + QPoint(int(0.25 * pps), 0))
    QTest.mouseMove(ptl, p0 + QPoint(int(0.5 * pps), 0))
    QTest.mouseRelease(ptl, Qt.MouseButton.LeftButton, shift, p0 + QPoint(int(0.5 * pps), 0))
    wait(0.2)
    assert abs(vocal.delay - (before + 0.5)) < 0.02, (before, vocal.delay)
    w.grab().save(str(SHOTS / "slide-3-group-panel-zoomed.png"))
    z.set(1.0)                                       # Fit
    wait(0.2)
    assert ptl.minimumWidth() == 0 and z.label.text() == "100 %"
    print("ok  cue panel: the group's cues together, with waveforms; zoom (− + Fit, Ctrl+wheel); "
          "drag while zoomed")

    # ------------------------------------------------------------ Shift+wheel slides, Ctrl+wheel zooms
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QWheelEvent

    def wheel(widget, dy, mods, dx=0, x=300.0, y=60.0):
        ev = QWheelEvent(QPointF(x, y), QPointF(widget.mapToGlobal(QPoint(int(x), int(y)))),
                         QPoint(0, 0), QPoint(dx, dy), Qt.MouseButton.NoButton, mods,
                         Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(widget, ev)
        wait(0.1)

    shift, ctrl = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.ControlModifier
    for name, timeline, area, zoom_to in (
            ("cue panel", ptl, insp.tl_scroll, lambda: z.set(4.0)),
            ("Timeline window", tl, tw.scroll, lambda: (w.open_timeline(), tw.set_zoom(4.0)))):
        zoom_to()
        wait(0.3)
        bar = area.horizontalScrollBar()
        bar.setValue(0)
        wait(0.1)
        assert bar.maximum() > 0, name
        step = area.viewport().width() * 0.15
        wheel(timeline, -120, shift)                         # Shift+wheel down: later in time
        assert abs(bar.value() - step) <= 2, (name, bar.value(), step)
        wheel(timeline, -120, shift)
        assert abs(bar.value() - 2 * step) <= 3, (name, bar.value())
        wheel(timeline, 120, shift)                          # up: back
        assert abs(bar.value() - step) <= 3, (name, bar.value())
        wheel(timeline, 0, shift, dx=120)                    # Shift+wheel that arrives sideways
        assert bar.value() <= 1, (name, bar.value())
        wheel(timeline, 120, shift)                          # at the start: stays there
        assert bar.value() == 0, name
        before = vocal.delay
        wheel(timeline, 120, ctrl)                           # Ctrl+wheel still zooms
        assert vocal.delay == before                         # and nothing moved in time
    assert z.zoom == 6.0 and tw.zoom == 6.0, (z.zoom, tw.zoom)
    z.set(1.0)
    tw.set_zoom(1.0)
    tw.close()
    wait(0.2)

    w.select_cue(vocal.id)                                   # a cue's own waveform
    wait(0.5)
    wv = insp.wave
    assert wv.loaded
    wv.zoom_by(4.0)
    wv.set_view(0.0, wv._view()[1] - wv._view()[0])
    v0 = wv._view()
    wheel(wv, -120, shift)
    v1 = wv._view()
    assert v1[0] > v0[0] + 0.05 and abs((v1[1] - v1[0]) - (v0[1] - v0[0])) < 1e-6, (v0, v1)
    wheel(wv, 120, ctrl)
    assert wv._view()[1] - wv._view()[0] < (v1[1] - v1[0]) - 1e-6     # Ctrl+wheel zooms in
    print("ok  Shift+wheel slides the group's timeline (cue panel and Timeline window) and the "
          "waveform left / right; Ctrl+wheel zooms")
    print("all slide tests passed")
    os._exit(0)                       # no "save changes?" question at the end


if __name__ == "__main__":
    main()
