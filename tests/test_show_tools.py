"""Audition, Fade cue, Show Mode, notes / colors / flags and Check Show, in the window.

Runs under xvfb-run:
    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_show_tools
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-tools-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                             # noqa: E402
import soundfile as sf                                         # noqa: E402
from PySide6.QtCore import Qt                                  # noqa: E402
from PySide6.QtTest import QTest                               # noqa: E402
from PySide6.QtWidgets import QAbstractItemView, QApplication, QMessageBox  # noqa: E402

from opencue.app import dark_palette                           # noqa: E402
from opencue.ui import (C_NAME, C_PLAYHEAD, C_STATUS, CUE_COLORS, KeyFilter,  # noqa: E402
                        MainWindow, Settings)

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))


def dc(path, seconds, amp=0.5, rate=48000):
    """A flat 'tone': the level on the meter is exactly the cue's gain."""
    sf.write(path, (amp * np.ones(int(seconds * rate))).astype(np.float32), rate, subtype="FLOAT")
    return str(path)


def answer(button):
    QMessageBox.question = staticmethod(lambda *a, **k: button)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)
    s = Settings()
    s.edit_go_stays = False      # these tests check GO moving the marker on
    s.channels = 4
    s.audition = "outs:3+4"
    s.advance_on_end = True
    s.video_windowed = True
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.show()

    def wait(sec, until=None):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.01)
        return until is None

    def voice(cid, engine=None):
        # (a voice a GO or STOP stopped waits silently for UNDO: not this cue's sound)
        return next((v for v in list((engine or w.engine)._voices)
                     if v.cue_id == cid and v.parked is None), None)

    def quiet():
        w.panic()
        return wait(3, lambda: not w._statuses())

    assert wait(10, lambda: w.engine.started)
    src = TMP / "src"
    src.mkdir()
    files = [dc(src / "Walk-in.wav", 8.0), dc(src / "Thunder.wav", 3.0), dc(src / "Bell.wav", 1.0)]
    w.add_files(files, None, 0)
    walkin, thunder, bell = w.show_.cues
    assert wait(20, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    insp = w.inspector
    w.activateWindow()
    wait(2, lambda: w.isActiveWindow())

    # ------------------------------------------------------------ audition
    w.tree.setCurrentItem(w.items[walkin.id])
    assert w.audition_on() and "Audition" in insp.play_btn.text()
    insp.play_btn.click()
    assert wait(2, lambda: voice(walkin.id) is not None)
    assert voice(walkin.id).outs == (2, 3) and walkin.id in w._auditioning
    assert wait(2, lambda: w.engine.peak[2] > 0.4)
    assert w.engine.peak[0] == 0.0, w.engine.peak               # nothing in the house
    wait(0.15)
    item = w.items[walkin.id]
    assert item.text(C_STATUS).startswith("🎧"), item.text(C_STATUS)
    assert w._standby() is walkin                                # ▶ Play never moves GO
    print("ok  ▶ Play auditions to outputs 3+4, the house outputs stay silent")

    w.go()                                                       # GO: the same cue, to the house
    assert wait(2, lambda: voice(walkin.id) is not None and voice(walkin.id).outs == (0, 1))
    wait(0.15)
    assert walkin.id not in w._auditioning and not item.text(C_STATUS).startswith("🎧")
    assert quiet()
    print("ok  GO plays the auditioned cue to the show output instead")

    w.tree.setCurrentItem(w.items[bell.id])
    w.fire(bell, from_pos=0.6, audition=True)                    # audition to the end
    assert wait(2, lambda: voice(bell.id) is not None)
    assert wait(3, lambda: not w._statuses())
    wait(0.2)
    assert w._standby() is bell, "an audition ending must not move the GO marker"
    print("ok  an audition that ends doesn't move the GO marker")

    s.audition = "outs:7+8"                                      # outputs that aren't open
    assert w.fire(walkin, audition=True) is False
    wait(0.2)
    assert voice(walkin.id) is None, "must not fall back to the house outputs"
    s.audition = ""
    w._setup_audition()
    assert not w.audition_on() and "Play" in insp.play_btn.text()
    w.fire(walkin, audition=True)                                # no audition: plays as set
    assert wait(2, lambda: voice(walkin.id) is not None and voice(walkin.id).outs == (0, 1))
    assert quiet()
    s.audition = "device:No Such Interface"
    w._setup_audition()
    assert w.aud_engine is None and not w.audition_on()
    s.audition = "outs:3+4"
    w._setup_audition()
    assert w.audition_on()
    print("ok  audition: refuses outputs that aren't open, off, and a missing device")

    # ------------------------------------------------------------ fade cue
    w.tree.setCurrentItem(w.items[walkin.id])
    w.add_fade_cue()
    fade = w._selected()
    assert fade.is_fade and fade.stop_target == walkin.number, fade
    insp.fade_out.setValue(0.5)
    insp.level.setValue(-20.0)
    wait(0.1)
    assert fade.fade_out == 0.5 and fade.fade_level == -20.0
    assert fade.name == f"Fade cue {walkin.number} to -20 dB", fade.name
    w.tree.setCurrentItem(w.items[walkin.id])
    w.go()
    assert wait(2, lambda: w.engine.peak[0] > 0.45)
    assert w._standby() is fade
    w.last_go = 0.0
    w.go()
    assert wait(0.4, lambda: "Fading" in w.items[fade.id].text(C_STATUS)), \
        w.items[fade.id].text(C_STATUS)
    assert wait(2, lambda: abs(w.engine.peak[0] - 0.05) < 0.005), w.engine.peak
    assert walkin.id in w._statuses()                            # still playing, just quieter
    assert quiet()
    print("ok  Fade cue brings a playing cue down to its level (and keeps it playing)")

    # ------------------------------------------------- notes, colors, flags
    w.tree.setCurrentItem(w.items[thunder.id])
    wait(0.1)
    insp.notes.setPlainText("Wait for the lightning\nthen GO")
    assert thunder.notes == "Wait for the lightning\nthen GO"
    row = w.items[thunder.id]
    assert row.text(C_NAME).endswith("✎") and "lightning" in row.toolTip(C_NAME)
    assert w.next_notes.isVisible() and "lightning" in w.next_notes.text()
    w._commit_undo()
    assert "notes" in w.history.undo_label(), w.history.undo_label()
    insp.color.setCurrentIndex(insp.color.findData("blue"))
    insp.color.activated.emit(insp.color.currentIndex())
    assert thunder.color == "blue"
    assert row.background(C_PLAYHEAD).color().name() == CUE_COLORS["blue"][1].lower()
    insp.flag_btn.click()
    assert thunder.flagged and row.text(C_NAME).startswith("⚑ ")
    w.set_color([walkin, bell], "green")
    assert walkin.color == bell.color == "green"
    insp.notes.setFocus()
    wait(0.1)
    typed = len(thunder.notes)
    QTest.keyClick(insp.notes, Qt.Key.Key_Space)                 # Space types, it doesn't GO
    wait(0.2)
    assert not w._statuses() and len(thunder.notes) == typed + 1, repr(thunder.notes)
    w.tree.setFocus()
    w.tree.setCurrentItem(w.items[bell.id])
    wait(0.1)
    assert not w.next_notes.isVisible()
    print("ok  notes (shown under NEXT), row colors and flags; Space types in the notes")

    # ------------------------------------------------------------ check show
    w.add_stop_cue()
    stop = w._selected()
    insp.stop_target.setText("99")
    insp.stop_target.editingFinished.emit()
    w._run_checks()
    texts = [p.text for p in w.problems]
    assert any("no cue 99" in t for t in texts), texts
    assert not w.problem_badge.isHidden() and w.problem_badge.text().startswith("⚠")
    w.open_check()
    dlg = w.check_dlg
    wait(0.2)
    assert dlg.isVisible() and dlg.list.topLevelItemCount() == len(w.problems) + 1  # + the flag
    w.tree.setCurrentItem(w.items[walkin.id])
    first = dlg.list.topLevelItem(0)
    dlg._go(first)
    assert w._selected().id == first.data(0, Qt.ItemDataRole.UserRole)
    flagged_row = dlg.list.topLevelItem(dlg.list.topLevelItemCount() - 1)
    assert flagged_row.text(0) == "⚑" and "lightning" in flagged_row.text(2)
    wait(0.3)
    if SHOTS:
        dlg.grab().save(str(SHOTS / "check_show.png"))
    stop.stop_target = walkin.number
    w._refresh_row(stop)
    w._run_checks()
    assert not any("no cue 99" in p.text for p in w.problems)
    assert w.problem_badge.isHidden(), [p.text for p in w.problems]
    dlg.close()
    print("ok  Check Show: badge, list, double-click goes to the cue, fixed = gone")

    # ------------------------------------------------------------ show mode
    w.tree.setCurrentItem(w.items[walkin.id])
    w.set_show_mode(True)
    wait(0.1)
    assert w.show_mode and Settings().show_mode
    for a in (w.a_add, w.a_stopcue, w.a_fadecue, w.a_delete, w.a_up, w.a_group,
              w.a_undo, w.a_redo, w.a_settings):
        assert not a.isEnabled(), a.text()
    assert not insp.name.isEnabled() and not insp.level.isEnabled() and insp.notes.isReadOnly()
    assert insp.wave.locked and w.tree.locked
    assert w.tree.dragDropMode() == QAbstractItemView.DragDropMode.NoDragDrop
    assert not w.mode_chip.isHidden() and "SHOW MODE" in w.windowTitle()
    assert w.mode_show_btn.isChecked() and not w.mode_edit_btn.isChecked()   # footer toggle
    before = [(c.id, c.then, c.color) for c in w.show_.cues]
    w.add_stop_cue()
    w.delete_cue()
    w.move_cue(1)
    w.set_then(walkin, "follow")
    w.set_color([walkin], "red")
    w.add_files([files[0]], None, 0)
    assert [(c.id, c.then, c.color) for c in w.show_.cues] == before
    w.set_flag([bell], True)                                     # flags still work
    assert bell.flagged
    insp.play_btn.click()                                        # audition still works
    assert wait(2, lambda: voice(walkin.id) is not None)
    assert quiet()
    w.tree.setCurrentItem(w.items[walkin.id])
    w.go()                                                       # and GO, of course
    assert wait(2, lambda: voice(walkin.id) is not None)
    assert quiet()
    if SHOTS:
        w.grab().save(str(SHOTS / "show_mode.png"))
    print("ok  Show Mode locks editing; GO, ▶ Play and flags still work")

    w2 = MainWindow(Settings())                                  # remembered next time
    assert w2.show_mode and not w2.a_add.isEnabled() and w2.tree.locked
    w2.close()
    wait(0.2)
    w.activateWindow()

    answer(QMessageBox.StandardButton.No)
    w.set_show_mode(False)
    assert w.show_mode and w.a_lock.isChecked()
    answer(QMessageBox.StandardButton.No)
    w.mode_edit_btn.click()                                      # footer toggle asks too
    assert w.show_mode and w.mode_show_btn.isChecked() and not w.mode_edit_btn.isChecked()
    answer(QMessageBox.StandardButton.Yes)
    w.set_show_mode(False)
    wait(0.1)
    assert not w.show_mode and not Settings().show_mode
    assert w.a_add.isEnabled() and insp.name.isEnabled() and not insp.notes.isReadOnly()
    assert w.tree.dragDropMode() == QAbstractItemView.DragDropMode.InternalMove
    assert not insp.wave.locked and w.mode_chip.isHidden()
    assert w.mode_edit_btn.isChecked() and not w.mode_show_btn.isChecked()
    w.mode_show_btn.click()                                      # footer toggle locks
    assert w.show_mode and w.a_lock.isChecked()
    answer(QMessageBox.StandardButton.Yes)
    w.mode_edit_btn.click()
    wait(0.1)
    assert not w.show_mode and w.mode_edit_btn.isChecked()
    n = len(w.show_.cues)
    w.add_stop_cue()
    assert len(w.show_.cues) == n + 1
    print("ok  leaving Show Mode asks first, then everything is editable again")

    # --------------------------------------------- Go to cue: go and play / go and wait
    w.add_files([dc(src / "Song A.wav", 0.6), dc(src / "Next B.wav", 3.0),
                 dc(src / "Target C.wav", 3.0)], None, len(w.show_.cues))
    a, b, c = w.show_.cues[-3:]
    assert wait(10, lambda: all(w.media.state(x) == "ready" for x in (a, b, c)))
    w.tree.setCurrentItem(w.items[a.id])
    wait(0.1)
    insp.goto.setText(c.number)
    insp.goto.editingFinished.emit()
    assert a.goto == c.number and a.then == "none" and insp.goto_action.isEnabled()
    assert insp.goto_action.currentData() == "wait"              # ● always waits
    insp.goto_action.setCurrentIndex(0)
    insp.goto_action.activated.emit(0)                           # ● + play -> ↓ plays it
    assert a.then == "follow" and not a.goto_wait
    insp.goto_action.setCurrentIndex(1)
    insp.goto_action.activated.emit(1)                           # ↓ + wait
    assert a.then == "follow" and a.goto_wait
    assert w.items[a.id].text(3).endswith("wait"), w.items[a.id].text(3)

    def go_from(cue):
        w.tree.setCurrentItem(w.items[cue.id])
        w.last_go = 0.0
        w.go()

    go_from(a)
    assert w._standby() is b, "during the cue, GO still fires the next cue in the list"
    assert wait(3, lambda: w._standby() is c)                    # ended: marker on C
    wait(0.5)
    assert not w._statuses() and w._standby() is c, "go and wait: C must not play"
    go_from(a)
    wait(0.2)
    w.stop_cue(a)                                                # stopped by hand: no jump
    wait(1.0)
    assert w._standby() is b, w._standby()
    print("ok  Go to cue + ↓ + Go and wait: when it ends, the marker waits on the target")

    w.set_goto_action(a, "play")
    assert not a.goto_wait and not w.items[a.id].text(3).endswith("wait")
    go_from(a)
    assert w._standby() is c                                     # play: marker jumps at GO
    assert wait(3, lambda: c.id in w._statuses())                # and C plays when A ends
    assert quiet()
    w.set_then(a, "continue")
    w.tree.setCurrentItem(w.items[a.id])
    wait(0.1)
    assert insp.goto_action.currentData() == "play"
    w.set_goto_action(a, "wait")                                 # ⇊ + wait -> ●
    assert a.then == "none"
    insp.goto.setText("")
    insp.goto.editingFinished.emit()
    assert not insp.goto_action.isEnabled()
    print("ok  Go and play / Go and wait follows the Then setting (● waits, ⇊ plays)")

    # ------------------------------------------------------------ video audition
    if w.video.available and shutil.which("ffmpeg"):
        clip = src / "Clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=320x180:rate=25:duration=4", "-pix_fmt", "yuv420p",
                        str(clip)], check=True)
        w.add_files([str(clip)], None, len(w.show_.cues))
        vcue = w.show_.cues[-1]
        assert wait(10, lambda: w.media.state(vcue) == "ready")
        w.fire(vcue, audition=True)
        assert wait(5, lambda: w.video.is_playing(vcue.id))
        assert -1 in w.video.screens and w.video.screens[-1].windowed
        w.stop_all()
        assert wait(5, lambda: not w.video.is_playing(vcue.id))
        print("ok  auditioning a video plays it in a small preview window")

    # ------------------------------------------------------------ the audio output
    quiet()
    w.settings.audio_device = "An interface that isn't plugged in"
    w.reconnect_audio()                       # it falls back to the default, and says so
    assert w._audio_missing and w.banner.isVisible()
    assert "isn't connected" in w.banner.text() and "Reconnect" in w.banner.text()
    assert w.video.show_device == ""          # video sound: the default too
    w.settings.audio_device = ""
    w.reconnect_audio()
    assert not w._audio_missing and "isn't connected" not in w.banner.text()
    if not w.engine.silent:                   # a sound card that stops calling: the banner says so
        w.engine.last_callback -= 10.0
        w.engine._stream.stop()
        assert wait(1, lambda: "stopped" in w.banner.text())
        w.reconnect_audio()
        assert wait(2, lambda: "stopped" not in w.banner.text())
    print("ok  the audio output: a missing or stopped device is reported, Reconnect reopens it")

    # ------------------------------------------------------------ opening another show
    w.new_show()
    assert not w.media.audio, "the old show's decoded files are still held"
    print("ok  a new show lets go of the old show's audio")

    answer(QMessageBox.StandardButton.Discard)
    w.close()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all show tools tests passed")


if __name__ == "__main__":
    main()
