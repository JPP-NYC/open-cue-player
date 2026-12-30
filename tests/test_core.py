"""Headless tests for the engine, decoding and show files.

Run from the project folder:   python -m tests.test_core
"""

import json
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="opencue-test-"))
os.environ["XDG_CACHE_HOME"] = str(TMP / "cache")

from opencue import media                                   # noqa: E402
from opencue.engine import AudioEngine, db_to_gain           # noqa: E402
from opencue.model import SHOW_EXT, Cue, Show, group_length, make_show_file  # noqa: E402

RATE = 48000


def tone(path, seconds=2.0, rate=44100, channels=1, amp=0.5):
    t = np.arange(int(seconds * rate)) / rate
    x = (amp * np.ones_like(t)).astype(np.float32)   # DC "tone": easy to measure gain
    if channels == 2:
        x = np.stack([x, x], axis=1)
    sf.write(path, x, rate, subtype="FLOAT")
    return path


def run(engine, seconds):
    """Drive the engine callback by hand; return the rendered output."""
    n = engine.blocksize
    blocks = int(seconds * RATE / n)
    out = np.zeros((blocks * n, 2), dtype=np.float32)
    buf = np.zeros((n, 2), dtype=np.float32)
    for b in range(blocks):
        engine._callback(buf, n, None, None)
        out[b * n:(b + 1) * n] = buf
    return out


def test_decode_resample_and_cache():
    p = tone(str(TMP / "mono44k.wav"), seconds=2.0, rate=44100, channels=1)
    a = media.load_audio(p, RATE)
    assert a.rate == RATE
    assert abs(a.duration - 2.0) < 0.01, a.duration
    assert a.data.shape[1] == 2
    mid = np.asarray(a.data[RATE // 2:RATE])
    assert np.allclose(mid, 0.5, atol=1e-3)
    assert a.peaks.max() > 0.49
    a2 = media.load_audio(p, RATE)       # second load comes from the cache
    assert a2.frames == a.frames
    print("ok  decode, resample 44.1k->48k, mono->stereo, cache")


def test_mp3_and_ffmpeg_fallback():
    if not shutil.which("ffmpeg"):
        print("skip ffmpeg fallback (ffmpeg not installed)")
        return
    src = tone(str(TMP / "src.wav"), seconds=1.0, rate=48000)
    m4a = str(TMP / "clip.m4a")
    os.system(f'ffmpeg -v error -y -i "{src}" -c:a aac "{m4a}"')
    a = media.load_audio(m4a, RATE)
    assert 0.9 < a.duration < 1.2, a.duration
    print("ok  ffmpeg fallback (m4a)")


def test_play_with_fades():
    p = tone(str(TMP / "dc.wav"), seconds=2.0, rate=RATE, channels=2, amp=0.5)
    a = media.load_audio(p, RATE)
    e = AudioEngine(rate=RATE, blocksize=480)
    e.play("c1", a, start=0.5, end=1.5, level_db=-6.0, fade_in=0.2, fade_out=0.2)
    out = run(e, 1.2)[:, 0]
    g = db_to_gain(-6.0) * 0.5
    assert abs(out[0]) < 1e-4, out[0]                       # fade starts at 0
    assert abs(out[int(0.5 * RATE)] - g) < 1e-3              # full level mid-cue
    assert out[int(0.1 * RATE)] < g                          # still fading in
    assert abs(out[int(1.0 * RATE) + 10]) < 1e-6             # stopped at end trim
    assert np.all(np.diff(out[:int(0.2 * RATE)]) >= -1e-7)   # fade-in is smooth
    assert not e.status()
    print("ok  trims, level, fade in/out")


def test_stop_all_fade_and_restart():
    p = tone(str(TMP / "dc2.wav"), seconds=3.0, rate=RATE, channels=2, amp=0.5)
    a = media.load_audio(p, RATE)
    e = AudioEngine(rate=RATE, blocksize=480)
    e.play("a", a, 0.0, None, 0.0, 0.0, 0.0)
    e.play("b", a, 0.0, None, 0.0, 0.0, 0.0)
    out = run(e, 0.2)[:, 0]
    assert abs(out[-1] - 1.0) < 1e-3                         # two cues summed
    e.stop_all(fade=0.5)
    out = run(e, 0.6)[:, 0]
    assert np.all(np.diff(out) <= 1e-7)                      # smooth fade down
    assert abs(out[-1]) < 1e-6 and not e.status()
    # GO on a cue that is already playing restarts it without a click
    e.play("a", a, 0.0, None, 0.0, 0.0, 0.0)
    run(e, 0.3)
    e.play("a", a, 0.0, None, 0.0, 0.0, 0.0)
    run(e, 0.1)
    assert e.status()["a"].elapsed < 0.2
    print("ok  stop all with fade, restart a playing cue")


def test_live_level_change():
    p = tone(str(TMP / "dc3.wav"), seconds=2.0, rate=RATE, channels=2, amp=0.5)
    a = media.load_audio(p, RATE)
    e = AudioEngine(rate=RATE, blocksize=480)
    e.play("a", a, 0.0, None, 0.0, 0.0, 0.0)
    run(e, 0.1)
    e.set_level("a", -60.0)
    out = run(e, 0.1)[:, 0]
    assert out[0] > 0.4 and abs(out[-1]) < 1e-6
    print("ok  live level change is smoothed")


def test_output_routing():
    p = tone(str(TMP / "dc4.wav"), seconds=2.0, rate=RATE, channels=2, amp=0.5)
    a = media.load_audio(p, RATE)
    e = AudioEngine(rate=RATE, blocksize=480, channels=8)
    assert e.play("pair", a, 0.0, None, 0.0, 0.0, 0.0, outs=(2, 3))
    assert e.play("mono", a, 0.0, None, 0.0, 0.0, 0.0, outs=(6,))
    buf = np.zeros((480, 8), dtype=np.float32)
    e._callback(buf, 480, None, None)
    levels = np.round(buf[-1], 3).tolist()
    assert levels == [0, 0, 0.5, 0.5, 0, 0, 0.5, 0], levels   # mono = average of L+R
    assert not e.play("bad", a, 0.0, None, 0.0, 0.0, 0.0, outs=(8, 9))  # doesn't exist
    e._callback(buf, 480, None, None)
    assert abs(buf[-1, 0] - 0.5) < 1e-3                       # fell back to outs 1+2
    print("ok  per-cue outputs: stereo pair, single output, fallback")


def test_play_from_position():
    p = tone(str(TMP / "dc5.wav"), seconds=4.0, rate=RATE, channels=2, amp=0.5)
    a = media.load_audio(p, RATE)
    e = AudioEngine(rate=RATE, blocksize=480)
    e.play("a", a, start=0.5, end=3.5, level_db=0.0, fade_in=0.0, fade_out=1.0, from_pos=2.0)
    out = run(e, 0.02)[:, 0]
    assert out[0] < 0.01                                        # 5 ms anti-click ramp
    assert abs(out[int(0.01 * RATE)] - 0.5) < 1e-3              # then full level
    assert abs(e.status()["a"].elapsed - 1.52) < 0.02           # position counts from start trim
    run(e, 1.0)
    out = run(e, 0.6)[:, 0]
    assert out[0] < 0.5                                          # inside the fade-out
    assert not e.status()                                        # ended at the end trim
    print("ok  play from a listening point (with anti-click ramp)")


def test_delay():
    p = tone(str(TMP / "dc6.wav"), seconds=2.0, rate=RATE, channels=2, amp=0.5)
    a = media.load_audio(p, RATE)
    e = AudioEngine(rate=RATE, blocksize=480)
    e.play("a", a, 0.0, None, 0.0, 0.0, 0.0, delay=0.25)
    e.play("b", a, 0.0, None, 0.0, 0.0, 0.0)
    run(e, 0.01)
    assert e.status()["a"].elapsed < -0.2                      # waiting
    out = run(e, 0.5)[:, 0]
    k = int(0.24 * RATE) - 480                                 # just before "a" comes in
    assert abs(out[k] - 0.5) < 1e-3 and abs(out[k + 960] - 1.0) < 1e-3, (out[k], out[k + 960])
    exact = np.argmax(out > 0.75) + 480                        # sample-accurate start
    assert abs(exact - 0.25 * RATE) <= 1, exact
    e.play("c", a, 0.0, None, 0.0, 0.0, 0.0, delay=1.0)
    run(e, 0.1)
    e.stop_cue("c", fade=0.5)                                  # stop while waiting = cancel
    run(e, 0.02)
    assert "c" not in e.status()
    print("ok  delayed start (sample-accurate), cancel while waiting")


def test_group_roundtrip():
    src = tone(str(TMP / "g1.wav"), seconds=1.0)
    show = Show()
    g = Cue(kind="group", number="1", name="Storm", level_db=-2)
    g.children = [Cue(kind="audio", path=src, name="Rain", delay=0.0),
                  Cue(kind="audio", path=src, name="Thunder", delay=1.5, output="3+4")]
    show.cues = [g, Cue(kind="audio", path=src, number="2", name="After")]
    show.file = make_show_file(str(TMP / "shows" / "Storm"))
    for c in show.media_cues():
        c.path = show.import_media(c.path)
    show.write()
    s2 = Show.read(show.file)
    g2 = s2.cues[0]
    assert g2.is_group and [c.name for c in g2.children] == ["Rain", "Thunder"]
    assert g2.children[1].delay == 1.5 and g2.children[1].output == "3+4"
    assert all(Path(c.path).exists() for c in s2.media_cues())
    assert s2.find(g2.children[1].id).name == "Thunder"
    assert s2.parent_of(g2.children[0].id) is g2 and s2.parent_of(s2.cues[1].id) is None
    assert group_length(g2, lambda c: 1.0) == 2.5
    print("ok  group cues: save, reopen, find, length")


def test_history():
    from opencue.history import History
    src = tone(str(TMP / "h1.wav"), seconds=1.0)
    show = Show(cues=[Cue(kind="audio", path=src, number="1", name="A"),
                      Cue(kind="audio", path=src, number="2", name="B")])
    h = History()
    h.reset(show.snapshot())
    show.cues[0].fade_in = 2.0
    assert h.commit(show.snapshot()) == "edit cue 1 (fade in)"
    show.cues.append(Cue(kind="stop", number="3", name="Stop all"))
    assert h.commit(show.snapshot()) == "add stop cue 3"
    del show.cues[1]
    assert h.commit(show.snapshot()) == "delete cue 2"
    g = Cue(kind="group", number="4", children=[show.cues.pop(0)])
    show.cues.insert(0, g)
    assert h.commit(show.snapshot()) == "group cues"
    assert h.commit(show.snapshot()) is None                     # nothing changed
    state, label = h.undo()
    assert label == "group cues" and not Show.from_snapshot(state, None).cues[0].is_group
    state, label = h.redo()
    assert Show.from_snapshot(state, None).cues[0].is_group
    copied = str(TMP / "show" / "media" / "h1.wav")              # absolute on every system
    h.remap_paths({src: copied})
    back = Show.from_snapshot(h.undo()[0], None)
    assert back.cues[0].path == copied, back.cues[0].path
    print("ok  undo history: descriptions, undo/redo, path remap after Save As")


def test_fade_to_level():
    p = tone(str(TMP / "dc7.wav"), seconds=3.0, rate=RATE, channels=2, amp=0.5)
    a = media.load_audio(p, RATE)
    e = AudioEngine(rate=RATE, blocksize=480)
    e.play("a", a, 0.0, None, 0.0, 0.0, 0.0)
    run(e, 0.1)
    e.fade_to("a", -20.0, 0.5)
    out = run(e, 0.6)[:, 0]
    assert np.all(np.diff(out) <= 1e-7)                        # smooth, only going down
    assert abs(out[-1] - 0.05) < 1e-3, out[-1]                 # 0.5 at -20 dB
    mid = out[int(0.25 * RATE)]
    assert 0.1 < mid < 0.25, mid                               # half-way in dB, not in volts
    e.fade_to("a", -60.0, 0.2)                                 # to silence: really silent
    out = run(e, 0.3)[:, 0]
    assert out[-1] == 0.0 and "a" in e.status()                # silent but still playing
    e.fade_to("a", 0.0, 0.0)                                   # instant back up
    out = run(e, 0.05)[:, 0]
    assert abs(out[-1] - 0.5) < 1e-3
    print("ok  fade a playing cue to a level (smooth, in dB), to silence, and back")


def test_pause_resume():
    p = tone(str(TMP / "dcpause.wav"), seconds=4.0, rate=RATE, channels=2, amp=0.5)
    a = media.load_audio(p, RATE)
    e = AudioEngine(rate=RATE, blocksize=480)
    e.play("a", a, 0.0, None, 0.0, 0.0, 0.0)
    e.play("late", a, 0.0, None, 0.0, 0.0, 0.0, delay=1.0)    # still waiting out its delay
    run(e, 0.5)
    e.pause_all(0.2)
    out = run(e, 0.4)[:, 0]
    assert np.all(np.diff(out) <= 1e-7) and out[0] > 0.45      # smooth fade down...
    assert np.all(out[int(0.21 * RATE):] == 0.0)               # ...then silent
    st = e.status()
    assert st["a"].paused and e.is_paused("a") and st["late"].paused
    held_at, late_wait = st["a"].elapsed, st["late"].elapsed
    assert 0.6 < held_at < 0.75, held_at                       # 0.5 s + part of the fade
    run(e, 0.5)                                                # time passes, nothing moves
    assert e.status()["a"].elapsed == held_at and e.status()["late"].elapsed == late_wait

    e.play("go", a, 0.0, None, -6.0, 0.0, 0.0)                 # GO while paused: plays
    out = run(e, 0.1)[:, 0]
    assert abs(out[-1] - 0.5 * 10 ** (-6 / 20)) < 1e-3 and not e.status()["go"].paused
    e.stop_cue("go", 0.0)
    run(e, 0.05)

    e.resume_all(0.2)
    out = run(e, 0.4)[:, 0]
    assert np.all(np.diff(out[: int(0.2 * RATE)]) >= -1e-7)    # fades back in
    assert abs(out[-1] - 0.5) < 1e-3
    st = e.status()
    assert not st["a"].paused and abs(st["a"].elapsed - (held_at + 0.4)) < 0.02
    assert abs(st["late"].elapsed - (late_wait + 0.4)) < 0.02  # its delay carried on

    e.pause_all(0.0)                                           # no fade: silent at once
    run(e, 0.05)
    e.stop_all(1.0)                                            # Esc while paused: gone now
    run(e, 0.05)
    assert e.status() == {}
    print("ok  Pause: fade out and hold (delays too), GO still plays, resume where it was, Esc")


def test_video_pause_logic():
    try:
        from opencue import video
    except ImportError as e:       # a build machine without Qt's graphics libraries
        print(f"skip video pause check ({e})")
        return

    class FakePlayer:                                          # what _Screen touches in mpv
        def __init__(self):
            self.pause, self.volume, self.time_pos, self.duration = False, 100.0, 5.0, 60.0
            self.idle_active = False
            self.contrast = self.saturation = self.brightness = 0

    class Owner:
        keep_black = manual_black = False

    clock = [100.0]
    real = video.time.monotonic
    video.time.monotonic = lambda: clock[0]
    try:
        s = video._Screen(Owner(), 0)
        s.player = FakePlayer()
        s.cue = dict(id="v", start=0.0, end=None, fade_in=0.0, fade_out=0.0, gain=1.0, still=False,
                     t0=99.0, stop=None, loaded=True, t_go=99.0)
        s.tick(clock[0])
        assert abs(s.player.volume - 100.0) < 1e-6
        assert s.pause(0.4) and s.is_paused() and not s.pause(0.4)
        clock[0] += 0.2
        s.tick(clock[0])
        assert 0 < s.player.volume < 100 and not s.player.pause      # sound fading, still running
        assert s.player.contrast == 0                                # the picture doesn't dim
        clock[0] += 0.3
        s.tick(clock[0])
        assert s.player.volume == 0.0 and s.player.pause is True      # silent, frame frozen
        s.resume(0.4)
        assert s.player.pause is False and s.is_paused() is False
        clock[0] += 0.2
        s.tick(clock[0])
        assert 0 < s.player.volume < 100
        clock[0] += 0.3
        s.tick(clock[0])
        assert abs(s.player.volume - 100.0) < 1e-6 and "pause" not in s.cue
        s.pause(0.0)                                                 # no fade: frozen at once
        assert s.player.pause is True
        s.stop(0.0)                                                  # Esc while paused
        assert s.cue is None and s.player.pause is False
    finally:
        video.time.monotonic = real
    print("ok  Video pause: sound fades, picture freezes, resume fades back in, stop while paused")


def test_show_roundtrip():
    src = tone(str(TMP / "walkin.wav"), seconds=1.0)
    show = Show()
    show.cues.append(Cue(kind="audio", path=src, number="1", name="Walk-in",
                         level_db=-3, fade_in=2, start=0.1, end=0.9, output="5"))
    show.default_output, show.default_screen = "3+4", 2
    f = make_show_file(str(TMP / "shows" / "Annie"))
    assert Path(f).parts[-2:] == ("Annie", "Annie.ocshow"), f
    show.file = f
    show.cues[0].path = show.import_media(src)
    show.write()
    assert (TMP / "shows" / "Annie" / "media" / "walkin.wav").exists()
    show.write()
    assert Path(f + ".bak").exists()
    # move the whole folder: the show must still find its media
    moved = TMP / "usb" / "Annie"
    shutil.move(str(TMP / "shows" / "Annie"), str(moved))
    s2 = Show.read(str(moved / "Annie.ocshow"))
    c = s2.cues[0]
    assert Path(c.path).exists(), c.path
    assert (c.name, c.level_db, c.fade_in, c.start, c.end) == ("Walk-in", -3, 2, 0.1, 0.9)
    assert c.output == "5" and (s2.default_output, s2.default_screen) == ("3+4", 2)
    assert s2.next_number() == "2"
    print("ok  show save, media copy, move folder, reopen")


def test_notes_colors_flags_roundtrip():
    show = Show()
    show.cues.append(Cue(kind="stop", number="1", name="Stop", color="red", flagged=True,
                         notes="Wait for the blackout\nthen go"))
    f = str(TMP / "flags" / "flags.ocshow")
    show.file = f
    show.write()
    c = Show.read(f).cues[0]
    assert (c.color, c.flagged, c.notes) == ("red", True, "Wait for the blackout\nthen go")
    print("ok  notes, colors and flags are saved")


def test_qlab_fades_notes_colors():
    from opencue import qlab
    tone(str(TMP / "walkin.wav"), seconds=0.5)

    def fade(num, end, dur, target="A"):
        return {"$cls": "FadeCue", "number": num, "cueTargetUniqueID": target, "duration": dur,
                "fade": {"entries": {"dict": {0: {"endValue": end, "live": True}}}}}
    raw = [
        {"$cls": "AudioCue", "uniqueID": "A", "number": "1", "name": "walkin.wav",
         "fileTarget": {"relativePath": "walkin.wav"}, "notes": {"NSString": "Preshow, house open"},
         "colorName": "forest", "flagged": True},
        fade("2", 0.1, 3.0),                      # to -20 dB: a Fade cue
        fade("3", 0.0, 4.0),                      # to silence: a Stop cue with that fade
    ]
    ws = qlab.Workspace(path=TMP / "ws.qlab5", name="t", version="5", lists=[("Main", raw)])
    r = qlab.convert(ws)
    a, f, s = r.show.cues
    assert (a.kind, a.name, a.notes, a.color, a.flagged) == \
        ("audio", "walkin", "Preshow, house open", "green", True), a
    assert (f.kind, f.stop_target, f.fade_level, f.fade_out) == ("fade", "1", -20.0, 3.0), f
    assert f.name == "Fade cue 1 to -20 dB", f.name
    assert (s.kind, s.stop_target, s.fade_out) == ("stop", "1", 4.0), s
    assert not r.missing
    print("ok  QLab import: fade to a level, fade to silence, notes, colors, flags")


def test_qlab_memo_wait_start_devamp():
    from opencue import qlab
    tone(str(TMP / "vamp.wav"), seconds=0.5)
    raw = [
        {"$cls": "AudioCue", "uniqueID": "A", "number": "1", "name": "vamp.wav",
         "fileTarget": {"relativePath": "vamp.wav"}, "armed": False},
        {"$cls": "MemoCue", "number": "2", "name": "Standby curtain"},
        {"$cls": "WaitCue", "number": "3", "duration": 2.5, "continueMode": 2},
        {"$cls": "StartCue", "number": "4", "cueTargetUniqueID": "A"},
        {"$cls": "DevampCue", "number": "5", "cueTargetUniqueID": "A"},
    ]
    ws = qlab.Workspace(path=TMP / "ws2.qlab5", name="t", version="5", lists=[("Main", raw)])
    a, memo, wait, start, dv = qlab.convert(ws).show.cues
    assert a.kind == "audio" and a.armed is False
    assert (memo.kind, memo.name) == ("memo", "Standby curtain")
    assert (wait.kind, wait.fade_out, wait.then, wait.name) == ("wait", 2.5, "follow", "Wait 2.5 s")
    assert (start.kind, start.stop_target) == ("start", "1")
    assert (dv.kind, dv.stop_target) == ("devamp", "1")
    print("ok  QLab import: memo, wait, start and devamp cues, and disarmed cues")


def test_check_show():
    from opencue.checks import check_show
    wav = tone(str(TMP / "check.wav"), seconds=2.0)
    vid = str(TMP / "clip.mp4")
    Path(vid).write_bytes(b"x")
    ok = Cue(kind="audio", path=wav, number="1", name="Fine")
    missing = Cue(kind="audio", path=str(TMP / "gone.wav"), number="2", name="Gone")
    broken = Cue(kind="audio", path=str(TMP / "check.wav"), number="3", name="Broken")
    out5 = Cue(kind="audio", path=wav, number="4", name="Out 5", output="5+6")
    trimmed = Cue(kind="audio", path=wav, number="5", name="Trim", start=1.0, end=1.0)
    late = Cue(kind="audio", path=wav, number="6", name="Late start", start=3.0)
    fades = Cue(kind="audio", path=wav, number="7", name="Fades", fade_in=1.5, fade_out=1.5)
    video = Cue(kind="video", path=vid, number="8", name="Clip", screen=2)
    stop_bad = Cue(kind="stop", number="9", stop_target="99")
    stop_ok = Cue(kind="stop", number="10", stop_target="1")
    fade_none = Cue(kind="fade", number="11")
    fade_ctrl = Cue(kind="fade", number="12", stop_target="10")
    goto_bad = Cue(kind="audio", path=wav, number="13", name="Goto", goto="77")
    empty = Cue(kind="group", number="14", name="Empty")
    dup = Cue(kind="audio", path=wav, number="1", name="Duplicate")
    last = Cue(kind="audio", path=wav, number="15", name="Last", then="follow")
    show = Show(cues=[ok, missing, broken, out5, trimmed, late, fades, video, stop_bad,
                      stop_ok, fade_none, fade_ctrl, goto_bad, empty, dup, last])
    # a broken file (exists, but failed to load) is reported with the reason
    broken.path = broken.path + "-x"
    Path(broken.path).write_bytes(b"")
    probs = check_show(show, lambda c: 2.0 if c.kind == "audio" else None,
                       errors={broken.path: "not a sound file"}, channels=2, screen_count=2,
                       video_ok=False)
    by = {}
    for p in probs:
        by.setdefault(p.number, []).append(p)

    def has(num, word, sev=None):
        hits = [p for p in by.get(num, []) if word.lower() in p.text.lower()
                and (sev is None or p.severity == sev)]
        assert hits, (num, word, [(p.severity, p.text) for p in by.get(num, [])])

    has("2", "missing", "error")
    has("3", "not a sound file", "error")
    has("4", "output 5+6", "error")
    has("5", "trimmed to nothing", "error")
    has("6", "only 2.00 s", "error")
    has("7", "longer than", "warning")
    has("8", "libmpv", "error")
    has("8", "screen 3", "warning")
    has("9", "no cue 99", "error")
    has("11", "no cue to fade", "error")
    has("12", "stop cue", "error")
    has("13", "no cue 77", "warning")
    has("14", "empty group", "warning")
    has("1", "used by 2 cues", "warning")
    has("15", "last cue", "warning")
    assert "10" not in by, by.get("10")             # a good Stop cue: nothing to say
    assert [p for p in by["1"] if p.cue_id == ok.id], "duplicate is reported on the first cue"
    # a clean show has nothing to report
    clean = Show(cues=[Cue(kind="audio", path=wav, number="1", name="A")])
    assert check_show(clean, lambda c: 2.0, channels=2) == []
    print("ok  Check Show finds missing files, bad targets, outputs, screens, trims")


def test_playlist_model():
    from opencue.checks import check_show
    wav = tone(str(TMP / "pl.wav"), seconds=2.0)
    kids = [Cue(kind="audio", path=wav, number=f"5.{k}", name=f"T{k}", delay=d)
            for k, d in ((1, 0.0), (2, 0.5), (3, 0.0))]
    pl = Cue(kind="group", number="5", name="Preshow", group_mode="playlist", loop=True,
             loop_count=4, shuffle=True, then="follow", children=kids)
    assert pl.is_playlist and not Cue(kind="group").is_playlist
    assert abs(group_length(pl, lambda c: 2.0) - 6.5) < 1e-9          # 2 + 0.5 + 2 + 2
    pl.group_mode = "all"
    assert abs(group_length(pl, lambda c: 2.0) - 2.5) < 1e-9          # together: latest end
    pl.group_mode = "playlist"
    assert group_length(pl, lambda c: None) is None
    show = Show(cues=[pl, Cue(kind="audio", path=wav, number="6")])
    f = str(TMP / "pl" / "pl.ocshow")
    show.file = f
    show.write()
    back = Show.read(f).cues[0]
    assert (back.group_mode, back.loop, back.loop_count, back.shuffle, len(back.children)) == \
        ("playlist", True, 4, True, 3)
    from opencue.model import playlist_passes
    assert playlist_passes(back) is None
    back.loop = False
    assert playlist_passes(back) == 4
    texts = [p.text for p in check_show(show, lambda c: 2.0)]
    assert any("loops forever, so it never ends" in t for t in texts), texts
    print("ok  playlist: one-after-another length, saved settings, loop + ↓ warning")


def test_osc_and_midi_bytes():
    from opencue import midi, osc, showcontrol
    # OSC: what goes on the wire, and back
    data = osc.encode("/-action/goscene", [5])
    assert data == b"/-action/goscene\0\0\0\0,i\0\0\0\0\0\x05", data
    assert osc.decode(osc.encode("/x", [1, 2.5, "two words", True])) == \
        [("/x", [1, 2.5, "two words", True])]
    assert osc.parse_text('/eos/chan/1/at 50 "a b" 0.5') == ("/eos/chan/1/at", [50, "a b", 0.5])
    bundle = b"#bundle\0" + b"\0" * 8
    for m in (osc.encode("/go"), osc.encode("/stop")):
        bundle += len(m).to_bytes(4, "big") + m
    assert [a for a, _ in osc.decode(bundle)] == ["/go", "/stop"]
    assert osc.decode(b"garbage") == []
    # hostile packets: a negative or oversized bundle size must not hang or crash
    hdr = b"#bundle\0" + b"\0" * 8
    assert osc.decode(hdr + struct.pack(">i", -4) + b"xxxx") == []
    assert osc.decode(hdr + struct.pack(">i", 1000) + osc.encode("/go")) == []
    deep = osc.encode("/go")
    for _ in range(2000):
        deep = hdr + struct.pack(">i", len(deep)) + deep
    assert osc.decode(deep) == []
    blob = osc._pad(b"/b") + osc._pad(b",bi") + struct.pack(">i", -8)
    assert osc.decode(blob) == [("/b", [])]
    # MSC exactly as ETC's support article spells it: device 1, GO cue 1, list 2
    assert midi.to_hex(midi.msc(1, "go", "1", "2")) == "F0 7F 01 02 01 01 31 00 32 F7"
    assert midi.parse_msc(midi.msc(1, "go", "12.5", "3")) == (1, "go", "12.5", "3")
    assert midi.to_hex(midi.program_change(1, 5)) == "C0 05"
    assert midi.to_hex(midi.note_on(10, 60, 100)) == "99 3C 64"
    assert midi.parse_hex("b0 14 7f") == bytes([0xB0, 0x14, 0x7F])
    # parser: running status, clock bytes in between, SysEx
    p = midi.Parser()
    got = p.feed(bytes([0x90, 60, 100, 0xF8, 62, 90, 0xF0, 0x7F, 1, 2, 1, 1, 0x31, 0xF7]))
    assert got == [bytes([0x90, 60, 100]), bytes([0x90, 62, 90]),
                   bytes([0xF0, 0x7F, 1, 2, 1, 1, 0x31, 0xF7])], got
    assert midi.trigger_of(bytes([0x90, 60, 100])) == "note:1:60"
    assert midi.trigger_of(bytes([0x90, 60, 0])) is None            # note on, velocity 0 = off
    assert midi.trigger_of(bytes([0xC9, 4])) == "pc:10:4"
    assert midi.describe_trigger("note:1:60") == "Note C4 (60), ch 1"
    # presets
    eos = {"name": "Eos", "type": "eos", "host": "10.101.100.101", "port": 8000}
    assert showcontrol.build_network(eos, {"cmd": "fire", "cue": "12", "list": "1"}) == \
        [("/eos/cue/1/12/fire", [])]
    assert showcontrol.build_network(eos, {"cmd": "fire", "cue": "4.5"}) == [("/eos/cue/4.5/fire", [])]
    assert showcontrol.build_network(eos, {"cmd": "go"}) == [("/eos/key/go_0", [])]
    x32 = {"name": "X32", "type": "x32"}
    assert showcontrol.build_network(x32, {"cmd": "scene", "num": "7"}) == [("/-action/goscene", [7])]
    wing = {"name": "Wing", "type": "wing"}
    assert showcontrol.build_network(wing, {"cmd": "item", "num": "3"}) == \
        [("/$ctl/lib/$actionidx", [3]), ("/$ctl/lib/$action", ["GO"])]
    for bad in ({"cmd": "scene", "num": "100"}, {"cmd": "scene", "num": ""}):
        try:
            showcontrol.build_network(x32, bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    assert showcontrol.describe_network(eos, {"cmd": "fire", "cue": "12", "list": "1"}) == \
        "Eos: fire cue 1/12"
    assert showcontrol.build_midi({"msg": "msc_go", "dev": 1, "cue": "1", "list": "2"}) == \
        [midi.msc(1, "go", "1", "2")]
    print("ok  OSC and MIDI bytes: Eos, X32, Wing, MSC (ETC's own example), parser")


def test_send_cues_saved_and_checked():
    from opencue.checks import check_show
    show = Show(network=[{"name": "Eos", "type": "eos", "host": "10.0.0.5", "port": 8000}])
    net = Cue(kind="network", number="1", params={"device": "Eos", "cmd": "fire", "cue": "5"},
              hotkey="F5", midi_trigger="note:1:60")
    bad = Cue(kind="network", number="2", params={"device": "Gone", "cmd": "fire", "cue": "5"})
    mid = Cue(kind="midi", number="3", params={"msg": "pc", "ch": 1, "num": 4}, hotkey="F5",
              midi_trigger="note:1:60")
    show.cues += [net, bad, mid]
    f = str(TMP / "sc" / "sc.ocshow")
    show.file = f
    show.write()
    back = Show.read(f)
    assert back.network == show.network and back.cues[0].params["cue"] == "5"
    assert back.cues[0].hotkey == "F5" and back.cues[0].midi_trigger == "note:1:60"
    assert back.cues[0].is_send and not back.cues[0].has_media
    texts = {(p.number, p.text) for p in check_show(back, midi_out=False)}
    assert any(n == "2" and "no device" in t for n, t in texts), texts
    assert any(n == "3" and "no MIDI output" in t for n, t in texts), texts
    assert any(n == "3" and "Hotkey F5" in t for n, t in texts), texts
    assert any(n == "3" and "MIDI trigger" in t for n, t in texts), texts
    assert not any(n == "1" for n, t in texts), texts
    print("ok  Network / MIDI cues, devices and triggers: saved, and Check Show finds problems")


def test_screen_numbers_for_mpv():
    from opencue.video import match_monitor, windows_monitors
    # Issue #4: Qt (the screen menu) lists the primary first, Windows (and so
    # mpv) lists the two DisplayLink monitors first.
    win = [(3840, 1071, 5760, 2151), (-1920, 1071, 0, 2151), (0, 0, 3840, 2160)]
    qt = [(0, 0, 3840, 2160), (3840, 1071, 1920, 1080), (-1920, 1071, 1920, 1080)]
    assert [match_monitor(g, 1.0, win) for g in qt] == [2, 0, 1]
    # 150% scaling on the 4K one: Qt keeps the corner, divides the size
    assert match_monitor((0, 0, 2560, 1440), 1.5, win) == 2
    # corner a little off: the monitor it overlaps most wins
    assert match_monitor((2, 0, 2560, 1440), 1.5, win) == 2
    assert match_monitor((9000, 9000, 100, 100), 1.0, win) is None
    note = ""
    if sys.platform == "win32":
        mons = windows_monitors()
        assert isinstance(mons, list) and all(r > x and b > y for x, y, r, b in mons), mons
        note = f" ({len(mons)} monitor(s) here)"
    print(f"ok  Screen numbers: the menu's screens are matched to mpv's on Windows{note}")


def test_markers_and_pin_saved():
    from opencue.history import describe
    from opencue.model import clean_markers
    a = Cue(kind="audio", path=str(TMP / "m.wav"), number="1", name="Song",
            markers=[{"t": 6, "name": "Out"}, {"t": "2.5"}, {"name": "no time"}, {"t": -1}],
            pin=True)
    a.markers = clean_markers(a.markers)
    assert a.markers == [{"t": 0.0, "name": ""}, {"t": 2.5, "name": ""}, {"t": 6.0, "name": "Out"}]
    assert a.marker_times() == [0.0, 2.5, 6.0]
    show = Show(cues=[a])
    before = show.snapshot()
    f = TMP / "Markers" / ("Markers" + SHOW_EXT)
    show.write(str(f))
    back = Show.read(str(f))
    assert back.cues[0].markers == a.markers and back.cues[0].pin is True
    # an older show (no markers, no pin) still opens; bad markers are dropped
    data = json.loads(show.to_json(None))
    del data["cues"][0]["markers"], data["cues"][0]["pin"]
    old = Show.from_data(data, Path("/"), None)
    assert old.cues[0].markers == [] and old.cues[0].pin is False
    data["cues"][0]["markers"] = "junk"
    assert Show.from_data(data, Path("/"), None).cues[0].markers == []
    a.markers = a.markers[1:]
    assert describe(before, show.snapshot()) == "edit cue 1 (markers)"
    print("ok  Markers and pin: saved in the show, cleaned up, named in Undo")


def test_stereo_waveform():
    rate = 48000
    t = np.arange(rate * 3) / rate
    left = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    w = media.compute_wave(np.stack([left, np.zeros_like(left)], 1), rate)
    assert w.shape == (media.WAVE_MIN, 2, 3)                 # short file: the minimum detail
    assert abs(w[:, 0, 0].min() + 0.5) < 1e-3 and abs(w[:, 0, 1].max() - 0.5) < 1e-3
    assert abs(float(np.median(w[:, 0, 2])) - 0.5 / np.sqrt(2)) < 0.01     # RMS of a sine
    assert not w[:, 1].any()                                  # right: silence
    assert media.compute_wave(np.zeros((5, 2), np.float32), rate).shape == (5, 2, 3)
    long = media.compute_wave(np.zeros((rate * 60, 2), np.float32), rate)
    assert len(long) == 60 * media.WAVE_PER_SEC
    # saved next to the decode, and made again if missing (caches from before 0.15)
    p = str(TMP / "stereo.wav")
    sf.write(p, np.stack([left, left * 0.25], 1), rate)
    a = media.load_audio(p, rate)
    assert a.wave is not None and a.wave.shape[1:] == (2, 3)
    assert abs(float(a.wave[:, 1, 1].max()) - 0.125) < 2e-3
    files = list(media.cache_dir().glob("*.wave.npy"))
    assert files
    for f in files:
        f.unlink()
    again = media.load_audio(p, rate)
    assert np.array_equal(again.wave, a.wave) and list(media.cache_dir().glob("*.wave.npy"))
    print("ok  Stereo waveform: min / max / RMS per channel, cached, made again for old caches")


def test_looks_complete():
    try:
        from PySide6.QtGui import QColor
        from opencue import theme
    except ImportError as e:       # a build machine without Qt's graphics libraries (libEGL)
        print(f"skip looks check (Qt's graphics libraries can't load here: {e})")
        return
    keys = set(theme.THEMES["dark"])
    for look, colors in theme.THEMES.items():
        assert set(colors) == keys, (look, keys ^ set(colors))
        for role, value in colors.items():
            if value:
                assert QColor(value.split("/")[0]).isValid(), (look, role, value)
    assert set(theme.LOOKS) == set(theme.THEMES)
    fonts = {f.name for f in theme.FONT_DIR.glob("*.ttf")}
    assert {"AtkinsonHyperlegible-Regular.ttf", "AtkinsonHyperlegible-Bold.ttf",
            "AtkinsonHyperlegibleMono-Regular.ttf"} <= fonts, fonts
    assert (theme.FONT_DIR / "OFL.txt").is_file()
    assert theme.valid("nope") == "dark" and theme.valid_scale(160) == 150
    print("ok  Looks: every look has every color, the High contrast fonts are there")


def _color_gap(a: str, b: str) -> float:
    """How different two colors look (distance in OKLab, times 100)."""
    def lab(c):
        v = np.array([int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)])
        v = np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
        lms = np.cbrt(np.array([[0.41222, 0.53633, 0.05145], [0.21190, 0.68070, 0.10740],
                                [0.08830, 0.28172, 0.62998]]) @ v)
        return np.array([[0.21045, 0.79362, -0.00407], [1.97800, -2.42859, 0.45059],
                         [0.02590, 0.78277, -0.80868]]) @ lms
    return 100 * float(np.linalg.norm(lab(a) - lab(b)))


def test_themes_readable():
    """Every color theme: words can be read, and cue states can't be mistaken for each other."""
    try:
        from opencue import theme
    except ImportError as e:
        print(f"skip themes check (Qt's graphics libraries can't load here: {e})")
        return
    from itertools import combinations
    from opencue.palettes import PALETTES, contrast
    lights = [k for k, p in PALETTES.items() if p.light]
    assert len(PALETTES) == 12 and len(lights) == 6, lights
    assert sorted(k for _t, ks in theme.groups() for k in ks) == sorted(theme.LOOKS)
    grounds = ("window", "panel", "base", "alt", "field")
    pairs = [(fg, bg, 4.5) for fg in ("text", "dim", "faint", "error", "warn", "ok") for bg in grounds]
    pairs += [(s + "_fg", s + "_bg", 4.5) for s in ("play", "fade", "sb", "wait", "aud", "go", "stop",
                                                    "pause", "resume", "undo_on", "banner", "chip")]
    pairs += [(fg, bg, 4.5) for fg in ("now_text", "now_cap", "now_num", "now_fading", "now_video")
              for bg in ("now_bg",)]
    pairs += [(fg, "sbx_bg", 4.5) for fg in ("sbx_text", "sbx_cap", "sbx_hint")]
    pairs += [("text", "button", 4.5), ("text", "button_hover", 4.5), ("accent_text", "accent", 4.5),
              ("tl_bar_text", "tl_audio", 4.5), ("tl_bar_text", "tl_video", 4.5), ("tl_line", "tl_audio", 4.5),
              ("dim", "film_bg", 4.5),
              ("badge_fg", "badge_err", 4.5), ("badge_fg", "badge_warn", 4.5), ("disabled", "panel", 2.0),
              ("marker_text", "marker", 4.5), ("flag_on", "flag_bg", 4.5)]
    pairs += [(fg, "base", 3.0) for fg in ("wave", "trim", "playhead", "marker", "fade_line")]
    for look in PALETTES:
        t = theme.THEMES[look]
        for fg, bg, need in pairs:
            got = contrast(t[fg], t[bg])
            assert got >= need, (look, fg, bg, round(got, 2))
        for a, b in combinations(("play_bg", "fade_bg", "sb_bg", "wait_bg", "base"), 2):
            assert _color_gap(t[a], t[b]) >= 5, (look, a, b, _color_gap(t[a], t[b]))
        assert _color_gap(t["go_bg"], t["stop_bg"]) >= 20, look
    import re                 # a color the app asks for by a name no look has would stop it painting
    for f in Path(theme.__file__).parent.glob("*.py"):
        for role in re.findall(r"theme\.(?:col|hx)\(\"(\w+)\"", f.read_text(encoding="utf-8")):
            assert role in theme.THEMES["dark"], (f.name, role)
    print("ok  Color themes: 6 dark, 6 light; words readable, cue states apart in all of them")


def test_auto_level():
    from opencue.history import describe
    t = np.arange(10 * RATE) / RATE
    for amp_db, want in ((-20.0, -20.0), (-6.0, -6.0)):
        x = (10 ** (amp_db / 20) * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
        got = media.measure_loudness(np.stack([x, x], axis=1), RATE)
        assert abs(got - want) < 0.15, (amp_db, got)            # BS.1770: 1 kHz stereo sine
    x = np.sin(2 * np.pi * 1000 * t).astype(np.float32)
    one = media.measure_loudness(np.stack([x, np.zeros_like(x)], axis=1), RATE)
    assert abs(one - (-3.01)) < 0.15, one                       # 0 dBFS in one channel
    assert media.measure_loudness(np.zeros((RATE * 3, 2), np.float32), RATE) is None
    # 2 s of tone then 8 s of silence: the gate ignores the silence (ungated: about -27)
    y = np.zeros_like(x)
    y[:2 * RATE] = 0.1 * np.sin(2 * np.pi * 1000 * t[:2 * RATE])
    assert abs(media.measure_loudness(np.stack([y, y], axis=1), RATE) - (-20.0)) < 0.5

    ref = media.AUTO_REFERENCE_LUFS
    assert media.auto_gain(None, 0.5) == (0.0, "")
    g, held = media.auto_gain(ref + 8, 1.0)                     # loud: turned down, even if it peaks
    assert abs(g + 8) < 1e-9 and held == ""
    g, held = media.auto_gain(ref - 6, 0.25)                    # quiet with room: boosted all the way
    assert abs(g - 6) < 1e-9 and held == ""
    g, held = media.auto_gain(ref - 6, 10 ** (-3 / 20))         # quiet, peaks at -3 dBFS: +2 dB only
    assert abs(g - 2) < 1e-6 and held == "peaks"
    g, held = media.auto_gain(ref - 6, 0.25, -6.0)              # a lower target needs no boost
    assert abs(g) < 1e-9 and held == ""
    assert media.auto_gain(ref - 40, 0.001) == (media.AUTO_MAX_BOOST_DB, "max")

    a = tone(str(TMP / "auto.wav"), seconds=3.0, rate=RATE, channels=2, amp=0.25)
    asset = media.load_audio(a, RATE)
    assert asset.loudness is not None and abs(asset.peak - 0.25) < 1e-3
    assert media.load_audio(a, RATE).loudness == asset.loudness     # from the cache

    show = Show(cues=[Cue(kind="audio", path=a, number="1")])
    old = show.snapshot()
    assert Show.from_snapshot(old, None).auto_level is False         # older shows: off
    show.auto_level, show.auto_target = True, -6.0
    show.cues[0].auto_level = False
    back = Show.from_snapshot(show.snapshot(), None)
    assert back.auto_level and back.auto_target == -6.0 and back.cues[0].auto_level is False
    assert describe(old, Show(cues=show.cues, auto_level=True).snapshot()).startswith("edit cue 1")
    assert describe(Show(cues=[]).snapshot(), Show(cues=[], auto_level=True).snapshot()) \
        == "change Auto level"
    print("ok  Auto level: BS.1770 loudness, gating, gain rules (no clipping), saved in the show")


def test_app_icon_files():
    import struct
    icons = ROOT / "opencue" / "icons"
    for n in (16, 24, 32, 48, 64, 128, 256, 512):
        data = (icons / f"open-cue-player-{n}.png").read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n", n
        assert struct.unpack(">II", data[16:24]) == (n, n), n        # PNG width, height
    assert (icons / "open-cue-player-macos-512.png").is_file()
    assert (icons / "open-cue-player.svg").read_text().lstrip().startswith("<svg")
    ico = (ROOT / "packaging" / "icons" / "OpenCuePlayer.ico").read_bytes()
    assert struct.unpack("<HHH", ico[:6])[:2] == (0, 1) and struct.unpack("<H", ico[4:6])[0] >= 5
    icns = (ROOT / "packaging" / "icons" / "OpenCuePlayer.icns").read_bytes()
    assert icns[:4] == b"icns" and struct.unpack(">I", icns[4:8])[0] == len(icns)
    assert b"ic10" in icns                                           # the 1024 px Retina size
    print("ok  App icon: PNGs 16-512 px, SVG, Windows .ico and Mac .icns are there and well formed")


class _FakeStream:
    """Stands in for sounddevice.OutputStream (no sound card needed)."""
    made = []

    def __init__(self, fail_start=False, fail_stop=False, **kw):
        self.fail_start, self.fail_stop = fail_start, fail_stop
        self.device, self.stopped, self.active, self.closed = 0, True, False, False
        _FakeStream.made.append(self)

    def start(self):
        if self.fail_start:
            raise RuntimeError("device busy")
        self.stopped, self.active = False, True

    def abort(self):
        if self.fail_stop:
            raise RuntimeError("device gone")     # what macOS does when it was unplugged
        self.stopped, self.active = True, False

    def close(self):
        self.closed = True


def test_engine_releases_the_sound_card():
    import types
    from opencue import engine as eng

    fake = {"fail_start": False, "fail_stop": False}
    sd = types.SimpleNamespace(
        OutputStream=lambda **kw: _FakeStream(**fake, **kw),
        query_devices=lambda i=None: {"name": "Fake out"})
    saved = eng._SD
    eng._SD = sd
    try:
        # a device that opens but won't start: the stream is closed, not left open
        _FakeStream.made.clear()
        fake["fail_start"] = True
        e = AudioEngine(rate=RATE, blocksize=256)
        e.start()
        assert e.silent and e.error and all(s.closed for s in _FakeStream.made)
        e.stop()
        # a device that was unplugged: stopping raises, the stream still gets closed
        _FakeStream.made.clear()
        fake.update(fail_start=False, fail_stop=True)
        e = AudioEngine(rate=RATE, blocksize=256)
        e.start()
        assert not e.silent and e.device_name == "Fake out"
        wav = tone(str(TMP / "rel.wav"), seconds=1.0, rate=RATE)
        asset = media.load_audio(wav, RATE)
        e.play("x", asset, 0.0, None, 0.0, 0.0, 0.0)       # queued, never picked up
        e.stop()
        assert _FakeStream.made[0].closed and e.silent
        assert e._cmds.empty(), "stop() keeps commands (and the voices' files) alive"
        # the stall check: the card stops asking for audio
        fake["fail_stop"] = False
        e = AudioEngine(rate=RATE, blocksize=256)
        e.start()
        assert not e.stalled
        e.last_callback -= 5.0
        assert e.stalled
        buf = np.zeros((256, 2), dtype=np.float32)
        e._callback(buf, 256, None, None)
        assert not e.stalled
        _FakeStream.made[-1].active = False
        assert e.stalled
        e.stop()
        assert not e.stalled                                  # no stream: not "stalled"
    finally:
        eng._SD = saved
    print("ok  Engine: closes the sound card on failure and when unplugged, notices a stall")


def test_video_sound_follows_the_audio_output():
    from opencue.video import match_audio_device
    mac = [{"name": "auto", "description": "Autoselect device"},
           {"name": "coreaudio/BuiltInSpeakerDevice", "description": "MacBook Air Speakers"},
           {"name": "coreaudio/AppleUSBAudioEngine:MOTU:M4", "description": "M4"},
           {"name": "coreaudio/AirPods", "description": "AirPods Pro"}]
    assert match_audio_device(mac, "M4") == "coreaudio/AppleUSBAudioEngine:MOTU:M4"
    assert match_audio_device(mac, "MacBook Air Speakers") == "coreaudio/BuiltInSpeakerDevice"
    assert match_audio_device(mac, "") == "auto"
    assert match_audio_device(mac, "Gone Interface") == "auto"
    assert match_audio_device(None, "M4") == "auto"
    win = [{"name": "wasapi/{0.0.0.00000000}.{abc}",
            "description": "Speakers (Focusrite USB Audio Interface)"}]
    # Windows MME cuts names at 31 characters
    assert match_audio_device(win, "Speakers (Focusrite USB Audio ") == win[0]["name"]
    print("ok  Video sound: plays on the chosen audio output, not the system default")


def test_media_cache_forgets_old_shows():
    try:
        from opencue.ui import MediaManager
    except ImportError as e:
        print(f"skip media cache check (Qt can't load here: {e})")
        return
    m = MediaManager(RATE)
    a = Cue(kind="audio", path=str(TMP / "a.wav"))
    b = Cue(kind="audio", path=str(TMP / "b.wav"))
    m.audio = {a.path: "A", b.path: "B"}
    m.errors = {b.path: "bad"}
    m.prune(Show(cues=[a]))
    assert m.audio == {a.path: "A"} and not m.errors
    m.shutdown()
    print("ok  Media cache: a new show lets go of the old show's decoded files")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all core tests passed")
