"""Undo / Redo for the show.

Every edit leaves the show in a new state; the history keeps the states as
text snapshots (a show is small, so this is cheap and can't get out of step).
Quick bursts of changes, like dragging a waveform marker, are recorded as one
step by the caller (it commits after a short pause).
"""

from __future__ import annotations

import json

LIMIT = 300

FIELD_NAMES = {
    "name": "name", "number": "number", "level_db": "level", "fade_in": "fade in",
    "fade_out": "fade out", "start": "start", "end": "end", "output": "output",
    "screen": "screen", "delay": "delay", "then": "then", "then_wait": "wait after",
    "goto": "go to cue", "goto_wait": "go to: play / wait",
    "group_mode": "group / playlist", "loop": "loop forever", "loop_count": "loop ×",
    "shuffle": "shuffle", "stop_target": "target", "path": "file", "kind": "type",
    "notes": "notes", "fade_level": "fade level", "color": "color", "flagged": "flag",
    "params": "message", "hotkey": "hotkey", "midi_trigger": "MIDI trigger",
    "markers": "markers", "pin": "pin", "auto_level": "auto level",
    "fade_shape": "fade shape", "vamp_from": "vamp", "vamp_to": "vamp", "armed": "arm / disarm",
    "cart": "in cart", "row_id": "timeline row", "volume_points": "volume points",
}


def _flatten(text: str) -> tuple[dict, dict]:
    """id -> (cue dict without children, parent id, position), and the defaults."""
    data = json.loads(text)
    out = {}
    for i, c in enumerate(data.get("cues", [])):
        out[c["id"]] = ({k: v for k, v in c.items() if k != "children"}, None, i)
        for j, ch in enumerate(c.get("children", [])):
            out[ch["id"]] = ({k: v for k, v in ch.items() if k != "children"}, c["id"], j)
    return out, {"defaults": data.get("defaults", {}), "network": data.get("network", [])}


def _label(c: dict) -> str:
    kind = {"group": "group", "stop": "stop cue", "fade": "fade cue", "network": "network cue",
            "midi": "MIDI cue", "memo": "memo cue", "wait": "wait cue", "start": "start cue",
            "devamp": "devamp cue"}.get(c.get("kind"), "cue")
    if c.get("kind") == "group" and c.get("group_mode") == "playlist":
        kind = "playlist"
    n = (c.get("number") or "").strip()
    return f"{kind} {n}" if n else (f"{kind} “{c.get('name', '')}”" if c.get("name") else kind)


def describe(before: str, after: str) -> str:
    """A few words saying what changed between two snapshots, e.g. 'edit cue 3 (fade in)'."""
    a, da = _flatten(before)
    b, db = _flatten(after)
    added = [b[i][0] for i in b if i not in a]
    removed = [a[i][0] for i in a if i not in b]
    common = [i for i in a if i in b]
    moved_parent = [i for i in common if a[i][1] != b[i][1]]
    if any(c.get("kind") == "group" for c in added) and moved_parent:
        return "group cues"
    if any(c.get("kind") == "group" for c in removed) and moved_parent:
        return "ungroup"
    if moved_parent and not added and not removed:
        return f"move {_label(b[moved_parent[0]][0])}" if len(moved_parent) == 1 else "move cues"
    if added and not removed:
        return f"add {_label(added[0])}" if len(added) == 1 else f"add {len(added)} cues"
    if removed and not added:
        return f"delete {_label(removed[0])}" if len(removed) == 1 else f"delete {len(removed)} cues"
    changed = {}
    for i in common:
        diff = [k for k in set(a[i][0]) | set(b[i][0]) if a[i][0].get(k) != b[i][0].get(k)]
        if diff:
            changed[i] = diff
    if len(changed) == 1:
        (i, diff), = changed.items()
        names = sorted({FIELD_NAMES.get(k, k) for k in diff})
        return f"edit {_label(b[i][0])} ({', '.join(names[:3])})"
    if len(changed) > 1:
        fields = {FIELD_NAMES.get(k, k) for d in changed.values() for k in d}
        what = ", ".join(sorted(fields)[:2])
        return f"edit {len(changed)} cues ({what})"
    order_a = sorted(common, key=lambda i: (a[i][1] or "", a[i][2]))
    order_b = sorted(common, key=lambda i: (b[i][1] or "", b[i][2]))
    if order_a != order_b:
        return "move cue"
    if da.get("network") != db.get("network"):
        return "change network devices"
    auto_a = {k: da.get("defaults", {}).get(k) for k in ("auto_level", "auto_target")}
    auto_b = {k: db.get("defaults", {}).get(k) for k in ("auto_level", "auto_target")}
    if auto_a != auto_b:
        return "change Auto level"
    if da != db:
        return "change show defaults"
    if added or removed:
        return "change cues"
    return "change"


class History:
    def __init__(self):
        self.undo_stack: list[tuple[str, str]] = []    # (state before, what the step did)
        self.redo_stack: list[tuple[str, str]] = []    # (state after, what the step did)
        self.base: str | None = None                   # the current committed state

    def reset(self, snapshot: str) -> None:
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.base = snapshot

    def commit(self, snapshot: str) -> str | None:
        """Record the show's new state. Returns what changed, or None if nothing did."""
        if self.base is None:
            self.base = snapshot
            return None
        if snapshot == self.base:
            return None
        label = describe(self.base, snapshot)
        self.undo_stack.append((self.base, label))
        del self.undo_stack[:-LIMIT]
        self.redo_stack.clear()
        self.base = snapshot
        return label

    def can_undo(self) -> bool:
        return bool(self.undo_stack)

    def can_redo(self) -> bool:
        return bool(self.redo_stack)

    def undo_label(self) -> str:
        return self.undo_stack[-1][1] if self.undo_stack else ""

    def redo_label(self) -> str:
        return self.redo_stack[-1][1] if self.redo_stack else ""

    def undo(self) -> tuple[str, str]:
        state, label = self.undo_stack.pop()
        self.redo_stack.append((self.base, label))
        self.base = state
        return state, label

    def redo(self) -> tuple[str, str]:
        state, label = self.redo_stack.pop()
        self.undo_stack.append((self.base, label))
        self.base = state
        return state, label

    def remap_paths(self, mapping: dict) -> None:
        """Media copied into a show folder: point every saved state at the copies."""
        if not mapping:
            return

        def fix(text):
            data = json.loads(text)
            for c in data.get("cues", []):
                for x in [c] + c.get("children", []):
                    if x.get("path") in mapping:
                        x["path"] = mapping[x["path"]]
            return json.dumps(data, indent=2)
        self.undo_stack = [(fix(s), lbl) for s, lbl in self.undo_stack]
        self.redo_stack = [(fix(s), lbl) for s, lbl in self.redo_stack]
        if self.base is not None:
            self.base = fix(self.base)
