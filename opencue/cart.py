"""The Cart: a pad of big buttons for sound effects, walk-on music, a doorbell.

Tick "In cart" on any main-list cue and it gets a button here. Clicking a
button fires the cue the way its hotkey would (its delay, ↓ and ⇊), without
moving the GO marker, so the main cue list carries on as it was. Clicking a
button that is playing stops it (with a short fade). The buttons show the
cue's color, its hotkey, and while it plays, the time left.

The window can sit on a second screen or beside the main window; Space, Esc
and the hotkeys work in it too. The web remote shows the same buttons on a
phone (opencue/remote.py), worded by `button_line()`.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from opencue import theme
from opencue.waveform import fmt_time

BUTTON_W = 190          # the grid gets one column per this many pixels of width


def _short(t: float) -> str:
    return fmt_time(max(0.0, t)).split(".")[0]


def cart_cues(show) -> list:
    """The main-list cues with "In cart" ticked, in list order."""
    return [c for c in show.cues if c.cart]


def button_line(cue, entry, verb: str = "click", hotkey: bool = True) -> tuple[str, str]:
    """What a cart button says under the cue's name, and its state: "play",
    "fade", "wait", "off" (disarmed) or "" (ready). `entry` is the cue's
    (elapsed, length, stopping) from the window's statuses, or None when it
    isn't running. The web remote uses it too, with verb="tap" and no hotkey
    (a phone has no F keys)."""
    if entry is not None:
        el, length, stopping = entry
        if el < 0:
            return f"in {-el:.1f} s", "wait"
        if stopping:
            return "fading out", "fade"
        if length:
            return f"▶ {_short(length - el)} left  ·  {verb} to stop", "play"
        return f"▶ {_short(el)}  ·  {verb} to stop", "play"
    if not cue.armed:
        return "⊘ disarmed", "off"
    return ((cue.hotkey if hotkey else "") or f"{verb} to play"), ""


class CartButton(QPushButton):
    def __init__(self, cue_id: str, parent=None):
        super().__init__(parent)
        self.cue_id = cue_id
        self.state = ""
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMinimumHeight(theme.px(78))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)


class CartWindow(QWidget):
    def __init__(self, main):
        super().__init__(main, Qt.WindowType.Window)
        self.main = main
        self.setWindowTitle("Cart")
        self.resize(820, 420)
        self.buttons: dict[str, CartButton] = {}
        self._cols = 0
        self.hint = QLabel("No cues in the cart yet. Select a cue and tick “In cart” at the "
                           "bottom of its panel: it gets a button here.")
        self.hint.setWordWrap(True)
        self.hint.setProperty("role", "dim")
        self.grid_box = QWidget()
        self.grid = QGridLayout(self.grid_box)
        self.grid.setSpacing(8)
        v = QVBoxLayout(self)
        v.addWidget(self.hint)
        v.addWidget(self.grid_box, 1)
        self.refresh()

    def cues(self) -> list:
        return cart_cues(self.main.show_)

    def refresh(self) -> None:
        """Make the buttons again (cues added to / taken out of the cart, renamed…)."""
        for b in self.buttons.values():
            b.deleteLater()
        self.buttons = {}
        cues = self.cues()
        self.hint.setVisible(not cues)
        cols = max(1, min(8, self.width() // BUTTON_W))
        self._cols = cols
        for k, c in enumerate(cues):
            b = CartButton(c.id, self.grid_box)
            b.clicked.connect(lambda _=False, cid=c.id: self.main.cart_press(cid))
            self.grid.addWidget(b, k // cols, k % cols)
            self.buttons[c.id] = b
        self.update_states({})

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if max(1, min(8, self.width() // BUTTON_W)) != self._cols:
            self.refresh()

    def update_states(self, st: dict) -> None:
        """Each tick: the time left on playing buttons, and their colors."""
        for cid, b in self.buttons.items():
            c = self.main.show_.find(cid)
            if c is None:
                continue
            head = f"{c.number}  {c.name}".strip()
            line, state = button_line(c, st.get(cid))
            text = f"{head}\n{line}"
            if b.text() != text:
                b.setText(text)
            key = (state, c.color, theme.version())
            if b.state != key:
                b.state = key
                b.setStyleSheet(self._style(state, c.color))
                b.setFont(theme.font(2, bold=True))

    @staticmethod
    def _style(state: str, color: str) -> str:
        from opencue.ui import CUE_COLORS
        edge = CUE_COLORS.get(color, ("", None))[1] or theme.hx("border")
        if state in ("play", "fade", "wait"):
            bg, fg = theme.hx(state + "_bg"), theme.hx(state + "_fg")
        else:
            bg, fg = theme.hx("button"), theme.hx("disabled" if state == "off" else "text")
        return (f"QPushButton {{ background: {bg}; color: {fg}; border: 3px solid {edge};"
                f" border-radius: 8px; padding: 6px; text-align: center; }}"
                f"QPushButton:hover {{ border-color: {theme.hx('accent')}; }}")
