"""Pause in the main window: the PAUSE / RESUME button and the P key, cues holding
their place (delays, groups and Stop cues too), GO while paused, Esc.

    QT_QPA_PLATFORM=offscreen python -m tests.test_pause
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-pause-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtCore import Qt                         # noqa: E402
from PySide6.QtTest import QTest                      # noqa: E402
from PySide6.QtWidgets import QApplication            # noqa: E402

from opencue.app import dark_palette                  # noqa: E402
from opencue.model import Cue                         # noqa: E402
from opencue.ui import C_STATUS, KeyFilter, MainWindow, Settings  # noqa: E402


def wav(name, seconds):
    t = np.arange(int(seconds * 48000)) / 48000
    x = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    p = TMP / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(p, np.stack([x, x], axis=1), 48000)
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
    dark_palette(app)
    s = Settings()
    s.fade_others_new = False      # cues here play over each other (tests/test_fade_others.py)
    assert s.pause_fade == 0.5
    s.pause_fade = 0.2
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.show()
    w.activateWindow()
    wait(app, 0.5, lambda: w.engine.started)

    w.add_files([wav("Walk-in.wav", 20.0), wav("Bell.wav", 20.0)], None, 0)
    assert wait(app, 30, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    walk, bell = w.show_.cues
    # a Stop cue 3 s after GO, aimed at the bell, waiting while paused
    stop = Cue(kind="stop", number="9", name="Stop the bell", stop_target=bell.number,
               delay=3.0, fade_out=0.1)
    w.show_.cues.append(stop)
    w._populate()

    w.toggle_pause()                                   # nothing playing: no pause
    assert not w.paused and w.pause_btn.word.text() == "PAUSE"

    w.fire(walk, honor_delay=True)
    assert wait(app, 2, lambda: walk.id in w.engine.status())
    wait(app, 0.6)
    w.tree.setFocus()
    QTest.keyClick(w.tree, Qt.Key.Key_P)               # the P key
    assert w.paused and w.pause_btn.word.text() == "RESUME"
    assert w.pause_btn.property("paused") is True and "PAUSED" in w.now_caption.text()
    assert wait(app, 1.0, lambda: w.engine.is_paused(walk.id))
    wait(app, 0.4)                                     # the 0.2 s fade is over
    held = w.engine.status()[walk.id].elapsed
    wait(app, 1.0)
    assert w.engine.status()[walk.id].elapsed == held, "a paused cue doesn't move"
    assert w.items[walk.id].text(C_STATUS).startswith("⏸ Paused"), w.items[walk.id].text(C_STATUS)
    print("ok  P pauses: fade, then the cue holds its place; button says RESUME")

    # GO while paused: the next cue plays, not paused; the paused one stays paused
    w.fire(bell, honor_delay=True)
    w.fire(stop, honor_delay=True)                     # its 3 s delay starts now
    assert wait(app, 2, lambda: bell.id in w.engine.status())
    wait(app, 0.3)
    assert not w.engine.is_paused(bell.id) and w.engine.is_paused(walk.id)
    print("ok  GO while paused plays the next cue")

    # pause again? No: P resumes. The walk-in carries on from where it was.
    w.toggle_pause()
    assert not w.paused and w.pause_btn.word.text() == "PAUSE"
    assert "NOW PLAYING" in w.now_caption.text()
    wait(app, 0.5)
    el = w.engine.status()[walk.id].elapsed
    assert held + 0.3 < el < held + 0.9, (held, el)
    print("ok  resume: from the same spot, fading back in")

    # a cue waiting out its delay waits longer while paused
    assert stop.id in w._pending
    w.toggle_pause()
    left = w._pending_left[stop.id]
    wait(app, 1.0)
    st = w._statuses()
    assert st[stop.id][0] == -left, (st[stop.id], left)              # countdown frozen
    assert bell.id in w.engine.status()                              # the Stop cue hasn't run
    w.toggle_pause()
    assert wait(app, left + 1.5, lambda: bell.id not in w.engine.status()), "Stop cue ran late"
    print("ok  delays wait while paused, then carry on")

    # groups: their clock stands still too
    w.show_.cues.remove(walk)
    w.show_.cues.remove(bell)
    g = Cue(kind="group", number="5", name="Group", children=[walk, bell])
    w.show_.cues.insert(0, g)
    w._populate()
    w.fire(g, honor_delay=True)
    assert wait(app, 2, lambda: g.id in w._statuses())
    wait(app, 0.5)
    w.toggle_pause()
    wait(app, 0.4)
    g_el = w._statuses()[g.id][0]
    wait(app, 0.8)
    assert w._statuses()[g.id][0] == g_el
    assert w.items[g.id].text(C_STATUS).startswith("⏸"), w.items[g.id].text(C_STATUS)
    w.toggle_pause()
    wait(app, 0.3)
    assert g_el + 0.2 < w._statuses()[g.id][0] < g_el + 0.6
    print("ok  a group's clock stands still while paused")

    # Esc while paused stops everything and ends the pause
    w.toggle_pause()
    assert w.paused
    w.panic()
    assert not w.paused and w.pause_btn.word.text() == "PAUSE"
    assert wait(app, 1.0, lambda: not w.engine.status())
    print("ok  Esc while paused stops everything")

    # Show Mode doesn't lock Pause; P can't be a cue hotkey
    w.set_show_mode(True, ask=False)
    w.fire(g, honor_delay=True)
    assert wait(app, 2, lambda: g.id in w._statuses())
    w.toggle_pause()
    assert w.paused
    w.panic()
    w.set_show_mode(False, ask=False)
    assert not w.set_hotkey(walk, "P") and w.set_hotkey(walk, "Shift+P")
    print("ok  Pause works in Show Mode; plain P can't be a cue hotkey")

    wait(app, 2.0, lambda: not w._running)
    w.show_.file = str(TMP / "pause.ocshow")           # saved: closing asks nothing
    w.close()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all pause tests passed")


if __name__ == "__main__":
    main()
