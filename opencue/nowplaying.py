"""The NOW PLAYING box: what is playing, split into a VIDEO lane (one row per
screen) and an AUDIO lane (one row per cue, oldest first). The cue in the big
playing strip (a pinned cue, else the earliest one) leads its lane. Every row has
its own Pause, Fade and Stop, so one cue can be handled without the cue list.

The main window builds the rows (NowEntry) on every tick and calls
NowLanes.update(); the buttons come back as the `action` signal.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from opencue import theme
from opencue.waveform import PlayingStrip, fmt_time

MAX_ROWS = 3          # rows per lane (the strip counts as one); the rest: "+ N more"


@dataclass
class NowEntry:
    id: str
    kind: str                 # "video" or "audio"
    number: str
    name: str
    elapsed: float            # < 0: still waiting out its delay
    length: float | None
    state: str                # play, fade, paused, wait, vamp
    where: str = ""           # video: "Screen 2"
    audition: bool = False    # ▶ Play in the editor (headphones), not the show
    pinned: bool = False

    def time_text(self) -> str:
        if self.state == "wait":
            return f"in {-self.elapsed:.1f} s"
        if self.state == "vamp":
            return "⟲ vamp"
        if self.length:
            return "−" + fmt_time(max(0.0, self.length - self.elapsed)).split(".")[0]
        return fmt_time(max(0.0, self.elapsed)).split(".")[0]

    def state_word(self) -> str:
        return {"fade": "↘ fading", "paused": "⏸ paused", "wait": "◷ waiting"}.get(self.state, "")


def _time_tip(e: NowEntry) -> str:
    return f"{e.number}  {e.name}".strip()


class _Bar(QWidget):
    """A thin progress line: blue for audio, violet for video, orange while it fades."""

    def __init__(self):
        super().__init__()
        self.frac = 0.0
        self.role = "now_fill"
        self.setFixedHeight(theme.px(6))
        self.setFixedWidth(theme.px(48))

    def set(self, frac: float, role: str) -> None:
        frac = min(1.0, max(0.0, frac))
        if (round(frac, 3), role) != (round(self.frac, 3), self.role):
            self.frac, self.role = frac, role
            self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        r = QRectF(self.rect())
        p.setBrush(theme.col("now_track"))
        p.drawRoundedRect(r, 3, 3)
        if self.frac > 0:
            p.setBrush(theme.col(self.role))
            p.drawRoundedRect(QRectF(r.left(), r.top(), r.width() * self.frac, r.height()), 3, 3)


class _Elide(QLabel):
    """A label that cuts long text with … instead of growing the box."""

    def __init__(self):
        super().__init__()
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_full(self, text: str) -> None:
        if text != self._full:
            self._full = text
            self._fit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self):
        self.setText(QFontMetrics(self.font()).elidedText(self._full, Qt.ElideRight,
                                                           max(10, self.width())))


def _icon(kind: str, role: str) -> QIcon:
    """Pause bars, a play triangle or a stop square, drawn (no font has them all)."""
    n = 64
    pm = QPixmap(n, n)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(theme.col(role))
    if kind == "pause":
        p.drawRoundedRect(QRectF(14, 10, 13, 44), 3, 3)
        p.drawRoundedRect(QRectF(37, 10, 13, 44), 3, 3)
    elif kind == "play":
        p.drawPolygon(QPolygonF([QPointF(16, 8), QPointF(54, 32), QPointF(16, 56)]))
    else:
        p.drawRoundedRect(QRectF(12, 12, 40, 40), 4, 4)
    p.end()
    return QIcon(pm)


class Buttons(QWidget):
    """⏸ Pause / ▶ Resume, ↘ Fade, ■ Stop for one cue."""

    pressed = Signal(str)             # pause, fade, stop, stop_now

    def __init__(self, vertical: bool = False):
        super().__init__()
        self.vertical = vertical
        lay = QVBoxLayout(self) if vertical else QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.pause = self._btn("", "Pause this cue (it holds its place). Click again to carry on.")
        self.fade = self._btn("↘", "Fade this cue out (the Fade & GO time).")
        self.stop = self._btn("", "Stop this cue (the Stop fade). Alt+click: stop at once.")
        self._paused = False
        self.stop.setProperty("role", "stop")
        self.pause.clicked.connect(lambda: self.pressed.emit("pause"))
        self.fade.clicked.connect(lambda: self.pressed.emit("fade"))
        self.stop.clicked.connect(self._stop)
        for b in (self.pause, self.fade, self.stop):
            lay.addWidget(b)

    def _btn(self, text: str, tip: str) -> QToolButton:
        b = QToolButton()
        b.setObjectName("laneBtn")
        b.setText(text)
        b.setToolTip(tip)
        b.setAccessibleName(tip.split(" (")[0].split(".")[0])
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)        # Space must never "click" a button
        b.setAutoRaise(False)
        return b

    def _stop(self):
        alt = QApplication.keyboardModifiers() & Qt.KeyboardModifier.AltModifier
        self.pressed.emit("stop_now" if alt else "stop")

    def set_state(self, e: NowEntry) -> None:
        paused = e.state == "paused"
        if paused != self._paused:
            self._paused = paused
            self._icons()
            self.pause.setToolTip("Carry on with this cue." if paused else
                                  "Pause this cue (it holds its place). Click again to carry on.")
            self.pause.setAccessibleName("Resume this cue" if paused else "Pause this cue")
        self.pause.setEnabled(e.state != "wait")

    def _icons(self) -> None:
        self.pause.setIcon(_icon("play" if self._paused else "pause", "text"))
        self.stop.setIcon(_icon("stop", "icon_stop"))

    def restyle(self) -> None:
        f = theme.font(-1)
        for b in (self.pause, self.fade, self.stop):
            b.setFont(f)
            b.setFixedHeight(theme.px(20))
            b.setIconSize(QSize(theme.px(11), theme.px(11)))
        for b in (self.pause, self.fade, self.stop):
            b.setFixedWidth(theme.px(24))
        self._icons()


class LaneRow(QWidget):
    """One playing cue: number, [screen], name, state, progress, time, buttons."""

    action = Signal(str, str)         # cue id, what

    def __init__(self):
        super().__init__()
        self.cue_id: str | None = None
        self._where = ""
        lay = QHBoxLayout(self)
        lay.setContentsMargins(theme.px(4), 1, 0, 1)
        lay.setSpacing(theme.px(5))
        self.num = QLabel()
        self.num.setProperty("role", "dim")
        self.where = QLabel()
        self.where.setObjectName("laneWhere")
        self.name = _Elide()
        self.word = QLabel()
        self.word.setObjectName("laneWord")
        self.bar = _Bar()
        self.time = QLabel()
        self.time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.buttons = Buttons()
        self.buttons.pressed.connect(lambda what: self.cue_id and self.action.emit(self.cue_id, what))
        for w in (self.num, self.where):
            lay.addWidget(w)
        lay.addWidget(self.name, 1)
        lay.addWidget(self.word)
        lay.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.time)
        lay.addWidget(self.buttons)
        self.restyle()

    def restyle(self) -> None:
        self.num.setFont(theme.font(0, bold=True))
        self.num.setMinimumWidth(QFontMetrics(theme.font(0, bold=True)).horizontalAdvance("00"))
        self.where.setFont(theme.font(-2, bold=True))
        self.name.setFont(theme.font(0))
        self.word.setFont(theme.font(-1.5))
        tf = theme.font(-0.5, bold=True, mono=True)
        self.time.setFont(tf)
        self.time.setProperty("role", "time")
        self.time.setMinimumWidth(QFontMetrics(tf).horizontalAdvance("−0:00"))
        self.bar.setFixedSize(theme.px(48), theme.px(6))
        self.buttons.restyle()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self) -> None:
        """A narrow box (big text, small window): drop the progress line first, then
        shorten "Screen 2" to "S2", then the Fade button (Stop and Pause stay)."""
        w = self.width()
        self.bar.setVisible(w >= theme.px(320))
        self.where.setText(self._where if w >= theme.px(300) else self._where.replace("Screen ", "S"))
        self.buttons.fade.setVisible(w >= theme.px(250))

    def mousePressEvent(self, e):                      # the row itself: select the cue
        if self.cue_id and e.button() == Qt.MouseButton.LeftButton:
            self.action.emit(self.cue_id, "select")
        super().mousePressEvent(e)

    def set(self, e: NowEntry) -> None:
        self.cue_id = e.id
        self.num.setText(e.number)
        if e.where != self._where:
            self._where = e.where
            self._fit()
        self.where.setVisible(bool(e.where))
        self.name.set_full(("🎧 " if e.audition else "") + e.name + (" 📌" if e.pinned else ""))
        self.name.setToolTip(_time_tip(e))
        self.word.setText(e.state_word() if e.state != "wait" else "")
        self.word.setVisible(e.state in ("fade", "paused"))
        self.word.setProperty("state", e.state)
        frac = (e.elapsed / e.length) if e.length else (1.0 if e.elapsed >= 0 else 0.0)
        role = ("now_fading" if e.state == "fade" else "wave_off" if e.state == "paused"
                else "tl_video" if e.kind == "video" else "now_fill")
        self.bar.set(frac if e.length or e.state != "vamp" else 1.0, role)
        self.time.setText(e.time_text())
        self.buttons.set_state(e)
        op = 0.75 if e.state in ("fade", "wait") else 1.0
        if self.property("dim") != (op < 1):
            self.setProperty("dim", op < 1)
            for w in (self.name, self.num, self.time):
                w.style().unpolish(w)
                w.style().polish(w)


class _Hero(QWidget):
    """The big playing strip with its cue's buttons beside it."""

    action = Signal(str, str)

    def __init__(self, strip: PlayingStrip):
        super().__init__()
        self.strip = strip
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.px(6))
        lay.addWidget(strip, 1)
        self.buttons = Buttons(vertical=True)
        self.buttons.pressed.connect(
            lambda what: self.strip.cue_id and self.action.emit(self.strip.cue_id, what))
        lay.addWidget(self.buttons, 0, Qt.AlignmentFlag.AlignVCenter)
        self.buttons.hide()


class _Lane(QWidget):
    def __init__(self, title: str, obj: str):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)
        head = QWidget()
        head.setObjectName("laneHead")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(0, theme.px(3), 0, 1)
        self.title = QLabel(title)
        self.title.setObjectName(obj)
        self.count = QLabel()
        self.count.setProperty("role", "dim")
        hl.addWidget(self.title)
        hl.addStretch()
        hl.addWidget(self.count)
        lay.addWidget(head)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(1)
        lay.addLayout(self.body)
        self.more = QLabel()
        self.more.setProperty("role", "dim")
        self.more.hide()
        lay.addWidget(self.more)
        self.rows: list[LaneRow] = []

    def restyle(self) -> None:
        cap = theme.font(-2, bold=True)
        self.title.setFont(cap)
        self.count.setFont(theme.font(-2))
        self.more.setFont(theme.font(-2))
        for r in self.rows:
            r.restyle()


class NowLanes(QWidget):
    """VIDEO and AUDIO lanes, with the playing strip leading the lane of its cue."""

    action = Signal(str, str)         # cue id, pause / fade / stop / stop_now / select

    def __init__(self, strip: PlayingStrip):
        super().__init__()
        self.strip = strip
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.hero = _Hero(strip)
        self.hero.action.connect(self.action)
        self.video = _Lane("🎬  VIDEO", "laneVideo")
        self.audio = _Lane("🔊  AUDIO", "laneAudio")
        lay.addWidget(self.hero)              # moved into a lane while a cue plays
        lay.addWidget(self.video)
        lay.addWidget(self.audio)
        self._hero_lane: _Lane | None = None
        self.video.hide()
        self.audio.hide()
        self.restyle()

    def restyle(self) -> None:
        self.video.restyle()
        self.audio.restyle()
        self.hero.buttons.restyle()

    def visible_rows(self) -> dict[str, LaneRow]:
        """cue id -> its row (tests and the main window)."""
        return {r.cue_id: r for lane in (self.video, self.audio) for r in lane.rows
                if r.isVisible() and r.cue_id}

    def _place_hero(self, lane: _Lane | None) -> None:
        if lane is self._hero_lane:
            return
        self.layout().removeWidget(self.hero) if self._hero_lane is None else \
            self._hero_lane.body.removeWidget(self.hero)
        if lane is None:
            self.layout().insertWidget(0, self.hero)
        else:
            lane.body.insertWidget(0, self.hero)
        self._hero_lane = lane

    def update_entries(self, entries: list[NowEntry], hero: NowEntry | None) -> None:
        video = [e for e in entries if e.kind == "video"]
        audio = [e for e in entries if e.kind != "video"]
        hero_lane = None if hero is None else self.video if hero.kind == "video" else self.audio
        self._place_hero(hero_lane)
        self.hero.buttons.setVisible(hero is not None)
        self.hero.setVisible(hero is not None or not entries)    # empty: "Nothing playing"
        if hero is not None:
            self.hero.buttons.set_state(hero)
        n_screens = len({e.where for e in video})
        self.video.count.setText(f"{n_screens} screen{'s' if n_screens != 1 else ''}")
        paused = sum(e.state == "paused" for e in audio)
        self.audio.count.setText(f"{len(audio)} playing" + (f" · {paused} paused" if paused else ""))
        for lane, items in ((self.video, video), (self.audio, audio)):
            lane.setVisible(bool(items))
            rest = [e for e in items if hero is None or e.id != hero.id]
            room = MAX_ROWS - (1 if lane is hero_lane else 0)
            shown, hidden = rest[:room], rest[room:]
            while len(lane.rows) < len(shown):
                row = LaneRow()
                row.action.connect(self.action)
                lane.rows.append(row)
                lane.body.addWidget(row)
            for i, row in enumerate(lane.rows):
                if i < len(shown):
                    row.set(shown[i])
                    row.show()
                else:
                    row.hide()
                    row.cue_id = None
            lane.more.setVisible(bool(hidden))
            if hidden:
                lane.more.setText(f"      + {len(hidden)} more")
                lane.more.setToolTip("\n".join(f"{e.number}  {e.name}  ·  {e.time_text()}"
                                               for e in hidden))
