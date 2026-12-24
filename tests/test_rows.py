"""Several cues on one row (0.18.7): in a group whose cues start together,
Duplicate puts the copy on its original's row; cues are dragged from row to
row (only where there's room) or below the last row for a row of its own; on
a row they stop against each other when dragged, trimmed or nudged; rows are
saved with the show; playlists keep one row per cue.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_rows
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-rows-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtCore import QPoint, Qt                 # noqa: E402
from PySide6.QtTest import QTest                      # noqa: E402
from PySide6.QtWidgets import QApplication            # noqa: E402

from opencue.app import dark_palette                  # noqa: E402
from opencue.model import Cue, Show, spans_clash      # noqa: E402
from opencue.timeline import GroupTimeline, Lane      # noqa: E402
from opencue.ui import KeyFilter, MainWindow, Settings  # noqa: E402

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))
L, R = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier


def make_wav(name, seconds, freq):
    t = np.arange(int(seconds * 44100)) / 44100
    x = (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    p = TMP / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(p, np.stack([x, x], axis=1), 44100)
    return str(p)


def layout_alone():
    """The layout by itself: same key = same row, in time order; an overlap goes
    on a row just below; no key = a row of its own; touching bars don't clash."""
    assert not spans_clash(0, 2, 2, 4) and spans_clash(0, 2.5, 2, 4)
    assert spans_clash(1, 1, 0, 2) and not spans_clash(1, 1, 3, 3) and spans_clash(1, 1, 1, 1)
    tl = GroupTimeline()

    def ln(cid, delay, length, key):
        return Lane(cid, cid, "audio", delay, length, 0, 0, row_key=key)
    lanes = [ln("a1", 0, 2, "k"), ln("p", 0, 9, ""), ln("a2", 2, 2, "k"), ln("a3", 3, 2, "k"),
             ln("b", 1, 1, ""), ln("a0", 6, 2, "k"), ln("still", 0, None, "s"), ln("after", 5, 1, "s")]
    tl.set_lanes(lanes)
    rows = [[x.cue_id for x in r] for r in tl.rows]
    assert rows == [["a1", "a2", "a0"], ["a3"], ["p"], ["b"], ["still"], ["after"]], rows
    assert tl.row_count() == 6
    # room on its row: from the end of the bar before to the start of the bar after
    a2 = lanes[2]
    assert tl._room(a2) == (2, 6), tl._room(a2)
    assert tl._room(lanes[0]) == (None, 2)
    # playlists: no keys, one row each
    tl.set_lanes([Lane("x", "x", "audio", 0, 1, 0, 0), Lane("y", "y", "audio", 1, 1, 0, 0, base=1)])
    assert [r[0].cue_id for r in tl.rows] == ["x", "y"]
    print("ok  layout: shared rows in time order, overlaps one row down, own rows, playlists")


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)
    layout_alone()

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
    w.add_files([make_wav("Loop.wav", 4.0, 220), make_wav("Pad.wav", 12.0, 330)], None, 0)
    assert wait(15, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    loop, pad = w.show_.cues
    loop.end = 2.0                                     # a 2-second bit of a 4-second file
    w.tree.clearSelection()
    w.items[loop.id].setSelected(True)
    w.items[pad.id].setSelected(True)
    g = w.group_selected()
    wait(0.2)
    w.select_cue(g.id)
    w.open_timeline()
    tw = w.timeline_win
    tw.resize(1200, 520)
    wait(0.6)
    tl = tw.timeline

    def lane(cue):
        return next(x for x in tl.lanes if x.cue_id == cue.id)

    def bar(cue):
        x = lane(cue)
        return tl._bar(tl.lanes.index(x), x)

    def row_ids():
        return [[x.cue_id for x in r] for r in tl.rows]

    def drag(cue, dt, to_row=None, below=False):
        """Drag a cue's bar by `dt` seconds, and onto row `to_row` (or below the last row)."""
        r = bar(cue)
        p0 = QPoint(int(r.left() + min(30, r.width() / 2)), int(r.center().y()))
        x = p0.x() + int(round(dt * tl._px_per_s()))
        if below:
            y = int(tl._row_top(len(tl.rows)) + tl.lane_h / 2)
        elif to_row is not None:
            y = int(tl._row_top(to_row) + tl.lane_h / 2)
        else:
            y = p0.y()
        QTest.mousePress(tl, L, R, p0)
        QTest.mouseMove(tl, QPoint((p0.x() + x) // 2, (p0.y() + y) // 2))
        QTest.mouseMove(tl, QPoint(x, y))
        wait(0.05)
        QTest.mouseRelease(tl, L, R, QPoint(x, y))
        wait(0.3)

    # ------------------------------------------------------------ Duplicate: copies on the same row
    last = loop
    for _ in range(3):
        last = w.duplicate_cues([last])[0]
        wait(0.2)
    l1, l2, l3, l4 = g.children[:4]
    assert l1 is loop and g.children[4] is pad
    assert [c.delay for c in (l1, l2, l3, l4)] == [0.0, 2.0, 4.0, 6.0], [c.delay for c in g.children]
    assert l1.row_id and all(c.row_id == l1.row_id for c in (l2, l3, l4)) and pad.row_id == ""
    w.select_cue(g.id)
    wait(0.3)
    assert row_ids() == [[l1.id, l2.id, l3.id, l4.id], [pad.id]], row_ids()
    assert tl.minimumHeight() < 22 + 4 * (tl.lane_h + 4)      # 2 rows tall, not 5
    tw.grab().save(str(SHOTS / "rows-1-duplicates.png"))
    print("ok  Duplicate x3: four copies of a bit on one row, one after the other")

    # a copy with no room after its original: a row of its own, just under
    l5 = w.duplicate_cues([l1])[0]
    wait(0.2)
    w.select_cue(g.id)
    wait(0.3)
    assert l5.delay == 2.0 and l5.row_id == "" and g.children[1] is l5
    assert row_ids() == [[l1.id, l2.id, l3.id, l4.id], [l5.id], [pad.id]], row_ids()
    print("ok  a copy that would overlap the next bar gets a row of its own")

    # ------------------------------------------------------------ drag from row to row
    w._commit_undo()
    drag(l5, 0.0, to_row=2)                           # onto the pad's row: no room there
    assert l5.row_id == "" and l5.delay == 2.0, (l5.row_id, l5.delay)
    assert "No room" in w.statusBar().currentMessage(), w.statusBar().currentMessage()
    assert row_ids()[1] == [l5.id]
    drag(l5, 6.0, to_row=0)                           # to 8 s on the loop row: free there
    assert l5.delay == 8.0 and l5.row_id == l1.row_id, (l5.delay, l5.row_id)
    assert g.children == [l1, l2, l3, l4, l5, pad], [c.number for c in g.children]
    assert row_ids() == [[l1.id, l2.id, l3.id, l4.id, l5.id], [pad.id]], row_ids()
    assert [w.items[g.id].child(k).data(0, Qt.ItemDataRole.UserRole) for k in range(6)] == [c.id for c in g.children]
    print("ok  drag to another row: refused where it would overlap, joins where there's room "
          "(and the list follows, in time order)")

    # ------------------------------------------------------------ neighbors stop a bar
    drag(l4, 1.0)                                     # l5 starts where l4 ends: no room
    assert l4.delay == 6.0, l4.delay
    drag(l5, 1.0)                                     # the last one: free to go
    assert l5.delay == 9.0, l5.delay
    drag(l4, 3.0)                                     # now it goes up to l5
    assert l4.delay == 7.0, l4.delay
    tl.selected = l4.id
    assert tl.nudge(0.01) and l4.delay == 7.0         # → can't go into l5
    assert tl.nudge(-0.01) and l4.delay == 6.99, l4.delay
    drag(l3, -1.0)                                    # left into l2: stops at its end
    assert l3.delay == 4.0, l3.delay
    r = bar(l3)                                       # its right edge: up to l4 (6.99)
    p0 = QPoint(int(r.right() - 2), int(r.center().y()))
    QTest.mousePress(tl, L, R, p0)
    QTest.mouseMove(tl, p0 + QPoint(20, 0))
    QTest.mouseMove(tl, p0 + QPoint(int(3 * tl._px_per_s()), 0))
    QTest.mouseRelease(tl, L, R, p0 + QPoint(int(3 * tl._px_per_s()), 0))
    wait(0.3)
    assert abs(l3.play_length(4.0) - 2.99) < 1e-6, (l3.end, l3.play_length(4.0))
    assert all(len(r) for r in tl.rows) and len(tl.rows) == 2, row_ids()
    print("ok  on a row, a dragged, nudged or trimmed bar stops against its neighbors")

    # ------------------------------------------------------------ below the last row: a row of its own
    drag(l2, 0.0, below=True)
    assert l2.row_id == "" and g.children[-1] is l2, [c.number for c in g.children]
    assert row_ids() == [[l1.id, l3.id, l4.id, l5.id], [pad.id], [l2.id]], row_ids()
    tw.grab().save(str(SHOTS / "rows-2-own-row.png"))
    print("ok  dropped below the last row: a row of its own, at the bottom")

    # ------------------------------------------------------------ Undo
    w._commit_undo()
    g = w.show_.find(g.id)
    c2 = w.show_.find(l2.id)
    w.move_lane_to_row(c2.id, w.show_.find(l1.id).id)   # back on the loop row (2-4 s is free)
    wait(0.2)
    c2 = w.show_.find(l2.id)
    assert c2.row_id == w.show_.find(l1.id).row_id and w.show_.find(g.id).children[1] is c2
    w.undo()
    wait(0.3)
    c2 = w.show_.find(l2.id)
    assert c2.row_id == "" and w.show_.find(g.id).children[-1].id == l2.id, \
        [c.number for c in w.show_.find(g.id).children]
    print("ok  Undo takes a row change back")

    # ------------------------------------------------------------ right-click: a row of its own
    g = w.show_.find(g.id)
    c5 = w.show_.find(l5.id)
    w.own_row(c5)
    wait(0.2)
    w.select_cue(g.id)
    wait(0.3)
    rows = row_ids()
    assert c5.row_id == "" and rows.index([c5.id]) == 1 + rows.index(next(r for r in rows if l1.id in r)), rows
    print("ok  Give it a row of its own: drawn just under the row it was on")

    # ------------------------------------------------------------ saved with the show; old shows
    data = json.loads(w.show_.to_json(None))
    back = Show.from_data(data, Path("/"), None)
    bg = back.find(g.id)
    assert [c.row_id for c in bg.children] == [c.row_id for c in g.children]
    for d in data["cues"]:
        for ch in d.get("children", []):
            ch.pop("row_id", None)
    old = Show.from_data(data, Path("/"), None)
    assert all(c.row_id == "" for c in old.find(g.id).children)
    assert Cue(kind="audio").row_id == ""
    print("ok  rows are saved with the show; a show from before opens one cue per row")

    # ------------------------------------------------------------ playlists: one row per cue
    pl_cues = [w.show_.find(l1.id), w.show_.find(l3.id)]
    gp = Cue(kind="group", group_mode="playlist", children=[])
    assert all(ln.row_key is None for ln in w.group_lanes(gp))
    g.group_mode = "playlist"
    lanes = w.group_lanes(g)
    assert all(ln.row_key is None for ln in lanes)
    tl.set_lanes(lanes)
    assert len(tl.rows) == len(g.children)
    g.group_mode = "all"
    assert pl_cues[0] is not None
    print("ok  a playlist keeps one row per cue")

    print("all row tests passed")
    os._exit(0)                       # no "save changes?" question at the end


if __name__ == "__main__":
    main()
