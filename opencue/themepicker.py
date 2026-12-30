"""View ▸ Look ▸ Browse Themes: a small picture of every look. A click puts it on right
away, so the main window itself is the preview; "Back to …" returns to the look the
window was opened with. It is not a dialog that blocks: cues play on, and GO, Esc and
the other show keys keep working while it's open."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from opencue import theme

COLUMNS = 3


class LookCard(QAbstractButton):
    """One look: the cue list in its four states, GO and STOP, in that look's own colors."""

    ROWS = (("play", "▶ Playing"), ("fade", "↘ Fading"), ("sb", "→ Standby"), ("", "○ Ready"))

    def __init__(self, look: str, parent=None):
        super().__init__(parent)
        self.look = look
        self.setText(theme.name_of(look))
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)       # Space stays GO
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"Use the {theme.name_of(look)} look")
        self.restyle()

    def restyle(self) -> None:
        self.setFixedSize(theme.px(196), theme.px(134))
        self.update()

    def paintEvent(self, _e):
        def c(role):
            return theme.col(role, self.look)

        px = theme.px
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        edge = theme.col("accent" if on or self.underMouse() else "border")
        p.setPen(QPen(edge, 3 if on else 1))
        p.setBrush(c("window"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), 7, 7)

        left, width = px(10), self.width() - px(20)
        p.setPen(c("text"))
        p.setFont(theme.font(0, bold=True))
        p.drawText(QRectF(left, px(6), width, px(20)), Qt.AlignmentFlag.AlignVCenter,
                   ("✓ " if on else "") + self.text())

        p.setFont(theme.font(-1.5, bold=True))
        for k, (name, word) in enumerate((("go", "GO"), ("stop", "STOP"))):
            r = QRectF(left, px(30) + k * px(48), px(48), px(44))
            line = c(name + "_line")
            p.setPen(QPen(line, 1) if line.alpha() else Qt.PenStyle.NoPen)
            p.setBrush(c(name + "_bg"))
            p.drawRoundedRect(r, 5, 5)
            p.setPen(c(name + "_fg"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, word)

        x, w, h = left + px(54), width - px(54), px(23)
        p.setFont(theme.font(-1.5))
        for k, (state, words) in enumerate(self.ROWS):
            r = QRectF(x, px(30) + k * h, w, h)
            p.fillRect(r, c(state + "_bg") if state else c("base"))
            p.setPen(c(state + "_fg") if state else c("text"))
            p.drawText(r.adjusted(px(6), 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, words)
        p.end()


class ThemePicker(QWidget):
    def __init__(self, main):
        super().__init__(main, Qt.WindowType.Window)
        self.main = main
        self.setWindowTitle("Themes")
        self.before = theme.current()
        self.cards: dict[str, LookCard] = {}
        self.titles: list[QLabel] = []
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setSpacing(8)
        row = 0
        for title, looks in theme.groups():
            lab = QLabel(title)
            self.titles.append(lab)
            grid.addWidget(lab, row, 0, 1, COLUMNS)
            row += 1
            for k, look in enumerate(looks):
                card = LookCard(look, inner)
                card.clicked.connect(lambda _=False, v=look: self.main.set_look(v))
                grid.addWidget(card, row + k // COLUMNS, k % COLUMNS)
                self.cards[look] = card
            row += (len(looks) + COLUMNS - 1) // COLUMNS
        grid.setRowStretch(row, 1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setWidget(inner)
        self.back = QPushButton()
        self.back.clicked.connect(lambda: self.main.set_look(self.before))
        self.done = QPushButton("Close")
        self.done.clicked.connect(self.close)
        for b in (self.back, self.done):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        foot = QHBoxLayout()
        foot.addWidget(self.back)
        foot.addStretch(1)
        foot.addWidget(self.done)
        v = QVBoxLayout(self)
        v.addWidget(self.scroll, 1)
        v.addLayout(foot)
        self.restyle()

    def open(self) -> None:
        if not self.isVisible():
            self.before = theme.current()
            hint, room = self.scroll.widget().sizeHint(), self.screen().availableGeometry()
            self.resize(min(hint.width() + 50, room.width()), min(hint.height() + 80, room.height() - 60))
        self.restyle()
        self.show()
        self.raise_()
        self.activateWindow()
        self.scroll.ensureWidgetVisible(self.cards[theme.current()])

    def restyle(self) -> None:
        """A new look or text size (also when it was changed from the menu)."""
        for look, card in self.cards.items():
            card.restyle()
            card.setChecked(look == theme.current())
        for lab in self.titles:
            lab.setFont(theme.font(0, bold=True))
        self.back.setText(f"Back to {theme.name_of(self.before)}")
        self.back.setEnabled(self.before != theme.current())
