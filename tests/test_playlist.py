"""Playlists: a group whose cues play one after another, in the window.

Runs under xvfb-run:
    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_playlist
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-playlist-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                             # noqa: E402
import soundfile as sf                                         # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

from opencue.app import dark_palette                           # noqa: E402
from opencue.model import Cue, Show                            # noqa: E402
from opencue.ui import C_LEN, C_STATUS, C_TYPE, KeyFilter, MainWindow, Settings  # noqa: E402

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))
LEN = 0.8                                                      # each track, seconds


def dc(path, seconds, amp, rate=48000):
    """A flat 'tone': the meter reads exactly its level, so we can tell tracks apart."""
    sf.write(path, (amp * np.ones(int(seconds * rate))).astype(np.float32), rate, subtype="FLOAT")
    return str(path)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)
    s = Settings()
    s.advance_on_end = True
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.show()

    def wait(sec, until=None):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.005)
        return until is None

    def quiet():
        w.panic()
        return wait(3, lambda: not w._statuses())

    def go_on(cue):
        w.tree.setCurrentItem(w.items[cue.id])
        w.last_go = 0.0
        w.go()

    def starts(ids, seconds):
        """When each cue really started (engine time), watching for `seconds`."""
        seen = {}
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            now = time.monotonic()
            for cid, (el, _ln, _s) in w._statuses().items():
                if cid in ids and el >= 0 and cid not in seen:
                    seen[cid] = now - el
            time.sleep(0.005)
        return seen

    assert wait(10, lambda: w.engine.started)
    src = TMP / "src"
    src.mkdir()
    files = [dc(src / "A.wav", LEN, 0.5), dc(src / "B.wav", LEN, 0.25),
             dc(src / "C.wav", LEN, 0.125), dc(src / "Next.wav", 1.0, 0.4)]
    w.add_files(files, None, 0)
    a, b, c, nxt = w.show_.cues
    assert wait(20, lambda: all(w.media.state(x) == "ready" for x in w.show_.cues))
    w.activateWindow()
    wait(1, lambda: w.isActiveWindow())

    # ---------------------------------------------- the "Pl" button, from a selection
    assert "playlist" in w.tool_buttons
    for x in (a, b, c):
        w.items[x.id].setSelected(True)
    w.tree.setCurrentItem(w.items[a.id])
    for x in (a, b, c):
        w.items[x.id].setSelected(True)
    w.new_playlist()
    pl = w.show_.cues[0]
    assert pl.is_playlist and [ch.id for ch in pl.children] == [a.id, b.id, c.id], pl
    assert pl.name == "Playlist" and w.show_.cues[1] is nxt
    row = w.items[pl.id]
    assert row.text(C_TYPE) == "Playlist" and "one after another" in row.text(C_STATUS)
    assert row.text(C_LEN) == "0:02.4", row.text(C_LEN)
    insp = w.inspector
    assert insp.group_row.isVisibleTo(insp) and insp.group_mode.currentData() == "playlist"
    assert insp.level_label.text() == "Playlist level"
    lanes = insp.timeline.lanes
    assert [round(ln.delay, 2) for ln in lanes] == [0.0, 0.8, 1.6], [ln.delay for ln in lanes]
    print("ok  Pl button: playlist from the selected cues, row, panel, timeline end to end")

    # ---------------------------------------------- GO: one after another, no gaps
    pl.then = "follow"                                 # ↓ after the playlist: Next plays
    go_on(pl)
    wait(0.25)
    assert "1/3" in row.text(C_STATUS), row.text(C_STATUS)
    t = starts({a.id, b.id, c.id, nxt.id}, 3.3)
    order = sorted(t, key=t.get)
    assert order == [a.id, b.id, c.id, nxt.id], order
    for x, y in ((a, b), (b, c), (c, nxt)):
        gap = t[y.id] - t[x.id]
        assert abs(gap - LEN) < 0.06, (x.name, y.name, gap)
    assert quiet()
    print("ok  GO plays A, B, C back to back (within 60 ms), then ↓ starts the next cue")

    # ---------------------------------------------- a gap before a track
    w.tree.setCurrentItem(w.items[pl.id])
    wait(0.1)
    insp._timeline_delay(b.id, 1.3)                   # drag B's bar to 1.3 s: a 0.5 s gap
    assert abs(b.delay - 0.5) < 1e-6, b.delay
    pl.then = "none"
    go_on(pl)
    t = starts({a.id, b.id, c.id}, 2.4)
    assert abs((t[b.id] - t[a.id]) - (LEN + 0.5)) < 0.06, t[b.id] - t[a.id]
    assert quiet()
    b.delay = 0.0
    print("ok  dragging a track right in the timeline adds a gap before it")

    # ---------------------------------------------- loop, then stop
    pl.loop = True
    w._refresh_row(pl)
    assert row.text(C_LEN).endswith("⟳")
    go_on(pl)
    t = starts({a.id}, 0.3)
    assert wait(3.0, lambda: "1/3" in row.text(C_STATUS) and w._playlists.get(pl.id, {}).get("pos") == 0
                and w._statuses().get(a.id, (0,))[0] > 0.2 and time.monotonic() - t[a.id] > 2.5), \
        "loop did not start again from the top"
    w.stop_cue(pl, 0.0)
    assert wait(1.0, lambda: not w._statuses())
    wait(1.0)
    assert not w._statuses() and pl.id not in w._playlists, "a stopped playlist must stay stopped"
    print("ok  Loop starts again from the top; stopping it stops it for good")

    # ---------------------------------------------- Loop ×2: the list twice, then it ends
    pl.loop = False
    w.tree.setCurrentItem(w.items[pl.id])
    wait(0.1)
    assert insp.loop_count.isEnabled() and insp.loop_count.text() == "off"
    insp.loop_count.stepUp()                                    # the ▲ arrow
    assert pl.loop_count == 2 and insp.loop_count.text() == "×2"
    assert row.text(C_LEN) == "0:04.8 ×2", row.text(C_LEN)
    assert "plays 2 times" in row.text(C_STATUS), row.text(C_STATUS)
    pl.then = "follow"
    go_on(pl)
    w.tree.setCurrentItem(w.items[pl.id])
    t = starts({a.id, nxt.id}, 0.3)
    assert wait(2.6, lambda: "loop 2/2" in row.text(C_STATUS)), row.text(C_STATUS)
    assert wait(3.0, lambda: w._statuses().get(nxt.id, (-1,))[0] >= 0.1), \
        "after 2 times through, ↓ starts Next"
    st = w._statuses()
    assert pl.id not in st and a.id not in st, st
    assert quiet()
    w.tree.setCurrentItem(w.items[pl.id])                       # the marker moved on: back
    wait(0.1)
    insp.loop_box.click()                                       # Forever
    assert pl.loop and not insp.loop_count.isEnabled()
    insp.loop_box.click()
    insp.loop_count.setValue(1)
    pl.then = "none"
    assert pl.loop_count == 1 and not pl.loop
    print("ok  Loop ×2 plays the list twice then ends (↓ goes on); Forever greys out the count")

    # ---------------------------------------------- shuffle
    pl.loop, pl.shuffle = False, True
    orders = set()
    for _ in range(8):
        w.fire(pl)
        orders.add(tuple(w._playlists[pl.id]["order"]))
        w.stop_cue(pl, 0.0)
        wait(0.05)
    assert all(sorted(o) == sorted([a.id, b.id, c.id]) for o in orders) and len(orders) > 1, orders
    pl.shuffle = False
    assert quiet()
    print("ok  Shuffle plays every track once, in a new order each time")

    # ---------------------------------------------- a Fade cue on a playlist
    fade = Cue(kind="fade", number="9", stop_target=pl.number, fade_level=-20.0, fade_out=0.05)
    w.show_.cues.append(fade)
    w._populate(select_id=pl.id)
    row = w.items[pl.id]
    go_on(pl)
    assert wait(1.0, lambda: w.engine.peak[0] > 0.45)          # A at full level
    w.fire(fade)
    assert wait(0.5, lambda: abs(w.engine.peak[0] - 0.05) < 0.005), w.engine.peak
    assert wait(1.5, lambda: b.id in w._statuses() and w._statuses()[b.id][0] > 0.1)
    wait(0.1)
    assert abs(w.engine.peak[0] - 0.025) < 0.004, w.engine.peak   # B starts at the faded level
    assert quiet()
    print("ok  a Fade cue on a playlist also sets the level of the tracks still to come")

    # ---------------------------------------------- ▶ Play (audition) runs the playlist too
    w.tree.setCurrentItem(w.items[pl.id])
    wait(0.1)
    insp.play_btn.click()
    assert wait(2.0, lambda: b.id in w._statuses()), "▶ Play didn't go on to the second track"
    assert w._standby() is pl
    assert quiet()
    print("ok  ▶ Play on a playlist plays it through too (GO marker stays put)")

    # ---------------------------------------------- the red line: click / drag to jump
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from opencue.timeline import RULER_H
    tl = insp.timeline
    w.tree.setCurrentItem(w.items[pl.id])
    wait(0.2)
    go_on(pl)
    w.tree.setCurrentItem(w.items[pl.id])            # GO moved on: look at the playlist again
    assert wait(1.0, lambda: tl.play_pos is not None and tl.play_pos > 0.1)
    QTest.mouseClick(tl, Qt.MouseButton.LeftButton, pos=QPoint(int(tl._x(1.9)), RULER_H // 2))
    assert wait(0.5, lambda: c.id in w._statuses() and w._statuses()[c.id][0] >= 0)
    assert wait(0.3, lambda: a.id not in w._statuses() and b.id not in w._statuses())
    st = w._statuses()                                            # the others were stopped
    assert 0.25 < st[c.id][0] < 0.6, st[c.id]                     # 1.9 s = 0.3 s into C
    wait(0.1)
    assert 1.95 < tl.play_pos < 2.3, tl.play_pos
    assert "3/3" in row.text(C_STATUS), row.text(C_STATUS)
    # drag the red line back into A: it follows the mouse, and jumps on release
    x0 = int(tl._x(tl.play_pos))
    QTest.mousePress(tl, Qt.MouseButton.LeftButton, pos=QPoint(x0, RULER_H + 8))
    for frac in (0.8, 0.5, 0.3):
        QTest.mouseMove(tl, QPoint(int(tl._x(0.2) + (x0 - tl._x(0.2)) * frac), RULER_H + 8))
    QTest.mouseMove(tl, QPoint(int(tl._x(0.2)), RULER_H + 8))
    assert tl._seek is not None and abs(tl._seek - 0.2) < 0.05, tl._seek
    assert c.id in w._statuses()                                  # nothing jumps mid-drag
    QTest.mouseRelease(tl, Qt.MouseButton.LeftButton, pos=QPoint(int(tl._x(0.2)), RULER_H + 8))
    assert wait(0.5, lambda: a.id in w._statuses() and c.id not in w._statuses())
    assert wait(1.5, lambda: b.id in w._statuses()), "after the jump it must go on to B"
    assert quiet()
    print("ok  red line: click the timeline or drag the line to jump in a playing playlist")

    # stopped: a click sets the green start point, ▶ Play starts there
    wait(0.2)
    QTest.mouseClick(tl, Qt.MouseButton.LeftButton, pos=QPoint(int(tl._x(1.0)), RULER_H // 2))
    assert tl.cursor is not None and abs(tl.cursor - 1.0) < 0.05 and not w._statuses()
    insp.play_btn.click()
    assert wait(0.5, lambda: b.id in w._statuses() and w._statuses()[b.id][0] >= 0)
    assert 0.1 < w._statuses()[b.id][0] < 0.45 and a.id not in w._statuses()
    assert w._standby() is pl                                      # ▶ Play doesn't move GO
    assert quiet()
    print("ok  stopped: click sets a green start point, ▶ Play starts the playlist there")

    # shuffled: the red line still sits in the bar of the track that's playing
    pl.shuffle = True
    go_on(pl)
    w.tree.setCurrentItem(w.items[pl.id])
    assert wait(1.0, lambda: tl.play_pos is not None and tl.play_pos >= 0)
    wait(0.3)
    run = w._playlists[pl.id]
    playing = w.show_.find(run["order"][run["pos"]])
    k = pl.children.index(playing)
    assert k * LEN <= tl.play_pos <= (k + 1) * LEN + 0.05, (k, tl.play_pos)
    assert quiet()
    pl.shuffle = False

    # a plain group: every cue jumps to where it is at that time
    pl.group_mode = "all"
    w.set_show_mode(False)
    w.tree.setCurrentItem(w.items[nxt.id])
    w.tree.setCurrentItem(w.items[pl.id])
    wait(0.2)
    go_on(pl)
    assert wait(1.0, lambda: all(x.id in w._statuses() for x in (a, b, c)))
    w.play_group_from(pl, 0.5)
    wait(0.1)
    st = w._statuses()
    assert all(0.5 < st[x.id][0] < 0.75 for x in (a, b, c)), {x.name: st[x.id] for x in (a, b, c)}
    assert quiet()
    pl.group_mode = "playlist"
    w.tree.setCurrentItem(w.items[nxt.id])
    w.tree.setCurrentItem(w.items[pl.id])
    print("ok  in a plain group the red line moves every cue to that time")

    # ---------------------------------------------- empty playlist + file picker
    picked = [dc(src / "D.wav", 0.5, 0.3), dc(src / "E.wav", 0.5, 0.3)]
    QFileDialog.getOpenFileNames = staticmethod(lambda *a_, **k: (picked, ""))
    w.tree.setCurrentItem(w.items[pl.id])            # a playlist is selected: nothing to take in
    w.new_playlist()
    pl2 = w.show_.cues[1]
    assert pl2.is_playlist and [ch.name for ch in pl2.children] == ["D", "E"], pl2
    assert [ch.number for ch in pl2.children] == [f"{pl2.number}.1", f"{pl2.number}.2"]
    print("ok  Pl with nothing selected: a new playlist, and the files picked go in it")

    # ---------------------------------------------- switch back to "all together"
    w._commit_undo()
    w.tree.setCurrentItem(w.items[pl2.id])
    wait(0.1)
    insp.group_mode.setCurrentIndex(0)
    insp.group_mode.activated.emit(0)
    assert not pl2.is_playlist and w.items[pl2.id].text(C_TYPE) == "Group"
    assert not insp.loop_box.isEnabled() and insp.level_label.text() == "Group level"
    w._commit_undo()
    assert "group / playlist" in w.history.undo_label(), w.history.undo_label()
    w.undo()
    assert w.show_.cues[1].is_playlist
    pl = w.show_.cues[0]                               # undo rebuilt the show: fresh objects
    print("ok  a playlist can become a plain group (and back with Undo)")

    # ---------------------------------------------- Show Mode locks it
    w.set_show_mode(True)
    assert not w.a_playlist.isEnabled() and not insp.group_mode.isEnabled()
    QMessageBox.question = staticmethod(lambda *a_, **k: QMessageBox.StandardButton.Yes)
    w.set_show_mode(False)
    assert w.a_playlist.isEnabled()

    # ---------------------------------------------- save and reopen
    w.tree.setCurrentItem(w.items[pl.id])
    pl.loop, pl.loop_count = True, 3
    w._changed()
    wait(0.3)
    if SHOTS:
        w.grab().save(str(SHOTS / "playlist.png"))
    show_file = TMP / "Shows" / "Mix" / "Mix.ocshow"
    w.show_.write(str(show_file))
    back = Show.read(str(show_file))
    p0 = back.cues[0]
    assert p0.is_playlist and p0.loop and p0.loop_count == 3 and len(p0.children) == 3
    print("ok  saved and reopened as a looping playlist")

    QMessageBox.question = staticmethod(lambda *a_, **k: QMessageBox.StandardButton.Discard)
    w.close()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all playlist tests passed")


if __name__ == "__main__":
    main()
