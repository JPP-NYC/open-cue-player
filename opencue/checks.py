"""Check Show: find the problems in a cue list before the audience does.

Pure logic (no Qt), so it can be tested on its own. The window passes in what
it knows about the machine: how long each file is, which files failed to
load, how many outputs and screens there are.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from opencue import midi, showcontrol
from opencue.model import Cue, Show, parse_output

STILL_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff")


@dataclass
class Problem:
    cue_id: str
    number: str
    name: str
    text: str
    severity: str = "error"        # "error": will go wrong in the show; "warning": check it

    @property
    def where(self) -> str:
        return f"{self.number}  {self.name}".strip() or "(no number)"


def check_show(show: Show, duration_of=lambda cue: None, *, errors: dict | None = None,
               channels: int | None = None, screen_count: int | None = None,
               windowed: bool = False, video_ok: bool = True,
               midi_out: bool | None = None) -> list[Problem]:
    """Every problem found, in cue-list order.

    duration_of(cue) -> seconds or None (not known yet)
    errors: file path -> why it can't be read
    channels: outputs set up for the show (None = don't check outputs)
    screen_count: screens connected (None = don't check screens)
    midi_out: a MIDI output is chosen in Settings (None = don't check)
    """
    errors = errors or {}
    out: list[Problem] = []

    def add(cue: Cue, text: str, severity: str = "error"):
        out.append(Problem(cue.id, cue.number, cue.name, text, severity))

    # duplicate numbers: Go to cue / Stop / Fade use the first one
    seen: dict[str, list[Cue]] = {}
    for c in show.all_cues():
        n = c.number.strip().lower()
        if n:
            seen.setdefault(n, []).append(c)
    dup_reported: set[str] = set()
    hotkeys: dict[str, Cue] = {}
    midi_trigs: dict[str, Cue] = {}

    top_ids = [c.id for c in show.cues]
    for c in show.all_cues():
        n = c.number.strip().lower()
        if n and len(seen[n]) > 1 and n not in dup_reported:
            dup_reported.add(n)
            add(c, f"Cue number {c.number} is used by {len(seen[n])} cues. "
                   "Go to cue, Stop and Fade cues will use the first one.", "warning")

        if c.hotkey:
            if c.hotkey in hotkeys:
                add(c, f"Hotkey {c.hotkey} is also cue {hotkeys[c.hotkey].number}'s: "
                       "only that one fires.", "warning")
            else:
                hotkeys[c.hotkey] = c
        if c.midi_trigger:
            if c.midi_trigger in midi_trigs:
                add(c, f"MIDI trigger {midi.describe_trigger(c.midi_trigger)} is also cue "
                       f"{midi_trigs[c.midi_trigger].number}'s: only that one fires.", "warning")
            else:
                midi_trigs[c.midi_trigger] = c

        if c.has_media:
            _check_media(c, add, duration_of, errors, channels, screen_count, windowed, video_ok)
        elif c.kind == "network":
            dev = showcontrol.find_device(show, c.params.get("device", ""))
            if dev is None:
                add(c, "Network cue with no device: add one in Show ▸ Network Devices and "
                       "choose it in the cue panel.")
            elif not dev.get("host"):
                add(c, f"Network device {dev['name']} has no IP address (Show ▸ Network Devices).")
            else:
                try:
                    showcontrol.build_network(dev, c.params)
                except ValueError as e:
                    add(c, f"Network cue: {e}.")
        elif c.kind == "midi":
            try:
                showcontrol.build_midi(c.params)
                if midi_out is False:
                    add(c, "MIDI cue, but no MIDI output is chosen (File ▸ Settings ▸ Show control).")
            except ValueError as e:
                add(c, f"MIDI cue: {e}.")
        elif c.is_group:
            what = "playlist" if c.is_playlist else "group"
            if not c.children:
                add(c, f"Empty {what}: GO does nothing here.", "warning")
            elif c.is_playlist and c.loop and c.then == "follow":
                add(c, "This playlist loops forever, so it never ends: its ↓ will never start "
                       "the next cue. Use Loop × instead, or a Stop cue.", "warning")
        elif c.is_stop:
            t = c.stop_target.strip()
            if t:
                target = show.find_number(t)
                if target is None:
                    add(c, f"Stops cue {t}, but there is no cue {t}.")
                elif target.is_control:
                    add(c, f"Stops cue {t}, which is a {target.kind.capitalize()} cue "
                           "(it plays nothing to stop).", "warning")
        elif c.kind == "start":
            t = c.stop_target.strip()
            target = show.find_number(t) if t else None
            if not t:
                add(c, "Start cue with no cue to start: type the cue number in its panel.")
            elif target is None:
                add(c, f"Starts cue {t}, but there is no cue {t}.")
            elif target is c:
                add(c, "This Start cue starts itself.")
        elif c.kind == "devamp":
            t = c.stop_target.strip()
            target = show.find_number(t) if t else None
            if t and target is None:
                add(c, f"Devamps cue {t}, but there is no cue {t}.")
            elif target is not None and not (target.has_vamp or (
                    target.is_group and any(ch.has_vamp for ch in target.children))):
                add(c, f"Devamps cue {t}, which has no vamp (set one in its panel).", "warning")
        elif c.kind == "wait" and c.fade_out <= 0:
            add(c, "Wait cue with no wait time: it does nothing.", "warning")
        elif c.is_fade:
            t = c.stop_target.strip()
            target = show.find_number(t) if t else None
            if not t:
                add(c, "Fade cue with no cue to fade: type the cue number in its panel.")
            elif target is None:
                add(c, f"Fades cue {t}, but there is no cue {t}.")
            elif not (target.has_media or target.is_group):
                add(c, f"Fades cue {t}, which is a {target.kind.capitalize()} cue "
                       "(it has no level to fade).")

        if not c.armed:
            add(c, "Disarmed: GO and triggers pass over this cue (right-click it ▸ Arm).",
                "warning")

        if c.id in top_ids:                           # Then / Go to: main-list cues only
            goto = c.goto.strip()
            if goto and show.find_number(goto) is None:
                add(c, f"Go to cue {goto}: there is no cue {goto}. "
                       "The show will just carry on with the next cue.", "warning")
            if c.then in ("follow", "continue") and not goto and c.id == top_ids[-1]:
                what = "↓" if c.then == "follow" else "⇊"
                add(c, f"{what} on the last cue: there is no next cue to start.", "warning")
    return out


def _check_media(c: Cue, add, duration_of, errors, channels, screen_count, windowed, video_ok):
    if not c.path or not os.path.exists(c.path):
        add(c, f"File missing: {os.path.basename(c.path) or '(none)'}. "
               "Use File ▸ Find Missing Media, or Replace file in the cue panel.")
        return
    if c.path in errors:
        add(c, f"Can't read the file: {errors[c.path]}")
        return
    if c.kind == "video" and not video_ok:
        add(c, "Video can't play on this computer: the video library (libmpv) isn't installed.")
    if c.kind == "audio" and channels:
        outs = parse_output(c.output)
        if max(outs) >= channels:
            add(c, f"Plays on output {c.output}, but only {channels} outputs are set up "
                   "(File ▸ Settings ▸ Outputs to use).")
    if c.kind == "video" and screen_count is not None and not windowed:
        if c.screen >= screen_count:
            add(c, f"Plays on screen {c.screen + 1}, but only {screen_count} "
                   f"screen{'s are' if screen_count != 1 else ' is'} connected: "
                   "it will play in a window.", "warning")
    if c.path.lower().endswith(STILL_EXTS):
        return
    dur = duration_of(c)
    if dur is None:
        return
    if c.start >= dur - 0.01:
        add(c, f"Starts at {c.start:g} s, but the file is only {dur:.2f} s long.")
        return
    length = c.play_length(dur)
    if length is not None and length < 0.05:
        add(c, "Trimmed to nothing: the end marker is on the start marker.")
        return
    if length is not None and c.fade_in + c.fade_out > length + 0.01:
        add(c, f"Fade in + fade out ({c.fade_in + c.fade_out:g} s) are longer than "
               f"the cue ({length:.2f} s).", "warning")
    if c.has_vamp:
        end = c.effective_end(dur)
        if c.vamp_to <= c.start or (end is not None and c.vamp_from >= end):
            add(c, "Its vamp loop is outside the trimmed part of the file: it won't vamp.",
                "warning")
        elif end is not None and c.fade_out and c.vamp_to > end - c.fade_out:
            add(c, "Its vamp loop reaches into the fade out: it fades down on every pass.",
                "warning")
