"""UNDO for the last GO, Fade & GO or STOP, for a few seconds after it.

A mistake during a show (GO too early, Esc by accident) is taken back like this:

* Just before the action, the window's playback state is noted: which cues run,
  the GO marker, the pause, the cues still waiting out a delay, where each video is.
* While the action runs, the audio engines "park" what it stops instead of ending
  it: the sound fades out as usual, then waits, silent, exactly where it was.
* UNDO, within UNDO_WINDOW seconds: what the action started stops (a short fade),
  what it stopped carries on from where it was stopped (fading back in), Fade cues
  and Devamps it ran are taken back, cues it cancelled wait out the rest of their
  delay, videos start again from where they went dark, and the GO marker goes back.

Only the action itself is undone. A ↓ auto-follow that fired later on its own
plays on, and Network / MIDI cues already sent can't be unsent (UNDO says so).
After UNDO_WINDOW seconds, or at the next GO or STOP, the parked sound is let go.
"""

from __future__ import annotations

import copy
import itertools
import time

UNDO_WINDOW = 5.0        # seconds after a GO / STOP that UNDO can take it back
UNDO_FADE_IN = 0.3       # what was stopped fades back in over this
UNDO_FADE_OUT = 0.15     # what the mistake started fades out over this

# The window's bookkeeping of what plays, restored cue by cue. Time values (monotonic
# seconds) move on by how long the cue stood still.
_SETS = ("_armed", "_stop_requested", "_auto_fired", "_auditioning", "_vamp_live")
_TIMES = ("_fired_at", "_followed", "_strip_seen", "_group_started")
_OTHER = ("_stop_runs", "_playlists", "_held", "_load_at", "_paused_ids", "_pending_left")

_tokens = itertools.count(1)


class Record:
    """One GO / Fade & GO / STOP that UNDO can take back."""

    def __init__(self, w, what: str, fade: float):
        self.token = next(_tokens)
        self.what = what                  # "GO on 3 Doorbell", "STOP", …
        self.fade = fade                  # how long its stops fade (for the clocks)
        self.t0 = time.monotonic()
        self.expires = 0.0
        self.before = _snapshot(w)
        self.marker = w._go_marker_id()     # the GO marker (None: past the end)
        self.pause_t0 = w._pause_t0
        self.video = {cid: st for cid, st in w.video.status().items()}
        self.audio_running = set()        # cue ids with sound playing just before
        for eng in w._engines():
            self.audio_running |= set(eng.status())
        self.fired: set[str] = set()      # cue ids the action fired (and their groups)
        self.cancelled: dict = {}         # cue id -> (QTimer, seconds it still had to wait)
        self.sent: list = []              # Network / MIDI cues sent (can't be undone)
        self.affected: set[str] = set()   # tops whose bookkeeping UNDO puts back


def _snapshot(w) -> dict:
    snap = {name: set(getattr(w, name)) for name in _SETS}
    for name in _TIMES:
        snap[name] = dict(getattr(w, name))
    snap["_stop_runs"] = dict(w._stop_runs)
    snap["_playlists"] = copy.deepcopy(w._playlists)
    snap["_held"] = dict(w._held)
    snap["_load_at"] = dict(w._load_at)
    snap["_paused_ids"] = set(w._paused_ids)
    snap["_pending_left"] = dict(w._pending_left)
    snap["_pending"] = dict(w._pending)
    return snap


class UndoGo:
    """The window's UNDO: begin() / end() around an action, undo() to take it back."""

    def __init__(self, window):
        self.w = window
        self.rec: Record | None = None    # the action UNDO can take back now
        self.cap: Record | None = None    # the action running now (between begin and end)

    # ------------------------------------------------------------ capture

    @property
    def capturing(self) -> bool:
        return self.cap is not None

    def available(self) -> bool:
        return self.rec is not None and time.monotonic() < self.rec.expires

    def left(self) -> float:
        return max(0.0, self.rec.expires - time.monotonic()) if self.rec is not None else 0.0

    def begin(self, what: str, fade: float, merge: bool = False) -> bool:
        """Before a GO / Fade & GO / STOP. False if one is already being captured
        (Fade & GO runs GO inside it: one action). `merge`: the second Esc of a
        stop-instantly carries on the STOP before it, so one UNDO takes back both."""
        if self.cap is not None:
            return False
        if merge and self.available():
            self.cap = self.rec
            self.rec = None
            self.cap.what = what
        else:
            self.forget()
            self.cap = Record(self.w, what, fade)
        for eng in self.w._engines():
            eng.capture_start(self.cap.token)
        return True

    def end(self) -> None:
        """After the action: keep it for UNDO if it changed anything."""
        rec, self.cap = self.cap, None
        if rec is None:
            return
        for eng in self.w._engines():
            eng.capture_end()
        w = self.w
        changed = set()
        for name in _SETS + _TIMES + _OTHER:
            before, now = rec.before[name], getattr(w, name)
            if isinstance(before, set):
                changed |= before ^ set(now)
            else:
                changed |= {k for k in set(before) | set(now)
                            if k not in before or k not in now or before[k] != now[k]}
        changed |= rec.fired | set(rec.cancelled)
        tops = set()
        for cid in changed:
            cue = w.show_.find(cid)
            if cue is not None:
                tops.add((w.show_.parent_of(cid) or cue).id)
        rec.affected |= tops
        if not rec.affected and not rec.sent:
            for eng in w._engines():
                eng.forget(rec.token)
            return
        rec.expires = time.monotonic() + UNDO_WINDOW
        self.rec = rec
        w._undo_changed()

    def note_fired(self, cue, top) -> None:
        if self.cap is not None:
            self.cap.fired |= {cue.id, top.id}

    def note_cancelled(self, cid: str, timer) -> None:
        """A cue waiting out its delay was cancelled by the action."""
        if self.cap is None or cid in self.cap.cancelled:
            return
        if self.cap.pause_t0 is not None and cid in self.cap.before["_pending_left"]:
            left = self.cap.before["_pending_left"][cid]      # held by the pause
        else:
            left = max(0.0, (timer.property("due") or time.monotonic()) - time.monotonic())
        self.cap.cancelled[cid] = (timer, left)

    def note_sent(self, cue) -> None:
        """A Network / MIDI cue went out: during the action, or later from a cue it fired."""
        for rec in (self.cap, self.rec):
            if rec is None:
                continue
            top = self.w.show_.parent_of(cue.id) or cue
            if rec is self.cap or top.id in rec.fired or cue.id in rec.fired:
                if cue not in rec.sent:
                    rec.sent.append(cue)

    def forget(self) -> None:
        """Let the parked sound go: the UNDO time is over, or another action came."""
        rec, self.rec = self.rec, None
        if rec is not None:
            for eng in self.w._engines():
                eng.forget(rec.token)
            self.w._undo_changed()

    # ------------------------------------------------------------ undo

    def undo(self) -> str | None:
        """Take back the last action. Returns what to tell the operator (None if
        there was nothing to undo)."""
        if not self.available():
            self.forget()
            return None
        rec, self.rec = self.rec, None
        w = self.w
        now = time.monotonic()
        shift = max(0.0, now - rec.t0 - rec.fade)        # how long the stopped cues stood still
        keys = set()
        for tid in rec.affected:
            top = w.show_.find(tid)
            keys.add(tid)
            if top is not None:
                keys |= {c.id for c in top.children}
        keys |= rec.fired
        fired = set(rec.fired)                             # the cues it fired, inside groups too
        for cid in rec.fired:
            top = w.show_.find(cid)
            if top is not None and top.is_group:
                fired |= {c.id for c in top.children}
        held_before = set(rec.before["_held"]) | (rec.before["_paused_ids"]
                                                  if rec.pause_t0 is not None else set())

        # sound: the engines bring back what they parked and stop what the action added
        for eng in w._engines():
            eng.undo(rec.token, UNDO_FADE_IN, UNDO_FADE_OUT)
        for cid in fired - rec.audio_running:              # (and any later cue of a playlist)
            for eng in w._engines():
                eng.stop_cue(cid, UNDO_FADE_OUT)

        # cues waiting out a delay: new ones go, cancelled ones wait out what they had left
        for cid in keys:
            t_now, t_before = w._pending.get(cid), rec.before["_pending"].get(cid)
            if t_now is not None and t_now is not t_before:
                w._pending.pop(cid).stop()
                w._pending_left.pop(cid, None)
        restart = []
        for cid, (timer, left) in rec.cancelled.items():
            if cid in keys and cid not in w._pending:
                w._pending[cid] = timer
                timer.setProperty("due", now + left)
                restart.append((timer, left, cid))

        # video: what the action started goes, what it stopped starts again where it was
        vstat = w.video.status()
        for cid in fired:
            cue = w.show_.find(cid)
            if cue is not None and cue.kind == "video" and cid not in rec.video:
                w.video.stop(UNDO_FADE_OUT, cue_id=cid)
        for cid, (el, _length, stopping) in rec.video.items():
            if cid not in keys or stopping:
                continue
            cur = vstat.get(cid)
            if cur is not None and not cur[2] and cid not in fired:
                continue                                     # still playing: leave it
            cue = w.show_.find(cid)
            if cue is None:
                continue
            pos = cue.start + max(0.0, el) + min(now - rec.t0, rec.fade)
            g = w.show_.parent_of(cid)
            w._fire_one(cue, pos, 0.0, g.level_db if g is not None else 0.0)
            if cid in held_before:
                w.video.pause_cue(cid, 0.0)

        # the window's bookkeeping for these cues, as it was (clocks moved on)
        def moved(cid, t):
            return t if cid in held_before else t + shift

        for name in _SETS:
            cur, before = getattr(w, name), rec.before[name]
            for k in keys:
                if k in before:
                    cur.add(k)
                else:
                    cur.discard(k)
        for name in _TIMES:
            cur, before = getattr(w, name), rec.before[name]
            for k in keys:
                if k in before:
                    cur[k] = moved(k, before[k])
                else:
                    cur.pop(k, None)
        for name in ("_held", "_load_at", "_pending_left"):
            cur, before = getattr(w, name), rec.before[name]
            for k in keys:
                if k in before:
                    cur[k] = before[k]
                else:
                    cur.pop(k, None)
        for k in keys:
            if k in rec.before["_stop_runs"]:
                t0, length = rec.before["_stop_runs"][k]
                w._stop_runs[k] = (moved(k, t0), length)
            else:
                w._stop_runs.pop(k, None)
            if k in rec.before["_playlists"]:
                run = copy.deepcopy(rec.before["_playlists"][k])
                # give the engine a moment to have its track playing again
                run["hold"] = max(moved(k, run.get("hold", 0.0)), now + 0.3)
                w._playlists[k] = run
            else:
                w._playlists.pop(k, None)

        # the pause, if the action ended it
        if rec.pause_t0 is not None:
            back = rec.before["_paused_ids"] & keys
            if back:
                if w._pause_t0 is None:
                    w._pause_t0 = rec.pause_t0
                w._paused_ids |= back
                for cid in back & set(rec.before["_pending_left"]):
                    w._pending_left[cid] = rec.before["_pending_left"][cid]
        for timer, left, cid in restart:
            if w._pause_t0 is not None and cid in w._pending_left:
                continue                                     # waits for RESUME
            timer.start(max(0, int(left * 1000)))
        w._update_pause_ui()

        # the GO marker
        if rec.marker is not None and rec.marker in w.items:
            w.select_cue(rec.marker)
        w._undo_changed()

        msg = f"Undone: {rec.what}."
        if rec.sent:
            names = ", ".join(f"{c.number} {c.name}".strip() for c in rec.sent[:3])
            more = f" and {len(rec.sent) - 3} more" if len(rec.sent) > 3 else ""
            msg += (f" Already sent, so not undone: {names}{more} (lighting / MIDI / OSC: "
                    "go back on the desk itself if needed).")
        return msg
