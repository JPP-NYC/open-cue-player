"""NOW PLAYING lanes: video and audio in their own lanes, the playing strip leading
its cue's lane, and Pause / Fade / Stop on each row for one cue at a time.

    QT_QPA_PLATFORM=offscreen python -m tests.test_now_lanes [video.mp4]

With a video file, a video cue is played too (needs libmpv).
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-lanes-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtWidgets import QApplication            # noqa: E402

from opencue.app import dark_palette                  # noqa: E402
from opencue.nowplaying import MAX_ROWS, NowEntry, NowLanes  # noqa: E402
from opencue.ui import KeyFilter, MainWindow, Settings  # noqa: E402
from opencue.waveform import PlayingStrip             # noqa: E402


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


def lanes_alone(app):
    """The widget on its own: rows land in the right lane, the strip leads its lane,
    extra cues fold into "+ N more"."""
    lanes = NowLanes(PlayingStrip())
    lanes.resize(500, 300)
    lanes.show()

    def e(i, kind, **kw):
        kw.setdefault("where", "Screen 1" if kind == "video" else "")
        return NowEntry(id=f"c{i}", kind=kind, number=str(i), name=f"Cue {i}", elapsed=1.0,
                        length=10.0, state="play", **kw)

    vids = [e(1, "video"), e(2, "video", where="Screen 2")]
    auds = [e(i, "audio") for i in range(3, 9)]
    lanes.update_entries(vids + auds, auds[0])
    app.processEvents()
    rows = lanes.visible_rows()
    assert {"c1", "c2"} <= set(rows) and "c3" not in rows, rows.keys()  # c3: the strip
    assert lanes._hero_lane is lanes.audio and lanes.audio.body.indexOf(lanes.hero) == 0
    assert lanes.video.count.text() == "2 screens", lanes.video.count.text()
    shown_audio = [k for k in rows if k not in ("c1", "c2")]
    assert len(shown_audio) == MAX_ROWS - 1, shown_audio
    assert lanes.audio.more.isVisible() and f"+ {6 - MAX_ROWS} more" in lanes.audio.more.text()
    # a pinned video leads the video lane instead
    lanes.update_entries(vids + auds, vids[1])
    assert lanes._hero_lane is lanes.video and "c2" not in lanes.visible_rows()
    # only audio: the video lane hides; nothing: just "Nothing playing"
    lanes.update_entries(auds[:1], auds[0])
    assert not lanes.video.isVisibleTo(lanes) and lanes.audio.isVisibleTo(lanes)
    lanes.update_entries([], None)
    assert not lanes.audio.isVisibleTo(lanes) and lanes.hero.isVisibleTo(lanes)
    # paused rows say so, and their button turns into ▶ (carry on)
    p = e(9, "audio", pinned=True)
    p.state = "paused"
    lanes.update_entries([auds[0], p], auds[0])
    row = lanes.visible_rows()["c9"]
    assert row.buttons._paused and "paused" in row.word.text() and "📌" in row.name._full
    lanes.close()
    print("ok  lanes: video and audio rows, strip leads its lane, + N more, paused rows")


def buttons(w, cid):
    """The ⏸ ↘ ■ buttons for a cue: on its row, or beside the strip if it leads."""
    if w.playing_strip.cue_id == cid:
        return w.now_lanes.hero.buttons
    return w.now_lanes.visible_rows()[cid].buttons


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    dark_palette(app)
    lanes_alone(app)

    s = Settings()
    s.fade_others_new = False      # cues here play over each other (tests/test_fade_others.py)
    s.pause_fade = 0.2
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.show()
    w.activateWindow()
    wait(app, 0.5, lambda: w.engine.started)

    files = [wav("Walk-in.wav", 20.0), wav("Rain.wav", 20.0), wav("Bell.wav", 20.0)]
    video = sys.argv[1] if len(sys.argv) > 1 and w.video.available else None
    if video:
        files.append(video)
    w.add_files(files, None, 0)
    assert wait(app, 30, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    walk, rain, bell = w.show_.cues[:3]
    for c in (walk, rain, bell):
        w.fire(c, honor_delay=True)
        wait(app, 0.15)
    assert wait(app, 2, lambda: {walk.id, rain.id, bell.id} <= set(w.engine.status()))
    wait(app, 0.3)
    assert w.playing_strip.cue_id == walk.id                # the earliest leads
    rows = w.now_lanes.visible_rows()
    assert {rain.id, bell.id} <= set(rows) and walk.id not in rows, rows.keys()
    assert w.now_lanes._hero_lane is w.now_lanes.audio
    print("ok  main window: audio lane, earliest cue in the strip")

    # ⏸ on one row: only that cue pauses and holds its place
    buttons(w, rain.id).pause.click()
    assert rain.id in w._held and w._is_paused(rain.id) and not w.paused
    assert wait(app, 1.0, lambda: w.engine.is_paused(rain.id))
    wait(app, 0.4)
    held = w.engine.status()[rain.id].elapsed
    wait(app, 0.6)
    assert w.engine.status()[rain.id].elapsed == held, "a paused cue doesn't move"
    assert not w.engine.is_paused(walk.id) and not w.engine.is_paused(bell.id)
    wait(app, 0.1)
    assert buttons(w, rain.id)._paused
    print("ok  ⏸ on a row pauses that cue only")

    # the big PAUSE and RESUME leave a cue paused on its own paused
    w.toggle_pause()
    assert w.paused and rain.id not in w._paused_ids
    wait(app, 0.4)
    w.toggle_pause()
    assert not w.paused
    wait(app, 0.5)
    assert w.engine.is_paused(rain.id) and not w.engine.is_paused(walk.id)
    assert w.engine.status()[rain.id].elapsed == held
    print("ok  big PAUSE / RESUME leave it paused")

    # ▶ on the row carries on from the same spot
    buttons(w, rain.id).pause.click()
    assert rain.id not in w._held
    wait(app, 0.5)
    el = w.engine.status()[rain.id].elapsed
    assert held + 0.3 < el < held + 0.8, (held, el)
    print("ok  ▶ on the row carries on")

    # a cue paused by the big PAUSE can be carried on from its own row
    w.toggle_pause()
    wait(app, 0.4)
    w._lane_action(bell.id, "pause")
    assert w.paused and bell.id not in w._paused_ids
    wait(app, 0.4)
    assert not w.engine.is_paused(bell.id) and w.engine.is_paused(walk.id)
    w.toggle_pause()
    print("ok  one cue carries on while the rest stay paused")

    # ↘ Fade on a row: that cue fades and stops, the rest play on
    s.fade_go = 0.4
    buttons(w, bell.id).fade.click()
    wait(app, 0.15)
    assert w.engine.status()[bell.id].stopping
    assert wait(app, 2.0, lambda: bell.id not in w.engine.status())
    assert walk.id in w.engine.status() and rain.id in w.engine.status()
    print("ok  ↘ Fade on a row fades that cue out")

    # ■ Stop on a row (the strip's own buttons, too)
    w._lane_action(rain.id, "stop_now")
    assert wait(app, 1.0, lambda: rain.id not in w.engine.status())
    wait(app, 0.1)
    assert w.playing_strip.cue_id == walk.id
    w.now_lanes.hero.buttons.stop.click()                 # the strip's own buttons
    assert wait(app, 2.0, lambda: walk.id not in w.engine.status())
    print("ok  ■ Stop on a row, and on the strip")

    # a paused cue that is stopped is forgotten; Esc clears every single pause
    w.fire(walk, honor_delay=True)
    assert wait(app, 2, lambda: walk.id in w.engine.status())
    wait(app, 0.2)
    w.pause_cue(walk)
    w.panic()
    assert not w._held
    assert wait(app, 1.0, lambda: not w.engine.status())
    print("ok  Esc forgets cues paused on their own")

    if video:
        vc = w.show_.cues[3]
        w.fire(vc, honor_delay=True)
        assert wait(app, 10, lambda: vc.id in w.video.status())
        wait(app, 0.3)
        assert w.now_lanes._hero_lane is w.now_lanes.video
        assert w.now_lanes.video.count.text() == "1 screen"
        w.pause_cue(vc)
        assert wait(app, 2.0, lambda: w.video.is_paused(vc.id))
        w.resume_cue(vc)
        assert wait(app, 2.0, lambda: not w.video.is_paused(vc.id))
        w.panic()
        print("ok  video: its own lane, pause and carry on")

    wait(app, 2.0, lambda: not w._running)
    w.show_.file = str(TMP / "lanes.ocshow")           # saved: closing asks nothing
    w.close()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all NOW PLAYING lane tests passed")


if __name__ == "__main__":
    main()
