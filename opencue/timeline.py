"""Group timeline: one lane per cue in the group, drag a cue to set its delay.

The bar's left edge is when the cue starts after GO (its delay), its width is
the cue's trimmed length, with its fade-in and fade-out drawn at each end.
Every cue starts at its own time, left to right: the order of the rows changes
nothing. Network and MIDI cues are moments, not clips: a diamond where they fire.
Click a bar to edit that cue.

Dragging a bar snaps it to the other cues' starts and ends, to their markers
(pink ticks) and to the green point; hold Shift for fine steps without snapping.

In a playlist the cues follow each other: each bar starts where the one above
ends (its `base`), and dragging it right adds a gap before it.

To line a track up with the others, drag it past GO (or the cue above, in a
playlist): it keeps sliding, and its beginning is cut instead (its Start trim
grows), the way a clip slides off the left edge of an editor's timeline. With a
cue selected, ← / → nudge it by 10 ms (Shift: 1 ms), the same way.

Drag a bar's left or right edge to trim it, like a region in an editor: the
right edge sets where it ends (End), the left edge cuts or brings back its
beginning (Start) while the sound stays where it is in time. Edges snap too.

The red line is where it's playing: drag it, or click the ruler or any empty
spot, to jump there. When nothing plays, a click sets the green start point
for ▶ Play, and a double-click plays from there.

Several cues can share one row (Cue.row_id), one after the other, like clips
on an editor's track: a piece repeated ten times is one row of ten bars, not
ten rows. Duplicate and Paste put a copy on its original's row when there is
room. Drag a bar up or down onto another row to join it (if it fits there),
or below the last row for a row of its own. Bars on one row never overlap: a
dragged, trimmed or nudged bar stops against its neighbors, and a cue that
would overlap one (its delay typed in, say) is drawn on a row just below.
Rows are only how the timeline looks: every cue still starts at its own time.
Playlists keep one row per cue.

As in a cue's own waveform, the white squares at the top of a bar (shown on the
bar under the mouse and on the picked one) set where its fade in ends and its
fade out starts; they snap to the other cues, to line a fade up with a cue
coming in. Fades are drawn with the cue's fade shape. Ctrl+drag a bar to slide
the sound inside it (its start time, length and fades stay). Right-click a bar
for its level and fade shape. Markers, the vamp and volume points are set in
the cue's own waveform (click the bar); a cue's volume points show here as a
thin line with dots.

The same widget draws the timeline in the cue panel and the big one in the
Timeline window. Both show each cue's waveform in its bar (once a lane is tall
enough), and both zoom (TimelineZoom: −, +, Fit, Ctrl+wheel). In the cue panel
the lanes grow to fill the room there is, so every cue of the group is seen at
once, big enough to line them up.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractScrollArea, QLabel, QSizePolicy, QToolButton, QWidget

from opencue import theme
from opencue.model import spans_clash, volume_at
from opencue.waveform import wave_pixmap

LABEL_W = 170
RULER_H = 22
LANE_H = 28
LANE_GAP = 4
SNAP_PX = 8                           # how close (pixels) a dragged cue must come to snap
PAN_STEP = 0.15                       # Shift+wheel: one notch slides the view this much of its width
MIN_KEEP = 0.1                        # sliding past GO always leaves this much of a cue
EDGE_PX = 6                           # px inside a bar's edge that grab the edge (trim)
EVENT_KINDS = ("network", "midi")     # cues that fire once: drawn as a moment, not a clip

# Colors come from the look (theme.py): tl_bg, tl_lane, tl_audio, tl_video, tl_event, tl_sel…
GRAB = 6                              # px either side of the red line that grab it


def _up3(t: float) -> float:
    """`t` rounded up to the millisecond (delays are kept in ms): at or after a bar's end."""
    return math.ceil(t * 1000 - 1e-6) / 1000


def shape_gain(u: float, shape: str) -> float:
    """A fade's gain at `u` (0..1) for a cue's fade shape (the same curves as the engine)."""
    if shape == "linear":
        return u
    if shape == "scurve":
        return u * u * (3.0 - 2.0 * u)
    if shape == "equal":
        return math.sin(u * math.pi / 2.0)
    return u * u


def _down3(t: float) -> float:
    """`t` rounded down to the millisecond: at or before the next bar's start."""
    return math.floor(t * 1000 + 1e-6) / 1000


class Lane:
    def __init__(self, cue_id, label, kind, delay, length, fade_in, fade_out, base=0.0,
                 markers=None, peaks=None, src=None, normalize=False, start=0.0, cut_room=0.0,
                 file_dur=None, row_key=None, fade_shape="linear", level_db=0.0, volume=None):
        self.cue_id, self.label, self.kind = cue_id, label, kind
        self.delay, self.length = delay, length      # delay = where the bar starts
        self.fade_in, self.fade_out = fade_in, fade_out
        self.base = base                             # earliest start (playlist: previous end)
        self.markers = list(markers or [])           # [(seconds from the bar's start, name)]
        self.peaks = peaks                           # the file's waveform, or None
        self.src = src                               # (file duration, start, end) for the waveform
        self.normalize = normalize
        self.start = start                           # where in the file the cue starts (s)
        self.cut_room = cut_room                     # how much more of its start can be cut
        self.file_dur = file_dur                     # the whole file's length (edges can be dragged)
        self.row_key = row_key                       # its cue's row_id ("": a row of its own);
                                                     # None: can't share a row (playlists)
        self.row = 0                                 # the row it's drawn on (set by the layout)
        self.fade_shape = fade_shape                 # how its fades are drawn (Cue.fade_shape)
        self.level_db = level_db                     # its level, said on the bar when not 0 dB
        self.volume = list(volume or [])             # its volume points, [{"t": seconds from
                                                     # the bar's start, "db"}] (drawn, not edited)

    def extent(self) -> tuple[float, float]:
        """The stretch of time it takes on its row (a still image: to the end)."""
        if self.length is None and not self.is_event:
            return self.delay, math.inf
        return self.delay, self.delay + self.span()

    def clashes(self, other: "Lane") -> bool:
        return spans_clash(*self.extent(), *other.extent())

    @property
    def trimmable(self) -> bool:
        return not self.is_event and self.length is not None and bool(self.file_dur)

    @property
    def fadeable(self) -> bool:
        """It has a length, so fade handles (a still image runs until stopped: no)."""
        return not self.is_event and self.length is not None

    @property
    def is_event(self) -> bool:
        return self.kind in EVENT_KINDS

    def span(self) -> float:
        """How long the bar is drawn, in seconds (still images: a stand-in)."""
        if self.is_event:
            return 0.0
        return self.length if self.length is not None else 3.0


class GroupTimeline(QWidget):
    delayChanged = Signal(str, float)     # cue id, new delay in seconds
    slid = Signal(str, float, float)      # slid past GO: cue id, new delay, new start in the file
    endTrimmed = Signal(str, object)      # right edge dragged: cue id, new end in the file (None = its end)
    cueClicked = Signal(str)              # cue id
    lanePicked = Signal(str)              # a lane pressed (it's highlighted now): cue id
    laneMenu = Signal(str, object)        # right-click on a cue's bar or name: cue id, where (global QPoint)
    seekRequested = Signal(float)         # jump the running group/playlist to this time
    cursorMoved = Signal(float)           # green start point set (nothing playing)
    playFrom = Signal(float)              # double-click: play from here
    zoomRequested = Signal(int, float)    # Ctrl+wheel: +1 / -1, at this x (pixels)
    rowChanged = Signal(str, str)         # dragged onto another row: cue id, a cue on that row
                                          # ("" = below the last row: a row of its own)
    notice = Signal(str)                  # something to tell the operator (the status bar)
    fadesChanged = Signal(str, float, float)  # a fade handle dragged: cue id, fade in, fade out
    slipped = Signal(str, float, object)  # Ctrl+drag: the sound slid inside the bar: cue id,
                                          # new start in the file, new end (None = the file's end)

    def __init__(self, parent=None, lane_h: int = LANE_H):
        super().__init__(parent)
        self.lane_h = lane_h
        self.lanes: list[Lane] = []
        self.rows: list[list[Lane]] = []      # the lanes on each row, in time order
        self._drag_target = None              # dragged up/down: a row number, "new", or None
        self._bounds = (None, None)           # the moving bar's room on its row: (from, to)
        self._fade = None                     # a fade handle being dragged: (lane, "in" / "out", x)
        self._slip = None                     # Ctrl+drag: (lane, x, start, length, src, markers)
        self._hover: str | None = None        # the bar under the mouse (its fade handles show)
        self.play_pos: float | None = None
        self.selected: str | None = None
        self._drag: Lane | None = None
        self._drag_x = 0.0
        self._drag_y = 0.0
        self._drag_delay = 0.0
        self._drag_scale = None
        self._drag_from = None                # the dragged lane as it was: (start, length, src, markers)
        self._trim: tuple | None = None       # an edge being dragged: (lane, "l" / "r", x, how it was)
        self._moved = False
        self._snap_t: float | None = None     # where the dragged cue snapped (guide line)
        self._wave_cache: dict = {}           # cue id -> (key, QPixmap)
        self.cursor: float | None = None      # green start point
        self._seek: float | None = None       # red line being dragged to here
        self.locked = False                   # Show Mode: click a cue to select it, no dragging
        self.empty_text = ("This group is empty.\n"
                           "Drag cues onto it in the list, or drop audio/video files on it.")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)    # ← / → nudge the selected cue
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setToolTip("Drag a cue left or right to change when it starts: it snaps to the other\n"
                        "cues and their markers. Hold Shift for fine steps without snapping.\n"
                        "Drag it past GO and its beginning is cut, to line it up with the others.\n"
                        "Drag a cue's left or right edge to trim it (the sound stays in place).\n"
                        "Drag it up or down onto another row to put it there (cues on one row\n"
                        "can't overlap), or below the last row for a row of its own.\n"
                        "The white squares at the top of a cue set its fades; Ctrl+drag slides\n"
                        "the sound inside it. Right-click: level and fade shape.\n"
                        "← / → nudge the selected cue by 10 ms (Shift: 1 ms). Click a cue to edit it.")
        self._fit_height()

    # ------------------------------------------------------------ data in

    def set_lanes(self, lanes: list[Lane]) -> None:
        if self._busy():
            return
        self.lanes = lanes
        keep = {ln.cue_id for ln in lanes}
        self._wave_cache = {k: v for k, v in self._wave_cache.items() if k in keep}
        self._layout()
        self._fit_height()
        self.update()

    def _layout(self) -> None:
        """Which row each lane is drawn on. Lanes with the same row key share a row,
        in list order; one that would overlap a bar already there goes on a row
        just below (still the same key). A lane without a key has a row of its own."""
        rows: list[list] = []                 # [key, [lanes]] from top to bottom
        for ln in self.lanes:
            key = ln.row_key or None
            spot = None
            if key is not None:
                last = None
                for i, (k, members) in enumerate(rows):
                    if k == key:
                        last = i
                        if not any(ln.clashes(o) for o in members):
                            spot = i
                            break
                if spot is None and last is not None:
                    rows.insert(last + 1, [key, []])
                    spot = last + 1
            if spot is None:
                rows.append([key, []])
                spot = len(rows) - 1
            rows[spot][1].append(ln)
        self.rows = []
        for i, (_key, members) in enumerate(rows):
            members.sort(key=lambda x: x.delay)
            for ln in members:
                ln.row = i
            self.rows.append(members)

    def _busy(self) -> bool:
        """A bar, an edge, a fade handle or the sound in a bar is being dragged."""
        return any(x is not None for x in (self._drag, self._trim, self._fade, self._slip))

    def row_count(self) -> int:
        return max(1, len(self.rows))

    def _room(self, ln: Lane) -> tuple[float | None, float | None]:
        """Where the bars before and after `ln` on its row leave it room:
        (the end of the one before, the start of the one after), None = no bar."""
        members = self.rows[ln.row] if 0 <= ln.row < len(self.rows) else [ln]
        k = members.index(ln) if ln in members else -1
        lo = members[k - 1].extent()[1] if k > 0 else None
        hi = members[k + 1].delay if 0 <= k < len(members) - 1 else None
        return lo, hi

    def set_cursor(self, t: float | None) -> None:
        if t != self.cursor:
            self.cursor = t
            self.update()

    def set_play_pos(self, t: float | None) -> None:
        if self._seek is not None:
            return                            # the user is dragging the red line
        if t != self.play_pos:
            self.play_pos = t
            self.update()

    def _fit_height(self):
        self.setMinimumHeight(RULER_H + self.row_count() * (self.lane_h + LANE_GAP) + 10)

    # ----------------------------------------------------------- geometry

    def _total(self) -> float:
        if self._drag_scale is not None:
            return self._drag_scale
        ends = [ln.delay + max(ln.span(), 0.5) for ln in self.lanes]
        return max(5.0, max(ends, default=0.0) * 1.15)

    def _px_per_s(self) -> float:
        return max(1.0, (self.width() - LABEL_W - 12)) / self._total()

    def _x(self, t: float) -> float:
        return LABEL_W + t * self._px_per_s()

    def _t(self, x: float) -> float:
        return max(0.0, min(self._total(), (x - LABEL_W) / self._px_per_s()))

    def _label_left(self) -> float:
        """Where the cue names are drawn: the left edge of what is visible, so they
        stay in view when the Timeline window is zoomed in and scrolled."""
        return float(self.visibleRegion().boundingRect().left())

    def _in_labels(self, pos: QPointF) -> bool:
        left = self._label_left()
        return left <= pos.x() < left + LABEL_W

    def _on_play_line(self, pos: QPointF) -> bool:
        return (self.play_pos is not None and self.play_pos >= 0 and pos.y() >= RULER_H - 6
                and abs(pos.x() - self._x(self.play_pos)) <= GRAB)

    def _free_spot(self, pos: QPointF) -> bool:
        """The ruler, or timeline space that isn't a bar (so it can't be a bar drag)."""
        return not self._in_labels(pos) and (pos.y() < RULER_H or self._lane_at(pos) is None)

    def _row_top(self, row: int) -> float:
        return RULER_H + row * (self.lane_h + LANE_GAP)

    def _bar(self, _i: int, ln: Lane) -> QRectF:
        """The bar of lane `ln` (`_i`: its place in self.lanes; the row comes from the layout)."""
        y = self._row_top(ln.row)
        x0 = self._x(ln.delay)
        if ln.is_event:
            return QRectF(x0 - 8, y, 16, self.lane_h)
        w = (ln.length * self._px_per_s()) if ln.length is not None else 60.0
        return QRectF(x0, y, max(6.0, w), self.lane_h)

    def _lane_at(self, pos: QPointF) -> Lane | None:
        if self._in_labels(pos):
            return None
        for i, ln in enumerate(self.lanes):
            if self._bar(i, ln).adjusted(-3, 0, 3, 0).contains(pos):
                return ln
        return None

    def _edge_at(self, pos: QPointF) -> tuple | None:
        """(lane, "l" or "r") when the mouse is on the left or right edge of a bar."""
        if self._in_labels(pos):
            return None
        for i, ln in enumerate(self.lanes):
            if not ln.trimmable:
                continue
            r = self._bar(i, ln)
            if not r.top() <= pos.y() <= r.bottom():
                continue
            zone = max(2.0, min(EDGE_PX, r.width() / 4))
            if abs(pos.x() - r.right()) <= zone:
                return ln, "r"
            if abs(pos.x() - r.left()) <= zone:
                return ln, "l"
        return None

    def _handle_size(self) -> float:
        return 10.0 if self.lane_h >= 36 else 8.0

    def _fade_handles(self, ln: Lane, r: QRectF) -> dict | None:
        """The centers of a bar's two fade squares (at its top, where each fade
        ends), or None: no length (a moment, a still image) or too narrow."""
        s = self._handle_size()
        if not ln.fadeable or r.width() < 3 * s:
            return None
        lo, hi = r.left() + s / 2 + 1, r.right() - s / 2 - 1
        y = r.top() + s / 2 + 1
        xi = min(hi, max(lo, self._x(ln.delay + ln.fade_in)))
        xo = min(hi, max(lo, self._x(ln.delay + ln.length - ln.fade_out)))
        return {"in": QPointF(xi, y), "out": QPointF(xo, y)}

    def _fade_at(self, pos: QPointF) -> tuple | None:
        """(lane, "in" or "out") when the mouse is on one of a bar's fade squares."""
        if self._in_labels(pos):
            return None
        s = self._handle_size()
        for i, ln in enumerate(self.lanes):
            r = self._bar(i, ln)
            h = self._fade_handles(ln, r)
            if h is None or not r.top() - 1 <= pos.y() <= r.top() + s + 3:
                continue
            gaps = {k: abs(pos.x() - h[k].x()) for k in ("in", "out")}
            near = [k for k in gaps if gaps[k] <= s / 2 + 2]
            if not near:
                continue
            if len(near) == 2 and abs(gaps["in"] - gaps["out"]) < 1:   # on top of each other
                return ln, ("in" if pos.x() <= h["in"].x() else "out")
            return ln, min(near, key=lambda k: gaps[k])
        return None

    def _row_index(self, y: float) -> int:
        return int((y - RULER_H) // (self.lane_h + LANE_GAP))

    def _row_at(self, pos: QPointF) -> Lane | None:
        """The lane a click on a row's name stands for: the picked one if it's on
        that row, otherwise the row's first."""
        i = self._row_index(pos.y())
        if pos.y() < RULER_H or not 0 <= i < len(self.rows):
            return None
        members = self.rows[i]
        return next((ln for ln in members if ln.cue_id == self.selected), members[0])

    # -------------------------------------------------------------- snapping

    def _snap_targets(self, moving: Lane) -> list[float]:
        """Times a dragged cue can line up with: GO, the green point, and the other
        cues' starts, ends and markers."""
        out = [0.0]
        if self.cursor is not None:
            out.append(self.cursor)
        for ln in self.lanes:
            if ln is moving:
                continue
            out.append(ln.delay)
            if ln.length is not None and not ln.is_event:
                out.append(ln.delay + ln.length)
            out.extend(ln.delay + off for off, _name in ln.markers)
        return out

    def _snapped(self, ln: Lane, raw: float, floor: float | None = None,
                 anchors: list | None = None) -> tuple[float, float] | None:
        """(new delay, the time it lines up with) if one of the cue's own points
        (start, end, markers) comes within SNAP_PX of a target. `floor`: the
        earliest delay allowed (below the base: the start gets cut)."""
        floor = ln.base if floor is None else floor
        if anchors is None:
            anchors = [0.0]
            if ln.length is not None and not ln.is_event:
                anchors.append(ln.length)
            anchors.extend(off for off, _name in ln.markers)
        reach = SNAP_PX / self._px_per_s()
        best = None
        for target in self._snap_targets(ln):
            for a in anchors:
                d = target - a
                if d < floor - 1e-9:
                    continue
                gap = abs(d - raw)
                if gap <= reach and (best is None or gap < best[0]):
                    best = (gap, d, target)
        return None if best is None else (round(best[1], 3), best[2])

    # -------------------------------------------------------------- mouse

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        pos = e.position()
        if self.lanes and (self._on_play_line(pos) or self._free_spot(pos)):
            self._drag_scale = self._total()
            t = self._t(pos.x())
            if self.play_pos is not None and self.play_pos >= 0:
                self._seek = t                    # move the red line; jump on release
            else:
                self.cursor = t
                self.cursorMoved.emit(t)
            self.setCursor(Qt.SizeHorCursor)
            self.update()
            return
        fade = None if self.locked else self._fade_at(pos)
        if fade is not None:
            ln, side = fade
            self._fade = (ln, side, pos.x())
            self._drag_scale = self._total()
            self.selected = ln.cue_id
            self.lanePicked.emit(ln.cue_id)
            self._moved = False
            self._snap_t = None
            self.setCursor(Qt.SizeHorCursor)
            self.update()
            return
        edge = None if self.locked else self._edge_at(pos)
        if edge is not None:
            ln, side = edge
            self._trim = (ln, side, pos.x(), ln.delay, ln.start, ln.length, ln.src, list(ln.markers))
            self._bounds = self._room(ln)
            self._drag_scale = self._total()
            self.selected = ln.cue_id
            self.lanePicked.emit(ln.cue_id)
            self._moved = False
            self._snap_t = None
            self.setCursor(Qt.SizeHorCursor)
            return
        ln = self._lane_at(pos)
        if (ln is not None and not self.locked and ln.trimmable
                and e.modifiers() & Qt.ControlModifier):     # slide the sound inside the bar
            self._slip = (ln, pos.x(), ln.start, ln.length, ln.src, list(ln.markers))
            self._drag_scale = self._total()
            self.selected = ln.cue_id
            self.lanePicked.emit(ln.cue_id)
            self._moved = False
            self._snap_t = None
            self.setCursor(Qt.ClosedHandCursor)
            self.update()
            return
        if ln is not None:
            self._drag = ln
            self._drag_x = e.position().x()
            self._drag_y = e.position().y()
            self._drag_delay = ln.delay
            self._drag_from = (ln.start, ln.length, ln.src, list(ln.markers), ln.cut_room)
            self._drag_target = None
            self._bounds = self._room(ln)
            self._drag_scale = self._total()
            self.selected = ln.cue_id
            self.lanePicked.emit(ln.cue_id)
            self._moved = False
            self._snap_t = None
            self.setCursor(Qt.ClosedHandCursor)
        else:
            row = self._row_at(e.position())
            if row is not None and self._in_labels(e.position()):
                self.cueClicked.emit(row.cue_id)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._trim is not None:
            if e.buttons() & Qt.LeftButton:
                self._trim_to(pos, bool(e.modifiers() & Qt.ShiftModifier))
            return
        if self._fade is not None:
            if e.buttons() & Qt.LeftButton:
                self._fade_to(pos, bool(e.modifiers() & Qt.ShiftModifier))
            return
        if self._slip is not None:
            if e.buttons() & Qt.LeftButton:
                self._slip_to(pos, bool(e.modifiers() & Qt.ShiftModifier))
            return
        if e.buttons() & Qt.LeftButton and self._drag is None and self._drag_scale is not None:
            t = self._t(pos.x())                  # dragging the red line / green point
            if self._seek is not None:
                self._seek = t
            else:
                self.cursor = t
                self.cursorMoved.emit(t)
            self.update()
            return
        if self._drag is None:
            over = self._lane_at(pos)
            hover = over.cue_id if over is not None else None
            if hover != self._hover:              # its fade squares show
                self._hover = hover
                self.update()
            if self.lanes and self._on_play_line(pos):
                self.setCursor(Qt.SizeHorCursor)
            elif self.lanes and self._free_spot(pos):
                self.setCursor(Qt.PointingHandCursor)
            elif not self.locked and (self._fade_at(pos) or self._edge_at(pos)) is not None:
                self.setCursor(Qt.SizeHorCursor)
            else:
                over = self._lane_at(pos) and not self.locked
                self.setCursor(Qt.OpenHandCursor if over else Qt.ArrowCursor)
            return
        if self.locked:
            return
        dx = e.position().x() - self._drag_x
        dy = e.position().y() - self._drag_y
        if abs(dx) >= 3 or abs(dy) >= max(6.0, self.lane_h / 2):
            self._moved = True
        if not self._moved:
            return
        fine = bool(e.modifiers() & Qt.ShiftModifier)
        ln = self._drag
        self._drag_target = self._target_row(ln, pos.y())
        start0, len0, src0, marks0, room0 = self._drag_from
        # on its own row it stays between its neighbors; going to another row, the
        # drop checks for room there instead
        lo, hi = self._bounds if self._drag_target is None else (None, None)
        floor = ln.base - room0 if lo is None else max(ln.base, _up3(lo))  # past the base: cut
        raw = max(floor, self._drag_delay + dx / self._px_per_s())
        anchors = [0.0] + ([len0] if len0 is not None and not ln.is_event else []) + \
            [off for off, _name in marks0]
        snap = None if fine else self._snapped(ln, raw, floor, anchors)
        if snap is not None:
            pos, self._snap_t = snap
        else:
            step = 0.01 if fine else 0.05
            pos = max(floor, round(round(raw / step) * step, 3))
            self._snap_t = None
        span0 = 0.0 if ln.is_event else len0
        if hi is not None and span0 is not None and pos > hi - span0:
            pos = max(floor, _down3(hi - span0))  # stops against the next bar on its row
            if self._snap_t is not None and abs(self._snap_t - hi) > 0.002:
                self._snap_t = None
        pos = max(floor, pos)
        self._place(ln, pos, start0, len0, src0, marks0)
        self.update()

    def _target_row(self, ln: Lane, y: float):
        """Dragged up or down: the row it would go on (a row number), "new" below
        the last row (a row of its own), or None (its own row)."""
        if ln.row_key is None:
            return None                           # (a playlist: one row per cue)
        i = self._row_index(y)
        if y < RULER_H or i == ln.row:
            return None
        if i >= len(self.rows):
            alone_at_bottom = ln.row == len(self.rows) - 1 and len(self.rows[ln.row]) == 1
            return None if alone_at_bottom else "new"
        if any(o.row_key is None for o in self.rows[i]):
            return None
        return i

    def _fits(self, ln: Lane, row: int) -> bool:
        return not any(ln.clashes(o) for o in self.rows[row] if o is not ln)

    def _drop(self, ln: Lane, target, drag_from) -> None:
        """Let go on another row: join it if there's room, or below the last row:
        a row of its own. No room: the cue goes back where it was."""
        if target == "new":
            self.rowChanged.emit(ln.cue_id, "")
            return
        if 0 <= target < len(self.rows) and self._fits(ln, target):
            other = next(o for o in self.rows[target] if o is not ln)
            self.rowChanged.emit(ln.cue_id, other.cue_id)
            return
        start0, len0, src0, marks0, _room0 = drag_from
        self._place(ln, self._drag_delay, start0, len0, src0, marks0)
        self.notice.emit("No room there: cues on one row can't overlap. Drop it on a free stretch "
                         "of that row, or below the last row for a row of its own.")

    def _fade_to(self, pos: QPointF, fine: bool) -> None:
        """Drag a fade square: where the fade in ends, or where the fade out starts.
        It snaps to the other cues (to line a fade up with a cue coming in); Shift:
        fine steps, no snapping. The two fades never cross."""
        ln, side, x0 = self._fade
        if abs(pos.x() - x0) >= 2:
            self._moved = True
        if not self._moved:
            return
        t = self._t(pos.x())
        snap = None if fine else self._snap_point(ln, t)
        self._snap_t = snap
        if snap is not None:
            t = snap
        step = 0.001 if fine or snap is not None else 0.01
        other = ln.fade_out if side == "in" else ln.fade_in
        v = t - ln.delay if side == "in" else ln.delay + ln.length - t
        v = round(round(v / step) * step, 3)
        v = max(0.0, min(v, _down3(ln.length - other)))
        if side == "in":
            ln.fade_in = v
        else:
            ln.fade_out = v
        self.fadesChanged.emit(ln.cue_id, ln.fade_in, ln.fade_out)
        self.update()

    def _slip_to(self, pos: QPointF, fine: bool) -> None:
        """Ctrl+drag: slide the sound inside the bar, which stays where it is (same
        start time, same length, same fades). Not past either end of the file."""
        ln, x0, start0, len0, src0, marks0 = self._slip
        if abs(pos.x() - x0) >= 3:
            self._moved = True
        if not self._moved:
            return
        step = 0.001 if fine else 0.01
        start = start0 - (pos.x() - x0) / self._px_per_s()   # drag right: earlier sound comes in
        start = round(round(start / step) * step, 3)
        start = max(0.0, min(start, _down3(ln.file_dur - len0)))
        shift = start - start0
        ln.start = start
        if src0 is not None:
            ln.src = (src0[0], start, start + len0)
        ln.markers = [(off - shift, name) for off, name in marks0 if 0 <= off - shift <= len0]
        end = start + len0
        self.slipped.emit(ln.cue_id, start, None if end >= ln.file_dur - 0.001 else round(end, 3))
        self.update()

    def _place(self, ln: Lane, pos: float, start0: float, len0, src0, marks0) -> None:
        """Put the cue whose content began at `start0` (in the file) at `pos` on the
        timeline. Before the base it stays at the base with its beginning cut."""
        cut = round(max(0.0, ln.base - pos), 3)
        delay = round(max(ln.base, pos), 3)
        start = round(start0 + cut, 3)
        if delay == ln.delay and abs(start - ln.start) < 1e-9:
            return
        ln.delay = delay
        if cut or abs(start - ln.start) > 1e-9:
            ln.start = start
            ln.length = None if len0 is None else round(len0 - cut, 3)
            if src0 is not None:
                ln.src = (src0[0], start, src0[2])
            ln.markers = [(off - cut, name) for off, name in marks0 if off - cut >= 0]
            self.slid.emit(ln.cue_id, delay, start)
        else:
            self.delayChanged.emit(ln.cue_id, delay)

    def _snap_point(self, moving: Lane, raw: float) -> float | None:
        """The nearest other cue's start, end or marker (or GO, or the green point)
        within SNAP_PX of `raw`."""
        reach = SNAP_PX / self._px_per_s()
        best = None
        for target in self._snap_targets(moving):
            gap = abs(target - raw)
            if gap <= reach and (best is None or gap < best[0]):
                best = (gap, target)
        return None if best is None else best[1]

    def _trim_to(self, pos: QPointF, fine: bool) -> None:
        """Drag an edge: the right one sets the end, the left one the start (and the
        delay with it, so the sound stays in place). Fades stay at the edges."""
        ln, side, x0, delay0, start0, len0, src0, marks0 = self._trim
        if abs(pos.x() - x0) >= 3:
            self._moved = True
        if not self._moved:
            return
        raw = (delay0 if side == "l" else delay0 + len0) + (pos.x() - x0) / self._px_per_s()
        snap = None if fine else self._snap_point(ln, raw)
        self._snap_t = snap
        if snap is not None:
            raw = snap
        else:
            step = 0.001 if fine else 0.01
            raw = round(raw / step) * step
        keep = max(MIN_KEEP, ln.fade_in + ln.fade_out)
        lo, hi = self._bounds                            # the bars before and after on its row
        if side == "r":
            length = min(max(keep, raw - delay0), ln.file_dur - start0)
            if hi is not None:
                length = max(keep, min(length, _down3(hi - delay0)))
            delay, start = delay0, start0
            end = start0 + length
            self._apply_trim(ln, delay, start, length, src0, marks0, start0)
            self.endTrimmed.emit(ln.cue_id, None if end >= ln.file_dur - 0.001 else round(end, 3))
        else:
            d = raw - delay0
            d = max(d, -start0, ln.base - delay0)        # not before the file, nor before the base
            if lo is not None:
                d = max(d, _up3(lo) - delay0)            # nor into the bar before it on its row
            d = min(d, len0 - keep)
            delay, start = round(delay0 + d, 3), round(start0 + d, 3)
            self._apply_trim(ln, delay, start, len0 - d, src0, marks0, start0)
            self.slid.emit(ln.cue_id, delay, start)
        self.update()

    def _apply_trim(self, ln: Lane, delay, start, length, src0, marks0, start0) -> None:
        ln.delay, ln.start, ln.length = delay, start, round(length, 3)
        if src0 is not None:
            ln.src = (src0[0], start, start + ln.length)
        shift = start - start0
        ln.markers = [(off - shift, name) for off, name in marks0 if 0 <= off - shift <= ln.length]

    def nudge(self, seconds: float) -> bool:
        """← / →: move the selected cue a little. Earlier than the base cuts its start."""
        if self.locked:
            return False
        ln = next((x for x in self.lanes if x.cue_id == self.selected), None)
        if ln is None:
            return False
        pos = ln.delay + seconds
        if pos < ln.base - ln.cut_room - 1e-9:
            pos = ln.base - ln.cut_room
        lo, hi = self._room(ln)                   # the bars before and after it on its row
        if lo is not None:
            pos = max(pos, _up3(lo))
        span = 0.0 if ln.is_event else ln.length
        if hi is not None and span is not None:
            pos = min(pos, max(ln.delay, _down3(hi - span)))
        if abs(pos - ln.delay) < 1e-9:
            return True
        cut = max(0.0, ln.base - pos)
        self._place(ln, pos, ln.start, ln.length, ln.src, list(ln.markers))
        ln.cut_room = max(0.0, ln.cut_room - cut)
        self.update()
        return True

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Left, Qt.Key_Right) and self.selected is not None:
            step = 0.001 if e.modifiers() & Qt.ShiftModifier else 0.01
            if self.nudge(-step if e.key() == Qt.Key_Left else step):
                e.accept()
                return
        super().keyPressEvent(e)

    def mouseReleaseEvent(self, e):
        over = self._lane_at(e.position())
        self._hover = over.cue_id if over is not None else None
        held = self._fade or self._slip
        if held is not None:                      # a fade square, or the sound slid inside a bar
            ln = held[0]
            self._fade = self._slip = None
            self._drag_scale = None
            self._snap_t = None
            if not self._moved:
                self.cueClicked.emit(ln.cue_id)
            self.setCursor(Qt.OpenHandCursor if self._lane_at(e.position()) else Qt.ArrowCursor)
            self.update()
            return
        if self._trim is not None:
            ln = self._trim[0]
            self._trim = None
            self._drag_scale = None
            self._snap_t = None
            if not self._moved:
                self.cueClicked.emit(ln.cue_id)     # a click on the edge: select the cue
            self.setCursor(Qt.SizeHorCursor if self._edge_at(e.position()) else Qt.ArrowCursor)
            self.update()
            return
        if self._seek is not None:
            t, self._seek = self._seek, None
            self._drag_scale = None
            self.play_pos = t
            self.seekRequested.emit(t)
            self.update()
            return
        ln, target, drag_from = self._drag, self._drag_target, self._drag_from
        self._drag = None
        self._drag_from = None
        self._drag_target = None
        self._drag_scale = None
        self._snap_t = None
        self.setCursor(Qt.OpenHandCursor if self._lane_at(e.position()) else Qt.ArrowCursor)
        if ln is not None and not self._moved:
            self.cueClicked.emit(ln.cue_id)
        elif ln is not None and target is not None and not self.locked:
            self._drop(ln, target, drag_from)
        self.update()

    def leaveEvent(self, e):
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(e)

    def mouseDoubleClickEvent(self, e):
        pos = e.position()
        if e.button() == Qt.LeftButton and self.lanes and self._free_spot(pos):
            t = self._t(pos.x())
            self.cursor = t
            self.update()
            self.playFrom.emit(t)

    def wheelEvent(self, e):
        """Ctrl+wheel zooms around the mouse; Shift+wheel slides the view left or
        right (when zoomed in), as in the cue's waveform. A plain wheel is left to
        the scroll area (up and down through the lanes)."""
        mods = e.modifiers()
        if mods & Qt.ControlModifier and e.angleDelta().y():
            self.zoomRequested.emit(1 if e.angleDelta().y() > 0 else -1, e.position().x())
            e.accept()
            return
        if mods & Qt.ShiftModifier:
            d = e.angleDelta().y() or e.angleDelta().x()   # (some systems turn Shift+wheel sideways)
            area = self._scroll_area()
            if d and area is not None:
                bar = area.horizontalScrollBar()
                bar.setValue(int(round(bar.value() - d / 120 * area.viewport().width() * PAN_STEP)))
            e.accept()
            return
        e.ignore()

    def contextMenuEvent(self, e):
        """Right-click on a cue's bar (or its name): it's highlighted, and the
        window shows Copy / Paste / Duplicate for it."""
        pos = QPointF(e.pos())
        ln = self._lane_at(pos) or (self._row_at(pos) if self._in_labels(pos) else None)
        if ln is None:
            e.ignore()
            return
        self.selected = ln.cue_id
        self.update()
        self.laneMenu.emit(ln.cue_id, e.globalPos())
        e.accept()

    def _scroll_area(self):
        w = self.parentWidget()
        while w is not None and not isinstance(w, QAbstractScrollArea):
            w = w.parentWidget()
        return w

    # -------------------------------------------------------------- paint

    def _wave_for(self, ln: Lane, r: QRectF):
        """The cue's waveform for its bar, drawn once per size."""
        if ln.peaks is None or ln.src is None or self.lane_h < 36:
            return None
        dur, start, end = ln.src
        key = (id(ln.peaks), dur, start, end, int(r.width()), int(r.height()), ln.normalize,
               theme.version())
        hit = self._wave_cache.get(ln.cue_id)
        if hit is not None and hit[0] == key:
            return hit[1]
        if r.width() > 20000:                 # zoomed in very far: not worth a picture
            return None
        pm = wave_pixmap(ln.peaks, dur, start, end, int(r.width()), int(r.height()),
                         theme.col("tl_wave"), ln.normalize)
        self._wave_cache[ln.cue_id] = (key, pm)
        return pm

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), theme.col("tl_bg"))
        if not self.lanes:
            p.setPen(theme.col("dim"))
            p.drawText(self.visibleRegion().boundingRect(), Qt.AlignCenter, self.empty_text)
            return
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, small.pointSizeF() - 1.5))
        lx = self._label_left()
        visible = self.visibleRegion().boundingRect()

        # ruler
        p.setFont(small)
        p.setPen(theme.col("dim"))
        step = self._ruler_step()
        t = 0.0
        while self._x(t) <= self.width() - 4:
            x = self._x(t)
            if x >= visible.left() - 60 and x <= visible.right() + 10:
                p.drawLine(QPointF(x, 14), QPointF(x, 20))
                m, s = divmod(t, 60)
                p.drawText(QPointF(x + 3, 12), f"{int(m)}:{s:04.1f}" if step < 1 else f"{int(m)}:{int(s):02d}")
            t += step

        pps = self._px_per_s()
        for i in range(len(self.rows)):           # the rows first, then the bars on them
            p.fillRect(QRectF(0, self._row_top(i), self.width(), self.lane_h), theme.col("tl_lane"))
        target = self._drag_target if self._drag is not None and self._moved else None
        fits, target_top = True, 0.0
        if target is not None:                    # dragged up or down: where it would go
            target_top = self._row_top(len(self.rows) if target == "new" else target)
            fits = target == "new" or self._fits(self._drag, target)
            glow = QColor(theme.col("tl_sel") if fits else theme.col("error"))
            glow.setAlpha(45)
            p.fillRect(QRectF(0, target_top, self.width(), self.lane_h), glow)
        starts = {}                               # where each bar's delay line starts
        for members in self.rows:
            prev = None
            for ln in members:
                if ln is self._drag and target is not None:
                    continue
                starts[id(ln)] = ln.base if prev is None else max(ln.base, prev.extent()[1])
                prev = ln
        order = list(enumerate(self.lanes))
        if target is not None:                    # the one being moved: on top of the others
            order.sort(key=lambda item: item[1] is self._drag)
        for i, ln in order:
            r = self._bar(i, ln)
            moving = ln is self._drag and target is not None
            if moving:
                r.moveTop(target_top)
                p.setOpacity(0.85)
            else:
                p.setOpacity(1.0)
            shared = not moving and len(self.rows[ln.row]) > 1
            # delay line from GO (playlist: from the end of the cue above; on a shared row:
            # from the end of the bar before it) to the cue
            base = starts.get(id(ln), ln.base)
            gap = 0.0 if moving else ln.delay - base
            mid = r.center().y()
            if gap > 0.001:
                p.setPen(QPen(theme.col("dim"), 1, Qt.DashLine))
                x0 = self._x(base)
                left = r.center().x() if ln.is_event else r.left()
                p.drawLine(QPointF(x0, mid), QPointF(left - (7 if ln.is_event else 0), mid))
                p.setFont(small)
                p.drawText(QRectF(x0 + 2, r.top(), max(0.0, left - x0 - 10), self.lane_h / 2),
                           Qt.AlignLeft | Qt.AlignVCenter, f"+{gap:.2f} s")
            sel = ln.cue_id == self.selected
            if moving and not fits:
                outline = QPen(theme.col("error"), 2)      # no room where it's held
            elif sel:
                outline = QPen(theme.col("tl_sel"), 2)
            else:
                outline = None
            if ln.is_event:                       # a moment: a diamond where it fires
                x = r.center().x()
                p.setPen(QPen(theme.col("tl_event"), 1, Qt.DotLine))
                p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
                p.setPen(outline or QPen(theme.col("tl_bg"), 1))
                p.setBrush(theme.col("tl_event"))
                d = min(8.0, self.lane_h / 2 - 2)
                p.drawPolygon(QPolygonF([QPointF(x, mid - d), QPointF(x + d, mid),
                                         QPointF(x, mid + d), QPointF(x - d, mid)]))
                p.setFont(small)
                p.setPen(theme.col("text"))
                what = "fires (MIDI)" if ln.kind == "midi" else "fires (network)"
                if shared:
                    what = f"{ln.label}  {what}"
                p.drawText(QRectF(x + d + 4, r.top(), 160, self.lane_h),
                           Qt.AlignLeft | Qt.AlignVCenter, what)
                continue
            # the bar (on a shared row, a thin edge keeps bars that touch apart)
            col = theme.col("tl_audio") if ln.kind == "audio" else theme.col("tl_video")
            if moving and not fits:
                col = QColor(theme.col("error"))
                col.setAlpha(150)
            p.setPen(outline or (QPen(theme.col("tl_bg"), 1) if shared else Qt.NoPen))
            p.setBrush(col)
            p.drawRoundedRect(r, 4, 4)
            pm = self._wave_for(ln, r)
            if pm is not None:
                p.save()
                p.setClipRect(r.adjusted(1, 1, -1, -1))
                p.drawPixmap(r.topLeft(), pm)
                p.restore()
            # fades: darker above the fade's curve (drawn with the cue's fade shape)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 110))
            top, bot, steps = r.top(), r.bottom(), 16
            if ln.fade_in > 0:
                w = min(r.width(), ln.fade_in * pps)
                curve = [QPointF(r.left() + w * k / steps,
                                 bot - (bot - top) * shape_gain(k / steps, ln.fade_shape))
                         for k in range(1, steps + 1)]
                p.drawPolygon(QPolygonF([r.topLeft(), r.bottomLeft()] + curve))
            if ln.fade_out > 0 and ln.length is not None:
                w = min(r.width(), ln.fade_out * pps)
                x0 = r.right() - w
                curve = [QPointF(x0 + w * k / steps,
                                 bot - (bot - top) * shape_gain(1 - k / steps, ln.fade_shape))
                         for k in range(0, steps + 1)]
                p.drawPolygon(QPolygonF(curve + [r.topRight()]))
            if ln.volume and ln.length is not None:   # volume points: a thin line with dots
                self._paint_volume(p, ln, r, pps)
            # markers: pink ticks (with their names on tall lanes)
            for off, name in ln.markers:
                if ln.length is not None and not (0 <= off <= ln.length):
                    continue
                x = self._x(ln.delay + off)
                p.setPen(QPen(theme.col("marker"), 1.5))
                p.drawLine(QPointF(x, r.top() + 1), QPointF(x, r.bottom() - 1))
                if name and self.lane_h >= 36:
                    p.setFont(small)
                    p.setPen(theme.col("tl_marker_text"))
                    p.drawText(QRectF(x + 3, r.top() + 1, 120, 14), Qt.AlignLeft | Qt.AlignVCenter,
                               name)
            if self._drag is ln and self._drag_from is not None:
                cut = ln.start - self._drag_from[0]
                if cut > 1e-6:                          # slid past GO: say what's cut
                    p.setFont(small)
                    p.setPen(theme.col("tl_bar_text"))
                    p.drawText(QRectF(r.left() + 6, r.top() + 1, 200, 14), Qt.AlignLeft | Qt.AlignVCenter,
                               f"✂ first {cut:.2f} s cut")
            held = (self._fade or (None,))[0] is ln
            if not self.locked and not moving and (held or ln.cue_id in (self.selected, self._hover)):
                h = self._fade_handles(ln, r)             # the fade squares, as in the waveform
                if h is not None:
                    s = self._handle_size()
                    p.setBrush(theme.col("fade_line"))
                    p.setPen(QPen(theme.col("tl_bg"), 1))
                    for c in h.values():
                        p.drawRect(QRectF(c.x() - s / 2, c.y() - s / 2, s, s))
            if ln.length is None:                       # still image: runs until stopped
                p.setPen(QPen(theme.col("text"), 1, Qt.DotLine))
                p.drawLine(QPointF(r.right(), r.center().y()), QPointF(self.width() - 6, r.center().y()))
            p.setFont(small)
            p.setPen(theme.col("tl_bar_text"))
            text = f"{ln.length:.1f} s" if ln.length is not None else "until stopped"
            if self.lane_h >= 36 and ln.length is not None:
                hold = max(0.0, ln.length - ln.fade_in - ln.fade_out)
                bits = []
                if ln.fade_in > 0:
                    bits.append(f"fade in {ln.fade_in:g} s")
                bits.append(f"hold {hold:.1f} s" if bits or ln.fade_out > 0 else text)
                if ln.fade_out > 0:
                    bits.append(f"fade out {ln.fade_out:g} s")
                text = "  ·  ".join(bits)
            if abs(ln.level_db) >= 0.05:                # its level, when it isn't as recorded
                text += "  ·  silent" if ln.level_db <= -60 else f"  ·  {ln.level_db:+.1f} dB"
            if shared:                                  # several cues on this row: say which
                text = f"{ln.label}  ·  {text}"
            tr = r.adjusted(6, 0, -4, 0)
            if self.lane_h >= 36:
                tr = QRectF(r.left() + 6, r.bottom() - 15, r.width() - 10, 14)
            p.drawText(tr, Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(text, Qt.ElideRight, int(r.width()) - 8))

        p.setOpacity(1.0)
        # the names column, drawn last so it stays readable over scrolled bars
        p.fillRect(QRectF(lx, 0, LABEL_W - 4, self.height()), theme.col("tl_bg"))
        p.setFont(small)
        p.setPen(theme.col("dim"))
        p.drawText(QRectF(lx + 8, 2, LABEL_W - 12, 18), Qt.AlignLeft | Qt.AlignVCenter, "GO →")
        for i, members in enumerate(self.rows):
            top = self._row_top(i)
            p.fillRect(QRectF(lx, top, LABEL_W - 4, self.lane_h), theme.col("tl_lane"))
            picked = next((ln for ln in members if ln.cue_id == self.selected), None)
            room = LABEL_W - 14
            if len(members) > 1:                  # a shared row: how many cues are on it
                count = f"{len(members)} cues"
                p.setFont(small)
                p.setPen(theme.col("dim"))
                p.drawText(QRectF(lx + 8, top, LABEL_W - 16, self.lane_h),
                           Qt.AlignRight | Qt.AlignVCenter, count)
                room -= p.fontMetrics().horizontalAdvance(count) + 8
            p.setFont(self.font())
            p.setPen(theme.col("tl_sel") if picked is not None else theme.col("text"))
            label = (picked or members[0]).label
            p.drawText(QRectF(lx + 8, top, room, self.lane_h), Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(label, Qt.ElideRight, room))

        if target == "new":                       # below the last row (maybe out of sight)
            p.setFont(small)
            txt = "↓  Let go: a row of its own"
            tw = p.fontMetrics().horizontalAdvance(txt) + 14
            y = min(target_top + (self.lane_h - 18) / 2, visible.bottom() - 20)
            pill = QRectF(visible.right() - tw - 10, y, tw, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(theme.col("tl_sel"))
            p.drawRoundedRect(pill, 5, 5)
            p.setPen(theme.col("tl_bg"))
            p.drawText(pill, Qt.AlignCenter, txt)

        edge = lx + LABEL_W - 6                    # lines hidden behind the names column
        if self._snap_t is not None and self._drag is not None and self._x(self._snap_t) >= edge:
            x = self._x(self._snap_t)
            p.setPen(QPen(theme.col("marker"), 1, Qt.DashLine))
            p.drawLine(QPointF(x, RULER_H - 4), QPointF(x, self.height()))
        if self.cursor is not None and self._x(self.cursor) >= edge:
            x = self._x(self.cursor)
            p.setPen(QPen(theme.col("cursor"), 2))
            p.drawLine(QPointF(x, RULER_H - 4), QPointF(x, self.height()))
        play = self._seek if self._seek is not None else self.play_pos
        if play is not None and play >= 0 and self._x(play) >= edge:
            x = self._x(play)
            p.setPen(QPen(theme.col("playhead"), 2))
            p.drawLine(QPointF(x, RULER_H - 4), QPointF(x, self.height()))
            p.setBrush(theme.col("playhead"))                    # a handle on the ruler to grab
            p.setPen(Qt.NoPen)
            p.drawPolygon(QPolygonF([QPointF(x - 5, RULER_H - 9), QPointF(x + 5, RULER_H - 9),
                                     QPointF(x, RULER_H - 2)]))

    def _paint_volume(self, p: QPainter, ln: Lane, r: QRectF, pps: float) -> None:
        top, bot = r.top() + 2, r.bottom() - 2
        offs = [0.0] + [v["t"] for v in ln.volume if 0.0 < v["t"] < ln.length] + [ln.length]
        pts = [QPointF(r.left() + min(r.width(), o * pps),
                       bot - (bot - top) * volume_at(ln.volume, o)) for o in offs]
        col = QColor(theme.col("fade_line"))
        col.setAlpha(200)
        p.setPen(QPen(col, 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF(pts))
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        for q in pts[1:-1]:
            p.drawEllipse(q, 2.5, 2.5)

    def _ruler_step(self) -> float:
        px = max(1.0, self.width() - LABEL_W)
        target = self._total() * 80 / px
        for s in (0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600):
            if s >= target:
                return float(s)
        return float(math.ceil(target / 600) * 600)


ZOOMS = (1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0, 12.0, 16.0, 24.0, 32.0)
FIT_LANE_MAX = 96                     # px: the tallest a lane grows to fill the room (fit_lanes)


class TimelineZoom(QObject):
    """Zoom for a GroupTimeline inside a QScrollArea: −, + and Fit buttons (put
    `widgets()` in a layout), and Ctrl+wheel over the timeline, around the mouse
    (Shift+wheel slides it: GroupTimeline.wheelEvent).
    Zoom 2 = the whole group is twice as wide as what's visible.

    `fit_lanes`: the lanes grow (up to FIT_LANE_MAX) to fill the height there is,
    so all the group's cues are seen at once, with their waveforms."""

    def __init__(self, timeline: GroupTimeline, scroll, parent=None, fit_lanes: bool = False):
        super().__init__(parent or scroll)
        self.tl = timeline
        self.scroll = scroll
        self.fit_lanes = fit_lanes
        self.base_lane_h = timeline.lane_h
        self.zoom = 1.0

        def tool(text, tip, slot):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(slot)
            return b
        self.out_btn = tool("−", "Zoom out (Ctrl+wheel over the timeline). "
                                 "Shift+wheel slides it left or right.", lambda: self.step(-1))
        self.in_btn = tool("+", "Zoom in (Ctrl+wheel over the timeline, around the mouse). "
                                "Shift+wheel slides it left or right.", lambda: self.step(1))
        self.fit_btn = tool("Fit", "Show the whole group", lambda: self.set(1.0))
        self.label = QLabel("100 %")
        self.label.setProperty("role", "dim")
        self.label.setMinimumWidth(48)
        self.label.setAlignment(Qt.AlignCenter)
        timeline.zoomRequested.connect(lambda d, x: self.step(d, x))
        scroll.viewport().installEventFilter(self)
        self.refresh_buttons()

    def widgets(self) -> list:
        return [self.out_btn, self.label, self.in_btn, self.fit_btn]

    def step(self, direction: int, at_x: float | None = None) -> None:
        k = min(range(len(ZOOMS)), key=lambda i: abs(ZOOMS[i] - self.zoom))
        k = max(0, min(len(ZOOMS) - 1, k + direction))
        self.set(ZOOMS[k], at_x)

    def set(self, zoom: float, at_x: float | None = None) -> None:
        """Zoom to `zoom`, keeping the moment under the mouse (or in the middle) in place."""
        bar = self.scroll.horizontalScrollBar()
        vw = max(1, self.scroll.viewport().width())
        anchor_px = (at_x - bar.value()) if at_x is not None else vw / 2
        t = self.tl._t(bar.value() + anchor_px)
        self.zoom = zoom
        self.refresh_buttons()
        self.apply()

        def keep():
            bar.setValue(int(self.tl._x(t) - anchor_px))
        QTimer.singleShot(0, keep)

    def refresh_buttons(self) -> None:
        """The zoom shown, and − / + only when they can still zoom."""
        self.label.setText(f"{int(round(self.zoom * 100))} %")
        self.out_btn.setEnabled(self.zoom > ZOOMS[0])
        self.in_btn.setEnabled(self.zoom < ZOOMS[-1])

    def apply(self) -> None:
        """Size the timeline for the zoom and the room there is (after a resize, or new lanes)."""
        vp = self.scroll.viewport()
        self.tl.setMinimumWidth(int(max(1, vp.width()) * self.zoom) if self.zoom > 1.0 else 0)
        if not self.fit_lanes:
            return
        n = self.tl.row_count()
        room = vp.height() - RULER_H - 10
        if self.zoom > 1.0 and not self.scroll.horizontalScrollBar().isVisible():
            room -= self.scroll.horizontalScrollBar().sizeHint().height()   # (it's coming)
        h = int(max(self.base_lane_h, min(FIT_LANE_MAX, room / n - LANE_GAP)))
        if h != self.tl.lane_h:
            self.tl.lane_h = h
            self.tl._fit_height()
            self.tl.update()

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Resize:
            self.apply()
        return False

