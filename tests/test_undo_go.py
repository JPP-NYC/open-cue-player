"""UNDO: for a few seconds after a GO, Fade & GO or STOP, take it back.

What the mistake started stops; what it stopped carries on from where it was
stopped; the GO marker goes back. Runs under xvfb-run:

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_undo_go
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-undo-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtCore import Qt                         # noqa: E402
from PySide6.QtTest import QTest                      # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from opencue import undogo                            # noqa: E402
from opencue.engine import Voice                      # noqa: E402
from opencue.model import Cue                         # noqa: E402
from opencue.ui import KeyFilter, MainWindow, Settings  # noqa: E402


def wav(name, seconds, f=440):
    t = np.arange(int(seconds * 48000)) / 48000
    x = (0.3 * np.sin(2 * np.pi * f * t)).astype(np.float32)
    p = TMP / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(p, np.stack([x, x], axis=1), 48000)
    return str(p)


def voice_alone():
    """Voice.park / unpark without a sound card."""
    class A:
        rate = 48000
        frames = 48000 * 4
        data = np.full((48000 * 4, 2), 0.5, dtype=np.float32)

    v = Voice("a", A(), 0.0, None, 0.0, 0.0, 0.0)
    out = np.zeros((480, 2), dtype=np.float32)
    v.render(out, 480)
    v.park(960, 7)                                     # fades out over 960 frames, then holds
    for _ in range(3):
        out[:] = 0
        v.render(out, 480)
    assert v.held and v.parked == 7 and v.pos == 480 + 960, v.pos
    st = v.status()
    assert st.stopping and not st.paused
    v.unpark(480)
    out[:] = 0
    v.render(out, 480)
    assert not v.held and v.pos == 480 + 960 + 480 and out[-1, 0] > 0.4, (v.pos, out[-1, 0])
    # a paused voice that gets stopped stays paused when UNDO brings it back
    v.pause(0)
    v.park(480, 8)
    v.unpark(480)
    assert v.held and v.parked is None
    # a voice still in its delay keeps the rest of its delay
    w = Voice("b", A(), 0.0, None, 0.0, 0.0, 0.0, delay_s=1.0)
    w.render(out, 4800)
    w.park(480, 9)
    assert w.held and w.wait == 48000 - 4800
    w.unpark(480)
    assert not w.held and w.wait == 48000 - 4800
    print("ok  voice: park fades out and holds its place; unpark carries on (paused stays paused)")


def wait(app, seconds, until=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.01)
    return until is None


def main():
    voice_alone()
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    s = Settings()
    s.edit_go_stays = False      # these tests check GO moving the marker on
    s.fade_others_new = False
    s.stop_fade = 0.2
    s.fade_go = 0.4
    s.pause_fade = 0.1
    s.double_go = 0.0
    s.video_windowed = True
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.show()
    w.activateWindow()
    assert wait(app, 10, lambda: w.engine.started)

    w.add_files([wav("Walk-in.wav", 30.0, 220), wav("Bell.wav", 30.0, 660),
                 wav("Song.wav", 30.0, 330)], None, 0)
    assert wait(app, 30, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    walk, bell, song = w.show_.cues
    eng = w.engine

    def st(c):
        return eng.status().get(c.id)

    def el(c):
        v = st(c)
        return None if v is None else v.elapsed

    def go_on(c):
        w.select_cue(c.id)
        w.last_go = 0.0
        w.go()

    def quiet():
        w.panic(undoable=False)
        return wait(app, 3, lambda: not w._statuses())

    assert not w.undo_btn.isEnabled() and w.undo_btn.property("live") in (None, False)
    w.undo_last_go()                                   # nothing yet
    assert "Nothing to undo" in w.statusBar().currentMessage(), w.statusBar().currentMessage()

    # ------------------------------------------------------------ GO too early
    bell.fade_others, bell.fade_others_time = True, 0.3
    go_on(walk)
    assert w._standby() is bell
    assert wait(app, 2, lambda: st(walk) is not None and st(walk).elapsed > 1.0)
    go_on(bell)                                        # oops: too early, and it fades the walk-in
    t_go = el(walk)
    assert w.undo_btn.isEnabled() and w.undo_btn.property("live") is True
    assert "s" in w.undo_btn.key.text()                # the countdown
    assert w._standby() is song
    assert wait(app, 2, lambda: st(walk) is None), "the walk-in stopped (faded out)"
    wait(app, 0.8)
    assert st(bell) is not None
    QTest.keyClick(w.tree, Qt.Key.Key_Backspace)      # UNDO
    assert "Undone: GO on" in w.statusBar().currentMessage(), w.statusBar().currentMessage()
    assert w._standby() is bell, "the GO marker goes back"
    assert wait(app, 1, lambda: st(walk) is not None and not st(walk).stopping)
    back = el(walk)
    assert t_go + 0.2 < back < t_go + 0.6, (t_go, back)          # from where it faded out
    assert wait(app, 1, lambda: st(bell) is None), "what the mistake started stops"
    assert walk.id in w._armed and walk.id not in w._stop_requested
    assert not w.undo_btn.isEnabled()
    w.undo_last_go()                                   # only once
    assert "Nothing to undo" in w.statusBar().currentMessage()
    bell.fade_others = False
    print("ok  GO too early: UNDO stops it, the faded cue carries on from where it was, marker back")

    # ------------------------------------------------------------ STOP by mistake
    go_on(bell)
    assert wait(app, 1, lambda: st(bell) is not None)
    wait(app, 0.6)
    t_walk, t_bell = el(walk), el(bell)
    w.last_esc = 0.0
    w.stop_all()
    assert wait(app, 1, lambda: not w._statuses())
    wait(app, 1.0)
    assert w._standby() is song
    w.undo_last_go()
    assert "Undone: STOP" in w.statusBar().currentMessage()
    assert wait(app, 1, lambda: st(walk) is not None and st(bell) is not None)
    assert t_walk < el(walk) < t_walk + 0.6 and t_bell < el(bell) < t_bell + 0.6, \
        (t_walk, el(walk), t_bell, el(bell))
    assert w._standby() is song
    print("ok  STOP by mistake: everything carries on from where it stopped")

    # ------------------------------------------------------------ Esc Esc, then the time runs out
    wait(app, 0.3)
    w.last_esc = 0.0
    w.stop_all()
    w.stop_all()                                       # second Esc: instantly
    assert wait(app, 1, lambda: not w._statuses())
    w.undo_last_go()                                   # one UNDO takes back both
    assert wait(app, 1, lambda: st(walk) is not None and st(bell) is not None)
    wait(app, 0.3)
    w.last_esc = 0.0
    w.stop_all()
    assert wait(app, 1, lambda: not w._statuses())
    undogo_window = undogo.UNDO_WINDOW
    assert wait(app, undogo_window + 1.0, lambda: not w.undo_btn.isEnabled()), "the time runs out"
    wait(app, 0.2)
    assert not eng._voices, "the stopped sound is let go"
    w.undo_last_go()
    wait(app, 0.4)
    assert not w._statuses()
    print("ok  Esc Esc: one UNDO; after the UNDO time nothing comes back")

    # ------------------------------------------------------------ Fade & GO, undone mid-fade
    go_on(walk)
    assert wait(app, 1, lambda: st(walk) is not None)
    wait(app, 0.5)
    w.select_cue(song.id)
    w.last_go = 0.0
    w.fade_go()
    assert wait(app, 1, lambda: st(song) is not None)
    wait(app, 0.1)
    assert st(walk) is not None and st(walk).stopping
    w.undo_last_go()
    assert "Undone: Fade & GO" in w.statusBar().currentMessage()
    assert wait(app, 1, lambda: st(song) is None)
    wait(app, 0.6)
    v = next(v for v in eng._voices if v.cue_id == walk.id)
    assert not st(walk).stopping and v.pause_x == 1.0, v.pause_x
    assert w._standby() is song
    assert quiet()
    print("ok  Fade & GO undone mid-fade: the old cue comes back up, the new one stops")

    # ------------------------------------------------------------ during a pause
    bell.fade_others, bell.fade_others_time = True, 0.2
    go_on(walk)
    assert wait(app, 1, lambda: st(walk) is not None)
    wait(app, 0.5)
    w.toggle_pause()
    assert wait(app, 1, lambda: eng.is_paused(walk.id))
    wait(app, 0.2)
    held = el(walk)
    go_on(bell)                                        # GO while paused, and it fades others
    assert wait(app, 1, lambda: st(walk) is None)
    w.undo_last_go()
    assert wait(app, 1, lambda: st(walk) is not None and st(bell) is None)
    assert eng.is_paused(walk.id) and w.paused, "it was paused: it stays paused"
    assert el(walk) == held
    w.toggle_pause()                                   # RESUME
    wait(app, 0.4)
    assert held < el(walk) < held + 0.7
    bell.fade_others = False
    assert quiet()
    print("ok  during a pause: UNDO keeps the paused cue paused; RESUME carries on")

    # ------------------------------------------------------------ a Fade cue, a delay, a playlist
    fade = Cue(kind="fade", number="9", name="Walk-in down", stop_target=walk.number,
               fade_level=-20.0, fade_out=0.2)
    w.show_.cues.append(fade)
    w._populate()
    go_on(walk)
    assert wait(app, 1, lambda: st(walk) is not None)
    wait(app, 0.4)
    go_on(fade)
    vw = next(v for v in eng._voices if v.cue_id == walk.id)
    assert wait(app, 1, lambda: vw.level < 0.2), vw.level
    w.undo_last_go()
    assert wait(app, 1, lambda: vw.level > 0.95), vw.level
    assert quiet()
    w.show_.cues.remove(fade)

    song.delay = 2.0                                   # GO on Song: it waits 2 s first
    go_on(song)
    wait(app, 0.6)
    assert st(song) is not None and st(song).elapsed < 0
    w.last_esc = 0.0
    w.stop_all()
    wait(app, 0.8)
    w.undo_last_go()
    assert wait(app, 0.5, lambda: st(song) is not None)
    left = -el(song)
    assert 1.0 < left < 1.6, left                      # the rest of its delay
    assert wait(app, 2.5, lambda: el(song) is not None and el(song) > 0)
    song.delay = 0.0
    assert quiet()

    pl = Cue(kind="group", number="20", name="Playlist", group_mode="playlist",
             children=[walk, bell])
    w.show_.cues = [pl, song]
    w._populate()
    go_on(pl)
    assert wait(app, 1, lambda: st(walk) is not None)
    wait(app, 0.5)
    w.last_esc = 0.0
    w.stop_all()
    assert wait(app, 1, lambda: not w._statuses())
    assert pl.id not in w._playlists
    w.undo_last_go()
    assert wait(app, 1, lambda: st(walk) is not None)
    assert pl.id in w._playlists and w._playlists[pl.id]["pos"] == 0
    wait(app, 0.5)
    assert st(walk) is not None and st(bell) is None, "it carries on with the same track"
    assert quiet()
    print("ok  a Fade cue's level, a cue's delay and a playlist's run come back")

    # ------------------------------------------------------------ a network cue can't be unsent
    w.show_.network = [{"name": "Desk", "type": "eos", "host": "127.0.0.1", "port": 9}]
    net = Cue(kind="network", number="30", name="Lights 12",
              params={"device": "Desk", "cmd": "fire", "list": "1", "cue": "12"})
    w.show_.cues = [net, song]
    w._populate()
    go_on(net)
    w.undo_last_go()
    msg = w.statusBar().currentMessage()
    assert "Already sent" in msg and "Lights 12" in msg, msg
    assert w._standby() is net
    print("ok  a Network cue already sent: UNDO says it can't take it back")

    # ------------------------------------------------------------ video
    video = sys.argv[1] if len(sys.argv) > 1 else None
    if video and w.video.available:
        w.add_files([video], None, len(w.show_.cues))
        vid = w.show_.cues[-1]
        assert vid.kind == "video"
        assert wait(app, 20, lambda: w.media.state(vid) == "ready")

        def vel():
            v = w.video.status().get(vid.id)
            return None if v is None or v[2] else v[0]

        go_on(vid)
        assert wait(app, 8, lambda: (vel() or 0) > 0.8), w.video.status()
        t_v = vel()
        w.last_esc = 0.0
        w.stop_all()
        assert wait(app, 3, lambda: vel() is None)
        wait(app, 0.5)
        w.undo_last_go()
        assert wait(app, 8, lambda: vel() is not None and vel() >= t_v), (t_v, w.video.status())
        assert vel() < t_v + 1.5, (t_v, vel())
        w.panic(undoable=False)
        wait(app, 0.5)
        print("ok  video: UNDO of a STOP plays it again from where it went dark")

    # ------------------------------------------------------------ a new show: nothing to undo
    go_on(song)
    assert wait(app, 1, lambda: st(song) is not None)
    assert w.undo_btn.isEnabled()
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Discard)
    w.new_show()
    assert not w.undo_btn.isEnabled()
    print("ok  a new show: nothing left to undo")

    w.close()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all UNDO tests passed")


if __name__ == "__main__":
    main()
