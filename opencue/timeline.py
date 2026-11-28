"""Group timeline: one lane per cue in the group, drag a cue to set its delay.

The bar's left edge is when the cue starts after GO (its delay), its width is
the cue's trimmed length.  Click a bar to edit that cue.

In a playlist the cues follow each other: each bar starts where the one above
ends (its `base`), and dragging it right adds a gap before it.

The red line is where it's playing: drag it, or click the ruler or any empty
spot, to jump there. When nothing plays, a click sets the green start point
for ▶ Play, and a double-click plays from there.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

LABEL_W = 170
RULER_H = 22
LANE_H = 28
LANE_GAP = 4

C_BG = QColor("#15171c")
C_LANE = QColor("#1c1f26")
C_AUDIO = QColor("#2f6fb3")
C_VIDEO = QColor("#7b5fb3")
C_SEL = QColor("#f5c542")
C_TEXT = QColor("#e6e9ef")
C_DIM = QColor("#8a93a3")
C_PLAY = QColor("#ff4d4d")
C_CURSOR = QColor("#3ddc84")          # start point for ▶ Play (green, like the waveform)
GRAB = 6                              # px either side of the red line that grab it


class Lane:
    def __init__(self, cue_id, label, kind, delay, length, fade_in, fade_out, base=0.0):
        self.cue_id, self.label, self.kind = cue_id, label, kind
        self.delay, self.length = delay, length      # delay = where the bar starts
        self.fade_in, self.fade_out = fade_in, fade_out
        self.base = base                             # earliest start (playlist: previous end)


class GroupTimeline(QWidget):
    delayChanged = Signal(str, float)     # cue id, new delay in seconds
    cueClicked = Signal(str)              # cue id
    seekRequested = Signal(float)         # jump the running group/playlist to this time
    cursorMoved = Signal(float)           # green start point set (nothing playing)
    playFrom = Signal(float)              # double-click: play from here

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lanes: list[Lane] = []
        self.play_pos: float | None = None
        self.selected: str | None = None
        self._drag: Lane | None = None
        self._drag_x = 0.0
        self._drag_delay = 0.0
        self._drag_scale = None
        self._moved = False
        self.cursor: float | None = None      # green start point
        self._seek: float | None = None       # red line being dragged to here
        self.locked = False                   # Show Mode: click a cue to select it, no dragging
        self.empty_text = ("This group is empty.\n"
                           "Drag cues onto it in the list, or drop audio/video files on it.")
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setToolTip("Drag a cue left or right to change when it starts.\n"
                        "Click a cue to edit it. Hold Shift for fine steps.")
        self._fit_height()

    # ------------------------------------------------------------ data in

    def set_lanes(self, lanes: list[Lane]) -> None:
        if self._drag is not None:
            return
        self.lanes = lanes
        self._fit_height()
        self.update()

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
        self.setMinimumHeight(RULER_H + max(1, len(self.lanes)) * (LANE_H + LANE_GAP) + 10)

    # ----------------------------------------------------------- geometry

    def _total(self) -> float:
        if self._drag_scale is not None:
            return self._drag_scale
        ends = [ln.delay + (ln.length if ln.length is not None else 3.0) for ln in self.lanes]
        return max(5.0, max(ends, default=0.0) * 1.15)

    def _px_per_s(self) -> float:
        return max(1.0, (self.width() - LABEL_W - 12)) / self._total()

    def _x(self, t: float) -> float:
        return LABEL_W + t * self._px_per_s()

    def _t(self, x: float) -> float:
        return max(0.0, min(self._total(), (x - LABEL_W) / self._px_per_s()))

    def _on_play_line(self, pos: QPointF) -> bool:
        return (self.play_pos is not None and self.play_pos >= 0 and pos.y() >= RULER_H - 6
                and abs(pos.x() - self._x(self.play_pos)) <= GRAB)

    def _free_spot(self, pos: QPointF) -> bool:
        """The ruler, or timeline space that isn't a bar (so it can't be a bar drag)."""
        return pos.x() >= LABEL_W and (pos.y() < RULER_H or self._lane_at(pos) is None)

    def _bar(self, i: int, ln: Lane) -> QRectF:
        y = RULER_H + i * (LANE_H + LANE_GAP)
        x0 = self._x(ln.delay)
        w = (ln.length * self._px_per_s()) if ln.length is not None else 60.0
        return QRectF(x0, y, max(6.0, w), LANE_H)

    def _lane_at(self, pos: QPointF) -> Lane | None:
        for i, ln in enumerate(self.lanes):
            if self._bar(i, ln).adjusted(-3, 0, 3, 0).contains(pos):
                return ln
        return None

    def _row_at(self, pos: QPointF) -> Lane | None:
        i = int((pos.y() - RULER_H) // (LANE_H + LANE_GAP))
        return self.lanes[i] if 0 <= i < len(self.lanes) and pos.y() >= RULER_H else None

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
        ln = self._lane_at(pos)
        if ln is not None:
            self._drag = ln
            self._drag_x = e.position().x()
            self._drag_delay = ln.delay
            self._drag_scale = self._total()
            self._moved = False
            self.setCursor(Qt.ClosedHandCursor)
        else:
            row = self._row_at(e.position())
            if row is not None and e.position().x() < LABEL_W:
                self.cueClicked.emit(row.cue_id)

    def mouseMoveEvent(self, e):
        pos = e.position()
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
            if self.lanes and self._on_play_line(pos):
                self.setCursor(Qt.SizeHorCursor)
            elif self.lanes and self._free_spot(pos):
                self.setCursor(Qt.PointingHandCursor)
            else:
                over = self._lane_at(pos) and not self.locked
                self.setCursor(Qt.OpenHandCursor if over else Qt.ArrowCursor)
            return
        if self.locked:
            return
        dx = e.position().x() - self._drag_x
        if abs(dx) >= 3:
            self._moved = True
        if not self._moved:
            return
        step = 0.01 if e.modifiers() & Qt.ShiftModifier else 0.05
        new = max(self._drag.base, self._drag_delay + dx / self._px_per_s())
        new = round(round(new / step) * step, 3)
        if new != self._drag.delay:
            self._drag.delay = new
            self.update()
            self.delayChanged.emit(self._drag.cue_id, new)

    def mouseReleaseEvent(self, e):
        if self._seek is not None:
            t, self._seek = self._seek, None
            self._drag_scale = None
            self.play_pos = t
            self.seekRequested.emit(t)
            self.update()
            return
        ln = self._drag
        self._drag = None
        self._drag_scale = None
        self.setCursor(Qt.OpenHandCursor if self._lane_at(e.position()) else Qt.ArrowCursor)
        if ln is not None and not self._moved:
            self.cueClicked.emit(ln.cue_id)
        self.update()

    def mouseDoubleClickEvent(self, e):
        pos = e.position()
        if e.button() == Qt.LeftButton and self.lanes and self._free_spot(pos):
            t = self._t(pos.x())
            self.cursor = t
            self.update()
            self.playFrom.emit(t)

    # -------------------------------------------------------------- paint

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), C_BG)
        if not self.lanes:
            p.setPen(C_DIM)
            p.drawText(self.rect(), Qt.AlignCenter, self.empty_text)
            return
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, small.pointSizeF() - 1.5))

        # ruler
        p.setFont(small)
        p.setPen(C_DIM)
        step = self._ruler_step()
        t = 0.0
        while self._x(t) <= self.width() - 4:
            x = self._x(t)
            p.drawLine(QPointF(x, 14), QPointF(x, 20))
            m, s = divmod(t, 60)
            p.drawText(QPointF(x + 3, 12), f"{int(m)}:{s:04.1f}" if step < 1 else f"{int(m)}:{int(s):02d}")
            t += step
        p.drawText(QRectF(8, 2, LABEL_W - 12, 18), Qt.AlignLeft | Qt.AlignVCenter, "GO →")

        for i, ln in enumerate(self.lanes):
            r = self._bar(i, ln)
            lane = QRectF(0, r.top(), self.width(), LANE_H)
            p.fillRect(lane, C_LANE)
            # label column
            p.setFont(self.font())
            p.setPen(C_SEL if ln.cue_id == self.selected else C_TEXT)
            p.drawText(QRectF(8, r.top(), LABEL_W - 14, LANE_H), Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(ln.label, Qt.ElideRight, LABEL_W - 14))
            # delay line from GO (playlist: from the end of the cue above) to the cue
            gap = ln.delay - ln.base
            if gap > 0.001:
                p.setPen(QPen(C_DIM, 1, Qt.DashLine))
                mid = r.center().y()
                x0 = self._x(ln.base)
                p.drawLine(QPointF(x0, mid), QPointF(r.left(), mid))
                p.setFont(small)
                p.drawText(QRectF(x0 + 2, r.top(), max(0.0, r.left() - x0 - 4), LANE_H / 2),
                           Qt.AlignLeft | Qt.AlignVCenter, f"+{gap:.2f} s")
            # the bar
            col = C_AUDIO if ln.kind == "audio" else C_VIDEO
            p.setPen(QPen(C_SEL, 2) if ln.cue_id == self.selected else Qt.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(r, 4, 4)
            # fades as dark wedges
            pps = self._px_per_s()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 110))
            if ln.fade_in > 0:
                w = min(r.width(), ln.fade_in * pps)
                p.drawPolygon(QPolygonF([r.topLeft(), QPointF(r.left() + w, r.top()), r.bottomLeft()]))
            if ln.fade_out > 0 and ln.length is not None:
                w = min(r.width(), ln.fade_out * pps)
                p.drawPolygon(QPolygonF([QPointF(r.right() - w, r.top()), r.topRight(), r.bottomRight()]))
            if ln.length is None:                       # still image: runs until stopped
                p.setPen(QPen(C_TEXT, 1, Qt.DotLine))
                p.drawLine(QPointF(r.right(), r.center().y()), QPointF(self.width() - 6, r.center().y()))
            p.setFont(small)
            p.setPen(C_TEXT)
            text = f"{ln.length:.1f} s" if ln.length is not None else "until stopped"
            p.drawText(r.adjusted(6, 0, -4, 0), Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(text, Qt.ElideRight, int(r.width()) - 8))

        if self.cursor is not None:
            x = self._x(self.cursor)
            p.setPen(QPen(C_CURSOR, 2))
            p.drawLine(QPointF(x, RULER_H - 4), QPointF(x, self.height()))
        play = self._seek if self._seek is not None else self.play_pos
        if play is not None and play >= 0:
            x = self._x(play)
            p.setPen(QPen(C_PLAY, 2))
            p.drawLine(QPointF(x, RULER_H - 4), QPointF(x, self.height()))
            p.setBrush(C_PLAY)                    # a handle on the ruler to grab
            p.setPen(Qt.NoPen)
            p.drawPolygon(QPolygonF([QPointF(x - 5, RULER_H - 9), QPointF(x + 5, RULER_H - 9),
                                     QPointF(x, RULER_H - 2)]))

    def _ruler_step(self) -> float:
        px = max(1.0, self.width() - LABEL_W)
        target = self._total() * 80 / px
        for s in (0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600):
            if s >= target:
                return float(s)
        return float(math.ceil(target / 600) * 600)
