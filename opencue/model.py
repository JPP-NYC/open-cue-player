"""Cues and shows: the data that gets saved to disk.

A show lives in its own folder:

    My Show/
        My Show.ocshow      <- the cue list (JSON, human readable)
        media/              <- copies of every audio/video file the show uses

Keeping copies inside the folder means the whole show can be moved to
another computer (USB stick, backup drive) and still open intact.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path

SHOW_EXT = ".ocshow"
FORMAT_VERSION = 1

AUDIO_EXTS = {".wav", ".wave", ".aif", ".aiff", ".aifc", ".flac", ".mp3",
              ".ogg", ".oga", ".opus", ".m4a", ".aac", ".wma", ".caf"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".mpg",
              ".mpeg", ".wmv", ".mts", ".m2ts", ".ts", ".png", ".jpg",
              ".jpeg", ".gif", ".bmp", ".tif", ".tiff"}


CONTROL_KINDS = ("stop", "fade", "memo", "wait", "start", "devamp")
MIN_VAMP = 0.05                    # seconds: a shorter vamp loop is ignored

# shape of an audio cue's fade in / out: value saved -> label
FADE_SHAPES = {
    "smooth": "Smooth",            # squared: the long-standing default
    "linear": "Linear",
    "scurve": "S-curve",
    "equal": "Equal power",        # for crossfades: the sum stays as loud
}


def new_row_id() -> str:
    """A fresh key for a shared row in a group's timeline (Cue.row_id)."""
    return uuid.uuid4().hex[:8]


CLASH_SLACK = 0.002                # s: overlaps this small don't count (times are kept in ms)


def join_row(cues: list, child) -> list:
    """The cues of a group in their new list order, now that `child` (one of them)
    has the row_id of the row it joins: next to its row-mates, and the whole row in
    time order. Cues with the same number keep their order in the list, because
    Stop, Fade, Go to… use the first one; where that and the time order can't both
    be had, the number wins. Otherwise the other cues stay in the order they were."""
    was = {c.id: k for k, c in enumerate(cues)}

    def twins(a, b) -> bool:
        n = a.number.strip().lower()
        return bool(n) and n == b.number.strip().lower()

    row = sorted((c for c in cues if c.row_id == child.row_id), key=lambda c: (c.delay, c is child))
    for c in list(row):                                   # twins on the row itself
        places = [k for k, o in enumerate(row) if twins(o, c)]
        for k, o in zip(places, sorted((row[k] for k in places), key=lambda o: was[o.id])):
            row[k] = o
    left = [c for c in cues if c is not child]
    places = [k for k, c in enumerate(left) if c.row_id == child.row_id]
    k = next(k for k, c in enumerate(row) if c is child)
    left.insert(places[k] if k < len(places) else places[-1] + 1, child)
    places = [k for k, c in enumerate(left) if c.row_id == child.row_id]
    for k, c in zip(places, row):
        left[k] = c
    # Twins on different rows: a cue waits for the twin that was above it, and for
    # those before it on its own row. (With no twins this changes nothing.)
    out = []
    while left:
        free = [c for c in left if not any(twins(o, c) and was[o.id] < was[c.id] for o in left)]
        pick = next((c for c in free if not (c.row_id and any(
            o.row_id == c.row_id for o in left[:left.index(c)]))), free[0])
        left.remove(pick)
        out.append(pick)
    return out


def spans_clash(a0: float, a1: float, b0: float, b1: float) -> bool:
    """Do two stretches of time [a0, a1] and [b0, b1] overlap? Touching ends don't.
    A moment (a0 == a1) clashes with a clip it falls inside of, and with the same moment."""
    if a0 == a1 and b0 == b1:
        return abs(a0 - b0) < CLASH_SLACK
    return a0 < b1 - CLASH_SLACK and b0 < a1 - CLASH_SLACK


def parse_time(text: str) -> float | None:
    """'83', '1:23', '1:23.5' or '1:02:03' -> seconds. None if it isn't a time."""
    t = str(text).strip()
    if not t:
        return None
    try:
        parts = [float(p) for p in t.split(":")]
    except ValueError:
        return None
    if len(parts) > 3 or any(p < 0 for p in parts):
        return None
    secs = 0.0
    for p in parts:
        secs = secs * 60 + p
    return secs


def kind_for_path(path: str) -> str | None:
    ext = Path(path).suffix.lower()
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in VIDEO_EXTS:
        return "video"
    return None


@dataclass
class Cue:
    kind: str                      # "audio", "video", "group", "stop", "fade", "network", "midi",
                                   # "memo", "wait", "start", "devamp"
    path: str = ""                 # absolute path while the app is running (not for groups)
    number: str = ""
    name: str = ""
    level_db: float = 0.0          # cue volume, 0 dB = file as recorded (group: added to its cues)
    fade_in: float = 0.0           # seconds
    fade_out: float = 0.0          # seconds, applied before the end point
    start: float = 0.0             # trim: where playback begins (seconds)
    end: float | None = None       # trim: where playback ends (None = end of file)
    output: str = "1+2"            # audio: "1+2" (stereo pair) or "5" (one output)
    screen: int = 1                # video: screen number, 0 = first screen
    delay: float = 0.0             # blank time between GO and the cue starting (seconds)
    then: str = "none"             # after this cue: "none", "follow" (start next when done),
                                   # "continue" (start next at the same time)
    then_wait: float = 0.0         # follow: blank time after the end before the next starts
    goto: str = ""                 # cue number the show goes to after this one ("" = next in list)
    goto_wait: bool = False        # ↓ with a Go to cue #: when it ends, stand by on that cue
                                   # (wait for GO) instead of playing it
    stop_target: str = ""          # stop / fade / start / devamp cue: the cue number it acts on
                                   # ("" = everything: stop and devamp only)
    fade_level: float = -20.0      # fade cue: level the target goes to (dB, -60 = silent)
    color: str = ""                # row color: "", "red", "orange", "yellow", "green", "blue", "purple"
    flagged: bool = False          # marked to come back to
    notes: str = ""
    group_mode: str = "all"        # group: "all" (start together) or "playlist" (one after another)
    loop: bool = False             # playlist: loop forever (start again from the top each time)
    loop_count: int = 1            # playlist: how many times the whole list plays (1 = once)
    shuffle: bool = False          # playlist: play the tracks in a random order
    params: dict = field(default_factory=dict)   # network / MIDI cue: what it sends
    hotkey: str = ""               # a key that fires this cue, e.g. "F5" or "Shift+A"
    midi_trigger: str = ""         # a MIDI message that fires it, e.g. "note:1:60"
    markers: list = field(default_factory=list)  # audio / video: spots in the file,
                                   # [{"t": seconds in the file, "name": ""}], in time order
    pin: bool = False              # while it plays, the strip at the top stays on this cue
    auto_level: bool = True        # audio: follow the show's Auto level (False = as recorded)
    fade_shape: str = "smooth"     # audio: shape of the fade in / out, see FADE_SHAPES
    vamp_from: float | None = None  # audio: loop from here (seconds in the file) ...
    vamp_to: float | None = None   # ... back from here, until a Devamp cue (None = no vamp)
    fade_others: bool = False      # audio: when it starts, other audio already playing fades
                                   # out and stops (off for sound effects that play over music;
                                   # new audio cues get it from Settings, old shows stay off)
    fade_others_time: float = 3.0  # ... over this many seconds
    armed: bool = True             # False: GO and triggers pass over it (it plays nothing)
    cart: bool = False             # shown as a button in the Cart window
    volume_points: list = field(default_factory=list)   # audio: the volume line between the
                                   # fades, [{"t": seconds in the file, "db": level}] in time
                                   # order; 0 dB = the cue's own level, -60 = silent. Straight
                                   # lines between points; before the first and after the last
                                   # the level holds. [] = the cue's level all the way.
    row_id: str = ""               # cue in a group whose cues start together: cues with the
                                   # same row_id share one row of the group's timeline, one
                                   # after the other ("" = a row of its own). Changes nothing
                                   # in how the group plays.
    children: list = field(default_factory=list)   # group: the cues inside it
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def is_group(self) -> bool:
        return self.kind == "group"

    @property
    def is_playlist(self) -> bool:
        """A group whose cues play one after another (each one's delay = gap before it)."""
        return self.kind == "group" and self.group_mode == "playlist"

    @property
    def is_stop(self) -> bool:
        return self.kind == "stop"

    @property
    def is_fade(self) -> bool:
        return self.kind == "fade"

    @property
    def is_control(self) -> bool:
        """Stop, Fade, Memo, Wait, Start and Devamp cues: they act on other cues
        (or just take time) instead of playing a file."""
        return self.kind in CONTROL_KINDS

    @property
    def has_vamp(self) -> bool:
        """An audio cue with a loop between two points that plays until a Devamp."""
        return (self.kind == "audio" and self.vamp_from is not None and self.vamp_to is not None
                and self.vamp_to - self.vamp_from >= MIN_VAMP)

    @property
    def is_send(self) -> bool:
        """Network (OSC) and MIDI cues: they send a message to another device."""
        return self.kind in ("network", "midi")

    @property
    def has_media(self) -> bool:
        return self.kind in ("audio", "video")

    def effective_end(self, duration: float | None) -> float | None:
        if self.end is not None:
            return self.end if duration is None else min(self.end, duration)
        return duration

    def play_length(self, duration: float | None) -> float | None:
        end = self.effective_end(duration)
        if end is None:
            return None
        return max(0.0, end - self.start)

    def volume_line(self) -> list[tuple[float, float]]:
        """The volume points as the engine takes them: [(seconds in the file, gain)]."""
        if self.kind != "audio":
            return []
        return [(float(p["t"]), volume_gain(float(p["db"]))) for p in self.volume_points]

    def marker_times(self) -> list[float]:
        """The markers' times in the file, earliest first (bad entries left out)."""
        out = []
        for m in self.markers:
            try:
                out.append(float(m["t"]))
            except (KeyError, TypeError, ValueError):
                pass
        return sorted(out)


def clean_markers(markers) -> list[dict]:
    """Markers as saved: {"t", "name"} dicts in time order, times rounded to the ms."""
    out = []
    for m in markers or []:
        try:
            t = round(max(0.0, float(m["t"])), 3)
        except (KeyError, TypeError, ValueError):
            continue
        out.append({"t": t, "name": str(m.get("name", "") or "")})
    out.sort(key=lambda m: m["t"])
    return out


VOLUME_FLOOR = -60.0               # dB: a volume point this low is silent


def clean_volume_points(points) -> list[dict]:
    """Volume points as saved: {"t", "db"} in time order, times to the ms, levels to
    0.1 dB between -60 (silent) and 0 (the cue's level). Two points at the same
    time: the later one in the list wins."""
    by_t: dict[float, float] = {}
    for p in points or []:
        try:
            t = round(max(0.0, float(p["t"])), 3)
            db = round(min(0.0, max(VOLUME_FLOOR, float(p["db"]))), 1)
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(t) and math.isfinite(db):
            by_t[t] = db
    return [{"t": t, "db": by_t[t]} for t in sorted(by_t)]


def volume_gain(db: float) -> float:
    """A volume point's level as a gain: 0 dB = 1, -60 dB or lower = silent."""
    return 0.0 if db <= VOLUME_FLOOR else 10.0 ** (db / 20.0)


def gain_db(gain: float) -> float:
    """The other way: a gain (0..1) as a volume point's level, rounded to 0.1 dB."""
    if gain <= 0.001:
        return VOLUME_FLOOR
    return round(min(0.0, max(VOLUME_FLOOR, 20.0 * math.log10(gain))), 1)


def volume_at(points: list[dict], t: float) -> float:
    """The volume line's gain at `t` seconds in the file: straight (in gain) between
    points, held before the first and after the last; 1.0 with no points.
    The engine does the same with numpy (np.interp)."""
    if not points:
        return 1.0
    if t <= points[0]["t"]:
        return volume_gain(points[0]["db"])
    if t >= points[-1]["t"]:
        return volume_gain(points[-1]["db"])
    for a, b in zip(points, points[1:]):
        if a["t"] <= t <= b["t"]:
            ga, gb = volume_gain(a["db"]), volume_gain(b["db"])
            span = b["t"] - a["t"]
            return ga if span <= 0 else ga + (gb - ga) * (t - a["t"]) / span
    return 1.0


def playlist_passes(group: Cue) -> int | None:
    """How many times a playlist plays its list: None = forever."""
    return None if group.loop else max(1, int(group.loop_count or 1))


def group_length(group: Cue, duration_of) -> float | None:
    """How long a group runs: the latest end among its cues (delay + length).
    Cues of unknown length (still images) are left out.
    A playlist runs its cues one after another: the sum of gaps + lengths (one pass),
    or None while a length is unknown."""
    if group.is_playlist:
        total = 0.0
        for ch in group.children:
            length = ch.play_length(duration_of(ch)) if ch.has_media else 0.0
            if length is None:
                return None
            total += ch.delay + length
        return total
    ends = []
    for ch in group.children:
        if not ch.has_media:
            continue
        length = ch.play_length(duration_of(ch))
        if length is not None:
            ends.append(ch.delay + length)
    if ends:
        return max(ends)
    return 0.0 if not group.children else None


def parse_output(text: str) -> tuple[int, ...]:
    """'1+2' -> (0, 1);  '5' -> (4,).  Bad text -> (0, 1)."""
    try:
        outs = tuple(int(p) - 1 for p in str(text).split("+"))
        if 1 <= len(outs) <= 2 and all(o >= 0 for o in outs):
            return outs
    except ValueError:
        pass
    return (0, 1)


def output_choices(channels: int) -> list[tuple[str, str]]:
    """(label, value) for the output picker: stereo pairs first, then single outputs."""
    pairs = [(f"Outs {i}+{i + 1}", f"{i}+{i + 1}") for i in range(1, channels, 2)]
    singles = [(f"Out {i} only", f"{i}") for i in range(1, channels + 1)]
    return pairs + singles


def output_label(value: str) -> str:
    outs = parse_output(value)
    return f"{outs[0] + 1}+{outs[1] + 1}" if len(outs) == 2 else f"{outs[0] + 1}"


@dataclass
class Show:
    cues: list[Cue] = field(default_factory=list)
    file: str | None = None        # path to the .ocshow file (None = never saved)
    default_output: str = "1+2"    # given to new audio cues
    default_screen: int | None = None  # given to new video cues (None = not chosen yet)
    network: list = field(default_factory=list)   # devices for Network cues:
                                                  # {"name", "type", "host", "port"}
    auto_level: bool = False       # Auto level: audio cues play at the same loudness
    auto_target: float = 0.0       # ... this many dB from the reference (0, -3, -6...)

    @property
    def folder(self) -> Path | None:
        return Path(self.file).parent if self.file else None

    @property
    def media_dir(self) -> Path | None:
        return self.folder / "media" if self.folder else None

    @property
    def name(self) -> str:
        return Path(self.file).stem if self.file else "Untitled show"

    def next_number(self) -> str:
        best = 0.0
        for c in self.cues:
            try:
                best = max(best, float(c.number))
            except ValueError:
                pass
        n = int(best) + 1
        return str(n)

    def all_cues(self):
        """Every cue, including the cues inside groups (groups included)."""
        for c in self.cues:
            yield c
            if c.is_group:
                yield from c.children

    def media_cues(self):
        """Every cue that plays a file (no groups, no stop cues)."""
        return (c for c in self.all_cues() if c.has_media)

    def find(self, cue_id: str) -> Cue | None:
        for c in self.all_cues():
            if c.id == cue_id:
                return c
        return None

    def find_number(self, text: str) -> Cue | None:
        """A cue by its number: the main list first, then inside groups."""
        t = str(text).strip().lower()
        if not t:
            return None
        for c in self.cues:
            if c.number.strip().lower() == t:
                return c
        for c in self.all_cues():
            if c.number.strip().lower() == t:
                return c
        return None

    def parent_of(self, cue_id: str) -> Cue | None:
        """The group a cue is in, or None if it's in the main list."""
        for c in self.cues:
            if c.is_group and any(ch.id == cue_id for ch in c.children):
                return c
        return None

    def container_of(self, cue_id: str) -> list:
        """The list holding this cue: show.cues or a group's children."""
        g = self.parent_of(cue_id)
        return g.children if g is not None else self.cues

    # ------------------------------------------------------------------ media

    def import_media(self, src: str) -> str:
        """Copy a media file into the show's media folder (if the show has
        been saved) and return the path the cue should use."""
        media = self.media_dir
        if media is None:
            return os.path.abspath(src)
        src_p = Path(src).resolve()
        try:
            src_p.relative_to(self.folder.resolve())
            return str(src_p)              # already inside the show folder
        except ValueError:
            pass
        media.mkdir(parents=True, exist_ok=True)
        dest = media / src_p.name
        n = 1
        while dest.exists():
            if dest.stat().st_size == src_p.stat().st_size:
                return str(dest)           # same file already copied
            dest = media / f"{src_p.stem}-{n}{src_p.suffix}"
            n += 1
        shutil.copy2(src_p, dest)
        return str(dest)

    # ------------------------------------------------------------- save/load

    def to_json(self, relative_to: Path | None) -> str:
        def encode(c: Cue) -> dict:
            d = asdict(c)
            d["children"] = [encode(ch) for ch in c.children]
            if not c.has_media:
                d["path"] = ""
            elif relative_to is not None:
                try:
                    d["path"] = Path(c.path).resolve().relative_to(
                        relative_to.resolve()).as_posix()
                except ValueError:
                    d["path"] = os.path.abspath(c.path)
            return d
        cues = [encode(c) for c in self.cues]
        defaults = {"output": self.default_output, "screen": self.default_screen,
                    "auto_level": self.auto_level, "auto_target": self.auto_target}
        return json.dumps({"app": "Open Cue Player", "format": FORMAT_VERSION,
                           "defaults": defaults, "network": self.network, "cues": cues},
                          indent=2)

    def write(self, file: str | None = None, relative: bool = True) -> None:
        """Write atomically, keeping the previous version as .bak."""
        file = file or self.file
        if file is None:
            raise ValueError("show has no file")
        target = Path(file)
        target.parent.mkdir(parents=True, exist_ok=True)
        text = self.to_json(target.parent if relative else None)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        if target.exists():
            try:
                shutil.copy2(target, target.with_suffix(target.suffix + ".bak"))
            except OSError:
                pass
        os.replace(tmp, target)

    @classmethod
    def read(cls, file: str) -> "Show":
        p = Path(file)
        data = json.loads(p.read_text(encoding="utf-8"))
        return cls.from_data(data, p.parent, str(p.resolve()))

    def snapshot(self) -> str:
        """The whole show as text (absolute paths), for Undo / Redo."""
        return self.to_json(None)

    @classmethod
    def from_snapshot(cls, text: str, file: str | None) -> "Show":
        return cls.from_data(json.loads(text), Path("/"), file)

    @classmethod
    def from_data(cls, data: dict, base: Path, file: str | None) -> "Show":
        known = set(Cue.__dataclass_fields__)

        def decode(d: dict, nested: bool) -> Cue:
            kids = d.get("children", []) if not nested else []   # no groups inside groups
            d = {k: v for k, v in d.items() if k in known and k != "children"}
            if d.get("kind") in ("audio", "video"):
                path = Path(d.get("path", ""))
                if not path.is_absolute():
                    path = (base / path).resolve()
                d["path"] = str(path)
            cue = Cue(**d)
            cue.markers = clean_markers(cue.markers) if isinstance(cue.markers, list) else []
            cue.volume_points = (clean_volume_points(cue.volume_points)
                                 if cue.kind == "audio" and isinstance(cue.volume_points, list)
                                 else [])
            if cue.fade_shape not in FADE_SHAPES:
                cue.fade_shape = "smooth"
            cue.fade_others = bool(cue.fade_others)
            try:
                cue.fade_others_time = max(0.0, float(cue.fade_others_time))
            except (TypeError, ValueError):
                cue.fade_others_time = 3.0
            for name in ("vamp_from", "vamp_to"):
                v = getattr(cue, name)
                try:
                    setattr(cue, name, None if v is None else max(0.0, float(v)))
                except (TypeError, ValueError):
                    setattr(cue, name, None)
            cue.row_id = cue.row_id if nested and isinstance(cue.row_id, str) else ""
            cue.children = [decode(k, True) for k in kids] if cue.is_group else []
            return cue
        cues = [decode(d, False) for d in data.get("cues", [])]
        defaults = data.get("defaults", {})
        network = [dict(d) for d in data.get("network", []) if isinstance(d, dict)]
        try:
            target = max(-24.0, min(0.0, float(defaults.get("auto_target", 0.0))))
        except (TypeError, ValueError):
            target = 0.0
        return cls(cues=cues, file=file,
                   default_output=str(defaults.get("output", "1+2")),
                   default_screen=defaults.get("screen"), network=network,
                   auto_level=bool(defaults.get("auto_level", False)), auto_target=target)


def make_show_file(chosen: str) -> str:
    """Turn a path picked in a 'Save As' dialog into <folder>/<name>.ocshow.

    Picking ~/Shows/Annie gives ~/Shows/Annie/Annie.ocshow.
    """
    p = Path(chosen)
    if p.suffix.lower() == SHOW_EXT:
        p = p.with_suffix("")
    if p.parent.name == p.name:            # already "<name>/<name>"
        folder = p.parent
    else:
        folder = p
    return str(folder / (p.name + SHOW_EXT))
