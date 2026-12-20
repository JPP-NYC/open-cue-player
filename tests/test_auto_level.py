"""Auto level in the main window: the menu, the cue panel, and the levels sent
to the audio engine (play, a level change, a Fade cue).

    QT_QPA_PLATFORM=offscreen python -m tests.test_auto_level
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-auto-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtWidgets import QApplication            # noqa: E402

from opencue.app import dark_palette                  # noqa: E402
from opencue.model import Cue, Show                   # noqa: E402
from opencue.ui import C_LEVEL, MainWindow, Settings  # noqa: E402


def sine(name, amp, seconds=3.0):
    t = np.arange(int(seconds * 48000)) / 48000
    x = (amp * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
    p = TMP / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(p, np.stack([x, x], axis=1), 48000)
    return str(p)


def wait(app, seconds, until):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.01)
    return False


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    dark_palette(app)
    w = MainWindow(Settings())
    w.show()

    # -10 LUFS (loud) and -30 LUFS with room to boost (quiet)
    loud = sine("loud.wav", 10 ** (-10 / 20))
    quiet = sine("quiet.wav", 10 ** (-30 / 20))
    w.add_files([loud, quiet], None, 0)
    assert wait(app, 30, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    c_loud, c_quiet = w.show_.cues
    assert abs(w.media.audio[loud].loudness - (-10.0)) < 0.2, w.media.audio[loud].loudness
    assert abs(w.media.audio[quiet].loudness - (-30.0)) < 0.2

    calls = []
    for eng in w._engines():
        eng.play = lambda cid, asset, start, end, level, *a, **k: calls.append(("play", cid, level)) or True
        eng.set_level = lambda cid, db: calls.append(("level", cid, db))
        eng.fade_to = lambda cid, db, secs: calls.append(("fade", cid, db))
        eng.is_playing = lambda cid: True

    # off: as recorded
    assert not w.show_.auto_level and not w.a_auto.isChecked()
    assert w.auto_gain(c_loud) is None
    w._fire_one(c_loud, None, 0.0, 0.0)
    assert calls[-1] == ("play", c_loud.id, 0.0), calls[-1]
    w.tree.setCurrentItem(w.items[c_loud.id])
    app.processEvents()
    assert w.inspector.auto_label.text() == "off", w.inspector.auto_label.text()
    print("ok  Auto level off: cues play as recorded")

    # on, target 0 dB = -18 LUFS: loud -8 dB, quiet +12 dB (the most it boosts)
    calls.clear()
    w.a_auto.trigger()
    assert w.show_.auto_level and w.a_auto.isChecked()
    lv = {cid: db for op, cid, db in calls if op == "level"}      # playing cues change now
    assert abs(lv[c_loud.id] - (-8.0)) < 0.25 and abs(lv[c_quiet.id] - 12.0) < 0.01, lv
    assert w.inspector.auto_label.text().startswith("-8."), w.inspector.auto_label.text()
    assert "LUFS" in w.inspector.auto_label.toolTip()
    assert w.items[c_loud.id].toolTip(C_LEVEL).startswith("Auto level adds -8.")
    calls.clear()
    c_quiet.level_db = -2.0
    w._fire_one(c_quiet, None, 0.0, 0.0)
    assert calls[-1][0] == "play" and abs(calls[-1][2] - 10.0) < 0.01, calls[-1]
    print("ok  Auto level on: loud cue turned down, quiet cue boosted (capped), Level adds on top")

    # target -6 dB
    calls.clear()
    w.auto_target_acts[-6.0].trigger()
    assert w.show_.auto_target == -6.0
    w._fire_one(c_loud, None, 0.0, 0.0)
    assert abs(calls[-1][2] - (-14.0)) < 0.25, calls[-1]
    print("ok  Auto Level Target -6 dB")

    # a cue with Auto unticked plays as recorded; the panel box does it
    calls.clear()
    w.tree.setCurrentItem(w.items[c_loud.id])
    app.processEvents()
    w.inspector.auto_box.setChecked(False)
    assert c_loud.auto_level is False
    assert calls and calls[-1] == ("level", c_loud.id, 0.0), calls
    assert w.inspector.auto_label.text() == "as recorded"
    w.inspector.auto_box.setChecked(True)
    print("ok  per-cue Auto box")

    # Fade cue: the target level gets the cue's Auto level too
    calls.clear()
    fade = Cue(kind="fade", number="9", stop_target=c_loud.number, fade_level=-10.0, fade_out=2.0)
    w._run_fade(fade, c_loud.number, 2.0)
    assert calls[-1][0] == "fade" and abs(calls[-1][2] - (-24.0)) < 0.25, calls[-1]
    print("ok  Fade cue keeps Auto level")

    # saved with the show, and Undo brings the menu back
    s2 = Show.from_snapshot(w.show_.snapshot(), None)
    assert s2.auto_level and s2.auto_target == -6.0
    w._commit_undo()
    w.undo()
    assert w.show_.auto_target == 0.0 and w.auto_target_acts[0.0].isChecked(), w.show_.auto_target
    print("ok  saved in the show, Undo restores the menu")

    # Show Mode blocks the switch
    w.set_show_mode(True, ask=False)
    before = w.show_.auto_level
    w.a_auto.trigger()
    assert w.show_.auto_level == before and w.a_auto.isChecked() == before
    w.set_show_mode(False, ask=False)
    print("ok  Show Mode locks Auto level")

    w.show_.file = str(TMP / "auto.ocshow")       # saved: closing asks nothing
    w.close()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all auto level tests passed")


if __name__ == "__main__":
    main()
