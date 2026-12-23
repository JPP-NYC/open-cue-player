"""Copy, Paste and Duplicate cues (0.18.3): the copy keeps the cue's settings,
gets a new number and no triggers; in a group it starts where the original ends
(a loop), it can be slid over the original (an echo) and both play; Show Mode
locks Paste; Undo takes a paste back; Ctrl+C in a text field copies text.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_copy_paste
"""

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
from PySide6.QtCore import QItemSelectionModel, Qt    # noqa: E402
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

    w.close()
    print("all copy / paste tests passed")


if __name__ == "__main__":
    main()
