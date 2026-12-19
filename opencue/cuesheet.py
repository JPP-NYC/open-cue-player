"""Cue sheet export: the cue list as a spreadsheet (CSV) or a printable page (HTML).

Pure logic (no Qt), so it can be tested on its own. The window passes in how
long each file is (duration_of) and how to describe Network / MIDI cues.
"""

from __future__ import annotations

import csv
import html
import io
import os
import time

from opencue.model import Cue, Show, group_length, playlist_passes

COLUMNS = [("number", "#"), ("name", "Name"), ("type", "Type"), ("what", "File / target"),
           ("length", "Length"), ("fade_in", "Fade in"), ("fade_out", "Fade out"),
           ("level", "Level"), ("delay", "Delay"), ("then", "Then"), ("trigger", "Hotkey / MIDI"),
           ("notes", "Notes")]

THEN_TEXT = {"none": "", "follow": "↓ auto-follow", "continue": "⇊ with next"}
TYPE_TEXT = {"audio": "Audio", "video": "Video", "group": "Group", "stop": "Stop",
             "fade": "Fade", "network": "Network", "midi": "MIDI", "memo": "Memo",
             "wait": "Wait", "start": "Start", "devamp": "Devamp"}


def _len(t) -> str:
    if t is None:
        return ""
    t = max(0.0, float(t))
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}"


def _secs(t: float) -> str:
    return f"{t:g} s" if t else ""


def rows(show: Show, duration_of=lambda cue: None, describe=lambda cue: "") -> list[dict]:
    """One dict per cue, in list order (cues in a group follow it, with depth 1)."""
    out = []

    def one(c: Cue, depth: int):
        r = {"depth": depth, "number": c.number, "name": c.name,
             "type": TYPE_TEXT.get(c.kind, c.kind.capitalize()), "what": "", "length": "",
             "fade_in": "", "fade_out": "", "level": "", "delay": _secs(c.delay),
             "then": THEN_TEXT.get(c.then, "") if depth == 0 else "",
             "trigger": " ".join(x for x in (c.hotkey, c.midi_trigger) if x),
             "notes": c.notes.strip(), "armed": c.armed}
        if depth == 0 and c.goto.strip():
            r["then"] = (r["then"] + f" → {c.goto.strip()}").strip()
        if c.has_media:
            r["what"] = os.path.basename(c.path)
            r["length"] = _len(c.play_length(duration_of(c)))
            r["fade_in"], r["fade_out"] = _secs(c.fade_in), _secs(c.fade_out)
            r["level"] = f"{c.level_db:+.1f} dB" if c.level_db else "0 dB"
            if c.has_vamp:
                r["what"] += f"  (vamps {_len(c.vamp_from)}–{_len(c.vamp_to)})"
        elif c.is_group:
            passes = playlist_passes(c) if c.is_playlist else 1
            r["type"] = "Playlist" if c.is_playlist else "Group"
            r["what"] = f"{len(c.children)} cues" + (", loops" if passes is None else
                                                    f", ×{passes}" if passes > 1 else "")
            r["length"] = _len(group_length(c, duration_of))
            r["level"] = f"{c.level_db:+.1f} dB" if c.level_db else ""
        elif c.is_control:
            t = c.stop_target.strip()
            if c.kind == "stop":
                r["what"] = f"stops {t}" if t else "stops everything"
                r["fade_out"] = _secs(c.fade_out)
            elif c.kind == "fade":
                r["what"] = f"fades {t}" if t else ""
                r["fade_out"] = _secs(c.fade_out)
                r["level"] = "silent" if c.fade_level <= -60 else f"{c.fade_level:+.1f} dB"
            elif c.kind == "wait":
                r["length"] = _len(c.fade_out)
            elif c.kind == "start":
                r["what"] = f"starts {t}"
            elif c.kind == "devamp":
                r["what"] = f"devamps {t}" if t else "devamps all"
        elif c.is_send:
            r["what"] = describe(c)
        if not c.armed:
            r["type"] += " (disarmed)"
        out.append(r)
        for ch in c.children:
            one(ch, depth + 1)

    for c in show.cues:
        one(c, 0)
    return out


def to_csv(rs: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([label for _k, label in COLUMNS])
    for r in rs:
        w.writerow([("    " * r["depth"] + r[k]) if k == "name" else r[k] for k, _l in COLUMNS])
    return buf.getvalue()


def to_html(rs: list[dict], title: str) -> str:
    """A page to print (or save as PDF) from any web browser."""
    e = html.escape
    head = "".join(f"<th>{e(label)}</th>" for _k, label in COLUMNS)
    body = []
    for r in rs:
        cells = []
        for k, _l in COLUMNS:
            v = e(str(r[k]))
            if k == "notes":
                v = v.replace("\n", "<br>")
            cells.append(f"<td class='{k}'>{v}</td>")
        cls = " class='child'" if r["depth"] else ""
        body.append(f"<tr{cls}>{''.join(cells)}</tr>")
    when = time.strftime("%Y-%m-%d %H:%M")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{e(title)} cue sheet</title>
<style>
body {{ font-family: system-ui, -apple-system, "Segoe UI", sans-serif; font-size: 10pt; margin: 1.5em; }}
h1 {{ font-size: 15pt; margin: 0 0 .2em; }} .sub {{ color: #555; margin-bottom: 1em; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ border: 1px solid #999; padding: 3px 5px; vertical-align: top; text-align: left; }}
th {{ background: #e8e8e8; }} tr.child td.name {{ padding-left: 1.6em; }}
tr.child {{ color: #333; }} td.notes {{ max-width: 22em; }} td.number {{ font-weight: 700; }}
@media print {{ body {{ margin: 0; }} th {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }} }}
</style></head><body>
<h1>{e(title)}</h1><div class="sub">Cue sheet · {len(rs)} cues · {e(when)}</div>
<table><thead><tr>{head}</tr></thead><tbody>
{chr(10).join(body)}
</tbody></table></body></html>
"""
