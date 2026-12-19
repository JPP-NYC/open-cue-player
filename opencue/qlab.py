"""Import QLab workspaces (.qlab3/.qlab4/.qlab5 and .qlab5backup).

A QLab workspace is an Apple "keyed archive": a binary property list whose
objects point at each other by number.  The cue lists are a second keyed
archive stored inside it.  We decode both with Python's plistlib, walk the
cues, and turn the ones Open Cue Player understands into its own cues:

    QLab                          Open Cue Player
    Audio cue / Video cue    ->   audio / video cue (start/end trims, level,
                                  pre-wait = Delay, continue mode = Then)
    Group (start all)        ->   group cue (each cue's pre-wait = its Delay)
    Group (other modes)      ->   its cues, one after another in the list
    Fade cue to silence      ->   Stop cue with that fade time
    Stop cue                 ->   Stop cue
    anything else            ->   left out, and listed in the import report

The workspace only stores where the media files were on the Mac, so the files
are looked up next to the workspace (QLab's usual "audio" / "video" folders)
and in any folder the user points at, by file name.
"""

from __future__ import annotations

import math
import os
import plistlib
from dataclasses import dataclass, field
from pathlib import Path

from opencue.model import Cue, Show, kind_for_path

SILENT = 0.001          # linear level at or below this counts as silence (-60 dB)


class QLabError(Exception):
    pass


# --------------------------------------------------------------------- decoding

def _unarchive(data: bytes):
    """Decode an NSKeyedArchiver plist into plain dicts / lists / values."""
    try:
        d = plistlib.loads(data)
    except Exception as exc:
        raise QLabError(f"This doesn't look like a QLab workspace ({exc}).") from exc
    if not isinstance(d, dict) or d.get("$archiver") != "NSKeyedArchiver":
        raise QLabError("This doesn't look like a QLab workspace.")
    objs = d["$objects"]
    cache: dict[int, object] = {}

    def res(x):
        if isinstance(x, plistlib.UID):
            i = x.data
            if i in cache:
                return cache[i]
            o = objs[i]
            if o == "$null":
                cache[i] = None
                return None
            if isinstance(o, dict) and "$class" in o:
                cls = objs[o["$class"].data].get("$classname", "")
                if cls in ("NSString", "NSMutableString"):
                    cache[i] = o.get("NS.string")
                    return cache[i]
                out: dict = {"$cls": cls}
                cache[i] = out
                if cls in ("NSArray", "NSMutableArray", "NSSet", "NSMutableSet", "NSOrderedSet"):
                    out["items"] = [res(v) for v in o.get("NS.objects", [])]
                elif cls in ("NSDictionary", "NSMutableDictionary"):
                    out["dict"] = {res(k): res(v) for k, v in
                                   zip(o.get("NS.keys", []), o.get("NS.objects", []))}
                elif cls in ("NSData", "NSMutableData"):
                    out["bytes"] = o.get("NS.data", b"")
                elif cls == "NSURL":
                    out["base"] = res(o.get("NS.base"))
                    out["relative"] = res(o.get("NS.relative"))
                else:
                    for k, v in o.items():
                        if k != "$class":
                            out[k] = res(v)
                return out
            cache[i] = o
            return o
        if isinstance(x, list):
            return [res(v) for v in x]
        return x

    return res(d["$top"]["root"])


def _items(v) -> list:
    return v.get("items", []) if isinstance(v, dict) else []


@dataclass
class Workspace:
    path: Path
    name: str
    version: str
    lists: list = field(default_factory=list)      # [(name, [raw cue dicts])]


def read_workspace(path: str) -> Workspace:
    p = Path(path)
    if p.is_dir():                                   # some QLab versions save a package folder
        inner = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in
                 (".qlab3", ".qlab4", ".qlab5", ".plist", ".qlab5backup")]
        if not inner:
            raise QLabError("No QLab workspace file found in that folder.")
        p = inner[0]
    root = _unarchive(p.read_bytes())
    top = root.get("dict", root) if isinstance(root, dict) else {}
    lists_raw = top.get("cueLists")
    if isinstance(lists_raw, dict) and "bytes" in lists_raw:
        lists_root = _unarchive(lists_raw["bytes"])
    else:
        lists_root = lists_raw
    if not isinstance(lists_root, dict):
        raise QLabError("Couldn't find any cue lists in this workspace.")
    if "cues" in lists_root:                         # the "root group of cue lists"
        cue_lists = _items(lists_root["cues"])
    else:
        cue_lists = _items(lists_root)
    lists = []
    for cl in cue_lists:
        if isinstance(cl, dict):
            lists.append((cl.get("name") or "Cue list", _items(cl.get("cues"))))
    if not lists:
        raise QLabError("This workspace has no cue lists.")
    return Workspace(path=p, name=str(top.get("workspaceName") or p.stem),
                     version=str(top.get("QLabShortVersionString") or "?"), lists=lists)


# ------------------------------------------------------------------- converting

def _db(level) -> float:
    try:
        level = float(level)
    except (TypeError, ValueError):
        return 0.0
    if level <= SILENT:
        return -60.0
    return max(-60.0, min(12.0, round(20 * math.log10(level), 1)))


def _main_level(cue: dict) -> float:
    """The cue's main volume (row 0, column 0 of its level matrix), in dB."""
    entries = (cue.get("levels") or {}).get("entries") or {}
    e = entries.get("dict", {}).get(0) if isinstance(entries, dict) else None
    if isinstance(e, dict):
        return _db(e.get("initialLevel", 1.0))
    return 0.0


def _fade_end_level(cue: dict):
    """Linear end level of a fade cue's main volume, or None if it doesn't fade volume."""
    fade = cue.get("fade") or {}
    entries = (fade.get("entries") or {}).get("dict", {}) if isinstance(fade, dict) else {}
    e = entries.get(0)
    if isinstance(e, dict) and e.get("live", True):
        try:
            return float(e.get("endValue"))
        except (TypeError, ValueError):
            return None
    return None


COLOR_MAP = {
    "red": "red", "crimson": "red", "maroon": "red", "berry": "red", "rose": "red",
    "orange": "orange", "peach": "orange", "brown": "orange", "copper": "orange",
    "yellow": "yellow", "gold": "yellow", "lemon": "yellow",
    "green": "green", "forest": "green", "olive": "green", "lime": "green", "mint": "green",
    "blue": "blue", "indigo": "blue", "midnight": "blue", "sky": "blue", "navy": "blue", "teal": "blue",
    "purple": "purple", "grape": "purple", "lilac": "purple", "pink": "purple", "magenta": "purple",
}


def _color(name) -> str:
    return COLOR_MAP.get(str(name or "").strip().lower(), "")


def _file_refs(cue: dict) -> list[str]:
    """Every way the workspace remembers the cue's file, best guess first."""
    refs = []
    if cue.get("relativePath"):
        refs.append(str(cue["relativePath"]))       # QLab 4: relative to the workspace
    ft = cue.get("fileTarget")
    if isinstance(ft, dict):
        for k in ("relativePath", "lastKnownPath", "path"):
            if ft.get(k):
                refs.append(str(ft[k]))
    return refs


class MediaFinder:
    """Finds media files by relative path, then by name, in a few folders."""

    def __init__(self, workspace_dir: Path, extra_dirs: list[Path]):
        self.workspace_dir = workspace_dir
        self.dirs = [workspace_dir] + [d for d in extra_dirs if d]
        self._index: dict[str, str] | None = None

    def _build_index(self):
        self._index = {}
        for d in self.dirs:
            base_depth = len(Path(d).parts)
            for root, dirs, files in os.walk(d):
                if len(Path(root).parts) - base_depth >= 4:
                    dirs[:] = []
                dirs[:] = [x for x in dirs if not x.startswith(".")]
                for f in files:
                    self._index.setdefault(f.lower(), os.path.join(root, f))

    def find(self, refs: list[str]) -> str | None:
        for r in refs:
            cand = Path(r) if os.path.isabs(r) else self.workspace_dir / r
            if cand.is_file():
                return str(cand.resolve())
        if self._index is None:
            self._build_index()
        for r in refs:
            name = r.replace("\\", "/").rsplit("/", 1)[-1].lower()
            if name in self._index:
                return self._index[name]
        return None


KIND_NAMES = {
    "MemoCue": "memo", "WaitCue": "wait", "MIDICue": "MIDI", "MIDIFileCue": "MIDI file",
    "OSCCue": "network (OSC)", "NetworkCue": "network", "ScriptCue": "script",
    "LightCue": "light", "CameraCue": "camera", "MicCue": "mic", "TimecodeCue": "timecode",
    "GotoCue": "go-to", "StartCue": "start", "TargetCue": "target", "LoadCue": "load",
    "ArmCue": "arm", "DisarmCue": "disarm", "ResetCue": "reset", "DevampCue": "devamp",
    "PauseCue": "pause", "TextCue": "text", "TitlesCue": "titles",
}


@dataclass
class ImportResult:
    show: Show
    report: list[str]
    missing: list[str]                 # cue labels whose media file wasn't found
    workspace: Workspace
    imported: int = 0


def convert(ws: Workspace, list_index: int = 0, media_dirs: list[str] | None = None) -> ImportResult:
    name, raw = ws.lists[list_index]
    finder = MediaFinder(ws.path.parent, [Path(d) for d in (media_dirs or [])])
    report: list[str] = []
    missing: list[str] = []

    # QLab cues point at each other by unique ID; we use cue numbers.
    id_to_number: dict[str, str] = {}

    def index(cues):
        for c in cues:
            if isinstance(c, dict):
                if c.get("uniqueID"):
                    id_to_number[c["uniqueID"]] = str(c.get("number") or "")
                index(_items(c.get("cues")))
    index(raw)

    def label(c) -> str:
        n = str(c.get("number") or "").strip()
        nm = str(c.get("name") or "").strip()
        return f"cue {n}" + (f" “{nm}”" if nm else "") if n else (f"“{nm}”" if nm else "an unnumbered cue")

    def common(cue: Cue, c: dict):
        cue.number = str(c.get("number") or "")
        cue.delay = max(0.0, float(c.get("preWait") or 0.0))
        notes = c.get("notes")
        if isinstance(notes, dict):
            notes = notes.get("NSString") or notes.get("NS.string") or ""
        cue.notes = str(notes or "").strip()
        cue.color = _color(c.get("colorName"))
        cue.flagged = bool(c.get("flagged"))
        mode = int(c.get("continueMode") or 0)
        cue.then = {1: "continue", 2: "follow"}.get(mode, "none")
        if c.get("armed") is False:
            cue.armed = False
            report.append(f"{label(c)} was disarmed in QLab: it's imported disarmed too "
                          "(right-click it ▸ Arm).")

    def media_cue(c: dict, cls: str):
        refs = _file_refs(c)
        found = finder.find(refs)
        path = found or (str(ws.path.parent / refs[0]) if refs else "")
        kind = kind_for_path(path) or ("video" if cls == "VideoCue" else "audio")
        stem = Path(path).stem if path else ""
        name = str(c.get("name") or "").strip()
        if path and name == Path(path).name:          # QLab's default name is the file name
            name = stem
        cue = Cue(kind=kind, path=path, name=name or stem)
        common(cue, c)
        cue.level_db = _main_level(c)
        cue.start = max(0.0, float(c.get("startTime") or 0.0))
        end = c.get("endTime")
        cue.end = float(end) if end not in (None, 0, 0.0) else None
        if c.get("infiniteLoop"):
            cue.then, cue.goto = "follow", cue.number
            report.append(f"{label(c)} loops forever in QLab: imported as ↓ onto itself "
                          "(it repeats until stopped).")
        elif int(c.get("playCount") or 1) > 1:
            report.append(f"{label(c)} plays {int(c['playCount'])} times in QLab; "
                          "here it plays once.")
        if not found:
            missing.append(label(c))
        return cue

    def convert_list(cues) -> list[Cue]:
        out: list[Cue] = []
        for c in cues:
            if not isinstance(c, dict):
                continue
            cls = c.get("$cls", "")
            if cls in ("AudioCue", "VideoCue"):
                out.append(media_cue(c, cls))
            elif cls == "GroupCue":
                kids = convert_list(_items(c.get("cues")))
                mode = int(c.get("groupMode") or 0)
                if mode == 3:                          # start all children together
                    g = Cue(kind="group", name=str(c.get("name") or "Group"))
                    common(g, c)
                    bad = [k for k in kids if not k.has_media]
                    for k in bad:
                        report.append(f"Group {g.number}: its {k.kind} cue {k.number} was moved "
                                      "out of the group (groups only hold audio and video here).")
                    g.children = [k for k in kids if k.has_media]
                    for k in g.children:
                        k.then, k.goto = "none", ""
                    out.append(g)
                    out.extend(bad)
                else:
                    report.append(f"Group {label(c)} plays its cues one after another in QLab; "
                                  "its cues are listed in order instead of as a group.")
                    out.extend(kids)
            elif cls == "FadeCue":
                end = _fade_end_level(c)
                target = id_to_number.get(c.get("cueTargetUniqueID") or "", "")
                dur = float(c.get("duration") or 0.0)
                stops = c.get("stopTargetWhenDone") or (c.get("fade") or {}).get("stopTargetWhenDone")
                if (end is not None and end <= SILENT) or stops:
                    cue = Cue(kind="stop", fade_out=dur,
                              name=str(c.get("name") or "").strip() or
                              (f"Fade out cue {target}" if target else "Fade out"))
                    common(cue, c)
                    cue.stop_target = target
                    out.append(cue)
                    report.append(f"{label(c)} (fade to silence over {dur:g} s) became a Stop cue "
                                  f"with a {dur:g} s fade.")
                elif end is not None:
                    cue = Cue(kind="fade", fade_out=dur, fade_level=_db(end), stop_target=target)
                    common(cue, c)
                    nm = str(c.get("name") or "").strip()
                    lvl = f"{_db(end):g} dB"
                    cue.name = nm or (f"Fade cue {target} to {lvl}" if target else "Fade cue")
                    out.append(cue)
                else:
                    report.append(f"Left out {label(c)}: it fades something other than the volume "
                                  "(e.g. video size or opacity), which isn't supported yet.")
            elif cls == "StopCue":
                target = id_to_number.get(c.get("cueTargetUniqueID") or "", "")
                cue = Cue(kind="stop", fade_out=0.0,
                          name=str(c.get("name") or "").strip() or
                          (f"Stop cue {target}" if target else "Stop all"))
                common(cue, c)
                cue.stop_target = target
                out.append(cue)
            elif cls in ("MemoCue", "WaitCue", "StartCue", "DevampCue"):
                kind = cls[:-3].lower()
                target = id_to_number.get(c.get("cueTargetUniqueID") or "", "")
                cue = Cue(kind=kind, stop_target=target if kind in ("start", "devamp") else "")
                if kind == "wait":
                    cue.fade_out = max(0.0, float(c.get("duration") or 0.0))
                common(cue, c)
                nm = str(c.get("name") or "").strip()
                cue.name = nm or {"memo": "Memo", "wait": f"Wait {cue.fade_out:g} s",
                                  "start": f"Start cue {target}" if target else "Start cue",
                                  "devamp": f"Devamp cue {target}" if target
                                  else "Devamp all"}[kind]
                if kind in ("start", "devamp") and not target:
                    report.append(f"{label(c)}: its target cue wasn't found; set it in the "
                                  "cue panel.")
                out.append(cue)
            else:
                what = KIND_NAMES.get(cls, cls.replace("Cue", "").lower() or "unknown")
                report.append(f"Left out {label(c)}: {what} cues aren't supported yet.")
        return out

    cues = convert_list(raw)

    # QLab "auto-continue" uses the post-wait as the gap before the next cue starts.
    def post_waits(cues_raw, converted):
        by_num = {c.number: c for c in converted if c.number}
        for idx, c in enumerate(cues_raw):
            if not isinstance(c, dict):
                continue
            pw = float(c.get("postWait") or 0.0)
            if pw > 0 and int(c.get("continueMode") or 0) == 1:
                me = by_num.get(str(c.get("number") or ""))
                if me is not None and me in converted:
                    j = converted.index(me)
                    if j + 1 < len(converted):
                        nxt = converted[j + 1]
                        nxt.delay += pw
                        report.append(f"{label(c)} auto-continues after {pw:g} s: those {pw:g} s "
                                      f"were added to the Delay of cue {nxt.number}.")
    post_waits(raw, cues)

    show = Show(cues=cues)
    imported = sum(1 for _ in show.all_cues())
    if len(ws.lists) > 1:
        others = ", ".join(n for i, (n, _) in enumerate(ws.lists) if i != list_index)
        report.append(f"Imported the cue list “{name}”. Other cue lists not imported: {others}.")
    return ImportResult(show=show, report=report, missing=missing, workspace=ws, imported=imported)
