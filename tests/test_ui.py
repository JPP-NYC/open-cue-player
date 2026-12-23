"""End-to-end test of the main window (runs under xvfb-run).

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_ui
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-ui-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtCore import QPoint, Qt                 # noqa: E402
from PySide6.QtTest import QTest                      # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

from opencue.app import dark_palette                  # noqa: E402
from opencue.ui import (C_LEN, C_LEVEL, C_NAME, C_OUT, C_STATUS, C_THEN,  # noqa: E402
                        KeyFilter, MainWindow, Settings)

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))


def make_wav(name, seconds, freq):
    t = np.arange(int(seconds * 44100)) / 44100
    env = np.minimum(1, np.minimum(t / 0.05, (seconds - t) / 0.05))
    x = (0.4 * np.sin(2 * np.pi * freq * t) * env * (0.6 + 0.4 * np.sin(2 * np.pi * 0.7 * t))).astype(np.float32)
    p = TMP / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(p, np.stack([x, x * 0.8], axis=1), 44100)
    return str(p)


def wait(app, seconds, until=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.01)
    return until is None


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)
    s = Settings()
    s.edit_go_stays = False      # these tests check GO moving the marker on
    s.fade_others_new = False      # cues here play over each other (tests/test_fade_others.py)
    s.video_windowed = True
    s.channels = 8
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.show()
    w.activateWindow()
    wait(app, 0.3)
    print("audio output:", w.engine.device_name, "| error:", w.engine.error)

    a1 = make_wav("Thunder.wav", 3.0, 110)
    a2 = make_wav("Doorbell.flac".replace(".flac", ".wav"), 2.0, 880)
    a3 = make_wav("Walk-in music.wav", 8.0, 330)
    vid = str(ROOT.parent / "scratch" / "white.mp4")
    files = [a3, a1, a2] + ([vid] if os.path.exists(vid) else [])
    w.add_files(files, None, 0)
    assert w.tree.topLevelItemCount() == len(files)
    assert wait(app, 15, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues)), \
        [(c.name, w.media.state(c), w.media.errors) for c in w.show_.cues]
    assert [c.number for c in w.show_.cues] == [str(i) for i in range(1, len(files) + 1)]
    print("ok  drop files, background loading, numbering")

    # Space = GO, playhead moves down
    w.tree.setFocus()
    w.tree.setCurrentItem(w.tree.topLevelItem(0))
    QTest.keyClick(w.tree, Qt.Key.Key_Space)
    wait(app, 0.1)
    c1, c2 = w.show_.cues[0], w.show_.cues[1]
    assert w.engine.is_playing(c1.id), w.engine.status()
    assert w._selected() is c2
    QTest.keyClick(w.tree, Qt.Key.Key_Space)          # inside double-GO window: ignored
    wait(app, 0.1)
    assert not w.engine.is_playing(c2.id)
    wait(app, 0.3)
    QTest.keyClick(w.tree, Qt.Key.Key_Space)
    wait(app, 0.15)
    assert w.engine.is_playing(c2.id)
    assert "▶" in w.items[c1.id].text(C_STATUS), w.items[c1.id].text(C_STATUS)
    print("ok  Space GO, double-GO protection, playing status")
    w.grab().save(str(SHOTS / "1-playing.png"))

    # Esc = stop all with fade; Esc twice = instant
    QTest.keyClick(w.tree, Qt.Key.Key_Escape)
    wait(app, 0.2)
    assert any(st.stopping for st in w.engine.status().values())
    wait(app, 1.2)
    assert not w.engine.status()
    QTest.keyClick(w.tree, Qt.Key.Key_Space)
    wait(app, 0.4)
    QTest.keyClick(w.tree, Qt.Key.Key_Escape)
    QTest.keyClick(w.tree, Qt.Key.Key_Escape)
    wait(app, 0.1)
    assert not w.engine.status()
    print("ok  Esc fade stop, Esc Esc instant stop")

    # Shift+Space = Fade & GO: what plays fades out while the standby cue starts
    w.settings.fade_go = 0.6
    w.tree.setCurrentItem(w.tree.topLevelItem(0))
    wait(app, 0.4)
    old = w.show_.cues[0]
    QTest.keyClick(w.tree, Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier)   # nothing playing: a plain GO
    wait(app, 0.4)
    assert w.engine.is_playing(old.id), w.engine.status()
    new = w._standby()
    assert new is not old
    QTest.keyClick(w.tree, Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier)
    wait(app, 0.2)
    st = w.engine.status()
    assert st[old.id].stopping and new.id in st and not st[new.id].stopping, st
    assert w._standby() is not new                    # the marker moved on, as with GO
    wait(app, 0.8)
    assert not w.engine.is_playing(old.id) and w.engine.is_playing(new.id), w.engine.status()
    assert "Fade && GO" in w.fade_go_act.text() and "Shift+Space" in w.fade_go_act.text()
    after = w._standby()
    QTest.mouseClick(w.go_btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier)  # Shift+click GO
    wait(app, 0.2)
    st = w.engine.status()
    assert st[new.id].stopping and after.id in st and not st[after.id].stopping, st
    QTest.keyClick(w.tree, Qt.Key.Key_Escape)
    QTest.keyClick(w.tree, Qt.Key.Key_Escape)
    wait(app, 0.1)
    assert not w.engine.status()
    print("ok  Shift+Space fade & GO: the playing cue fades out, the standby cue starts at once")

    # Typing a space in the name field must not fire GO
    w.tree.setCurrentItem(w.items[c1.id])
    w.inspector.name.setFocus()
    w.inspector.name.selectAll()
    QTest.keyClicks(w.inspector.name, "Big thunder")
    QTest.keyClick(w.inspector.name, Qt.Key.Key_Return)
    wait(app, 0.1)
    assert not w.engine.status(), "Space in the name field fired a cue"
    assert c1.name == "Big thunder", c1.name
    assert w.items[c1.id].text(C_NAME) == "Big thunder"
    print("ok  typing in fields doesn't trigger GO")

    # Trims and fades from the inspector and the waveform
    w.inspector.fade_in.setValue(2.0)
    w.inspector.wave.trimsChanged.emit(1.0, 6.0, 2.0, 1.5)
    wait(app, 0.1)
    assert (c1.start, c1.end, c1.fade_in, c1.fade_out) == (1.0, 6.0, 2.0, 1.5), (c1.start, c1.end, c1.fade_in, c1.fade_out)
    assert abs(w.inspector.start.value() - 1.0) < 1e-6 and abs(w.inspector.end.value() - 6.0) < 1e-6
    w.inspector.level.setValue(-6.0)
    assert c1.level_db == -6.0 and w.items[c1.id].text(C_LEVEL) == "-6.0 dB"
    w.inspector.fade_out.setValue(10.0)                       # longer than the cue: clamped
    assert c1.fade_in + c1.fade_out <= 5.0 + 1e-6, (c1.fade_in, c1.fade_out)
    w.tree.setFocus()
    w.inspector.play_btn.click()
    wait(app, 0.6)
    assert w.engine.is_playing(c1.id)
    assert w.inspector.wave.play_pos is not None
    w.grab().save(str(SHOTS / "2-inspector.png"))
    w.panic()
    wait(app, 0.1)
    print("ok  trims, fades, level, play from inspector")

    # Listening point: click the waveform, Play starts there; clicking while playing jumps
    wave = w.inspector.wave
    def x_for(t):
        a = wave._area()
        return int(a.left() + t / wave.duration * a.width())
    y = int(wave._area().center().y())
    QTest.mouseClick(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x_for(4.0), y))
    assert wave.cursor is not None and abs(wave.cursor - 4.0) < 0.05, wave.cursor
    assert not w.engine.status()                                 # a click alone doesn't play
    w.inspector.play_btn.click()
    wait(app, 0.2)
    el = w.engine.status()[c1.id].elapsed
    assert 2.9 < el < 3.4, el                                    # 4.0 s in the file = 3.0 s after start trim
    QTest.mouseClick(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x_for(2.0), y))
    wait(app, 0.15)
    el = w.engine.status()[c1.id].elapsed
    assert 0.9 < el < 1.4, el                                    # jumped back while playing
    w.grab().save(str(SHOTS / "4-listening-point.png"))
    w.panic()
    wait(app, 0.1)
    QTest.mouseDClick(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x_for(5.0), y))
    wait(app, 0.15)
    assert w.engine.is_playing(c1.id) and 3.9 < w.engine.status()[c1.id].elapsed < 4.4
    w.panic()
    wait(app, 0.1)
    print("ok  listening point: click, play from there, jump while playing, double-click")

    # Per-cue output and "use for all audio cues"
    insp = w.inspector
    labels = [insp.route.itemText(i) for i in range(insp.route.count())]
    assert labels[:4] == ["Outs 1+2", "Outs 3+4", "Outs 5+6", "Outs 7+8"], labels
    i = insp.route.findData("5")
    insp.route.setCurrentIndex(i)
    insp.route.activated.emit(i)
    assert c1.output == "5" and w.items[c1.id].text(C_OUT) == "5"
    w.fire(c1)
    wait(app, 0.1)
    assert w.engine._voices[-1].outs == (4,), w.engine._voices[-1].outs
    w.panic()
    i = insp.route.findData("3+4")
    insp.route.setCurrentIndex(i)
    insp.route.activated.emit(i)
    insp.route_all.click()
    audio = [c for c in w.show_.cues if c.kind == "audio"]
    assert all(c.output == "3+4" for c in audio) and w.show_.default_output == "3+4"
    assert w.meter.width() > 80                                  # 8 output bars
    print("ok  per-cue output, use for all audio cues, 8-output meter")

    # Reorder (with the small tool buttons under GO / STOP)
    w.tree.setCurrentItem(w.items[c1.id])
    w.tool_buttons["down"].click()
    assert w.show_.cues[1] is c1
    w.tool_buttons["up"].click()
    assert w.show_.cues[0] is c1
    w.move_cue(1)
    assert w.show_.cues[1] is c1
    assert "Ctrl" in w.tool_buttons["group"].toolTip() and "delete" not in w.tool_buttons
    print("ok  move cue (tool buttons and shortcut)")

    # Video cue
    if len(files) == 4 and w.video.available:
        vcue = w.show_.cues[3]
        w.tree.setCurrentItem(w.items[vcue.id])
        wait(app, 0.4)
        w.go()
        assert wait(app, 5, lambda: vcue.id in w.video.status()), "video did not start"
        w.grab().save(str(SHOTS / "3-video.png"))
        w.inspector.fill_route()
        assert w.inspector.route_label.text() == "Screen"
        w.stop_all()
        assert wait(app, 3, lambda: not w.video.status())
        p = w.video.screens[vcue.screen].player
        assert wait(app, 2, lambda: not p.vo_configured), "video window did not close"
        print("ok  video cue GO, stop, window closes")

    # Stand by: when the cue at the GO marker finishes, the marker moves on
    bell = next(c for c in w.show_.cues if c.name == "Doorbell")
    after_bell = w.show_.cues[w.show_.cues.index(bell) + 1]
    w.tree.setCurrentItem(w.items[bell.id])
    w.tree.setFocus()
    w.fire(bell)                                              # like ▶ Play: marker stays put
    wait(app, 0.3)
    assert w._standby() is bell
    assert wait(app, 3, lambda: w._standby() is after_bell), w._standby()
    w.tree.setCurrentItem(w.items[bell.id])
    w.fire(bell)
    wait(app, 0.3)
    w.stop_all()                                              # stopped by hand: stay on it
    wait(app, 1.5)
    assert w._standby() is bell, w._standby()
    print("ok  stand by on the next cue when a cue finishes (not when stopped by hand)")

    # Then: ↓ auto-follow, timed to the end of the cue (+ wait)
    thunder = next(c for c in w.show_.cues if c.name == "Thunder")
    big = next(c for c in w.show_.cues if c.name == "Big thunder")
    order = [c.name for c in w.show_.cues]
    assert order[:3] == ["Thunder", "Big thunder", "Doorbell"], order
    assert not w.items[thunder.id].icon(C_THEN).isNull()
    w.tree.setCurrentItem(w.items[thunder.id])
    assert not w.inspector.then_wait.isEnabled()              # wait only matters for ↓
    i = w.inspector.then_combo.findData("follow")
    w.inspector.then_combo.setCurrentIndex(i)
    w.inspector.then_combo.activated.emit(i)
    assert thunder.then == "follow"
    assert w.inspector.then_wait.isEnabled() and w.inspector.then_combo.currentData() == "follow"
    w.inspector.then_wait.setValue(0.5)
    assert thunder.then_wait == 0.5
    assert w.items[thunder.id].text(C_THEN) == "+0.5s"
    w.tree.setFocus()
    wait(app, 0.4)
    w.go()
    assert w._standby() is big
    seen = {}

    def thunder_done():
        s2 = w._statuses()
        if thunder.id in s2:
            seen["last"] = s2.get(big.id)
            return False
        seen["at_end"] = s2.get(big.id)
        return True
    assert wait(app, 5, thunder_done)
    at_end = seen["at_end"]
    assert at_end is not None and -0.6 < at_end[0] < -0.4, at_end   # starts 0.5 s after the end
    assert wait(app, 1.0, lambda: w._statuses().get(big.id, (-1,))[0] >= 0)
    assert w._standby() is bell                               # marker skipped the auto-started cue
    w.panic()
    wait(app, 0.2)
    print("ok  ↓ auto-follow: next cue starts 0.5 s after the end, GO marker moves on")

    # ⇊ auto-continue: next cue starts together with this one
    w.set_then(big, "continue")
    w.tree.setCurrentItem(w.items[big.id])
    wait(app, 0.4)
    w.go()
    wait(app, 0.15)
    assert w.engine.is_playing(big.id) and w.engine.is_playing(bell.id)
    assert w._standby() is not bell and w._standby() is not big
    w.panic()
    wait(app, 0.2)
    w.tree.setCurrentItem(w.items[thunder.id])
    w.grab().save(str(SHOTS / "6-then.png"))
    print("ok  ⇊ auto-continue: both start on one GO")

    # Stopping cancels the follow; ▶ Play (audition) doesn't trigger it
    w.tree.setCurrentItem(w.items[thunder.id])
    wait(app, 0.4)
    w.go()
    wait(app, 1.0)
    w.stop_all()
    wait(app, 3.0)
    assert not w.engine.is_playing(big.id), "follow ran after Stop All"
    w.fire(thunder)
    wait(app, 3.6)
    assert not w.engine.is_playing(big.id), "▶ Play triggered the follow"
    w.panic()
    w.set_then(thunder, "none")
    w.set_then(big, "none")
    print("ok  Stop All cancels ↓; ▶ Play doesn't trigger it")

    # GO key setting
    s.go_key = "pagedown"
    w._apply_go_key()
    assert "Page Down" in w.next_caption.text()
    w.tree.setCurrentItem(w.items[bell.id])
    w.tree.setFocus()
    wait(app, 0.4)
    QTest.keyClick(w.tree, Qt.Key.Key_Space)
    wait(app, 0.1)
    assert not w.engine.is_playing(bell.id)
    QTest.keyClick(w.tree, Qt.Key.Key_PageDown)
    wait(app, 0.1)
    assert w.engine.is_playing(bell.id)
    w.panic()
    s.go_key = "space"
    w._apply_go_key()
    wait(app, 0.2)
    print("ok  GO key can be Page Down")

    # Groups
    w.tree.clearSelection()
    w.tree.setCurrentItem(w.items[thunder.id])
    w.items[bell.id].setSelected(True)
    w.group_selected()
    w.tree.setFocus()
    group = w.show_.cues[0]
    assert group.is_group and [c.name for c in group.children] == ["Thunder", "Doorbell"], w.show_.cues
    assert [c.number for c in group.children] == [f"{group.number}.1", f"{group.number}.2"]
    assert w.items[group.id].childCount() == 2
    assert w.inspector.view_stack.currentIndex() == 1          # the timeline panel
    w.inspector.timeline.delayChanged.emit(bell.id, 1.0)       # drag Doorbell to start at +1 s
    assert bell.delay == 1.0 and w.items[group.id].text(C_LEN) == "0:03.0", w.items[group.id].text(C_LEN)
    has_video = len(files) == 4 and w.video.available
    if has_video:
        w.add_files([vid], group.id, 2)
        vchild = group.children[2]
        vchild.delay = 0.5
        assert vchild.number == f"{group.number}.3", vchild.number
        assert wait(app, 5, lambda: w.media.state(vchild) == "ready")
    w.tree.setCurrentItem(w.items[bell.id])                   # a cue inside the group...
    assert w._standby() is group                               # ...stands by the whole group
    wait(app, 0.4)
    w.go()
    wait(app, 0.15)
    st = w._statuses()
    assert thunder.id in st and st[thunder.id][0] >= 0
    assert st[bell.id][0] < 0, st[bell.id]                     # Doorbell waiting its 1 s
    assert group.id in st and w.items[group.id].text(C_STATUS).startswith("▶")
    assert w._standby() is not group                           # marker moved past the group
    if has_video:
        assert st[vchild.id][0] < 0                            # video waiting its 0.5 s
        assert wait(app, 3, lambda: vchild.id in w.video.status()), "video in group didn't start"
    assert wait(app, 1.5, lambda: w._statuses().get(bell.id, (-1,))[0] >= 0)
    w.tree.setCurrentItem(w.items[group.id])
    wait(app, 0.1)
    assert w.inspector.timeline.play_pos is not None
    w.inspector.level.setValue(-10.0)                          # group level, live
    wait(app, 0.1)
    v = next(v for v in w.engine._voices if v.cue_id == thunder.id)
    assert abs(v.level - 10 ** (-10 / 20)) < 1e-3, v.level
    w.grab().save(str(SHOTS / "5-group.png"))
    w.stop_all()
    assert wait(app, 3, lambda: not w._statuses())
    print("ok  group: make, timeline delay, GO starts all, delayed starts, group level, stop")

    # GO on a group with a delayed cue, then Esc before it starts: it must not start
    w.tree.setCurrentItem(w.items[group.id])
    wait(app, 0.4)
    bell.delay = 2.0
    w.go()
    wait(app, 0.3)
    w.panic()
    wait(app, 2.2)
    assert bell.id not in w._statuses()
    print("ok  stopping a group cancels cues still waiting to start")

    # Save As: folder with show file and copied media; reopen
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(TMP / "Shows" / "Annie"), ""))
    assert w.save_as()
    show_file = TMP / "Shows" / "Annie" / "Annie.ocshow"
    assert show_file.exists()
    media = sorted(p.name for p in (TMP / "Shows" / "Annie" / "media").iterdir())
    assert "Thunder.wav" in media and len(media) == len(files), media
    assert wait(app, 10, lambda: all(w.media.state(c) == "ready" for c in w.show_.media_cues()))
    w.show_.cues[0].name = "changed"
    w._changed()
    wait(app, 1.6)                                           # autosave
    assert '"changed"' in show_file.read_text()
    assert w.open_show(str(show_file))
    names = [c.name for c in w.show_.cues]
    assert names[0] == "changed" and "Big thunder" in names, names
    g2 = w.show_.cues[0]
    assert g2.is_group and [c.name for c in g2.children][:2] == ["Thunder", "Doorbell"]
    assert g2.children[1].delay == 2.0 and w.items[g2.id].childCount() == len(g2.children)
    print("ok  save as (media copied), autosave, reopen (group kept)")

    # Ungroup
    w.tree.setCurrentItem(w.items[g2.children[0].id])
    n_top = len(w.show_.cues)
    w.ungroup()
    assert len(w.show_.cues) == n_top - 1 + len(g2.children)
    assert not any(c.is_group for c in w.show_.cues)
    print("ok  ungroup")

    # Go to cue pop-up (Ctrl+J): Enter = stand by, Shift+Enter = play now, Esc = close
    w.panic()
    wait(app, 0.2)
    target = w.show_.cues[2]
    w.tree.setCurrentItem(w.tree.topLevelItem(0))
    w.tree.setFocus()
    w.focus_jump()
    box = w.jump_box
    wait(app, 0.1)
    assert box.isVisible()
    QTest.keyClicks(box.field, target.number)
    assert target.name in box.info.text(), box.info.text()
    QTest.keyClick(box.field, Qt.Key.Key_Return)
    wait(app, 0.1)
    assert w._standby() is target and not w._statuses()       # standing by, nothing playing
    assert not box.isVisible()
    w.tree.setCurrentItem(w.tree.topLevelItem(0))
    w.focus_jump()
    QTest.keyClicks(box.field, target.number)
    QTest.keyClick(box.field, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    wait(app, 0.15)
    assert target.id in w._statuses(), "Shift+Enter did not play the cue"
    nxt = w.show_.cues[3] if len(w.show_.cues) > 3 else None
    assert w._standby() is nxt                                 # marker moved past it
    w.focus_jump()
    QTest.keyClicks(box.field, "999")
    assert "No cue" in box.info.text()
    QTest.keyClick(box.field, Qt.Key.Key_Return)
    assert box.isVisible()                                     # unknown number: box stays open
    box.reject()
    wait(app, 0.1)
    assert target.id in w._statuses(), "closing the go-to box stopped the show"
    w.panic()
    wait(app, 0.2)
    print("ok  go to cue pop-up: stand by, play now, unknown number")

    # Per-cue "Go to cue #": ● jumps the marker, ↓ plays the target, own number loops
    a, b, c = w.show_.cues[0], w.show_.cues[1], w.show_.cues[2]
    for x in (a, b, c):
        w.set_then(x, "none")
        x.goto = ""
    w.tree.setCurrentItem(w.items[a.id])
    w.inspector.goto.setText(c.number)
    w.inspector.goto.editingFinished.emit()
    assert a.goto == c.number and "→" in w.items[a.id].text(C_THEN)
    assert c.name in w.inspector.goto_info.text()
    w.tree.setFocus()
    wait(app, 0.4)
    w.go()
    assert w._standby() is c, w._standby()                     # skipped b
    w.panic()
    wait(app, 0.2)
    w.set_then(a, "follow")
    w.tree.setCurrentItem(w.items[a.id])
    wait(app, 0.4)
    w.go()
    wait(app, 0.1)
    la = w._statuses()[a.id][1]
    assert wait(app, la + 1.5, lambda: c.id in w._statuses()), "↓ did not play the go-to target"
    assert b.id not in w._statuses()
    w.panic()
    wait(app, 0.2)
    # loop: ↓ onto itself (use the 2 s Doorbell if it's in the list)
    loop = next((x for x in w.show_.cues if x.name == "Doorbell"), a)
    w.set_then(loop, "follow")
    loop.goto = loop.number
    w.tree.setCurrentItem(w.items[loop.id])
    wait(app, 0.4)
    w.go()
    wait(app, 0.1)
    length = w._statuses()[loop.id][1]
    wait(app, length + 0.5)
    st = w._statuses()
    assert loop.id in st and 0.2 < st[loop.id][0] < 1.0, st.get(loop.id)   # second time round
    assert sum(1 for v in w.engine._voices if v.cue_id == loop.id) == 1      # no pile-up
    wait(app, length)
    assert loop.id in w._statuses()                            # third time round
    w.stop_all()
    assert wait(app, 2.5, lambda: not w._statuses()), "loop didn't stop"
    wait(app, length)
    assert not w._statuses(), "loop restarted after Stop All"
    # unknown target: falls back to the next cue in the list
    w.set_then(loop, "none")
    loop.goto = "999"
    w.tree.setCurrentItem(w.items[loop.id])
    wait(app, 0.4)
    w.go()
    i = w.show_.cues.index(loop)
    expected = w.show_.cues[i + 1] if i + 1 < len(w.show_.cues) else None
    assert w._standby() is expected
    w.panic()
    for x in w.show_.cues:
        x.goto, x.then = "", "none"
        w._refresh_row(x)
    w.grab().save(str(SHOTS / "7-goto.png"))
    print("ok  per-cue go to cue: marker jump, ↓ to target, loop onto itself, unknown target")

    # Stop cue: GO on it fades out what's playing (not what starts after it)
    w.panic()
    wait(app, 0.2)
    first = w.show_.cues[0]
    w.tree.setCurrentItem(w.items[first.id])
    w.add_stop_cue()
    stop = w._selected()
    assert stop.is_stop and w.show_.cues[1] is stop and stop.name == "Stop all"
    w.inspector.fade_out.setValue(0.5)
    assert stop.fade_out == 0.5 and "0.5 s fade" in w.items[stop.id].text(C_STATUS)
    w.tree.setCurrentItem(w.items[first.id])
    wait(app, 0.4)
    w.go()                                                  # play the first cue
    wait(app, 0.3)
    assert first.id in w._statuses() and w._standby() is stop
    wait(app, 0.4)
    w.go()                                                  # GO on the Stop cue
    wait(app, 0.15)
    st = w._statuses()
    assert st.get(first.id, (0, 0, False))[2], "first cue isn't fading out"
    assert wait(app, 1.0, lambda: first.id not in w._statuses())
    # Stop cue with ⇊ into the next cue: the next cue must keep playing
    nxt = w.show_.cues[2]
    w.set_then(stop, "continue")
    w.tree.setCurrentItem(w.items[first.id])
    wait(app, 0.4)
    w.go()
    wait(app, 0.4)
    w.go()                                                  # stop + next together
    wait(app, 0.8)
    st = w._statuses()
    assert first.id not in st and nxt.id in st, st
    w.panic()
    wait(app, 0.2)
    # targeted stop: only cue `nxt`
    w.set_then(stop, "none")
    w.inspector.set_cue(stop)
    w.tree.setCurrentItem(w.items[stop.id])
    w.inspector.stop_target.setText(nxt.number)
    w.inspector.stop_target.editingFinished.emit()
    assert stop.stop_target == nxt.number and stop.name == f"Stop cue {nxt.number}"
    w.fire(first)
    w.fire(nxt)
    wait(app, 0.2)
    w.fire(stop)
    wait(app, 0.9)
    st = w._statuses()
    assert first.id in st and nxt.id not in st, st
    w.panic()
    wait(app, 0.2)
    w.grab().save(str(SHOTS / "8-stop.png"))
    w.tree.setCurrentItem(w.items[stop.id])
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    w.delete_cue()
    assert not any(c.is_stop for c in w.show_.cues)
    print("ok  stop cue: stop all with fade, ⇊ into next keeps it playing, targeted stop")

    # Undo / Redo
    w.panic()
    wait(app, 0.2)
    w._commit_undo()
    first = w.show_.cues[0]
    w.tree.setCurrentItem(w.items[first.id])
    old_fi = first.fade_in
    w.inspector.fade_in.setValue(old_fi + 1.5)
    w._commit_undo()
    assert "fade in" in w.a_undo.text(), w.a_undo.text()
    w.tool_buttons["undo"].click()
    first = w.show_.find(first.id)
    assert first.fade_in == old_fi, first.fade_in
    assert abs(w.inspector.fade_in.value() - old_fi) < 1e-6        # panel shows the undone value
    w.tool_buttons["redo"].click()
    assert w.show_.find(first.id).fade_in == old_fi + 1.5
    w.undo()
    # delete, then undo brings the cue back in the same place with the same id
    n = len(w.show_.cues)
    victim = w.show_.cues[1]
    vid, vname = victim.id, victim.name
    w.tree.setCurrentItem(w.items[vid])
    w.delete_cue()
    assert w.show_.find(vid) is None
    QTest.keyClick(w.tree, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert len(w.show_.cues) == n and w.show_.cues[1].id == vid and w.show_.cues[1].name == vname
    QTest.keyClick(w.tree, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert w.show_.find(vid) is None
    w.undo()
    assert w.show_.find(vid) is not None
    # a burst of edits (like dragging a marker) is one step
    c0 = w.show_.cues[0]
    w.tree.setCurrentItem(w.items[c0.id])
    before = c0.level_db
    for v in (-1, -2, -3, -4, -5):
        w.inspector.level.setValue(v)
    w._commit_undo()
    w.undo()
    assert w.show_.find(c0.id).level_db == before, w.show_.find(c0.id).level_db
    # Ctrl+Z while typing in a field undoes the typing, not the show
    w.tree.setCurrentItem(w.items[c0.id])
    w.inspector.name.setFocus()
    w.inspector.name.selectAll()
    QTest.keyClicks(w.inspector.name, "zzz")
    steps = len(w.history.undo_stack)
    QTest.keyClick(w.inspector.name, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert len(w.history.undo_stack) == steps and app.focusWidget() is w.inspector.name
    QTest.keyClick(w.inspector.name, Qt.Key.Key_Escape)
    w.tree.setFocus()
    w.inspector.set_cue(w._selected())
    print("ok  undo / redo: edit, delete, Ctrl+Z / Ctrl+Y, bursts as one step, text fields keep their own undo")

    # Delete
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    n = len(w.show_.cues)
    w.tree.setCurrentItem(w.tree.topLevelItem(0))
    w.delete_cue()
    assert len(w.show_.cues) == n - 1 and w.tree.topLevelItemCount() == n - 1
    print("ok  delete cue")

    # GO past the last cue
    w.tree.setCurrentItem(w.tree.topLevelItem(w.tree.topLevelItemCount() - 1))
    wait(app, 0.4)
    w.go()
    wait(app, 0.1)
    assert w._selected() is None and "end" in w.next_label.text()
    w.panic()
    print("ok  GO on last cue -> end of list")

    w.close()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all UI tests passed")


if __name__ == "__main__":
    main()
