"""Waveform editor: drag the start/end markers and the fade handles.

Nothing here touches the audio file; it only changes the cue's start, end,
fade-in and fade-out numbers, and its markers (named spots in the file).

Also here: the playing strip, a small read-only waveform of the cue that is
playing, shown at the top of the main window.
"""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QLineF, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from opencue import theme
from opencue.model import VOLUME_FLOOR, gain_db, volume_at, volume_gain

MIN_LEN = 0.05      # shortest allowed cue, seconds
HIT = 8             # pixels, how close the mouse must be to grab a handle
MIN_VIEW = 0.2      # zoomed all the way in: this many seconds across the waveform
RAW_LIMIT = 1_500_000   # zoomed in to fewer samples than this: draw from the samples themselves
HANDLE_HALF = 6     # pixels the trim triangles and fade squares reach past their line
POINT_R = 4.5       # pixels: radius of a volume point's dot
LINE_HIT = 6        # pixels: how close a double-click must be to the volume line to add a point
POINT_GAP = 0.01    # seconds: closest two volume points can be

# Colors come from the look (theme.py): wave, wave_off, trim (yellow handles), fade_line,
# playhead (red), cursor (the green point), ruler, marker (pink, apart from the trims).


def column_peaks(peaks: np.ndarray, duration: float, t0: float, t1: float, cols: int,
                 normalize: bool = False) -> np.ndarray:
    """The loudest value in each of `cols` pixel columns covering t0..t1 (seconds)."""
    n = len(peaks) if peaks is not None else 0
    if n == 0 or cols <= 0 or not duration or t1 <= t0:
        return np.zeros(max(0, cols))
    i0 = int(max(0.0, t0) / duration * n)
    i1 = int(min(duration, t1) / duration * n)
    i1 = max(i1, i0 + 1)
    seg = peaks[min(i0, n - 1):min(i1, n)]
    if len(seg) == 0:
        return np.zeros(cols)
    idx = (np.arange(cols) * len(seg) / cols).astype(int)
    idx = np.minimum(idx, len(seg) - 1)
    out = np.maximum.reduceat(seg, idx) if len(seg) >= cols else seg[idx]
    out = np.asarray(out, dtype=float)
    if normalize:
        top = float(peaks.max())
        if top > 1e-4:
            out = out * (0.95 / top)
    return np.minimum(out, 1.0)


def wave_pixmap(peaks, duration: float, t0: float, t1: float, w: int, h: int,
                color: QColor, normalize: bool = False) -> QPixmap:
    """t0..t1 of a file's waveform as a w × h picture (transparent behind), bars
    mirrored around the middle. Drawn once and reused: painting it is cheap."""
    pm = QPixmap(max(1, w), max(1, h))
    pm.fill(Qt.transparent)
    if peaks is None or w <= 0 or h <= 2:
        return pm
    vals = column_peaks(peaks, duration, t0, t1, w, normalize)
    mid, half = h / 2, h / 2 - 1
    p = QPainter(pm)
    p.setPen(color)
    p.drawLines([QLineF(x + 0.5, mid - max(0.5, v * half), x + 0.5, mid + max(0.5, v * half))
                 for x, v in enumerate(vals)])
    p.end()
    return pm


def fmt_time(t: float) -> str:
    if t is None:
        return "--:--"
    t = max(0.0, t)
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:05.2f}" if t < 600 else f"{int(m)}:{int(s):02d}"


class WaveformView(QWidget):
    """Shows one cue's file and lets the user set trims and fades."""

    trimsChanged = Signal(float, float, float, float)   # start, end, fade_in, fade_out
    cursorMoved = Signal(float)     # single click: new listening point (seconds in the file)
    playFrom = Signal(float)        # double click: play from here
    markersChanged = Signal(list)   # a marker was dragged: all markers [{"t", "name"}]
    markerEdit = Signal(int)        # double-click on a marker: edit its time / name
    menuRequested = Signal(float, int, int, QPoint)   # right-click: time, marker index (-1),
                                                      # volume point index (-1), where
    volumeChanged = Signal(list)    # a volume point added or dragged: all points [{"t", "db"}]
    pointEdit = Signal(int)         # double-click on a volume point: type its time / level
    viewChanged = Signal(float, float)   # zoom / scroll: the seconds shown, first and last

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.peaks: np.ndarray | None = None
        self.wave: np.ndarray | None = None   # stereo detail (bins, 2, [min, max, rms]): media.py
        self.data = None                      # the decoded samples (for close zoom)
        self.rate = 0
        self.mono = False                     # both channels the same: one lane
        self.v0 = self.v1 = 0.0               # zoom: the seconds shown (0, 0 = the whole file)
        self._cols = None                     # (key, columns) for the stereo drawing
        self.loaded = False                   # something to edit (audio or video)
        self.locked = False                   # Show Mode: clicks set the green point, no marker drags
        self.thumbs: list = []                # video: QImage per thumbnail
        self.thumb_times: list = []
        self.thumb_aspect = 16 / 9
        self.normalize = False                # video soundtrack: show its shape, not its level
        self.duration = 0.0
        self.start = 0.0
        self.end = 0.0
        self.fade_in = 0.0
        self.fade_out = 0.0
        self.play_pos: float | None = None
        self.cursor: float | None = None      # listening point
        self.markers: list[dict] = []         # [{"t": seconds in the file, "name": ""}]
        self.vamp: tuple | None = None        # (from, to): the vamp loop, drawn as a band
        self.points: list[dict] = []          # volume points [{"t": seconds in the file, "db"}]
        self.points_on = False                # the cue can have volume points (audio cues)
        self._hover_point = -1                # the volume point under the mouse (its dB shown)
        self._hover_seg = -1                  # the stretch of line from point i to i + 1 under it
        self._grab: tuple | None = None       # dragging a volume point: (press pos, t, gain);
                                              # a stretch of line: (press pos, gain i, gain i + 1)
        self.message = "Select an audio cue to see its waveform"
        self._drag: str | None = None
        self._press: QPointF | None = None
        self._slide: tuple | None = None      # sliding the bright part: (start, end, press x)
        self._marker_moved = False
        self.setToolTip("Click to set where ▶ Play starts listening. Double-click to play from there.\n"
                        "Drag the yellow markers to trim, the white squares to set fades.\n"
                        "Pink lines are your markers: click one to listen from it, drag it to move it,\n"
                        "double-click it to name it. Right-click to add or delete markers (M adds one).\n"
                        "Drag the bright part (between the yellow markers) to slide it along the file:\n"
                        "same length, same fades. Ctrl+wheel zooms; Shift+wheel (or the wheel) moves\n"
                        "along when zoomed in.\n"
                        "Audio: double-click the white line (or right-click) to add a volume point; drag\n"
                        "a point up or down for its level, left or right to move it (Shift: fine steps).\n"
                        "Drag the line between two points to move both up or down together (a region).\n"
                        "Double-click a point to type its level; right-click it to delete it.")

    # ------------------------------------------------------------ data in

    def clear(self, message: str) -> None:
        self.peaks = None
        self.wave = self.data = None
        self.thumbs = []
        self.loaded = False
        self.duration = 0.0
        self.message = message
        self.play_pos = None
        self._hover_point = self._hover_seg = -1
        self._reset_view()
        self.update()

    def set_audio(self, peaks: np.ndarray, duration: float, wave=None, data=None, rate: int = 0) -> None:
        """An audio cue. `wave` (media.compute_wave) draws left and right with their
        loudness; without it, the simple outline from `peaks`."""
        same = wave is not None and wave is self.wave and duration == self.duration
        self.peaks = peaks
        self.wave, self.data, self.rate = wave, data, rate
        self.mono = bool(wave is not None and np.array_equal(wave[:, 0], wave[:, 1]))
        self.thumbs = []
        self.normalize = False
        self.loaded = True
        self.duration = duration
        if not same:
            self._reset_view()
        self.update()

    def set_video(self, thumbs: list, times: list, peaks, duration: float) -> None:
        """A video cue: a strip of frames (QImages), and its soundtrack if it has one."""
        self.thumbs = [t for t in thumbs if t is not None and not t.isNull()]
        self.thumb_times = [tt for tt, t in zip(times, thumbs) if t is not None and not t.isNull()]
        if self.thumbs:
            self.thumb_aspect = self.thumbs[0].width() / max(1, self.thumbs[0].height())
        same = duration == self.duration and peaks is self.peaks
        self.peaks = peaks
        self.wave = self.data = None
        self.normalize = True
        self.loaded = True
        self.duration = duration
        if not same:
            self._reset_view()
        self.update()

    def set_trims(self, start: float, end: float, fade_in: float, fade_out: float) -> None:
        if self._drag:
            return                          # don't fight the mouse
        self.start, self.end, self.fade_in, self.fade_out = start, end, fade_in, fade_out
        self.update()

    def set_play_pos(self, t: float | None) -> None:
        if t != self.play_pos:
            self.play_pos = t
            if t is not None and self.zoom > 1.001:          # zoomed in: keep the playhead in sight
                v0, v1 = self._view()
                at = self.start + t
                if not v0 <= at <= v1:
                    span = v1 - v0
                    self.set_view(at - 0.05 * span, at + 0.95 * span)
            self.update()

    # ------------------------------------------------------------ zoom

    def _reset_view(self) -> None:
        changed = (self.v0, self.v1) != (0.0, 0.0)
        self.v0 = self.v1 = 0.0
        self._cols = None
        if changed:
            self.viewChanged.emit(0.0, self.duration)

    def _view(self) -> tuple[float, float]:
        """The seconds of the file shown, first and last."""
        if self.duration and self.v1 > self.v0:
            return self.v0, self.v1
        return 0.0, self.duration

    @property
    def zoom(self) -> float:
        v0, v1 = self._view()
        return self.duration / (v1 - v0) if v1 > v0 else 1.0

    def set_view(self, v0: float, v1: float) -> None:
        if not self.duration:
            return
        span = min(self.duration, max(MIN_VIEW, v1 - v0))
        v0 = min(max(0.0, v0), self.duration - span)
        if span >= self.duration - 1e-6:
            v0, v1 = 0.0, 0.0                    # the whole file
        else:
            v1 = v0 + span
        if (v0, v1) != (self.v0, self.v1):
            self.v0, self.v1 = v0, v1
            self.update()
            self.viewChanged.emit(*self._view())

    def zoom_by(self, factor: float, at: float | None = None) -> None:
        """Zoom in (factor > 1) or out, keeping the moment `at` where it is on screen
        (default: the green point or the playhead if in sight, else the middle)."""
        if not self.loaded or not self.duration:
            return
        v0, v1 = self._view()
        if at is None:
            at = (v0 + v1) / 2
            for t in (self.cursor, None if self.play_pos is None else self.start + self.play_pos):
                if t is not None and v0 <= t <= v1:
                    at = t
        frac = (at - v0) / (v1 - v0) if v1 > v0 else 0.5
        span = (v1 - v0) / factor
        self.set_view(at - frac * span, at - frac * span + span)

    def fit(self) -> None:
        self.set_view(0.0, self.duration)

    def wheelEvent(self, e):
        if not self.loaded or not self.duration:
            e.ignore()
            return
        d = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.ControlModifier:
            if d:
                self.zoom_by(1.25 if d > 0 else 0.8, self._t(e.position().x()))
            e.accept()
            return
        if self.zoom > 1.001 and d:
            v0, v1 = self._view()
            shift = -d / 120 * (v1 - v0) * 0.15
            self.set_view(v0 + shift, v1 + shift)
            e.accept()
            return
        e.ignore()

    def set_cursor(self, t: float | None) -> None:
        self.cursor = t
        self.update()

    def set_vamp(self, t0: float | None, t1: float | None) -> None:
        """Show the vamp loop (from t0 back from t1) as a band; None hides it."""
        self.vamp = (t0, t1) if t0 is not None and t1 is not None and t1 > t0 else None
        self.update()

    def set_markers(self, markers: list) -> None:
        if self._drag and self._drag.startswith("m:"):
            return                          # don't fight the mouse
        self.markers = [dict(m) for m in markers]
        self.update()

    def set_volume_points(self, points: list, enabled: bool = True) -> None:
        """The cue's volume points (audio cues; `enabled` False: none, nothing to add)."""
        if self._drag and self._drag.startswith("p:"):
            return                          # don't fight the mouse
        self.points_on = bool(enabled)
        self.points = [dict(p) for p in points] if enabled else []
        if not 0 <= self._hover_point < len(self.points):
            self._hover_point = -1
        if not 0 <= self._hover_seg < len(self.points) - 1:
            self._hover_seg = -1
        self.update()

    def marker_numbers(self) -> dict[int, int]:
        """Index in self.markers -> its number on screen (1 = earliest)."""
        order = sorted(range(len(self.markers)), key=lambda i: self.markers[i]["t"])
        return {i: k for k, i in enumerate(order, 1)}

    def marker_at(self, x: float) -> int:
        """The marker under (or nearest within reach of) x, or -1."""
        best, dist = -1, HIT + 1
        for i, m in enumerate(self.markers):
            d = abs(x - self._x(m["t"]))
            if d < dist:
                best, dist = i, d
        return best

    # ----------------------------------------------------------- geometry

    def _stereo(self) -> bool:
        return self.wave is not None and not self.thumbs

    def _gutter(self) -> int:
        """Room on the left for L / R and the 1.0 / 0 / −1.0 scale, plus room for
        the start handles, which reach past the left edge of the picture."""
        return theme.px(40) + HANDLE_HALF + 2 if self._stereo() else 0

    def _scale_right(self) -> float:
        """Where the scale's numbers end: clear of the start trim and fade-in
        handles when they sit at the very start of the picture."""
        return self._area().left() - HANDLE_HALF - 4

    def _area(self) -> QRectF:
        g = self._gutter()
        return QRectF(8 + g, 22, max(10, self.width() - 16 - g), max(10, self.height() - 34))

    def _x(self, t: float) -> float:
        a = self._area()
        v0, v1 = self._view()
        return a.left() + ((t - v0) / (v1 - v0)) * a.width() if v1 > v0 else a.left()

    def _t(self, x: float) -> float:
        a = self._area()
        v0, v1 = self._view()
        if v1 <= v0:
            return 0.0
        return min(self.duration, max(0.0, v0 + (x - a.left()) / a.width() * (v1 - v0)))

    def _vol_top(self) -> float:
        """Where the volume line is at the cue's full level (0 dB)."""
        return self._area().top() + 4

    def _vy(self, gain: float) -> float:
        """The height of a gain (0 = silent, at the bottom; 1 = the cue's level, at the top)."""
        top, bottom = self._vol_top(), self._area().bottom()
        return bottom - (bottom - top) * max(0.0, min(1.0, gain))

    def _vgain(self, y: float) -> float:
        top, bottom = self._vol_top(), self._area().bottom()
        return max(0.0, min(1.0, (bottom - y) / max(1.0, bottom - top)))

    def env(self, t: float) -> float:
        """The volume line's gain at `t` seconds in the file (1.0 with no points)."""
        return volume_at(self.points, t)

    def point_pos(self, i: int) -> QPointF:
        p = self.points[i]
        return QPointF(self._x(p["t"]), self._vy(volume_gain(p["db"])))

    def point_at(self, pos: QPointF) -> int:
        """The volume point under the mouse (the nearest within reach), or -1."""
        best, dist = -1, (HIT + 1) ** 2
        for i in range(len(self.points)):
            c = self.point_pos(i)
            d = (pos.x() - c.x()) ** 2 + (pos.y() - c.y()) ** 2
            if d < dist:
                best, dist = i, d
        return best

    def segment_at(self, pos: QPointF) -> int:
        """On the volume line between points i and i + 1 (not on a point): i, else -1.
        Dragging it moves both points up or down together."""
        if not self.points_on or self.locked or len(self.points) < 2:
            return -1
        t = self._t(pos.x())
        for i in range(len(self.points) - 1):
            if self.points[i]["t"] < t < self.points[i + 1]["t"]:
                return i if abs(pos.y() - self._vy(self.env(t))) <= LINE_HIT else -1
        return -1

    def on_line(self, pos: QPointF) -> bool:
        """On the volume line, between the trims: where a double-click adds a point."""
        if not self.points_on or not self.loaded or self.locked or not self.duration:
            return False
        t = self._t(pos.x())
        if not self.start <= t <= self.end:
            return False
        return abs(pos.y() - self._vy(self.env(t))) <= LINE_HIT

    def _handles(self) -> dict[str, QPointF]:
        a = self._area()
        t_in, t_out = self.start + self.fade_in, self.end - self.fade_out
        return {                            # the fade squares sit on the volume line
            "fade_in": QPointF(self._x(t_in), self._vy(self.env(t_in))),
            "fade_out": QPointF(self._x(t_out), self._vy(self.env(t_out))),
            "start": QPointF(self._x(self.start), a.bottom()),
            "end": QPointF(self._x(self.end), a.bottom()),
        }

    def _marker_label_zone(self, pos: QPointF) -> bool:
        a = self._area()
        return a.top() + 12 <= pos.y() <= a.top() + 28

    def _hit(self, pos: QPointF) -> str | None:
        if not self.loaded or self.locked:
            return None
        h = self._handles()
        near = [n for n in ("fade_in", "fade_out")          # small squares at the top
                if abs(pos.x() - h[n].x()) <= HIT and abs(pos.y() - h[n].y()) <= HIT + 4]
        if len(near) == 2:                  # handles on top of each other: pick by side
            return "fade_in" if pos.x() <= h["fade_in"].x() else "fade_out"
        if near:
            return near[0]
        i = self.point_at(pos)
        if i >= 0:
            return f"p:{i}"
        best, dist = None, HIT + 1
        for name in ("start", "end"):                      # whole marker line
            d = abs(pos.x() - h[name].x())
            if d < dist:
                best, dist = name, d
        seg = self.segment_at(pos)
        if seg >= 0 and best is None:                      # the line between two points
            return f"s:{seg}"
        m = self.marker_at(pos.x())
        if m >= 0:
            dm = abs(pos.x() - self._x(self.markers[m]["t"]))
            if best is None or dm < dist or self._marker_label_zone(pos):
                return f"m:{m}"
        return best

    # -------------------------------------------------------------- mouse

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = self._hit(e.position())
            self._marker_moved = False
            self._press = None if self._drag else e.position()
            if self._drag and self._drag.startswith("m:"):
                self._press = e.position()          # a click (no move) listens from the marker
            self._grab = None
            if self._drag and self._drag.startswith("p:"):
                p = self.points[int(self._drag[2:])]
                self._grab = (e.position(), p["t"], volume_gain(p["db"]))
            elif self._drag and self._drag.startswith("s:"):
                i = int(self._drag[2:])
                self._press = e.position()          # a click (no move) still sets the green point
                self._grab = (e.position(), volume_gain(self.points[i]["db"]),
                              volume_gain(self.points[i + 1]["db"]))
            self._slide = None
            if (not self._drag and self.loaded and not self.locked and self.duration
                    and self._x(self.start) < e.position().x() < self._x(self.end)
                    and self.end - self.start < self.duration - 1e-6):
                self._slide = (self.start, self.end, e.position().x())   # maybe a slide

    def mouseDoubleClickEvent(self, e):
        if e.button() != Qt.LeftButton or not self.loaded:
            return
        i = self.point_at(e.position()) if not self.locked else -1
        if i >= 0:
            self._drag = None
            self.pointEdit.emit(i)
            return
        hit = self._hit(e.position())
        if self.on_line(e.position()) and (hit is None or hit.startswith("s:")):
            self._drag = None
            self._press = None
            self.add_point(self._t(e.position().x()))
            return
        m = self.marker_at(e.position().x())
        if m >= 0 and not self.locked:
            self._drag = None
            self.markerEdit.emit(m)
            return
        if not self._hit(e.position()):
            t = round(self._t(e.position().x()), 3)
            if m >= 0:
                t = self.markers[m]["t"]
            self.set_cursor(t)
            self.playFrom.emit(t)

    def contextMenuEvent(self, e):
        if not self.loaded or not self.duration:
            return
        x = e.pos().x()
        pt = self.point_at(QPointF(e.pos())) if self.points_on else -1
        self.menuRequested.emit(round(self._t(x), 3), self.marker_at(x) if pt < 0 else -1, pt,
                                e.globalPos())

    def add_point(self, t: float) -> int:
        """A new volume point at `t`, on the line where it is now (it changes nothing
        until it's dragged). Returns its index, or -1 (no room: too close to another)."""
        if not self.points_on or not self.duration:
            return -1
        t = round(min(max(0.0, t), self.duration), 3)
        if any(abs(p["t"] - t) < POINT_GAP for p in self.points):
            return -1
        self.points.append({"t": t, "db": gain_db(self.env(t))})
        self.points.sort(key=lambda p: p["t"])
        i = next(k for k, p in enumerate(self.points) if p["t"] == t)
        self._hover_point = i
        self.update()
        self.volumeChanged.emit([dict(p) for p in self.points])
        return i

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._slide is not None and e.buttons() & Qt.LeftButton:
            s0, e0, x0 = self._slide
            if abs(pos.x() - x0) >= 4 or self._press is None:
                self._press = None                  # a slide, not a click
                a = self._area()
                v0, v1 = self._view()
                d = (pos.x() - x0) / max(1.0, a.width()) * (v1 - v0)
                d = min(max(d, -s0), self.duration - e0)
                ns, ne = round(s0 + d, 3), round(e0 + d, 3)
                if (ns, ne) != (self.start, self.end):
                    self.start, self.end = ns, ne
                    self.update()
                    self.trimsChanged.emit(self.start, self.end, self.fade_in, self.fade_out)
                self.setCursor(Qt.ClosedHandCursor)
            return
        if not self._drag:
            hit = self._hit(pos)
            hover = int(hit[2:]) if hit and hit.startswith("p:") else -1
            seg = int(hit[2:]) if hit and hit.startswith("s:") else -1
            if (hover, seg) != (self._hover_point, self._hover_seg):
                self._hover_point, self._hover_seg = hover, seg
                self.update()
            self.setCursor(Qt.SizeAllCursor if hover >= 0 else Qt.SizeVerCursor if seg >= 0 else
                           Qt.SizeHorCursor if hit else
                           Qt.PointingHandCursor if self.loaded and self.marker_at(pos.x()) >= 0
                           else Qt.ArrowCursor)
            return
        if self._drag.startswith("p:"):
            self._drag_point(int(self._drag[2:]), pos, bool(e.modifiers() & Qt.ShiftModifier))
            return
        if self._drag.startswith("s:"):
            if self._press is not None and abs(pos.y() - self._press.y()) < 3 \
                    and abs(pos.x() - self._press.x()) < 4:
                return                              # not moved yet: maybe just a click
            self._press = None
            self._drag_segment(int(self._drag[2:]), pos, bool(e.modifiers() & Qt.ShiftModifier))
            return
        t = self._t(pos.x())
        if self._drag.startswith("m:"):
            if self._press is not None and abs(pos.x() - self._press.x()) < 4 and not self._marker_moved:
                return
            self._marker_moved = True
            i = int(self._drag[2:])
            if 0 <= i < len(self.markers):
                self.markers[i]["t"] = round(t, 3)
                self.update()
                self.markersChanged.emit([dict(m) for m in self.markers])
            return
        length = self.end - self.start
        if self._drag == "start":
            self.start = min(t, self.end - MIN_LEN)
            self._fit_fades()
        elif self._drag == "end":
            self.end = max(t, self.start + MIN_LEN)
            self._fit_fades()
        elif self._drag == "fade_in":
            self.fade_in = min(max(0.0, t - self.start), length - self.fade_out)
        elif self._drag == "fade_out":
            self.fade_out = min(max(0.0, self.end - t), length - self.fade_in)
        self.fade_in, self.fade_out = round(self.fade_in, 2), round(self.fade_out, 2)
        self.start, self.end = round(self.start, 3), round(self.end, 3)
        self.update()
        self.trimsChanged.emit(self.start, self.end, self.fade_in, self.fade_out)

    def _drag_point(self, i: int, pos: QPointF, fine: bool) -> None:
        """Move volume point i: left / right in time (never past its neighbors), up /
        down in level (top = the cue's level, bottom = silent). Shift: a tenth as far."""
        if self._grab is None or not 0 <= i < len(self.points):
            return
        p0, t0, g0 = self._grab
        t, g = self._t(pos.x()), self._vgain(pos.y())
        if fine:
            t, g = t0 + (t - t0) * 0.1, g0 + (g - g0) * 0.1
        lo = self.points[i - 1]["t"] + POINT_GAP if i > 0 else 0.0
        hi = self.points[i + 1]["t"] - POINT_GAP if i + 1 < len(self.points) else self.duration
        new = {"t": round(min(max(t, lo), hi), 3), "db": gain_db(max(0.0, min(1.0, g)))}
        self._hover_point = i
        if new != self.points[i]:
            self.points[i] = new
            self.update()
            self.volumeChanged.emit([dict(p) for p in self.points])

    def _drag_segment(self, i: int, pos: QPointF, fine: bool) -> None:
        """Move points i and i + 1 up or down together, by the same amount (the ramps on
        either side follow): a region's volume. Shift: a tenth as far."""
        if self._grab is None or not 0 <= i < len(self.points) - 1:
            return
        p0, g0, g1 = self._grab
        d = self._vgain(pos.y()) - self._vgain(p0.y())
        if fine:
            d *= 0.1
        d = max(-min(g0, g1), min(1.0 - max(g0, g1), d))      # both stay between silent and 0 dB
        a = dict(self.points[i], db=gain_db(g0 + d))
        b = dict(self.points[i + 1], db=gain_db(g1 + d))
        self._hover_seg = i
        if (a, b) != (self.points[i], self.points[i + 1]):
            self.points[i], self.points[i + 1] = a, b
            self.update()
            self.volumeChanged.emit([dict(p) for p in self.points])

    def add_region(self, a: float, d: float, ramp: float) -> bool:
        """Four volume points for a region from a to d, as in Mixbus: one at each end and
        one `ramp` seconds inside each end, all on the line where it is now (nothing
        changes until the line between the middle two is dragged). False: no room."""
        if not self.points_on or not self.duration:
            return False
        a, d = round(max(0.0, a), 3), round(min(self.duration, d), 3)
        ramp = min(ramp, (d - a) / 3)
        if ramp < POINT_GAP or any(a - POINT_GAP < p["t"] < d + POINT_GAP for p in self.points):
            return False
        ts = [a, round(a + ramp, 3), round(d - ramp, 3), d]
        self.points += [{"t": t, "db": gain_db(self.env(t))} for t in ts]
        self.points.sort(key=lambda p: p["t"])
        self._hover_seg = next(k for k, p in enumerate(self.points) if p["t"] == ts[1])
        self.update()
        self.volumeChanged.emit([dict(p) for p in self.points])
        return True

    def leaveEvent(self, e):
        if (self._hover_point >= 0 or self._hover_seg >= 0) and not self._drag:
            self._hover_point = self._hover_seg = -1
            self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        dragged_marker = bool(self._drag and self._drag.startswith("m:") and self._marker_moved)
        if (self._press is not None and self.loaded and not dragged_marker and
                abs(e.position().x() - self._press.x()) < 4):
            t = round(self._t(e.position().x()), 3)
            m = self.marker_at(e.position().x())
            if m >= 0:
                t = self.markers[m]["t"]             # a click on a marker: listen from it
            self.set_cursor(t)
            self.cursorMoved.emit(t)
        self._drag = None
        self._press = None
        self._slide = None
        self._grab = None
        self._marker_moved = False
        if dragged_marker:
            self.markers.sort(key=lambda m: m["t"])
            self.markersChanged.emit([dict(m) for m in self.markers])
            self.update()

    def _fit_fades(self):
        length = self.end - self.start
        if self.fade_in + self.fade_out > length:
            over = self.fade_in + self.fade_out - length
            take = min(over, self.fade_out)
            self.fade_out -= take
            self.fade_in -= over - take

    # -------------------------------------------------------------- paint

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), theme.col("wave_bg"))
        a = self._area()
        if not self.loaded or not self.duration:
            p.setPen(theme.col("ruler"))
            p.drawText(self.rect(), Qt.AlignCenter, self.message)
            return

        # ruler
        p.setPen(theme.col("ruler"))
        f = QFont(self.font())
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
        p.setFont(f)
        step = self._ruler_step()
        v0, v1 = self._view()
        p.save()
        p.setClipRect(QRectF(a.left() - 1, 0, a.width() + 10, a.top()))
        t = math.floor(v0 / step) * step
        while t <= v1 + 1e-6:
            x = self._x(t)
            p.drawLine(QPointF(x, 14), QPointF(x, 20))
            label = f"{t:.2f}".rstrip("0").rstrip(".") + "s" if step < 1 else fmt_time(t).split(".")[0]
            p.drawText(QPointF(x + 3, 12), label)
            t += step
        p.restore()
        p.save()                     # what's off to the sides when zoomed in stays hidden
        p.setClipRect(QRectF(a.left() - 7, 0, a.width() + 14, self.height()))

        wave_area = a
        if self.thumbs or (self.loaded and self.peaks is None):
            # video: filmstrip on top, soundtrack (if any) in a band underneath
            strip = QRectF(a.left(), a.top(), a.width(), a.height() * (0.72 if self.peaks is not None else 1.0))
            self._paint_strip(p, strip)
            wave_area = QRectF(a.left(), strip.bottom() + 2, a.width(), a.bottom() - strip.bottom() - 2)
        if self._stereo() and wave_area.height() > 8:
            self._paint_stereo(p, wave_area)
        elif self.peaks is not None and wave_area.height() > 4:
            self._paint_wave(p, wave_area)

        # dim outside the trims
        dim = QColor(0, 0, 0, 175 if self.thumbs else 120)
        xs = min(a.right(), max(a.left(), self._x(self.start)))
        xe = min(a.right(), max(a.left(), self._x(self.end)))
        p.fillRect(QRectF(a.left(), a.top(), xs - a.left(), a.height()), dim)
        p.fillRect(QRectF(xe, a.top(), a.right() - xe, a.height()), dim)

        # the volume line: what's heard (fades × volume points); where the volume
        # points' own line differs (inside the fades, outside the trims) it shows faintly
        if self.points:
            faint = QColor(theme.col("fade_line"))
            faint.setAlpha(110)
            p.setPen(QPen(faint, 1.0, Qt.DashLine))
            p.drawLines(self._line(v0, v1, fades=False))
        p.setPen(QPen(theme.col("fade_line"), 1.5))
        p.drawLines(self._line(self.start, self.end, fades=True))

        # markers and handles
        h = self._handles()
        p.setPen(QPen(theme.col("trim"), 2))
        for name in ("start", "end"):
            x = h[name].x()
            p.drawLine(QPointF(x, a.top()), QPointF(x, a.bottom()))
            tri = QPolygonF([QPointF(x - HANDLE_HALF, a.bottom() + 9), QPointF(x + HANDLE_HALF, a.bottom() + 9),
                             QPointF(x, a.bottom())])
            p.setBrush(theme.col("trim"))
            p.drawPolygon(tri)
        p.setBrush(theme.col("fade_line"))
        p.setPen(QPen(theme.col("wave_bg"), 1))
        for name in ("fade_in", "fade_out"):
            c = h[name]
            p.drawRect(QRectF(c.x() - 5, c.y() - 5, 10, 10))
        self._paint_points(p, a, f)

        vamp = self.vamp
        if vamp is not None:                 # the vamp loop: a band with ⟲ at its top
            x0, x1 = self._x(vamp[0]), self._x(vamp[1])
            band = QColor(theme.col("marker"))
            band.setAlpha(45)
            p.fillRect(QRectF(x0, a.top(), x1 - x0, a.height()), band)
            p.setPen(QPen(theme.col("marker"), 1.0, Qt.DashLine))
            p.drawLine(QPointF(x0, a.top()), QPointF(x0, a.bottom()))
            p.drawLine(QPointF(x1, a.top()), QPointF(x1, a.bottom()))
            p.setPen(theme.col("marker"))
            p.setFont(f)
            p.drawText(QRectF(x0, a.bottom() - 16, max(30.0, x1 - x0), 16), Qt.AlignCenter, "⟲ vamp")
        self._paint_markers(p, a, f)

        # listening point
        if self.cursor is not None:
            x = self._x(self.cursor)
            pen = QPen(theme.col("cursor"), 1.5, Qt.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(x, a.top()), QPointF(x, a.bottom()))
            p.setPen(Qt.NoPen)
            p.setBrush(theme.col("cursor"))
            p.drawPolygon(QPolygonF([QPointF(x - 6, a.top() - 8), QPointF(x + 6, a.top() - 8),
                                     QPointF(x, a.top())]))

        # playhead
        if self.play_pos is not None:
            x = self._x(min(self.duration, self.start + self.play_pos))
            p.setPen(QPen(theme.col("playhead"), 2))
            p.drawLine(QPointF(x, a.top() - 4), QPointF(x, a.bottom()))
        p.restore()

    def _gains(self, ts: np.ndarray, fades: bool) -> np.ndarray:
        """The volume line's gain at the times `ts` (fades: times the fade in / out,
        drawn as before, u²). Same line as env() / model.volume_at, all at once."""
        if self.points:
            g = np.interp(ts, [p["t"] for p in self.points],
                          [volume_gain(p["db"]) for p in self.points])
        else:
            g = np.ones_like(ts)
        if fades:
            if self.fade_in > 0:
                u = np.clip((ts - self.start) / self.fade_in, 0.0, 1.0)
                g = g * u * u
            if self.fade_out > 0:
                u = np.clip((self.end - ts) / self.fade_out, 0.0, 1.0)
                g = g * u * u
        return g

    def _line(self, t0: float, t1: float, fades: bool) -> list[QLineF]:
        """The volume line from t0 to t1 (clipped to what's in view), as segments (drawn
        one by one: much quicker than one joined path). It's straight between volume
        points, so only the fades get small steps."""
        v0, v1 = self._view()
        a, b = max(t0, v0 - 1e-6), min(t1, v1 + 1e-6)
        if b < a:
            return []
        parts = [np.array([a, b] + [pt["t"] for pt in self.points if a < pt["t"] < b], dtype=float)]
        if fades:
            for f0, f1 in ((self.start, self.start + self.fade_in),
                           (self.end - self.fade_out, self.end)):
                lo, hi = max(a, f0), min(b, f1)
                if hi > lo:
                    steps = int(min(64, max(8, (self._x(hi) - self._x(lo)) / 4)))
                    parts.append(np.linspace(lo, hi, steps + 1))
        ts = np.unique(np.concatenate(parts))
        g = np.clip(self._gains(ts, fades), 0.0, 1.0)
        area = self._area()
        top, bottom = self._vol_top(), area.bottom()
        span = (v1 - v0) or 1.0
        xs = area.left() + (ts - v0) / span * area.width()
        ys = bottom - (bottom - top) * g
        pts = [QPointF(x, y) for x, y in zip(xs.tolist(), ys.tolist())]
        return [QLineF(q0, q1) for q0, q1 in zip(pts, pts[1:])]

    def _paint_points(self, p: QPainter, a: QRectF, font: QFont):
        """The volume points: dots on the line (dimmer outside the trims); the one under
        the mouse or being dragged is bigger and says its level and time."""
        if not self.points:
            return
        v0, v1 = self._view()
        for i, pt in enumerate(self.points):
            if not v0 - 1 <= pt["t"] <= v1 + 1:
                continue
            c = self.point_pos(i)
            col = QColor(theme.col("fade_line"))
            if not self.start <= pt["t"] <= self.end:
                col.setAlpha(120)
            big = i == self._hover_point and not self.locked
            r = POINT_R + (1.5 if big else 0.0)
            p.setPen(QPen(theme.col("wave_bg"), 1.2))
            p.setBrush(col)
            p.drawEllipse(c, r, r)
        def level(db):
            return ("silent" if db <= VOLUME_FLOOR else "0 dB" if db >= 0 else
                    f"{db:.1f} dB".replace("-", "−"))

        k = self._hover_seg
        if not self.locked and 0 <= k < len(self.points) - 1:     # the stretch of line to drag
            c0, c1 = self.point_pos(k), self.point_pos(k + 1)
            p.setPen(QPen(theme.col("fade_line"), 3.0))
            p.drawLine(c0, c1)
            for q in (c0, c1):
                p.setPen(QPen(theme.col("wave_bg"), 1.2))
                p.setBrush(theme.col("fade_line"))
                p.drawEllipse(q, POINT_R + 1.0, POINT_R + 1.0)
            d0, d1 = self.points[k]["db"], self.points[k + 1]["db"]
            text = level(d0) if d0 == d1 else f"{level(d0)} → {level(d1)}"
            self._paint_label(p, a, font, QPointF((c0.x() + c1.x()) / 2, (c0.y() + c1.y()) / 2), text)
        i = self._hover_point
        if self.locked or not 0 <= i < len(self.points):
            return
        pt, c = self.points[i], self.point_pos(i)
        self._paint_label(p, a, font, c, f"{level(pt['db'])}  ·  {fmt_time(pt['t'])}")

    def _paint_label(self, p: QPainter, a: QRectF, font: QFont, c: QPointF, text: str):
        """A small label above `c` (below it when there's no room above)."""
        p.setFont(font)
        fm = p.fontMetrics()
        box = QRectF(0, 0, fm.horizontalAdvance(text) + 10, fm.height() + 4)
        box.moveCenter(QPointF(c.x(), c.y() - POINT_R - 6 - box.height() / 2))
        if box.top() < a.top():                     # no room above: say it below
            box.moveTop(c.y() + POINT_R + 6)
        box.moveLeft(min(max(box.left(), a.left()), a.right() - box.width()))
        p.setPen(Qt.NoPen)
        bg = QColor(theme.col("wave_bg"))
        bg.setAlpha(225)
        p.setBrush(bg)
        p.drawRoundedRect(box, 3, 3)
        p.setPen(theme.col("fade_line"))
        p.drawText(box, Qt.AlignCenter, text)

    def _paint_markers(self, p: QPainter, a: QRectF, font: QFont):
        """Pink lines with a tag at the top: the marker's number, or its name."""
        if not self.markers:
            return
        p.setFont(font)
        fm = p.fontMetrics()
        nums = self.marker_numbers()
        for i, m in enumerate(self.markers):
            x = self._x(m["t"])
            p.setPen(QPen(theme.col("marker"), 1.5))
            p.drawLine(QPointF(x, a.top() + 12), QPointF(x, a.bottom()))
            text = m.get("name") or str(nums.get(i, i + 1))
            text = fm.elidedText(text, Qt.ElideRight, 120)
            tag = QRectF(x, a.top() + 12, fm.horizontalAdvance(text) + 8, 15)
            if tag.right() > a.right():                     # near the end: tag on the left
                tag.moveRight(x)
            p.setPen(Qt.NoPen)
            p.setBrush(theme.col("marker"))
            p.drawRoundedRect(tag, 2, 2)
            p.setPen(theme.col("marker_text"))
            p.drawText(tag, Qt.AlignCenter, text)

    def _paint_wave(self, p: QPainter, a: QRectF):
        """One bar per pixel column."""
        w = int(a.width())
        n = len(self.peaks)
        v0, v1 = self._view()
        idx = ((v0 + np.arange(w + 1) / max(1, w) * (v1 - v0)) / self.duration * n).astype(int)
        mid = a.center().y()
        half = a.height() / 2 - 2
        scale = 1.0
        if self.normalize:
            top = float(self.peaks.max()) if n else 0.0
            scale = 0.95 / top if top > 1e-4 else 1.0
        on, off = [], []
        for col in range(w):
            lo, hi = idx[col], max(idx[col] + 1, idx[col + 1])
            v = float(self.peaks[lo:hi].max()) * scale if lo < n else 0.0
            x = math.floor(a.left()) + col + 0.5        # on the pixel: crisp, the full color
            t = v0 + (col / w) * (v1 - v0)
            h = max(0.5, min(1.0, v) * half)
            (on if self.start <= t <= self.end else off).append(
                QLineF(x, mid - h, x, mid + h))
        p.setPen(theme.col("wave"))
        p.drawLines(on)
        p.setPen(theme.col("wave_off"))
        p.drawLines(off)

    def _paint_strip(self, p: QPainter, a: QRectF):
        """Frames of the video side by side, each showing the moment under it."""
        p.fillRect(a, theme.col("film_bg"))
        if not self.thumbs:
            p.setPen(theme.col("ruler"))
            p.drawText(a, Qt.AlignCenter, "Reading the video's frames…")
            return
        tile_w = max(24.0, a.height() * self.thumb_aspect)
        n_tiles = max(1, int(math.ceil(a.width() / tile_w)))
        tile_w = a.width() / n_tiles
        times = self.thumb_times
        p.save()
        p.setClipRect(a)
        v0, v1 = self._view()
        for k in range(n_tiles):
            t = v0 + (k + 0.5) / n_tiles * (v1 - v0)
            i = min(range(len(times)), key=lambda j: abs(times[j] - t))
            img = self.thumbs[i]
            target = QRectF(a.left() + k * tile_w, a.top(), tile_w, a.height())
            # crop the frame to fill the tile without stretching it
            ia = img.width() / max(1, img.height())
            ta = target.width() / max(1.0, target.height())
            if ia > ta:
                sw = img.height() * ta
                src = QRectF((img.width() - sw) / 2, 0, sw, img.height())
            else:
                sh = img.width() / ta
                src = QRectF(0, (img.height() - sh) / 2, img.width(), sh)
            p.drawImage(target, img, src)
            p.setPen(QPen(QColor(0, 0, 0, 160), 1))
            p.drawLine(QPointF(target.left(), a.top()), QPointF(target.left(), a.bottom()))
        p.restore()

    def _ruler_step(self) -> float:
        px = max(1.0, self._area().width())
        v0, v1 = self._view()
        target = (v1 - v0) * 80 / px              # about one label per 80 px
        for s in (0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600):
            if s >= target:
                return float(s)
        return float(math.ceil(target / 600) * 600)

    # ------------------------------------------------------------ the stereo picture

    def _columns(self, w: int) -> np.ndarray:
        """Per channel and pixel column: lowest, highest and RMS. Shape (2, 3, w).
        From the 10 ms slices, or from the samples themselves when zoomed in close."""
        v0, v1 = self._view()
        key = (id(self.wave), v0, v1, w)
        if self._cols is not None and self._cols[0] == key:
            return self._cols[1]
        out = np.zeros((2, 3, w), dtype=np.float32)
        if self.data is not None and self.rate and (v1 - v0) * self.rate <= RAW_LIMIT:
            n = len(self.data)
            f0 = min(n, int(v0 * self.rate))
            f1 = min(n, max(f0 + 1, int(math.ceil(v1 * self.rate))))
            src = np.asarray(self.data[f0:f1], dtype=np.float32)
            edges = (np.arange(w + 1) / w * len(src)).astype(np.int64)
            if len(src):
                starts = np.minimum(edges[:-1], len(src) - 1)
                out[:, 0] = np.minimum.reduceat(src, starts, axis=0).T
                out[:, 1] = np.maximum.reduceat(src, starts, axis=0).T
                sq = np.add.reduceat(src.astype(np.float64) ** 2, starts, axis=0)
                count = np.maximum(1, np.diff(np.append(starts, len(src))))[:, None]
                out[:, 2] = np.sqrt(sq / count).T
        else:
            wv = self.wave
            n = len(wv)
            idx = ((v0 + np.arange(w + 1) / w * (v1 - v0)) / self.duration * n).astype(np.int64)
            starts = np.clip(idx[:-1], 0, n - 1)
            end = int(min(n, max(starts[-1] + 1, idx[-1])))
            seg = wv[:end]
            out[:, 0] = np.minimum.reduceat(seg[:, :, 0], starts, axis=0).T
            out[:, 1] = np.maximum.reduceat(seg[:, :, 1], starts, axis=0).T
            sq = np.add.reduceat(seg[:, :, 2].astype(np.float64) ** 2, starts, axis=0)
            count = np.maximum(1, np.diff(np.append(starts, end)))[:, None]
            out[:, 2] = np.sqrt(sq / count).T
        self._cols = (key, out)
        return out

    def _paint_stereo(self, p: QPainter, a: QRectF):
        """Left above right (one lane for a mono file), like an audio editor: the
        peaks in the darker color, the RMS (what you hear) lighter inside, a center
        line, and the 1.0 / 0 / −1.0 scale on the left."""
        w = int(a.width())
        if w < 2:
            return
        cols = self._columns(w)
        lanes = 1 if self.mono else 2
        gap = 3.0
        lane_h = (a.height() - gap * (lanes - 1)) / lanes
        v0, v1 = self._view()
        ts = v0 + (np.arange(w) + 0.5) / w * (v1 - v0)
        inside = (ts >= self.start) & (ts <= self.end)
        x0 = math.floor(a.left()) + 0.5
        peak_on, core_on = theme.col("wave_peak"), theme.col("wave_core")
        peak_off = theme.col("wave_off")
        core_off = QColor(peak_off).lighter(135)
        small = QFont(self.font())
        small.setPointSizeF(max(6.5, small.pointSizeF() - 2))
        p.setFont(small)
        fm = p.fontMetrics()
        for lane in range(lanes):
            top = a.top() + lane * (lane_h + gap)
            mid, half = top + lane_h / 2, lane_h / 2 - 1
            p.setPen(QPen(theme.col("wave_mid"), 1))
            p.drawLine(QPointF(a.left(), mid), QPointF(a.right(), mid))
            mn = np.clip(cols[lane, 0], -1, 1)
            mx = np.clip(cols[lane, 1], -1, 1)
            rms = np.minimum(cols[lane, 2], 1)
            y_top, y_bot = mid - mx * half, mid - mn * half
            r_top = np.maximum(y_top, mid - rms * half)
            r_bot = np.minimum(y_bot, mid + rms * half)
            for on, peak_c, core_c in ((True, peak_on, core_on), (False, peak_off, core_off)):
                sel = np.nonzero(inside == on)[0]
                if not len(sel):
                    continue
                p.setPen(peak_c)
                p.drawLines([QLineF(x0 + c, y_top[c], x0 + c, max(y_top[c] + 0.5, y_bot[c])) for c in sel])
                p.setPen(core_c)
                p.drawLines([QLineF(x0 + c, r_top[c], x0 + c, r_bot[c]) for c in sel if r_bot[c] > r_top[c]])
            # the scale, and which side (in the margin, outside the zoomed picture)
            p.save()
            p.setClipping(False)
            g = self._gutter()
            if lane:
                p.setPen(QPen(theme.col("border"), 1))
                p.drawLine(QPointF(a.left() - g, top - gap / 2), QPointF(a.right(), top - gap / 2))
            p.setPen(theme.col("ruler"))
            right = self._scale_right()
            marks = [(0.0, mid)]
            if lane_h >= fm.height() * 3.2:              # room for the ends of the scale too
                marks += [(1.0, top + fm.ascent() / 2 + 1), (-1.0, top + lane_h - fm.ascent() / 2 - 1)]
            for v, y in marks:
                text = "0" if v == 0 else f"{v:.1f}".replace("-", "−")
                p.drawText(QRectF(a.left() - g + 12, y - fm.height() / 2, right - (a.left() - g + 12), fm.height()),
                           Qt.AlignRight | Qt.AlignVCenter, text)
            if lanes == 2:
                bold = QFont(small)
                bold.setBold(True)
                p.setFont(bold)
                p.setPen(theme.col("text"))
                p.drawText(QRectF(a.left() - g - 2, mid - fm.height() / 2, 14, fm.height()),
                           Qt.AlignLeft | Qt.AlignVCenter, "L" if lane == 0 else "R")
            p.restore()
            p.setFont(small)


class PlayingStrip(QWidget):
    """The cue that is playing, in the NOW PLAYING box: its number and name, the
    time left (big), and its waveform as the progress bar (played part bright, the
    rest dim, a playhead line, pink ticks for markers). The cue list moves on after
    GO; this keeps the cue that is still sounding in sight (the earliest one, or a
    pinned one)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(200)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolTip("The cue that is playing: the earliest one still sounding, or a cue\n"
                        "with \"Pin at top\" ticked. Pink ticks are its markers.")
        self.cue_id: str | None = None
        self.label = ""
        self.peaks = None
        self.duration = 0.0
        self.start = 0.0
        self.end: float | None = None
        self.markers: list[float] = []
        self.normalize = False
        self.pinned = False
        self.elapsed = 0.0
        self.length: float | None = None
        self.stopping = False
        self.more = 0
        self.vamping = False
        self._pix: QPixmap | None = None
        self._pix_key = None
        self.restyle()

    def restyle(self) -> None:
        """Fonts and height for the look's text size."""
        self._title_font = theme.font(3.5, bold=True)
        self._time_font = theme.font(6, bold=True, mono=True)
        self._tag_font = theme.font(-1)
        self._head_h = max(QFontMetrics(self._title_font).height(), QFontMetrics(self._time_font).height())
        self._wave_h = theme.px(22)
        self.setFixedHeight(self._head_h + theme.px(6) + self._wave_h)
        self._pix_key = None
        self.update()

    def show_cue(self, cue_id: str, label: str, peaks, duration: float | None, start: float,
                 end: float | None, markers: list, normalize: bool = False,
                 pinned: bool = False) -> None:
        new = (cue_id, label, id(peaks), duration, start, end, tuple(markers), normalize, pinned)
        if new == getattr(self, "_shown", None):
            return
        self._shown = new
        self.cue_id, self.label, self.peaks = cue_id, label, peaks
        self.duration, self.start, self.end = duration or 0.0, start, end
        self.markers, self.normalize, self.pinned = list(markers), normalize, pinned
        self.update()

    def set_progress(self, elapsed: float, length: float | None, stopping: bool, more: int,
                     vamping: bool = False) -> None:
        self.vamping = vamping
        self.elapsed, self.length, self.stopping, self.more = elapsed, length, stopping, more
        self.update()

    def clear(self) -> None:
        if self.cue_id is None:
            return
        self.cue_id = None
        self._shown = None
        self.peaks = None
        self.update()

    def _wave_area(self) -> QRectF:
        return QRectF(0, self._head_h + theme.px(6), max(10, self.width()), self._wave_h)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        a = self._wave_area()
        p.setPen(Qt.NoPen)
        p.setBrush(theme.col("now_track"))
        p.drawRoundedRect(a, 4, 4)
        head = QRectF(0, 0, self.width(), self._head_h)
        if self.cue_id is None:
            p.setFont(self._title_font)
            p.setPen(theme.col("now_num"))
            p.drawText(head, Qt.AlignLeft | Qt.AlignVCenter, "Nothing playing")
            return

        # the time left, big, on the right (orange while it fades out)
        if self.vamping:                       # looping until a Devamp: no time left to count
            t = "⟲ vamp"
        elif self.length:
            t = "−" + fmt_time(max(0.0, self.length - self.elapsed)).split(".")[0]
        else:
            t = fmt_time(self.elapsed).split(".")[0]
        p.setFont(self._time_font)
        tw = p.fontMetrics().horizontalAdvance(t) + 4
        p.setPen(theme.col("now_fading" if self.stopping else "now_cap"))
        p.drawText(QRectF(self.width() - tw, 0, tw, self._head_h), Qt.AlignRight | Qt.AlignVCenter, t)

        # number and name on the left, then "fading" / "pinned"
        num, _sp, name = self.label.partition("  ")
        if not name:
            num, name = "", self.label
        p.setFont(self._title_font)
        fm = p.fontMetrics()
        x, room = 0.0, self.width() - tw - 12
        if num:
            p.setPen(theme.col("now_num"))
            p.drawText(QRectF(0, 0, room, self._head_h), Qt.AlignLeft | Qt.AlignVCenter, num)
            x = fm.horizontalAdvance(num + "  ")
        tags = [w for w, on in (("fading", self.stopping), ("pinned", self.pinned)) if on]
        tag = ("  · " + " · ".join(tags)) if tags else ""
        tag_w = QFontMetrics(self._tag_font).horizontalAdvance(tag) if tag else 0
        name_w = max(0, int(room - x - tag_w))
        shown = fm.elidedText(name, Qt.ElideRight, name_w)
        p.setPen(theme.col("now_text"))
        p.drawText(QRectF(x, 0, name_w, self._head_h), Qt.AlignLeft | Qt.AlignVCenter, shown)
        if tag:
            p.setFont(self._tag_font)
            p.setPen(theme.col("now_fading" if self.stopping else "now_num"))
            p.drawText(QRectF(x + fm.horizontalAdvance(shown), 0, tag_w + 4, self._head_h),
                       Qt.AlignLeft | Qt.AlignVCenter, tag)

        # the waveform: what has played is bright, what is left is dim
        end = self.end if self.end is not None else self.duration
        frac = min(1.0, max(0.0, self.elapsed / self.length)) if self.length else 0.0
        px_ = a.left() + frac * a.width()
        if self.peaks is not None and self.duration and end > self.start:
            key = (self._shown, int(a.width()), int(a.height()), theme.version())
            if key != self._pix_key:
                self._pix = wave_pixmap(self.peaks, self.duration, self.start, end,
                                        int(a.width()), int(a.height()), theme.col("now_fill"),
                                        self.normalize)
                self._pix_key = key
            p.save()
            p.setClipRect(QRectF(a.left(), a.top(), px_ - a.left(), a.height()))
            p.drawPixmap(a.topLeft(), self._pix)
            p.setClipRect(QRectF(px_, a.top(), a.right() - px_, a.height()))
            p.setOpacity(0.4)
            p.drawPixmap(a.topLeft(), self._pix)
            p.restore()
        elif self.length:                       # no picture (a video with no sound): a plain bar
            p.setBrush(theme.col("now_fill"))
            p.drawRoundedRect(QRectF(a.left(), a.top(), px_ - a.left(), a.height()), 4, 4)
        span = end - self.start if end > self.start else 0.0
        if span:
            p.setPen(QPen(theme.col("marker"), 1.5))
            for t_ in self.markers:
                if self.start <= t_ <= end:
                    mx = a.left() + (t_ - self.start) / span * a.width()
                    p.drawLine(QPointF(mx, a.top()), QPointF(mx, a.bottom()))
        if self.length:
            p.setPen(QPen(theme.col("now_play"), 2))
            p.drawLine(QPointF(px_, a.top() - 2), QPointF(px_, a.bottom() + 2))
