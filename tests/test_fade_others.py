"""Fade out other audio: an audio cue that fades out the audio already playing
when it starts (on for new audio cues, per Settings), and the Fade & GO button.

Runs under xvfb-run:
    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_fade_others
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-fadeothers-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())

import numpy as np                                             # noqa: E402
import soundfile as sf                                         # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox                   # noqa: E402

from opencue.app import dark_palette                           # noqa: E402
from opencue.model import Cue, Show                            # noqa: E402
from opencue.ui import MainWindow, Settings, SettingsDialog    # noqa: E402


def dc(path, seconds, amp=0.3, rate=48000):
    sf.write(path, (amp * np.ones(int(seconds * rate))).astype(np.float32), rate, subtype="FLOAT")
    return str(path)


def pure_tests():
    # a show saved before this option: its audio cues stay off (old shows behave the same)
    old = {"cues": [{"kind": "audio", "path": "/x/a.wav", "number": "1"}]}
    c = Show.from_data(old, Path("/"), None).cues[0]
    assert c.fade_others is False and c.fade_others_time == 3.0
    show = Show(cues=[Cue(kind="audio", path="/x/a.wav", fade_others=True, fade_others_time=1.5)])
    back = Show.from_snapshot(show.snapshot(), None).cues[0]
    assert (back.fade_others, back.fade_others_time) == (True, 1.5)
    bad = json.loads(show.snapshot())
    bad["cues"][0]["fade_others_time"] = "nonsense"
    assert Show.from_data(bad, Path("/"), None).cues[0].fade_others_time == 3.0
    print("ok  the option saves and loads; shows from before it stay off")


def main():
    pure_tests()
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)
    s = Settings()
    assert s.fade_others_new is True and s.fade_others_time == 3.0     # the defaults
    s.advance_on_end = True
    s.video_windowed = True
    w = MainWindow(s)
    w.show()

    def wait(sec, until=None):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.01)
        return until is None

    def playing(cid):
        st = w.engine.status().get(cid)
        return st is not None and not st.stopping

    def gone(cid):
        return cid not in w.engine.status()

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
    files = [dc(src / "Walk-in.wav", 8.0), dc(src / "Overture.wav", 8.0), dc(src / "Thunder.wav", 3.0)]
    w.add_files(files, None, 0)
    walk, overture, thunder = w.show_.cues
    assert all(c.fade_others and c.fade_others_time == 3.0 for c in w.show_.cues)
    assert wait(20, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    print("ok  new audio cues start with Fade out other audio on, over 3 s")

    # ---- the cue panel: the box and the time edit the cue
    insp = w.inspector
    w.tree.setCurrentItem(w.items[thunder.id])
    wait(0.1)
    assert insp.fade_others_box.isVisible() and insp.fade_others_box.isChecked()
    insp.fade_others_box.click()                       # a sound effect: plays over the music
    assert thunder.fade_others is False and not insp.fade_others_time.isEnabled()
    w.tree.setCurrentItem(w.items[overture.id])
    wait(0.1)
    insp.fade_others_time.setValue(0.5)
    assert overture.fade_others_time == 0.5 and overture.fade_others
    print("ok  the cue panel turns it off and sets its time")

    # ---- a song fades out the song before it
    go_on(walk)
    assert wait(2, lambda: playing(walk.id))
    wait(0.3)
    go_on(overture)
    assert wait(2, lambda: playing(overture.id))
    assert wait(0.3, lambda: w.engine.status().get(walk.id) is None
                or w.engine.status()[walk.id].stopping), "walk-in should be fading"
    assert wait(1.5, lambda: gone(walk.id)), "walk-in should have stopped"
    assert playing(overture.id)
    print("ok  starting a song fades out the one already playing")

    # ---- a sound effect with it off plays over the music
    go_on(thunder)
    assert wait(2, lambda: playing(thunder.id))
    wait(0.8)
    assert playing(overture.id), "the overture should keep playing under the thunder"
    assert quiet()
    print("ok  with it off, a sound effect plays over the music")

    # ---- the fade waits for the cue's delay
    go_on(walk)
    assert wait(2, lambda: playing(walk.id))
    wait(0.2)
    overture.delay = 0.8
    t0 = time.monotonic()
    go_on(overture)
    wait(0.5)
    assert playing(walk.id), "nothing fades before the delay is over"
    assert wait(1.0, lambda: not playing(walk.id))
    assert time.monotonic() - t0 > 0.75, time.monotonic() - t0
    overture.delay = 0.0
    assert quiet()
    print("ok  with a delay, the fade starts when the cue does")

    # ---- cues started together (⇊) aren't faded by each other
    walk.then = "continue"
    go_on(walk)                                         # Walk-in ⇊ Overture
    assert wait(2, lambda: playing(walk.id) and playing(overture.id))
    wait(0.8)
    assert playing(walk.id) and playing(overture.id)
    walk.then = "none"
    assert quiet()
    print("ok  cues started with the same GO keep playing together")

    # ---- a group whose songs all have it on: they play together
    w.tree.clearSelection()
    w.items[walk.id].setSelected(True)
    w.items[overture.id].setSelected(True)
    group = w.group_selected()
    assert group is not None and len(group.children) == 2
    go_on(group)
    assert wait(2, lambda: playing(walk.id) and playing(overture.id))
    wait(0.8)
    assert playing(walk.id) and playing(overture.id)
    assert quiet()
    print("ok  songs in the same group don't fade each other")

    # ---- the setting off: new audio cues don't get it
    s.fade_others_new = False
    w.add_files([dc(src / "Doorbell.wav", 1.0)], None, len(w.show_.cues))
    assert w.show_.cues[-1].fade_others is False
    s.fade_others_new = True
    s.fade_others_time = 2.0
    w.add_files([dc(src / "Finale.wav", 1.0)], None, len(w.show_.cues))
    assert w.show_.cues[-1].fade_others and w.show_.cues[-1].fade_others_time == 2.0
    dlg = SettingsDialog(s, w)
    assert dlg.fade_others_new.isChecked() and dlg.fade_others_time.value() == 2.0
    dlg.fade_others_new.setChecked(False)
    dlg.fade_others_time.setValue(4.0)
    dlg.apply()
    assert s.fade_others_new is False and s.fade_others_time == 4.0
    s.fade_others_new, s.fade_others_time = True, 3.0
    print("ok  Settings decides whether new audio cues start with it on")

    # ---- the Fade & GO button
    s.fade_go = 0.5
    w._apply_go_key()
    assert w.fade_go_btn.isVisible() and w.fade_go_btn.key.text().startswith("Shift+")
    go_on(thunder)
    assert wait(2, lambda: playing(thunder.id))
    w.tree.setCurrentItem(w.items[group.id])
    w.last_go = 0.0
    w.fade_go_btn.click()
    assert wait(2, lambda: playing(walk.id))
    assert wait(0.3, lambda: not playing(thunder.id)), "Fade & GO should fade the thunder"
    assert quiet()
    print("ok  the Fade & GO button fades out what plays and fires the next cue")

    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Discard)
    w.close()
    print("all fade-out-other-audio tests passed")


if __name__ == "__main__":
    main()
