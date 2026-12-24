"""Copy, Paste and Duplicate cues (0.18.3): the copy keeps the cue's settings,
gets a new number and no triggers; in a group it starts where the original ends
(a loop), it can be slid over the original (an echo) and both play; Show Mode
locks Paste; Undo takes a paste back; Ctrl+C in a text field copies text.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_copy_paste
"""

import copy
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-copy-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtCore import QItemSelectionModel, QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest                      # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from opencue.app import dark_palette                  # noqa: E402
from opencue.ui import KeyFilter, MainWindow, Settings  # noqa: E402


def dc(path, seconds, amp=0.3, rate=48000):
    sf.write(path, (amp * np.ones(int(seconds * rate))).astype(np.float32), rate, subtype="FLOAT")
    return str(path)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)

    def wait(seconds, until=None):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.01)
        return until is None

    s = Settings()
    s.advance_on_end = True
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.resize(1300, 900)
    w.show()
    w.activateWindow()
    wait(1.5, lambda: w.isActiveWindow())

    def playing(cid):
        st = w.engine.status().get(cid)
        return st is not None and not st.stopping and st.elapsed >= 0

    def quiet():
        w.panic()
        return wait(3, lambda: not w._statuses())

    def go_on(cue):
        w.tree.setCurrentItem(w.items[cue.id])
        w.last_go = 0.0
        w.go()

    assert wait(10, lambda: w.engine.started)
    src = TMP / "src"
    src.mkdir()
    w.add_files([dc(src / "Song.wav", 4.0), dc(src / "Bell.wav", 0.6), dc(src / "Door.wav", 1.0)],
                None, 0)
    assert wait(20, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    song, bell, door = w.show_.cues
    w.tree.clearSelection()
    w.items[song.id].setSelected(True)
    w.items[bell.id].setSelected(True)
    group = w.group_selected()
    assert group is not None and group.children == [song, bell]
    assert [c.number for c in w.show_.cues] == ["1", "3"], [c.number for c in w.show_.cues]
    song.start, song.end, song.fade_in, song.level_db = 0.5, 2.5, 0.2, -3.0
    song.markers = [{"t": 1.0, "name": "hit"}]
    song.notes, song.hotkey, song.midi_trigger, song.color = "Hook", "F5", "note:1:60", "blue"
    song.fade_others = True                   # copies in the same group must not fade it out
    w.rebuild_triggers()

    # ------------------------------------------------------------ duplicate in a group
    w.tree.clearSelection()
    w.select_cue(song.id)
    copies = w.duplicate_cues()
    assert len(copies) == 1
    dup = copies[0]
    assert group.children == [song, dup, bell], [c.number for c in group.children]
    assert dup.id != song.id and dup.number == "1.3", dup.number
    assert (dup.path, dup.start, dup.end, dup.fade_in, dup.level_db) == \
        (song.path, 0.5, 2.5, 0.2, -3.0)
    assert dup.markers == song.markers and dup.markers is not song.markers
    assert dup.notes == "Hook" and dup.color == "blue" and dup.fade_others
    assert dup.hotkey == "" and dup.midi_trigger == ""          # one key never fires two cues
    assert w._hotkeys.get("F5") == song.id
    assert abs(dup.delay - 2.0) < 1e-6, dup.delay               # starts where the original ends
    assert w._selected() is dup
    assert w._clipboard == []                                   # Duplicate leaves the clipboard
    print("ok  Duplicate: same file, trims, fades, level, markers; new number, no triggers;"
          " it starts where the original ends")

    go_on(group)                              # loop: the copy follows the original
    assert wait(2, lambda: playing(song.id))
    assert not playing(dup.id)
    assert wait(3, lambda: playing(dup.id)), "the copy didn't start"
    assert quiet()
    dup.delay = 0.3                           # echo: slid over the original, both play
    go_on(group)
    assert wait(2, lambda: playing(song.id) and playing(dup.id))
    wait(0.5)
    assert playing(song.id) and playing(dup.id), "a copy in the same group faded the original"
    assert quiet()
    print("ok  the copy loops after the original, or overlaps it (echo): both play")

    # ------------------------------------------------------------ copy, paste in the main list
    w.tree.clearSelection()
    w.select_cue(door.id)
    assert w.copy_cues() == 1
    door.name = "Changed after Copy"
    w.select_cue(group.id)
    pasted = w.paste_cues()
    assert len(pasted) == 1
    p = pasted[0]
    assert w.show_.cues == [group, p, door], [c.number for c in w.show_.cues]
    assert p.name == "Door" and p.number == "4" and p.delay == door.delay == 0.0
    again = w.paste_cues()[0]                 # the clipboard pastes as many times as wanted
    assert again.id != p.id and again.number == "5" and w.show_.cues.index(again) == 2
    print("ok  Copy + Paste: after the selected cue, as it was when copied, as often as wanted")

    # ------------------------------------------------------------ a group, pasted from inside one
    w.tree.clearSelection()
    w.select_cue(group.id)
    w.copy_cues()
    w.select_cue(bell.id)                     # inside the group: a group goes after it
    gcopy = w.paste_cues()[0]
    assert gcopy.is_group and w.show_.cues.index(gcopy) == 1
    assert [c.number for c in gcopy.children] == [f"{gcopy.number}.{k}" for k in (1, 2, 3)]
    assert {c.id for c in gcopy.children}.isdisjoint({c.id for c in group.children})
    assert all(c.hotkey == "" for c in gcopy.children)
    assert w.show_.find(gcopy.children[0].id) is gcopy.children[0]
    assert w.items[gcopy.id].childCount() == 3
    print("ok  a copied group comes with copies of its cues, after the group it was pasted in")

    # ------------------------------------------------------------ a cue pasted into a playlist
    w.tree.clearSelection()
    w.items[p.id].setSelected(True)
    w.items[again.id].setSelected(True)
    pl = w.group_selected(playlist=True)
    w.select_cue(pl.children[0].id)
    one = w.duplicate_cues()[0]
    assert one.delay == pl.children[0].delay == 0.0           # a playlist plays in turn: no shift
    print("ok  in a playlist the copy keeps its delay (the cues play one after another)")

    # ------------------------------------------------------------ several cues at once
    w.tree.clearSelection()
    w.items[song.id].setSelected(True)
    w.items[bell.id].setSelected(True)
    w.tree.setCurrentItem(w.items[bell.id], 0, QItemSelectionModel.SelectionFlag.NoUpdate)
    song.delay, bell.delay = 0.0, 1.0
    w._commit_undo()                           # so Undo below takes back just this duplicate
    two = w.duplicate_cues()
    assert len(two) == 2 and group.children[-2:] == two, [c.number for c in group.children]
    span = max(0.0 + 2.0, 1.0 + 0.6)                           # the copied block's length
    assert abs(two[0].delay - span) < 1e-6 and abs(two[1].delay - (1.0 + span)) < 1e-6, \
        [c.delay for c in two]
    print("ok  several cues duplicated together keep their timing, after the block")

    # ------------------------------------------------------------ undo, Show Mode
    count = len(group.children)
    w._commit_undo()
    w.undo()
    g2 = w.show_.find(group.id)                # Undo rebuilds the show: find it again
    assert len(g2.children) == count - 2, (len(g2.children), count)
    w.set_show_mode(True, ask=False)
    w.select_cue(door.id)
    assert w.copy_cues() == 1                  # Copy changes nothing: allowed
    n = len(w.show_.cues)
    assert w.paste_cues() == [] and w.duplicate_cues() == [] and len(w.show_.cues) == n
    w.set_show_mode(False, ask=False)
    print("ok  Undo takes a paste back; Show Mode locks Paste and Duplicate, not Copy")

    # ------------------------------------------------------------ Stop, Fade, Wait… cues
    # A group never runs a control cue inside it, so a paste may not put one there.
    from opencue.model import CONTROL_KINDS, Cue
    g2 = w.show_.find(group.id)
    kids = [c.id for c in g2.children]
    for kind in CONTROL_KINDS:
        w._clipboard = [Cue(kind=kind)]
        w.select_cue(kids[0])
        c = w.paste_cues()[0]
        assert c.kind == kind and w.show_.parent_of(c.id) is None, f"a {kind} cue went in the group"
        assert w.show_.cues.index(c) == w.show_.cues.index(g2) + 1
    w._clipboard = [Cue(kind="stop"), copy.deepcopy(g2.children[0])]   # with an audio cue: together
    w.select_cue(kids[0])
    assert all(w.show_.parent_of(c.id) is None for c in w.paste_cues())
    assert [c.id for c in g2.children] == kids
    print("ok  Stop, Fade, Wait… cues pasted from inside a group go after it")

    # ... nor from a lane in the group's timeline: Ctrl+V on it, or its right-click menu
    w._clipboard = [Cue(kind="stop")]
    for by_menu in (False, True):
        w.tree.clearSelection()
        w.select_cue(g2.id)
        w.inspector.timeline.selected = kids[0]
        c = w.paste_cues(after=g2.children[0] if by_menu else None)[0]
        assert w.show_.cues.index(c) == w.show_.cues.index(g2) + 1 and w._selected() is c
    assert [c.id for c in g2.children] == kids
    print("ok  ... and from a lane in the group's timeline too")

    # ------------------------------------------------------------ duplicate across groups
    a, b = Cue(kind="group", number="90"), Cue(kind="group", number="91", group_mode="playlist")
    a.children = [copy.deepcopy(g2.children[0])]
    b.children = [copy.deepcopy(g2.children[1]), copy.deepcopy(g2.children[0])]
    lone = copy.deepcopy(g2.children[0])
    for c in (*a.children, *b.children, lone):
        c.id = Cue(kind=c.kind).id
    lone.number, b.children[0].delay = "92", 0.5
    originals = [a.children[0], b.children[0], lone]
    w.show_.cues += [a, b, lone]
    w._populate(select_id=originals[0].id)
    w._commit_undo()
    order = [c.id for c in w.show_.cues]
    for c in originals:
        w.items[c.id].setSelected(True)
    made = w.duplicate_cues()
    assert [w.show_.parent_of(c.id) for c in made] == [a, b, None], "a copy left its group"
    assert a.children == [originals[0], made[0]] and b.children[1] is made[1]
    assert made[0].delay > originals[0].delay and made[1].delay == 0.5    # as in one group
    assert w.show_.cues[-2:] == [lone, made[2]] and len({c.number for c in made}) == 3
    assert {c.id for c in w._selected_cues()} == {c.id for c in made}
    w._commit_undo()
    w.undo()                                   # one Undo takes them all back
    assert [c.id for c in w.show_.cues] == order
    assert [len(w.show_.find(g.id).children) for g in (a, b)] == [1, 2]
    print("ok  Duplicate with cues from several groups: each copy stays in its own group")

    # ------------------------------------------------------------ keys
    w.tree.setFocus()
    w.select_cue(w.show_.find(door.id).id)
    w._clipboard = []
    QTest.keyClick(w.tree, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    wait(0.1)
    assert len(w._clipboard) == 1 and w._clipboard[0].id == door.id, "Ctrl+C didn't copy the cue"
    n = len(w.show_.cues)
    QTest.keyClick(w.tree, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    wait(0.1)
    assert len(w.show_.cues) == n + 1, "Ctrl+V didn't paste"
    QTest.keyClick(w.tree, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    wait(0.1)
    assert len(w.show_.cues) == n + 2, "Ctrl+D didn't duplicate"
    name = w.inspector.name
    name.setFocus()
    wait(0.1)
    name.selectAll()
    before = list(w._clipboard)
    QTest.keyClick(name, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    wait(0.1)
    assert QApplication.clipboard().text() == name.text(), QApplication.clipboard().text()
    assert w._clipboard == before, "Ctrl+C in a text field copied the cue"
    n = len(w.show_.cues)
    QTest.keyClick(name, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    wait(0.1)
    assert len(w.show_.cues) == n, "Ctrl+V in a text field pasted a cue"
    print("ok  Ctrl+C / Ctrl+V / Ctrl+D in the list; in a text field they copy and paste text")

    # ------------------------------------------------------------ a lane dragged in the timeline
    g = w.show_.find(group.id)                 # (Undo made new cue objects)
    w.tree.clearSelection()
    w.select_cue(g.id)                         # the group's row: its timeline in the cue panel
    wait(0.5)
    tl = w.inspector.timeline
    assert w.inspector.cue is g and tl.isVisible()

    def drag_lane(tl, cue, dx=40):
        i = next(k for k, x in enumerate(tl.lanes) if x.cue_id == cue.id)
        r = tl._bar(i, tl.lanes[i])
        p0 = r.center().toPoint()
        QTest.mousePress(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p0)
        QTest.mouseMove(tl, p0 + type(p0)(dx // 2, 0))
        QTest.mouseMove(tl, p0 + type(p0)(dx, 0))
        QTest.mouseRelease(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           p0 + type(p0)(dx, 0))
        wait(0.2)

    first = g.children[0]
    before_top, before_kids = len(w.show_.cues), len(g.children)
    old_delay = first.delay
    drag_lane(tl, first)
    assert first.delay != old_delay, "the drag didn't move the lane"
    assert w._selected() is g and tl.selected == first.id     # highlighted, the list still on the group
    QTest.keyClick(tl, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    wait(0.3)
    assert len(w.show_.cues) == before_top, "Ctrl+D copied the whole group"
    assert len(g.children) == before_kids + 1
    lane_copy = g.children[1]
    assert lane_copy.path == first.path and lane_copy.id != first.id
    assert w._selected() is g and w.inspector.cue is g       # the group's timeline stays shown
    assert tl.selected == lane_copy.id                         # with the copy highlighted
    assert any(x.cue_id == lane_copy.id for x in tl.lanes)
    QTest.keyClick(tl, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)   # again: the copy's copy
    wait(0.3)
    assert len(g.children) == before_kids + 2 and tl.selected == g.children[2].id
    assert abs(g.children[2].delay - (lane_copy.delay + 2.0)) < 1e-6   # end to end: a loop
    print("ok  a lane dragged in the group's timeline: Ctrl+D copies that lane, in the same group,"
          " and the timeline stays with the copy picked")

    # the Timeline window, and Copy + Paste there
    w.open_timeline()
    tw = w.timeline_win
    tw.resize(1100, 500)
    wait(0.5)
    wtl = tw.timeline
    w.copy_cues()                              # nothing picked in the window yet: copies...
    assert w._clipboard[0].id == g.children[2].id           # ... the lane picked in the panel
    w.tree.setFocus()
    w.select_cue(door.id)
    w.tree.clearSelection()                    # (a click on a row selects just that row)
    w.select_cue(g.id)                         # the group's row again: no lane picked any more
    wait(0.3)
    assert tl.selected is None and wtl.selected is None
    target = g.children[-1]
    drag_lane(wtl, target)
    assert w._selected() is g and wtl.selected == target.id
    n_kids = len(g.children)
    w.copy_cues()
    assert w._clipboard[0].id == target.id
    pasted = w.paste_cues()
    assert len(pasted) == 1 and pasted[0] in g.children and len(g.children) == n_kids + 1
    assert w._selected() is g and wtl.selected == pasted[0].id
    # a lane picked in one view is the one picked in the other: no older pick is left behind
    one, two = g.children[0], g.children[1]
    for here, there in ((tl, wtl), (wtl, tl)):
        drag_lane(here, one, 6)
        assert tl.selected == wtl.selected == one.id
        drag_lane(there, two, 6)
        assert tl.selected == wtl.selected == two.id
        w.activateWindow()
        w.tree.setFocus()                      # (as when the Edit menu is used)
        w.copy_cues()
        assert w._clipboard[0].id == two.id, "Copy took the lane picked earlier in the other view"
    tw.close()
    w.select_cue(door.id)
    w.tree.clearSelection()
    w.select_cue(g.id)
    wait(0.3)
    n = len(w.show_.cues)
    w.duplicate_cues()                         # the group's row, no lane picked: the whole group
    assert len(w.show_.cues) == n + 1 and w.show_.cues[w.show_.cues.index(g) + 1].is_group
    print("ok  the same in the Timeline window; the group's own row still copies the whole group")

    # ------------------------------------------------------------ right-click menus
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtWidgets import QMenu
    import opencue.ui as ui_mod
    shown = []

    class NoWaitMenu(QMenu):                   # records what a right-click menu offers
        def exec(self, *a, **k):
            shown.append({x.text().split("\t")[0]: x for x in self.actions() if x.text()})

    real_menu, ui_mod.QMenu = ui_mod.QMenu, NoWaitMenu

    def right_click(widget, point):
        QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point,
                                                         widget.mapToGlobal(point)))
        wait(0.2)
        return shown[-1]

    w.tree.clearSelection()
    w.select_cue(g.id)
    wait(0.4)
    lane_cue = g.children[0]
    i = next(k for k, x in enumerate(tl.lanes) if x.cue_id == lane_cue.id)
    menu = right_click(tl, tl._bar(i, tl.lanes[i]).center().toPoint())
    assert tl.selected == lane_cue.id                          # the lane right-clicked is picked
    assert f"Copy cue {lane_cue.number}" in menu and f"Duplicate cue {lane_cue.number}" in menu, menu
    assert any(k.startswith("Paste the copied cue") for k in menu), menu
    n = len(g.children)
    menu[f"Duplicate cue {lane_cue.number}"].trigger()
    wait(0.3)
    assert len(g.children) == n + 1 and g.children[1].path == lane_cue.path
    assert w._selected() is g and tl.selected == g.children[1].id   # the timeline stays
    menu = right_click(tl, tl._bar(0, tl.lanes[0]).center().toPoint())
    menu[f"Copy cue {g.children[0].number}"].trigger()
    assert w._clipboard[0].id == g.children[0].id
    print("ok  right-click on a lane in a group's timeline: Copy / Paste / Duplicate that cue")

    w.select_cue(lane_cue.id)                                 # the cue's own waveform
    wait(0.5)
    wv = w.inspector.wave
    assert w.inspector.cue is lane_cue and wv.loaded
    menu = right_click(wv, QPoint(wv.width() // 2, wv.height() // 2))
    assert "Play from" in " ".join(menu) and f"Copy cue {lane_cue.number}" in menu, menu
    n = len(g.children)
    menu[f"Duplicate cue {lane_cue.number}"].trigger()
    wait(0.3)
    assert len(g.children) == n + 1
    dup2 = w._selected()
    assert dup2 is not lane_cue and dup2.path == lane_cue.path and dup2 in g.children
    w.set_show_mode(True, ask=False)
    menu = right_click(wv, QPoint(wv.width() // 2, wv.height() // 2))
    assert any(k.startswith("Copy cue") for k in menu)
    assert not any(k.startswith(("Duplicate", "Paste")) for k in menu), menu
    w.set_show_mode(False, ask=False)
    ui_mod.QMenu = real_menu
    print("ok  right-click on a cue's waveform: Copy / Paste / Duplicate (Show Mode: Copy only)")

    # ------------------------------------------------------------ "GO stays on the cue" while editing
    assert Settings().edit_go_stays is True                  # on to begin with
    s.edit_go_stays = False
    assert quiet()
    d = w.show_.find(door.id)
    after = w.show_.cues[w.show_.cues.index(d) + 1]
    go_on(d)
    assert wait(1, lambda: w._standby() is after)             # off: GO moves on, as before
    assert quiet()
    s.edit_go_stays = True
    go_on(d)
    assert wait(1, lambda: playing(d.id))
    assert w._standby() is d                                 # on: the marker stays on the cue
    assert wait(3, lambda: not playing(d.id))                # (Door is 1 s long)
    wait(0.5)
    assert w._standby() is d                                 # ... also when it ends by itself
    w.set_show_mode(True, ask=False)
    go_on(d)
    assert wait(1, lambda: w._standby() is after)             # Show Mode: GO always moves on
    w.set_show_mode(False, ask=False)
    s.edit_go_stays = False
    assert quiet()
    print("ok  \"GO stays on the cue\" while editing: off = moves on; on = stays (also when the cue"
          " ends); Show Mode always moves on")

    # ------------------------------------------------------------ Space plays, Space stops (editing)
    s.edit_go_stays = True
    d = w.show_.find(door.id)
    go_on(d)
    assert wait(1, lambda: playing(d.id))
    go_on(d)                                                 # GO again while it plays: stops it
    assert wait(1, lambda: d.id not in w._statuses())
    assert w._standby() is d
    go_on(d)                                                 # and again: plays it
    assert wait(1, lambda: playing(d.id))
    w.set_show_mode(True, ask=False)                         # Show Mode: GO is GO, moves on
    assert quiet()
    go_on(d)
    assert wait(1, lambda: playing(d.id) and w._standby() is not d)
    w.set_show_mode(False, ask=False)
    assert quiet()
    print("ok  while editing, Space plays the cue and Space again stops it; Show Mode moves on")

    # ------------------------------------------------------------ Reverse
    rate = 48000
    ramp = np.linspace(0.0, 0.8, 2 * rate, endpoint=False).astype(np.float32)   # louder and louder
    sf.write(src / "Ramp.wav", ramp, rate, subtype="FLOAT")
    w.add_files([str(src / "Ramp.wav")], None, len(w.show_.cues))
    rc = w.show_.cues[-1]
    assert wait(20, lambda: w.media.state(rc) == "ready")
    original = Path(rc.path)
    before_bytes = original.read_bytes()
    rc.start, rc.end, rc.fade_in, rc.level_db = 0.5, 1.5, 0.1, -2.0
    rc.markers = [{"t": 0.7, "name": "hit"}, {"t": 1.8, "name": "outside"}]
    w._commit_undo()                           # (trims set in the panel are their own undo step)
    w.select_cue(rc.id)
    wait(0.3)
    shown.clear()
    real_menu, ui_mod.QMenu = ui_mod.QMenu, NoWaitMenu
    wv = w.inspector.wave
    wait(0.3, lambda: wv.loaded)
    menu = right_click(wv, QPoint(wv.width() // 2, wv.height() // 2))
    assert "Reverse (play it backwards)" in menu, menu
    menu["Reverse (play it backwards)"].trigger()
    wait(0.3)
    ui_mod.QMenu = real_menu
    rev = Path(rc.path)
    assert rev.name == "Ramp-reversed.flac" and rev.parent.name == "reversed", rev   # (show not saved)
    assert (rc.start, rc.end, rc.fade_in, rc.level_db) == (0.0, None, 0.1, -2.0)
    assert rc.name == "Ramp (reversed)" and rc.markers == [{"t": 0.8, "name": "hit"}], rc.markers
    data, r2 = sf.read(str(rev), dtype="float32")
    assert data.ndim == 2 and abs(len(data) / r2 - 1.0) < 0.002, (data.shape, r2)
    head, tail = data[:200, 0].mean(), data[-200:, 0].mean()
    assert abs(head - 0.6) < 0.01 and abs(tail - 0.2) < 0.01, (head, tail)   # quieter and quieter
    assert original.read_bytes() == before_bytes                              # the file isn't touched
    assert wait(20, lambda: w.media.state(rc) == "ready")
    go_on(rc)
    assert wait(2, lambda: playing(rc.id)), "the reversed cue doesn't play"
    assert quiet()
    w._commit_undo()
    w.undo()
    rc = w.show_.find(rc.id)
    assert (Path(rc.path), rc.start, rc.end, rc.name) == (original, 0.5, 1.5, "Ramp"), rc
    assert wait(20, lambda: w.media.state(rc) == "ready")
    assert w.reverse_cue(rc)
    assert not w.reverse_cue(rc)                              # the new file is still loading: says so
    assert wait(20, lambda: w.media.state(rc) == "ready")
    assert w.reverse_cue(rc)                                  # twice: forwards again
    assert rc.name == "Ramp" and Path(rc.path).name == "Ramp-reversed-2-reversed.flac", rc.path
    assert rev.exists()                                       # (an existing file is never overwritten)
    w.set_show_mode(True, ask=False)
    assert not w.reverse_cue(rc)                              # Show Mode: locked
    w.set_show_mode(False, ask=False)
    print("ok  Reverse: the part between the trims, backwards, in a new file; markers mirrored;"
          " the original untouched; Undo; twice = forwards; locked in Show Mode")

    # a file that goes above full scale (float WAV, loud MP3): its peaks survive, for a turned-down cue
    sf.write(src / "Hot.wav", ramp * 2, rate, subtype="FLOAT")                # up to 1.6
    w.add_files([str(src / "Hot.wav")], None, len(w.show_.cues))
    hot = w.show_.cues[-1]
    assert wait(20, lambda: w.media.state(hot) == "ready")
    assert w.reverse_cue(hot) and Path(hot.path).name == "Hot-reversed.wav", hot.path
    data, _ = sf.read(hot.path, dtype="float32")
    assert np.allclose(data[:, 0], ramp[::-1] * 2, atol=1e-6), "the peaks were cut off"
    assert wait(20, lambda: w.media.state(hot) == "ready")
    assert w.media.audio[hot.path].peak > 1.5
    print("ok  Reverse keeps what goes above full scale (as a float WAV)")

    w.close()
    print("all copy / paste tests passed")


if __name__ == "__main__":
    main()
