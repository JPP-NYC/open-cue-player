"""Waveform editor: drag the start/end markers and the fade handles.

Nothing here touches the audio file; it only changes the cue's start, end,
fade-in and fade-out numbers.
"""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

MIN_LEN = 0.05      # shortest allowed cue, seconds
HIT = 8             # pixels, how close the mouse must be to grab a handle

C_BG = QColor("#15171c")
C_WAVE = QColor("#5aa9e6")
C_WAVE_OFF = QColor("#3a4250")
C_MARK = QColor("#f5c542")
C_FADE = QColor("#ffffff")
C_PLAY = QColor("#ff4d4d")
C_CURSOR = QColor("#7ee08a")
C_RULER = QColor("#8a93a3")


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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.peaks: np.ndarray | None = None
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
        self.message = "Select an audio cue to see its waveform"
        self._drag: str | None = None
        self._press: QPointF | None = None
        self.setToolTip("Click to set where ▶ Play starts listening. Double-click to play from there.\n"
                        "Drag the yellow markers to trim, the white squares to set fades.")

    # ------------------------------------------------------------ data in

    def clear(self, message: str) -> None:
        self.peaks = None
        self.thumbs = []
        self.loaded = False
        self.duration = 0.0
        self.message = message
        self.play_pos = None
        self.update()

    def set_audio(self, peaks: np.ndarray, duration: float) -> None:
        self.peaks = peaks
        self.thumbs = []
        self.normalize = False
        self.loaded = True
        self.duration = duration
        self.update()

    def set_video(self, thumbs: list, times: list, peaks, duration: float) -> None:
        """A video cue: a strip of frames (QImages), and its soundtrack if it has one."""
        self.thumbs = [t for t in thumbs if t is not None and not t.isNull()]
        self.thumb_times = [tt for tt, t in zip(times, thumbs) if t is not None and not t.isNull()]
        if self.thumbs:
            self.thumb_aspect = self.thumbs[0].width() / max(1, self.thumbs[0].height())
        self.peaks = peaks
        self.normalize = True
        self.loaded = True
        self.duration = duration
        self.update()

    def set_trims(self, start: float, end: float, fade_in: float, fade_out: float) -> None:
        if self._drag:
            return                          # don't fight the mouse
        self.start, self.end, self.fade_in, self.fade_out = start, end, fade_in, fade_out
        self.update()

    def set_play_pos(self, t: float | None) -> None:
        if t != self.play_pos:
            self.play_pos = t
            self.update()

    def set_cursor(self, t: float | None) -> None:
        self.cursor = t
        self.update()

    # ----------------------------------------------------------- geometry

    def _area(self) -> QRectF:
        return QRectF(8, 22, max(10, self.width() - 16), max(10, self.height() - 34))

    def _x(self, t: float) -> float:
        a = self._area()
        return a.left() + (t / self.duration) * a.width() if self.duration else a.left()

    def _t(self, x: float) -> float:
        a = self._area()
        if not self.duration:
            return 0.0
        return min(self.duration, max(0.0, (x - a.left()) / a.width() * self.duration))

    def _handles(self) -> dict[str, QPointF]:
        a = self._area()
        return {
            "fade_in": QPointF(self._x(self.start + self.fade_in), a.top() + 4),
            "fade_out": QPointF(self._x(self.end - self.fade_out), a.top() + 4),
            "start": QPointF(self._x(self.start), a.bottom()),
            "end": QPointF(self._x(self.end), a.bottom()),
        }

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
        best, dist = None, HIT + 1
        for name in ("start", "end"):                      # whole marker line
            d = abs(pos.x() - h[name].x())
            if d < dist:
                best, dist = name, d
        return best

    # -------------------------------------------------------------- mouse

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = self._hit(e.position())
            self._press = None if self._drag else e.position()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and self.loaded and not self._hit(e.position()):
            t = round(self._t(e.position().x()), 3)
            self.set_cursor(t)
            self.playFrom.emit(t)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if not self._drag:
            self.setCursor(Qt.SizeHorCursor if self._hit(pos) else Qt.ArrowCursor)
            return
        t = self._t(pos.x())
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

    def mouseReleaseEvent(self, e):
        if (self._press is not None and self.loaded and
                abs(e.position().x() - self._press.x()) < 4):
            t = round(self._t(e.position().x()), 3)
            self.set_cursor(t)
            self.cursorMoved.emit(t)
        self._drag = None
        self._press = None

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
        p.fillRect(self.rect(), C_BG)
        a = self._area()
        if not self.loaded or not self.duration:
            p.setPen(C_RULER)
            p.drawText(self.rect(), Qt.AlignCenter, self.message)
            return

        # ruler
        p.setPen(C_RULER)
        f = QFont(self.font())
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
        p.setFont(f)
        step = self._ruler_step()
        t = 0.0
        while t <= self.duration + 1e-6:
            x = self._x(t)
            p.drawLine(QPointF(x, 14), QPointF(x, 20))
            label = f"{t:.2f}".rstrip("0").rstrip(".") + "s" if step < 1 else fmt_time(t).split(".")[0]
            p.drawText(QPointF(x + 3, 12), label)
            t += step

        wave_area = a
        if self.thumbs or (self.loaded and self.peaks is None):
            # video: filmstrip on top, soundtrack (if any) in a band underneath
            strip = QRectF(a.left(), a.top(), a.width(), a.height() * (0.72 if self.peaks is not None else 1.0))
            self._paint_strip(p, strip)
            wave_area = QRectF(a.left(), strip.bottom() + 2, a.width(), a.bottom() - strip.bottom() - 2)
        if self.peaks is not None and wave_area.height() > 4:
            self._paint_wave(p, wave_area)

        # dim outside the trims
        dim = QColor(0, 0, 0, 175 if self.thumbs else 120)
        p.fillRect(QRectF(a.left(), a.top(), self._x(self.start) - a.left(), a.height()), dim)
        p.fillRect(QRectF(self._x(self.end), a.top(), a.right() - self._x(self.end), a.height()), dim)

        # fade envelope
        top, bottom = a.top() + 4, a.bottom()
        xs, xe = self._x(self.start), self._x(self.end)
        xfi, xfo = self._x(self.start + self.fade_in), self._x(self.end - self.fade_out)
        env = QPainterPath(QPointF(xs, bottom if self.fade_in > 0 else top))
        if self.fade_in > 0:
            for k in range(1, 21):
                u = k / 20
                env.lineTo(xs + (xfi - xs) * u, bottom - (bottom - top) * u * u)
        env.lineTo(xfo, top)
        if self.fade_out > 0:
            for k in range(1, 21):
                u = 1 - k / 20
                env.lineTo(xfo + (xe - xfo) * (k / 20), bottom - (bottom - top) * u * u)
        else:
            env.lineTo(xe, top)
        p.setPen(QPen(C_FADE, 1.5))
        p.drawPath(env)

        # markers and handles
        h = self._handles()
        p.setPen(QPen(C_MARK, 2))
        for name in ("start", "end"):
            x = h[name].x()
            p.drawLine(QPointF(x, a.top()), QPointF(x, a.bottom()))
            tri = QPolygonF([QPointF(x - 6, a.bottom() + 9), QPointF(x + 6, a.bottom() + 9),
                             QPointF(x, a.bottom())])
            p.setBrush(C_MARK)
            p.drawPolygon(tri)
        p.setBrush(C_FADE)
        p.setPen(QPen(C_BG, 1))
        for name in ("fade_in", "fade_out"):
            c = h[name]
            p.drawRect(QRectF(c.x() - 5, c.y() - 5, 10, 10))

        # listening point
        if self.cursor is not None:
            x = self._x(self.cursor)
            pen = QPen(C_CURSOR, 1.5, Qt.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(x, a.top()), QPointF(x, a.bottom()))
            p.setPen(Qt.NoPen)
            p.setBrush(C_CURSOR)
            p.drawPolygon(QPolygonF([QPointF(x - 6, a.top() - 8), QPointF(x + 6, a.top() - 8),
                                     QPointF(x, a.top())]))

        # playhead
        if self.play_pos is not None:
            x = self._x(min(self.duration, self.start + self.play_pos))
            p.setPen(QPen(C_PLAY, 2))
            p.drawLine(QPointF(x, a.top() - 4), QPointF(x, a.bottom()))

    def _paint_wave(self, p: QPainter, a: QRectF):
        """One bar per pixel column."""
        w = int(a.width())
        n = len(self.peaks)
        idx = (np.arange(w + 1) * n / max(1, w)).astype(int)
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
            x = a.left() + col
            t = (col / w) * self.duration
            h = max(0.5, min(1.0, v) * half)
            (on if self.start <= t <= self.end else off).append(
                QLineF(x, mid - h, x, mid + h))
        p.setPen(C_WAVE)
        p.drawLines(on)
        p.setPen(C_WAVE_OFF)
        p.drawLines(off)

    def _paint_strip(self, p: QPainter, a: QRectF):
        """Frames of the video side by side, each showing the moment under it."""
        p.fillRect(a, QColor("#0b0c0f"))
        if not self.thumbs:
            p.setPen(C_RULER)
            p.drawText(a, Qt.AlignCenter, "Reading the video's frames…")
            return
        tile_w = max(24.0, a.height() * self.thumb_aspect)
        n_tiles = max(1, int(math.ceil(a.width() / tile_w)))
        tile_w = a.width() / n_tiles
        times = self.thumb_times
        p.save()
        p.setClipRect(a)
        for k in range(n_tiles):
            t = (k + 0.5) / n_tiles * self.duration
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
        target = self.duration * 80 / px          # about one label per 80 px
        for s in (0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600):
            if s >= target:
                return float(s)
        return float(math.ceil(target / 600) * 600)
