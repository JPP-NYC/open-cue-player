"""The VIDEO OUT box: a small copy of the picture the video output is showing.

The picture is copied from the output window after mpv has drawn it, so fades,
black and a frozen or wrong picture show up here too. It can't tell what happens
after the computer: a projector that is off, or a bad cable.

It works where the app draws the video itself (embedded mode, macOS; see
video.py). Off stops the copying, not just the picture; so does hiding the box.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from opencue import theme

OFF, LIVE = 0.0, 0.1              # seconds between copies
RATES = {OFF: "Off", 10.0: "Every 10 s", 5.0: "Every 5 s", 2.0: "Every 2 s", 1.0: "Every 1 s",
         LIVE: "Live"}
RATE_DEFAULT = 2.0
SLOW_MS = 15.0                    # a copy that holds up the app this long is slow...
SLOW_MAX = 5                      # ...and this many in a row turn Live off, back to stills


class _Picture(QWidget):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.image: QImage | None = None
        self.text = ""
        p = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        p.setHeightForWidth(True)
        self.setSizePolicy(p)

    def sizeHint(self) -> QSize:
        return QSize(280, 158)

    def minimumSizeHint(self) -> QSize:
        return QSize(120, 68)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return w * 9 // 16

    def show_image(self, image: QImage | None, text: str = "") -> None:
        if image is self.image and text == self.text:
            return
        self.image, self.text = image, text
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), theme.col("film_bg"))
        if self.image is not None:
            size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            r = QRect((self.width() - size.width()) // 2, (self.height() - size.height()) // 2,
                      size.width(), size.height())
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(r, self.image)
        elif self.text:
            p.setPen(theme.col("dim"))
            p.setFont(theme.font(-1))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.text)

    def mousePressEvent(self, _e):
        self.clicked.emit()


class VideoOutBox(QFrame):
    rateChanged = Signal(float)

    def __init__(self, video, cue_name):
        """`cue_name(cue_id)` gives the text for a cue ("12  Storm")."""
        super().__init__()
        self.setObjectName("videoOutBox")
        self.video = video
        self.cue_name = cue_name
        self.rate = RATE_DEFAULT
        self._seen = None             # what was on at the last refresh
        self._pick: int | None = None  # the screen clicked to, when several play
        self._image: QImage | None = None
        self._image_of = None
        self._slow = 0
        self._note = ""

        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(5)
        head = QHBoxLayout()
        head.setSpacing(2)
        self.caption = QLabel("VIDEO OUT")
        self.caption.setObjectName("videoOutCap")
        head.addWidget(self.caption)
        head.addStretch()
        self.rate_btn = QToolButton()
        self.rate_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)      # Space must stay GO
        self.rate_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.rate_btn.setToolTip("How often to copy the picture from the video output.\n"
                                 "Nothing is copied in between, nor when it's off. Live is 10 a second.")
        menu = QMenu(self.rate_btn)
        self.rate_acts = {}
        for rate, label in RATES.items():
            a = menu.addAction(label, lambda r=rate: self.choose(r))
            a.setCheckable(True)
            self.rate_acts[rate] = a
        self.rate_btn.setMenu(menu)
        head.addWidget(self.rate_btn)
        self.picture = _Picture()
        self.picture.clicked.connect(self.next_screen)
        self.line = QLabel("")
        self.line.setProperty("role", "dim")
        self.line.setTextFormat(Qt.TextFormat.PlainText)
        self.line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        v.addLayout(head)
        v.addWidget(self.picture)
        v.addWidget(self.line)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        video.previewReady.connect(self._got_image)
        video.previewFailed.connect(self._failed)
        self.set_rate(self.rate)

    # ------------------------------------------------------------ rate

    def choose(self, rate: float) -> None:
        """Picked in the drop-down."""
        self._note = ""
        self.set_rate(rate)
        self.rateChanged.emit(self.rate)

    def set_rate(self, rate: float) -> None:
        self.rate = rate if rate in RATES else RATE_DEFAULT
        self._slow = 0
        for r, a in self.rate_acts.items():
            a.setChecked(r == self.rate)
        self.rate_btn.setText(RATES[self.rate])
        self._apply()

    def _apply(self) -> None:
        """Copy only while the box is on screen and not Off."""
        self.video.set_preview(self.rate if self.isVisible() else OFF)
        if self.rate == OFF:
            self._image = None
        self._seen = None
        self.refresh()

    def showEvent(self, e):
        super().showEvent(e)
        self._apply()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._image = None
        self.video.set_preview(0.0)

    # --------------------------------------------------------- picture

    def next_screen(self) -> None:
        """Several screens are showing video: a click goes to the next one."""
        on = self.video.preview_screens()
        cur = self.video.preview_screen()
        if len(on) > 1 and cur in on:
            self._pick = on[(on.index(cur) + 1) % len(on)]
            self.video.preview_pick = self._pick
            self.refresh()

    def refresh(self) -> None:
        """Called on every tick of the main window."""
        if not self.isVisible():
            return
        index = self.video.preview_screen()
        cue_id = self.video.cue_on(index) if index is not None else None
        seen = (index, cue_id)
        if seen != self._seen:
            self._seen = seen
            self._image = None            # never leave the last cue's picture under a new name
            self.video.preview_soon()
        if index is None:
            line = "Nothing on the video screens"
        else:
            line = f"Screen {index + 1}  ·  {self.cue_name(cue_id) if cue_id else 'Black screen'}"
            n = len(self.video.preview_screens())
            if n > 1:
                line += f"  (1 of {n}: click the picture)"
        if self._note:
            line = self._note
        if self.line.text() != line:
            self.line.setText(line)
            self.line.setToolTip(line)
        if self.rate == OFF:
            self.picture.show_image(None, "Preview off")
        elif index is None:
            self.picture.show_image(None, "No video")
        else:
            self.picture.show_image(self._image, "" if self._image is not None else "…")

    def _got_image(self, index: int, image: QImage, ms: float) -> None:
        if self.rate == OFF or self._seen is None or index != self._seen[0]:
            return
        self._image = image
        self.picture.setToolTip(f"What the app drew on screen {index + 1} at "
                                f"{time.strftime('%H:%M:%S')} (the copy took {ms:.1f} ms).\n"
                                "It can't see the projector itself.")
        self.refresh()
        self._slow = self._slow + 1 if ms > SLOW_MS else 0
        if self.rate == LIVE and self._slow >= SLOW_MAX:
            self.set_rate(RATE_DEFAULT)   # for now: the choice saved in the settings stays
            self._note = "Live was slowing the video: now every 2 s"
            self.refresh()

    def _failed(self, message: str) -> None:
        self.set_rate(OFF)
        self._note = f"Preview stopped: {message}"
        self.refresh()

    def restyle(self) -> None:
        cap = theme.font(-1, bold=True)
        self.caption.setFont(cap)
        self.line.setFont(theme.font(-1))
        self.rate_btn.setFont(theme.font(-1))
        self.picture.update()
