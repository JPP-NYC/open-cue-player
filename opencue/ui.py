"""The main window: GO bar, cue list, cue inspector."""

from __future__ import annotations

import copy
import math
import os
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import (QByteArray, QEvent, QModelIndex, QObject, QSettings, QSize, QStandardPaths,
                            Qt, QTimer, Signal)
from PySide6.QtGui import QAction, QActionGroup, QBrush, QColor, QFont, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSlider, QSplitter,
    QKeySequenceEdit, QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem, QToolButton,
    QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QWidgetAction,
)

from opencue import APP_NAME, __version__
from opencue import media as media_mod
from opencue.engine import AudioEngine, get_sd, rescan_devices
from opencue import midi, osc, showcontrol
from opencue.checks import check_show
from opencue.history import History
from opencue.model import (CONTROL_KINDS, FADE_SHAPES, SHOW_EXT, VOLUME_FLOOR, Cue, Show,
                           clean_markers, clean_volume_points, gain_db, group_length, volume_at,
                           join_row, kind_for_path, new_row_id, parse_time, spans_clash,
                           playlist_passes, make_show_file, output_choices, output_label,
                           parse_output)
from opencue.timeline import MIN_KEEP, GroupTimeline, Lane, TimelineZoom
from opencue.timeline_window import TimelineWindow
from opencue.video import STILL_EXTS, VideoOutput
from opencue import theme
from opencue.nowplaying import NowEntry, NowLanes
from opencue.videoout import RATE_DEFAULT, VideoOutBox
from opencue.undogo import UNDO_WINDOW, UndoGo
from opencue.updates import RELEASES_PAGE, UpdateChecker, how_to_update, is_newer
from opencue.waveform import MIN_LEN, PlayingStrip, WaveformView, fmt_time

ROLE_ID = Qt.ItemDataRole.UserRole
ROLE_KIND = Qt.ItemDataRole.UserRole + 1
ROLE_COLOR = Qt.ItemDataRole.UserRole + 2        # the cue's own color, "#rrggbb" or None

COLS = ["", "#", "Name", "Then", "Type", "Out", "Length", "Fade in", "Fade out", "Level", "Status"]
(C_PLAYHEAD, C_NUM, C_NAME, C_THEN, C_TYPE, C_OUT, C_LEN, C_FI, C_FO, C_LEVEL,
 C_STATUS) = range(11)

TEXT_INPUTS = (QLineEdit, QAbstractSpinBox, QPlainTextEdit)  # Space types, Esc leaves the field

RESERVED_KEYS = {Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape,
                 Qt.Key.Key_Tab, Qt.Key.Key_Backtab, Qt.Key.Key_Backspace, Qt.Key.Key_Delete,
                 Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right,
                 Qt.Key.Key_PageUp, Qt.Key.Key_PageDown, Qt.Key.Key_Home, Qt.Key.Key_End,
                 Qt.Key.Key_F1}


def hotkey_text(combo) -> str:
    """A key press (QKeyCombination) as saved: 'F5', 'Shift+A', '7'. Keypad keys
    count as the same key."""
    from PySide6.QtGui import QKeySequence
    mods = combo.keyboardModifiers() & ~Qt.KeyboardModifier.KeypadModifier
    return QKeySequence(combo.key() | mods).toString(QKeySequence.SequenceFormat.PortableText)

# row colors: value saved in the show -> (menu label, swatch)
CUE_COLORS = {
    "": ("No color", None),
    "red": ("Red", "#c62828"),
    "orange": ("Orange", "#e65100"),
    "yellow": ("Yellow", "#c49000"),
    "green": ("Green", "#2e7d32"),
    "blue": ("Blue", "#1565c0"),
    "purple": ("Purple", "#7b1fa2"),
}
_SWATCHES: dict = {}


def color_swatch(color: str):
    """A small colored square for menus and the color picker."""
    key = (color, theme.version())
    if key not in _SWATCHES:
        from PySide6.QtGui import QIcon, QPixmap
        pm = QPixmap(14, 14)
        hexc = CUE_COLORS.get(color, ("", None))[1]
        pm.fill(QColor(hexc) if hexc else Qt.GlobalColor.transparent)
        if not hexc:
            p = QPainter(pm)
            p.setPen(theme.col("dim"))
            p.drawRect(0, 0, 13, 13)
            p.drawLine(2, 11, 11, 2)
            p.end()
        _SWATCHES[key] = QIcon(pm)
    return _SWATCHES[key]


def control_auto_name(cue, show=None) -> str:
    """The name a Stop / Fade / Network / MIDI cue gets until the user types their own."""
    if cue.kind == "network":
        dev = showcontrol.find_device(show, cue.params.get("device", "")) if show else None
        return showcontrol.describe_network(dev, cue.params)
    if cue.kind == "midi":
        return showcontrol.describe_midi(cue.params)
    t = cue.stop_target.strip()
    if cue.is_fade:
        lvl = "silence" if cue.fade_level <= -60 else f"{cue.fade_level:g} dB"
        return f"Fade cue {t} to {lvl}" if t else "Fade cue"
    if cue.kind == "memo":
        return "Memo"
    if cue.kind == "wait":
        return f"Wait {cue.fade_out:g} s"
    if cue.kind == "start":
        return f"Start cue {t}" if t else "Start cue"
    if cue.kind == "devamp":
        return f"Devamp cue {t}" if t else "Devamp all"
    return f"Stop cue {t}" if t else "Stop all"


# what the panel and the list call each control cue: kind -> (Type column, target label)
CONTROL_LABELS = {
    "stop": ("Stop", "Stops cue #"),
    "fade": ("Fade", "Fades cue #"),
    "memo": ("Memo", ""),
    "wait": ("Wait", ""),
    "start": ("Start", "Starts cue #"),
    "devamp": ("Devamp", "Devamps cue #"),
}


_TOOL_ICONS: dict = {}


def tool_icon(name: str):
    """Small line icons for the tool row under GO / STOP."""
    key = (name, theme.version())
    if key in _TOOL_ICONS:
        return _TOOL_ICONS[key]
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtGui import QIcon, QPen, QPixmap, QPolygonF
    pm = QPixmap(22, 22)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    fg = theme.col("icon")
    pen = QPen(fg, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if name == "add":                       # plus, with a little note head
        p.drawLine(QPointF(8, 4), QPointF(8, 16))
        p.drawLine(QPointF(2, 10), QPointF(14, 10))
        p.setBrush(fg)
        p.drawEllipse(QPointF(17, 17), 2.6, 2.0)
        p.drawLine(QPointF(19.4, 17), QPointF(19.4, 9))
    elif name == "stop":                    # red square
        p.setPen(QPen(theme.col("icon_stop"), 2.2))
        p.drawRoundedRect(QRectF(5, 5, 12, 12), 2, 2)
    elif name == "fade":                    # a level line ramping down
        p.drawPolyline(QPolygonF([QPointF(3, 6), QPointF(8, 6), QPointF(15, 15), QPointF(19, 15)]))
        p.setPen(QPen(fg, 1.2))
        p.drawLine(QPointF(3, 18.5), QPointF(19, 18.5))
    elif name == "network":                 # a sender and two receivers, linked
        p.setBrush(fg)
        for x, y in ((5, 11), (17, 5), (17, 17)):
            p.drawEllipse(QPointF(x, y), 2.2, 2.2)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(7, 10), QPointF(15, 6))
        p.drawLine(QPointF(7, 12), QPointF(15, 16))
    elif name == "midi":                    # a 5-pin DIN socket
        p.drawEllipse(QPointF(11, 11), 8, 8)
        p.setBrush(fg)
        for x, y in ((6.5, 11.5), (15.5, 11.5), (8, 7.8), (14, 7.8), (11, 6.5)):
            p.drawEllipse(QPointF(x, y), 1.1, 1.1)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(9.5, 17), QPointF(12.5, 17))
    elif name in ("up", "down"):
        y0, y1 = (14, 7) if name == "up" else (8, 15)
        p.drawPolyline(QPolygonF([QPointF(5, y0), QPointF(11, y1), QPointF(17, y0)]))
    elif name == "group":                   # bracket around three rows
        for y in (6, 11, 16):
            p.drawLine(QPointF(9, y), QPointF(18, y))
        p.drawPolyline(QPolygonF([QPointF(6, 4), QPointF(4, 4), QPointF(4, 18), QPointF(6, 18)]))
    elif name == "playlist":                # the letters "Pl", as asked for
        f = QFont(theme.mono_named("DejaVu Sans Mono"))   # its "l" has a tail, so it can't read as "I"
        f.setStyleHint(QFont.StyleHint.Monospace)
        f.setPixelSize(13)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(0, 0, 22, 22), Qt.AlignmentFlag.AlignCenter, "Pl")
        p.setPen(QPen(fg, 1.2))
        p.drawLine(QPointF(4, 19.5), QPointF(18, 19.5))
    elif name == "ungroup":                 # rows sliding out of the bracket
        p.drawLine(QPointF(9, 6), QPointF(18, 6))
        p.drawLine(QPointF(12, 11), QPointF(20, 11))
        p.drawLine(QPointF(9, 16), QPointF(18, 16))
        p.setPen(QPen(fg, 1.6, Qt.PenStyle.DashLine))
        p.drawPolyline(QPolygonF([QPointF(6, 4), QPointF(4, 4), QPointF(4, 18), QPointF(6, 18)]))
    elif name == "goto":                    # arrow jumping to a marker
        p.drawLine(QPointF(3, 11), QPointF(14, 11))
        p.drawPolyline(QPolygonF([QPointF(10, 7), QPointF(14, 11), QPointF(10, 15)]))
        p.drawLine(QPointF(18, 4), QPointF(18, 18))
    elif name == "play":                    # outlined play triangle
        p.drawPolygon(QPolygonF([QPointF(7, 5), QPointF(17, 11), QPointF(7, 17)]))
    elif name == "black":                   # a screen, filled black
        p.setBrush(QColor("#000000"))
        p.drawRect(QRectF(3, 4, 16, 11))
        p.drawLine(QPointF(8, 18.5), QPointF(14, 18.5))
    elif name in ("undo", "redo"):          # curved arrow
        from PySide6.QtGui import QPainterPath
        path = QPainterPath()
        if name == "undo":
            path.moveTo(17, 17)
            path.cubicTo(18, 9, 12, 6, 5, 9)
            p.drawPath(path)
            p.drawPolyline(QPolygonF([QPointF(8, 4.5), QPointF(4.5, 9.2), QPointF(9.5, 12)]))
        else:
            path.moveTo(5, 17)
            path.cubicTo(4, 9, 10, 6, 17, 9)
            p.drawPath(path)
            p.drawPolyline(QPolygonF([QPointF(14, 4.5), QPointF(17.5, 9.2), QPointF(12.5, 12)]))
    elif name == "lock":                    # padlock
        p.drawRoundedRect(QRectF(4.5, 10, 13, 9), 1.5, 1.5)
        from PySide6.QtGui import QPainterPath
        path = QPainterPath()
        path.moveTo(7.5, 10)
        path.lineTo(7.5, 7)
        path.cubicTo(7.5, 2.5, 14.5, 2.5, 14.5, 7)
        path.lineTo(14.5, 10)
        p.drawPath(path)
        p.setBrush(fg)
        p.drawEllipse(QPointF(11, 14.5), 1.3, 1.3)
    elif name == "check":                   # clipboard with a tick
        p.drawRoundedRect(QRectF(4.5, 4, 13, 15.5), 1.5, 1.5)
        p.drawLine(QPointF(8.5, 3), QPointF(13.5, 3))
        p.setPen(QPen(theme.col("ok"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPolyline(QPolygonF([QPointF(7.5, 12), QPointF(10, 14.5), QPointF(14.5, 9)]))
    elif name == "settings":                # gear
        import math
        p.setBrush(fg)
        p.setPen(Qt.PenStyle.NoPen)
        for k in range(8):
            a = k * math.pi / 4
            cx, cy = 11 + 7.2 * math.cos(a), 11 + 7.2 * math.sin(a)
            p.drawEllipse(QPointF(cx, cy), 2.1, 2.1)
        p.drawEllipse(QPointF(11, 11), 6.4, 6.4)
        p.setBrush(theme.col("window"))
        p.drawEllipse(QPointF(11, 11), 2.6, 2.6)
    p.end()
    _TOOL_ICONS[key] = QIcon(pm)
    return _TOOL_ICONS[key]


# GO key choices: setting value -> (label, Qt keys, mpv key names)
GO_KEYS = {
    "space": ("Space", (Qt.Key.Key_Space,), ("SPACE",)),
    "enter": ("Enter", (Qt.Key.Key_Return, Qt.Key.Key_Enter), ("ENTER", "KP_ENTER")),
    "pagedown": ("Page Down (clicker)", (Qt.Key.Key_PageDown,), ("PGDWN",)),
}

THEN_MODES = ["none", "follow", "continue"]
THEN_LABELS = {
    "none": "Just this cue",
    "follow": "When it ends, start the next cue",
    "continue": "Start the next cue at the same time",
}
_THEN_ICONS: dict = {}


def then_icon(mode: str):
    """● just this cue,  ↓ start the next when done,  ⇊ start the next together."""
    key = (mode, theme.version())
    if key in _THEN_ICONS:
        return _THEN_ICONS[key]
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QIcon, QPen, QPixmap, QPolygonF
    size = 20
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if mode == "none":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.col("then_none"))
        p.drawEllipse(QPointF(10, 10), 5.5, 5.5)
    else:
        col = theme.col("trim") if mode == "follow" else theme.col("then_cont")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)

        def arrow(y0, y1, shaft=True):
            if shaft:
                p.setPen(QPen(col, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
                p.drawLine(QPointF(10, y0), QPointF(10, y1 - 5))
                p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([QPointF(4.5, y1 - 6), QPointF(15.5, y1 - 6), QPointF(10, y1)]))
        if mode == "follow":
            arrow(2, 18)
        else:
            arrow(2, 11, shaft=False)
            arrow(10, 19, shaft=False)
    p.end()
    _THEN_ICONS[key] = QIcon(pm)
    return _THEN_ICONS[key]


def screen_choices() -> list[tuple[str, int]]:
    out = []
    for i, sc in enumerate(QApplication.screens()):
        g = sc.geometry()
        out.append((f"Screen {i + 1}: {sc.name()} ({g.width()}×{g.height()})", i))
    return out

# status text kinds (colors come from the look: theme.py)
TXT_ERROR = "error"
TXT_DIM = "dim"


def set_role(widget, role: str) -> None:
    """Color a label by its role in the look (dim, faint, error, warn, ok); "" = normal text."""
    widget.setProperty("role", role)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def tint(role: str, text: str) -> str:
    """Rich text in one of the look's colors."""
    return f"<span style='color:{theme.hx(role)}'>{text}</span>"


EDIT_STOP_FADE = 0.1          # Edit mode, "GO stays": GO on a playing cue stops it this fast
REVERSE_BLOCK = 1 << 18       # Reverse writes this many frames at a time (bounded memory)


def data_dir() -> Path:
    d = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))
    d.mkdir(parents=True, exist_ok=True)
    return d


def untitled_autosave() -> Path:
    return data_dir() / ("untitled-autosave" + SHOW_EXT)


def fmt_len(t):
    if t is None:
        return ""
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m)}:{s:04.1f}"


def human_bytes(n: int) -> str:
    """1500 -> "1.5 KB", 3_400_000_000 -> "3.4 GB" (1000s, the way Finder counts)."""
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n} bytes" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000
    return ""


# ======================================================================
# Settings
# ======================================================================

class Settings:
    def __init__(self):
        # OPENCUE_SETTINGS=<file.ini> keeps settings in that file instead: the
        # tests use it, so a test run never changes the real preferences (on a
        # Mac QSettings ignores XDG_CONFIG_HOME and writes to ~/Library/Preferences).
        path = os.environ.get("OPENCUE_SETTINGS")
        self.q = (QSettings(path, QSettings.Format.IniFormat) if path
                  else QSettings("OpenCuePlayer", "OpenCuePlayer"))

    def _get(self, key, default, typ):
        v = self.q.value(key, default)
        try:
            if typ is bool:
                return v in (True, "true", "1", 1)
            return typ(v)
        except (TypeError, ValueError):
            return default

    audio_device = property(lambda s: s._get("audio/device", "", str),
                            lambda s, v: s.q.setValue("audio/device", v))
    blocksize = property(lambda s: s._get("audio/blocksize", 512, int),
                         lambda s, v: s.q.setValue("audio/blocksize", v))
    rate = property(lambda s: s._get("audio/rate", 48000, int),
                    lambda s, v: s.q.setValue("audio/rate", v))
    stop_fade = property(lambda s: s._get("show/stop_fade", 1.0, float),
                         lambda s, v: s.q.setValue("show/stop_fade", v))
    fade_go = property(lambda s: s._get("show/fade_go", 2.0, float),
                       lambda s, v: s.q.setValue("show/fade_go", v))
    fade_others_new = property(lambda s: s._get("show/fade_others_new", True, bool),
                               lambda s, v: s.q.setValue("show/fade_others_new", bool(v)))
    fade_others_time = property(lambda s: s._get("show/fade_others_time", 3.0, float),
                                lambda s, v: s.q.setValue("show/fade_others_time", v))
    pause_fade = property(lambda s: s._get("show/pause_fade", 0.5, float),
                          lambda s, v: s.q.setValue("show/pause_fade", v))
    double_go = property(lambda s: s._get("show/double_go", 0.3, float),
                         lambda s, v: s.q.setValue("show/double_go", v))
    midi_in = property(lambda s: s._get("control/midi_in", "", str),
                       lambda s, v: s.q.setValue("control/midi_in", v))
    midi_out = property(lambda s: s._get("control/midi_out", "", str),
                        lambda s, v: s.q.setValue("control/midi_out", v))
    midi_go = property(lambda s: s._get("control/midi_go", "", str),
                       lambda s, v: s.q.setValue("control/midi_go", v))
    midi_stop = property(lambda s: s._get("control/midi_stop", "", str),
                         lambda s, v: s.q.setValue("control/midi_stop", v))
    msc_follow = property(lambda s: s._get("control/msc_follow", False, bool),
                          lambda s, v: s.q.setValue("control/msc_follow", v))
    msc_device = property(lambda s: s._get("control/msc_device", 127, int),
                          lambda s, v: s.q.setValue("control/msc_device", v))
    osc_in = property(lambda s: s._get("control/osc_in", False, bool),
                      lambda s, v: s.q.setValue("control/osc_in", v))
    osc_port = property(lambda s: s._get("control/osc_port", 53000, int),
                        lambda s, v: s.q.setValue("control/osc_port", v))
    follow_eos = property(lambda s: s._get("control/follow_eos", False, bool),
                          lambda s, v: s.q.setValue("control/follow_eos", v))
    osc_allow = property(lambda s: s._get("control/allow", "", str),
                         lambda s, v: s.q.setValue("control/allow", v))
    remote_on = property(lambda s: s._get("control/remote_on", False, bool),
                         lambda s, v: s.q.setValue("control/remote_on", v))
    remote_port = property(lambda s: s._get("control/remote_port", 8088, int),
                           lambda s, v: s.q.setValue("control/remote_port", v))
    remote_pin = property(lambda s: s._get("control/remote_pin", "", str),
                          lambda s, v: s.q.setValue("control/remote_pin", v))
    audition = property(lambda s: s._get("audio/audition", "", str),
                        lambda s, v: s.q.setValue("audio/audition", v))
    show_mode = property(lambda s: s._get("show/show_mode", False, bool),
                         lambda s, v: s.q.setValue("show/show_mode", v))
    look = property(lambda s: theme.valid(s._get("look/theme", "dark", str)),
                    lambda s, v: s.q.setValue("look/theme", v))
    text_scale = property(lambda s: theme.valid_scale(s._get("look/text_scale", 100, int)),
                          lambda s, v: s.q.setValue("look/text_scale", int(v)))

    @property
    def go_key(self) -> str:
        v = self._get("show/go_key", "space", str)
        return v if v in GO_KEYS else "space"

    @go_key.setter
    def go_key(self, v):
        self.q.setValue("show/go_key", v)

    advance_on_end = property(lambda s: s._get("show/advance_on_end", True, bool),
                              lambda s, v: s.q.setValue("show/advance_on_end", v))
    # Edit mode: GO plays the cue at the marker and the marker stays on it (Show Mode moves on)
    edit_go_stays = property(lambda s: s._get("show/edit_go_stays", True, bool),
                             lambda s, v: s.q.setValue("show/edit_go_stays", bool(v)))
    last_show = property(lambda s: s._get("show/last", "", str),
                         lambda s, v: s.q.setValue("show/last", v))
    channels = property(lambda s: s._get("audio/channels", 2, int),
                        lambda s, v: s.q.setValue("audio/channels", v))
    cache_limit_gb = property(lambda s: max(0, s._get("cache/limit_gb", 0, int)),
                              lambda s, v: s.q.setValue("cache/limit_gb", int(v)))
    video_keep_black = property(lambda s: s._get("video/keep_black", False, bool),
                                lambda s, v: s.q.setValue("video/keep_black", v))
    preview_box = property(lambda s: s._get("video/preview_box", True, bool),
                           lambda s, v: s.q.setValue("video/preview_box", v))
    preview_rate = property(lambda s: s._get("video/preview_rate", RATE_DEFAULT, float),
                            lambda s, v: s.q.setValue("video/preview_rate", float(v)))
    @property
    def video_windowed(self) -> bool:
        """Video in a window (for testing). Automatic until the user ticks or unticks it
        in Settings: a window with one monitor, full screen as soon as there are two.
        (Before 0.15 the box was saved with every OK, so an old "on" from a time with one
        monitor stuck after a projector was plugged in: those old values are ignored.)"""
        if self._get("video/windowed_chosen", False, bool):
            return self._get("video/windowed", False, bool)
        return len(QApplication.screens()) < 2

    @video_windowed.setter
    def video_windowed(self, v):
        self.q.setValue("video/windowed", bool(v))
        self.q.setValue("video/windowed_chosen", True)
    video_screen = property(lambda s: s._get("video/screen", 1 if len(QApplication.screens()) > 1 else 0, int),
                            lambda s, v: s.q.setValue("video/screen", v))


def resolve_device(name: str):
    """Saved device name -> PortAudio device index (None = system default)."""
    sd = get_sd() if name else None
    if not name or sd is None:
        return None
    try:
        for i, d in enumerate(sd.query_devices()):
            if d["max_output_channels"] >= 2 and d["name"] == name:
                return i
    except Exception:
        pass
    return None


# ======================================================================
# Background media loading
# ======================================================================

class MediaManager(QObject):
    changed = Signal(str)                      # a file finished loading (or failed)
    visualReady = Signal(str)                  # a video's frames / soundtrack are ready
    frameReady = Signal(str, float, bytes)     # an exact preview frame (path, time, JPEG)
    _done = Signal(str, object, str, int)
    _visual_done = Signal(str, object, str)

    def __init__(self, rate: int):
        super().__init__()
        self.rate = rate
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.gen = 0
        self.audio: dict[str, media_mod.AudioAsset] = {}
        self.video: dict[str, float | None] = {}
        self.errors: dict[str, str] = {}
        self.pending: set[str] = set()
        self.visuals: dict[str, media_mod.VideoVisual] = {}
        self.visual_errors: dict[str, str] = {}
        self.visual_pending: set[str] = set()
        self.visual_pool = ThreadPoolExecutor(max_workers=1)   # one video at a time
        self.frame_pool = ThreadPoolExecutor(max_workers=1)
        self._frame_want: dict[str, float] = {}
        self.cache_limit = 0                       # bytes, 0 = no limit (Settings ▸ Disk cache)
        self.keep: set[str] = set()                # the open show's files: never trimmed
        self.cache_pool = ThreadPoolExecutor(max_workers=1)
        self._trim_queued = False
        self._done.connect(self._on_done)
        self._visual_done.connect(self._on_visual_done)

    # ---------------------------------------------------------------- video editor

    def request_visual(self, cue: Cue) -> None:
        """Frames + soundtrack for the video editor (asked for when a video cue is selected)."""
        path = cue.path
        if path in self.visuals or path in self.visual_pending or path in self.visual_errors:
            return
        self.visual_pending.add(path)
        self.visual_pool.submit(self._visual_work, path)

    def _visual_work(self, path):
        try:
            self._visual_done.emit(path, media_mod.video_visual(path), "")
        except media_mod.MediaError as exc:
            self._visual_done.emit(path, None, str(exc))
        except Exception as exc:                         # noqa: BLE001
            self._visual_done.emit(path, None, f"Couldn't read the video ({exc})")

    def _on_visual_done(self, path, res, err):
        self.visual_pending.discard(path)
        if err:
            self.visual_errors[path] = err
        else:
            self.visuals[path] = res
            if self.video.get(path) is None:
                self.video[path] = res.duration
        self.visualReady.emit(path)

    def request_frame(self, path: str, t: float) -> None:
        """Ask for the exact frame at t; only the newest request per file is delivered."""
        self._frame_want[path] = t
        self.frame_pool.submit(self._frame_work, path, t)

    def _frame_work(self, path, t):
        if self._frame_want.get(path) != t:
            return                                      # a newer request came in
        data = media_mod.frame_at(path, t, 240)
        if data and self._frame_want.get(path) == t:
            self.frameReady.emit(path, t, data)

    def request(self, cue: Cue, force: bool = False) -> None:
        path = cue.path
        if not force and (path in self.audio or path in self.video or path in self.pending):
            return
        if force:
            self.audio.pop(path, None)
            self.video.pop(path, None)
            self.visuals.pop(path, None)
            self.visual_errors.pop(path, None)
        self.errors.pop(path, None)
        self.pending.add(path)
        self.pool.submit(self._work, path, cue.kind, self.gen)

    def _work(self, path, kind, gen):
        try:
            if kind == "audio":
                res = media_mod.load_audio(path, self.rate)
            else:
                res = media_mod.probe_duration(path)
            self._done.emit(path, res, "", gen)
        except media_mod.MediaError as exc:
            self._done.emit(path, None, str(exc), gen)
        except Exception as exc:                         # noqa: BLE001
            self._done.emit(path, None, f"Could not read the file ({exc})", gen)

    def _on_done(self, path, res, err, gen):
        if gen != self.gen:
            return
        self.pending.discard(path)
        if err:
            self.errors[path] = err
        elif isinstance(res, media_mod.AudioAsset):
            self.audio[path] = res
        else:
            self.video[path] = res
        if not self.pending:
            self.trim_cache()                     # a new decode may have pushed it over
        self.changed.emit(path)

    def in_use(self) -> set[str]:
        """Every file the open show uses or that is loaded right now."""
        return (self.keep | set(self.audio) | set(self.video) | self.pending
                | set(self.visuals) | self.visual_pending)

    def trim_cache(self) -> None:
        """Keep the disk cache under the size limit, in the background, never
        removing what the open show uses."""
        if self.cache_limit <= 0 or self._trim_queued:
            return
        self._trim_queued = True
        self.cache_pool.submit(self._trim_work, self.in_use(), self.rate, self.cache_limit)

    def _trim_work(self, paths, rate, limit):
        try:
            self._trim_queued = False
            media_mod.trim_cache(limit, media_mod.keys_in_use(paths, rate))
        except Exception:                                # noqa: BLE001
            pass                                         # the cache is only a cache

    def state(self, cue: Cue) -> str:
        if cue.path in self.pending:
            return "loading"
        if cue.path in self.errors:
            return "error"
        if cue.path in self.audio or cue.path in self.video:
            return "ready"
        return "unknown"

    def duration(self, cue: Cue) -> float | None:
        if cue.kind == "audio":
            a = self.audio.get(cue.path)
            return a.duration if a else None
        return self.video.get(cue.path)

    def prune(self, show) -> None:
        """Forget the files a newly opened show doesn't use. Each decoded file
        stays mapped into memory while it is listed here, so without this every
        show opened since start-up kept its audio (and video frames) loaded."""
        keep = {c.path for c in show.media_cues()}
        self.keep = keep
        for d in (self.audio, self.video, self.errors, self.visuals, self.visual_errors):
            for path in [p for p in d if p not in keep]:
                del d[path]
        for path in [p for p in self._frame_want if p not in keep]:
            del self._frame_want[path]

    def set_rate(self, rate: int) -> None:
        self.rate = rate
        self.gen += 1
        self.audio.clear()
        self.pending.clear()
        self.errors.clear()

    def shutdown(self):
        for pool in (self.pool, self.visual_pool, self.frame_pool, self.cache_pool):
            pool.shutdown(wait=False, cancel_futures=True)


# ======================================================================
# Widgets
# ======================================================================

class CueRowDelegate(QStyledItemDelegate):
    """Shades a group's rows and indents the names of the cues in it. A row that is
    playing, fading or next up keeps its own color."""

    INDENT = 20

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if (option.backgroundBrush.style() == Qt.BrushStyle.NoBrush
                and self.parent().group_place(index)[0]):
            option.backgroundBrush = QBrush(theme.col("group_bg"))

    def paint(self, painter, option, index):
        if index.column() == C_NAME and index.parent().isValid():
            # the row's color fills the indent too; only the words move over
            brush = index.data(Qt.ItemDataRole.BackgroundRole)
            if option.state & QStyle.StateFlag.State_Selected:
                brush = QBrush(theme.col("sb_bg"))
            elif brush is None or brush.style() == Qt.BrushStyle.NoBrush:
                brush = QBrush(theme.col("group_bg"))
            painter.fillRect(option.rect, brush)
            option = QStyleOptionViewItem(option)
            option.rect = option.rect.adjusted(theme.px(self.INDENT), 0, 0, 0)
        super().paint(painter, option, index)


class CueTree(QTreeWidget):
    filesDropped = Signal(list, object, int)    # paths, group id (or None), insert index
    orderChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(len(COLS))
        self.setHeaderLabels(COLS)
        self.setRootIsDecorated(True)
        self.setIndentation(16)
        self.setIconSize(QSize(18, 18))
        self.setUniformRowHeights(True)
        self.setAlternatingRowColors(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(True)
        self.setAcceptDrops(True)
        self.setItemDelegate(CueRowDelegate(self))
        self.locked = False                   # Show Mode: no dragging, no dropping files
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        h = self.header()
        h.setStretchLastSection(True)
        h.setSectionResizeMode(C_NAME, QHeaderView.ResizeMode.Stretch)
        self.restyle()

    COL_WIDTHS = ((C_PLAYHEAD, 28), (C_NUM, 50), (C_THEN, 84), (C_TYPE, 62), (C_OUT, 64), (C_LEN, 70),
                  (C_FI, 68), (C_FO, 74), (C_LEVEL, 64), (C_STATUS, 200))

    def restyle(self):
        """The look's text size: a bigger font, wider columns."""
        self.setFont(theme.font(1.5))
        if getattr(self, "_widths_at", None) != theme.scale():
            self._widths_at = theme.scale()
            grow = 0.4 + 0.6 * theme.scale() / 100     # short numbers: less room than the words
            for col, w in self.COL_WIDTHS:
                self.setColumnWidth(col, theme.px(w) if col == C_STATUS else int(w * grow))

    @staticmethod
    def is_group_item(item) -> bool:
        return item is not None and item.data(0, ROLE_KIND) == "group"

    def group_place(self, index) -> tuple[bool, bool]:
        """(the row belongs to a group with cues in it, it is the last row shown of it)."""
        parent = index.parent()
        if parent.isValid():
            return True, index.row() == self.model().rowCount(parent) - 1
        first = index.siblingAtColumn(0)
        has_cues = self.model().rowCount(first) > 0
        return has_cues, has_cues and not self.isExpanded(first)

    def drawRow(self, painter, option, index):
        """An open group: a bracket down the left of its cues, and a line where it ends.
        The bracket is beside the rows' own colors, so it shows while they play."""
        super().drawRow(painter, option, index)
        in_group, last = self.group_place(index)
        child = index.parent().isValid()
        if not in_group or (last and not child):            # not a group, or a closed one
            return
        head = index.parent() if child else index.siblingAtColumn(0)
        line = QColor(head.data(ROLE_COLOR) or theme.col("group_line"))
        top, bottom, gutter = option.rect.top(), option.rect.bottom() + 1, self.columnWidth(C_PLAYHEAD)
        x, thick = 6 - self.header().offset(), 4
        if not child:                                       # just under the group's arrow
            painter.fillRect(x, bottom - 5, thick, 5, line)
            return
        painter.fillRect(x - 6, top, gutter, bottom - top, theme.col("group_bg"))
        painter.fillRect(x, top, thick, bottom - top - (4 if last else 0), line)
        if last:
            painter.fillRect(x, bottom - 8, gutter - 12, thick, line)
            painter.fillRect(0, bottom - 1, self.viewport().width(), 1, line)

    def file_target(self, e) -> tuple:
        """Where dropped files go: (group id or None, index in that list)."""
        pos = e.position().toPoint()
        item = self.itemAt(pos)
        if item is None:
            return None, self.topLevelItemCount()
        rect = self.visualItemRect(item)
        frac = (pos.y() - rect.top()) / max(1, rect.height())
        parent = item.parent()
        if parent is not None:                              # on a cue inside a group
            i = parent.indexOfChild(item)
            return parent.data(0, ROLE_ID), i + (1 if frac > 0.5 else 0)
        row = self.indexOfTopLevelItem(item)
        if self.is_group_item(item):
            if 0.25 <= frac <= 0.75:                       # onto the group: add inside it
                return item.data(0, ROLE_ID), item.childCount()
            if frac > 0.75 and item.isExpanded() and item.childCount():
                return item.data(0, ROLE_ID), 0
        return None, row + (1 if frac > 0.5 else 0)

    def _group_into_group(self, e) -> bool:
        """Groups and Stop cues can't go inside groups."""
        if not any(self.is_group_item(i) or i.data(0, ROLE_KIND) in CONTROL_KINDS
                   for i in self.selectedItems()):
            return False
        target = self.itemAt(e.position().toPoint())
        if target is None:
            return False
        pos = self.dropIndicatorPosition()
        if pos == QAbstractItemView.DropIndicatorPosition.OnItem:
            return self.is_group_item(target)
        return target.parent() is not None

    def set_locked(self, on: bool):
        self.locked = on
        self.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop if on
                             else QAbstractItemView.DragDropMode.InternalMove)
        self.setAcceptDrops(not on)

    def dragEnterEvent(self, e):
        if self.locked:
            e.ignore()
            return
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            return
        super().dragMoveEvent(e)
        if self._group_into_group(e):
            e.ignore()

    def dropEvent(self, e):
        if self.locked:
            e.ignore()
            return
        if e.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
            e.acceptProposedAction()
            group_id, index = self.file_target(e)
            self.filesDropped.emit(paths, group_id, index)
            return
        if self._group_into_group(e):
            e.ignore()
            return
        super().dropEvent(e)
        self.orderChanged.emit()


class JumpField(QLineEdit):
    """'Go to cue' box: Enter = stand by on that cue, Shift/Ctrl+Enter = play it now."""
    submitted = Signal(bool)          # True = play now

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            mods = e.modifiers()
            self.submitted.emit(bool(mods & (Qt.KeyboardModifier.ShiftModifier |
                                             Qt.KeyboardModifier.ControlModifier)))
            return
        super().keyPressEvent(e)


class JumpDialog(QDialog):
    """Ctrl+J: jump the GO marker to any cue (Enter), or play it now (Shift+Enter)."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Go to cue")
        self.setModal(False)
        self.field = JumpField()
        self.field.setPlaceholderText("cue number or part of a name")
        self.field.setMinimumWidth(240)
        self.info = QLabel("")
        set_role(self.info, "dim")
        self.standby_btn = QPushButton("Stand by  (Enter)")
        self.play_btn = QPushButton("▶ Play now  (Shift+Enter)")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Go to cue:"))
        lay.addWidget(self.field)
        lay.addWidget(self.info)
        row = QHBoxLayout()
        row.addWidget(self.standby_btn)
        row.addWidget(self.play_btn)
        lay.addLayout(row)
        self.field.textChanged.connect(self._preview)
        self.field.submitted.connect(self._go)
        self.standby_btn.clicked.connect(lambda: self._go(False))
        self.play_btn.clicked.connect(lambda: self._go(True))

    def _preview(self, text):
        self.info.setText(self.main.jump_preview_text(text))

    def _go(self, play: bool):
        if self.main.jump(self.field.text(), play):
            self.field.clear()
            self.hide()

    def open_box(self):
        self.field.clear()
        self.info.setText("")
        self.show()
        self.raise_()
        self.activateWindow()
        self.field.setFocus()


class Meter(QWidget):
    """One bar per output channel, -60..0 dBFS, numbered underneath."""

    BAR, GAP = 10, 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.set_channels(2)
        self.setToolTip("Output level per output")

    def set_channels(self, n: int):
        self.levels = [0.0] * n
        self.restyle()

    def restyle(self):
        n = len(self.levels)
        self.setFixedWidth(theme.px(12) + n * theme.px(self.BAR + self.GAP))
        self.setMinimumHeight(theme.px(84))
        self.update()

    def set_levels(self, peaks):
        import math
        for i in range(len(self.levels)):
            v = float(peaks[i]) if i < len(peaks) else 0.0
            db = 20 * math.log10(v) if v > 1e-6 else -120
            x = min(1.0, max(0.0, (db + 60) / 60))
            self.levels[i] = max(x, self.levels[i] - 0.04)   # gentle fall-back
        self.update()

    def paintEvent(self, _e):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bw = theme.line()
        p.setPen(QPen(theme.col("border"), bw))
        p.setBrush(theme.col("panel"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(bw / 2, bw / 2, -bw / 2, -bw / 2), 8, 8)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setFont(theme.font(size=7))
        fh = p.fontMetrics().height()
        bar, gap = theme.px(self.BAR), theme.px(self.GAP)
        top, bottom = theme.px(10), self.height() - fh - theme.px(8)
        for i, lv in enumerate(self.levels):
            x = theme.px(6) + i * (bar + gap)
            p.fillRect(x, top, bar, bottom - top, theme.col("m_track"))
            h = int((bottom - top) * lv)
            col = theme.col("m_ok" if lv < 0.85 else "m_hot" if lv < 0.98 else "m_clip")
            p.fillRect(x, bottom - h, bar, h, col)
            p.setPen(theme.col("dim"))
            p.drawText(x - 3, bottom + 2, bar + 6, fh, Qt.AlignmentFlag.AlignCenter, str(i + 1))


class BigButton(QPushButton):
    """GO and STOP: the word, big, with its key underneath. Colors: theme.py (goBtn, stopBtn)."""

    def __init__(self, text: str, name: str, tip: str, width: int, size: float = 24):
        super().__init__()
        self.word_size = size
        self.setObjectName(name)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)          # Space must never "click" a button
        self.setToolTip(tip)
        self.setAccessibleName(text)
        self.base_width = width
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(0)
        self.word = QLabel(text)
        self.key = QLabel("")
        for lab in (self.word, self.key):
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lab.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addStretch()
        lay.addWidget(self.word)
        lay.addWidget(self.key)
        lay.addStretch()
        self.key.hide()
        self.restyle()

    def set_key(self, key: str) -> None:
        self.key.setText(key)
        self.key.setVisible(bool(key))

    def restyle(self) -> None:
        self.word.setFont(theme.font(size=self.word_size, bold=True))
        self.key.setFont(theme.font(-0.5))
        grow = 0.5 + theme.scale() / 200              # half as fast as the text
        self.setFixedWidth(int(self.base_width * grow))
        self.setMinimumHeight(theme.px(84))


class Inspector(QFrame):
    """Edit the selected cue: name, level, trims, fades, waveform."""

    edited = Signal(object, bool)     # cue, level_only

    def __init__(self, main, parent=None):
        super().__init__(parent)
        self.main = main
        self.cue: Cue | None = None
        self.duration: float | None = None
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._loading = False

        self.number = QLineEdit()
        self.number.setMaximumWidth(70)
        self.name = QLineEdit()
        self.color = QComboBox()
        for value, (label, _hex) in CUE_COLORS.items():
            self.color.addItem(color_swatch(value), label, value)
        self.color.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.color.setToolTip("Row color, to spot this cue in the list")
        self.flag_btn = QToolButton()
        self.flag_btn.setText("⚑")
        self.flag_btn.setCheckable(True)
        self.flag_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.flag_btn.setToolTip("Flag this cue to come back to it later\n"
                                 "(Show ▸ Check Show lists the flagged cues)")
        self.flag_btn.setObjectName("flagBtn")
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Notes for this cue: what to watch for, who calls it… "
                                      "(shown in the STANDBY box when this cue is next)")
        self.notes.setMaximumHeight(52)
        self.notes.setTabChangesFocus(True)
        self.file_label = QLabel()
        set_role(self.file_label, "dim")
        self.file_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.replace_btn = QPushButton("Replace file…")

        self.level_slider = QSlider(Qt.Orientation.Horizontal)
        self.level_slider.setRange(-120, 12)                    # half-dB steps
        self.level_slider.setMinimumWidth(160)
        self.level = QDoubleSpinBox()
        self.level.setRange(-60, 6)
        self.level.setSingleStep(0.5)
        self.level.setDecimals(1)
        self.level.setSuffix(" dB")
        self.level.setSpecialValueText("silent")
        self.auto_box = QCheckBox("Auto")
        self.auto_box.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.auto_label = QLabel()
        set_role(self.auto_label, "dim")
        self.auto_label.setMinimumWidth(90)

        def secs(maxv=86400.0):
            s = QDoubleSpinBox()
            s.setRange(0, maxv)
            s.setDecimals(2)
            s.setSingleStep(0.1)
            s.setSuffix(" s")
            s.setKeyboardTracking(False)
            return s
        self.start = secs()
        self.end = secs()
        self.end.setSpecialValueText("end of file")
        self.fade_in = secs(600)
        self.fade_out = secs(600)
        self.delay = secs(3600)
        self.delay.setToolTip("Blank time between GO and this cue starting.\n"
                              "In a group: when this cue starts after the group's GO.")
        self.reset_btn = QPushButton("Reset trims")
        self.lbl_shape = QLabel("Fade shape")
        self.shape = QComboBox()
        for value, label in FADE_SHAPES.items():
            self.shape.addItem(label, value)
        self.shape.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.shape.setToolTip("How the fade in and fade out move:\n"
                              "Smooth: gentle start, natural to the ear (the usual)\n"
                              "Linear: the same change every second\n"
                              "S-curve: slow at both ends\n"
                              "Equal power: for crossfades (two cues overlapping stay as loud)")
        self.vamp_box = QCheckBox("Vamp")
        self.vamp_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.vamp_box.setToolTip(
            "Loop a section until a Devamp cue: when the playhead reaches 'to', it jumps back\n"
            "to 'from' and keeps going round. A Devamp cue (or Devamp now) lets it play on to\n"
            "the end. Handy for underscoring that waits for a line, or a vamp before a song.\n"
            "Right-click the waveform to set the loop from there.")
        self.vamp_from = secs()
        self.lbl_vamp_to = QLabel("to")
        self.vamp_to = secs()
        for w_ in (self.vamp_from, self.vamp_to):
            w_.setFixedWidth(110)
        self.fade_others_box = QCheckBox("Fade out other audio")
        self.fade_others_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fade_others_box.setToolTip(
            "When this cue starts, any other audio already playing fades out over this\n"
            "time and stops (like Fade && GO, but just for audio and set on this cue).\n"
            "Untick it for sound effects that play over the music.\n"
            "Cues started with it (its group, ⇊) keep playing. Video isn't touched.\n"
            "Settings sets whether new audio cues start with this ticked.")
        self.fade_others_time = secs(60)
        self.fade_others_time.setFixedWidth(90)
        self.fade_others_time.setToolTip(self.fade_others_box.toolTip())
        self.devamp_btn = QPushButton("Devamp now")
        self.devamp_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.devamp_btn.setToolTip("While it plays: stop looping and play on to the end")

        self.lbl_then = QLabel("Then")
        self.then_combo = QComboBox()
        for mode in THEN_MODES:
            self.then_combo.addItem(then_icon(mode), THEN_LABELS[mode], mode)
        self.then_combo.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.then_combo.setToolTip("What happens after this cue:\n"
                                   "● nothing  ·  ↓ when it ends, start the next cue  ·  "
                                   "⇊ start the next cue at the same time")
        self.lbl_wait = QLabel("after")
        self.then_wait = secs(3600)
        self.then_wait.setFixedWidth(110)
        self.then_wait.setToolTip("Blank time after this cue ends, before the next cue starts")
        self.lbl_goto = QLabel("Go to cue #")
        self.goto = QLineEdit()
        self.goto.setPlaceholderText("next")
        self.goto.setFixedWidth(70)
        self.goto.setToolTip(
            "Where the show goes after this cue.\n"
            "Empty: the next cue in the list.\n"
            "A cue number: go there instead —\n"
            "  ●  the GO marker jumps there and waits for GO\n"
            "  ↓  when this cue ends: Go and play (type this cue's own number to loop it),\n"
            "      or Go and wait (the GO marker goes there and waits for GO)\n"
            "  ⇊  it plays at the same time as this cue")
        self.goto_action = QComboBox()
        self.goto_action.addItem("Go and play", "play")
        self.goto_action.addItem("Go and wait", "wait")
        self.goto_action.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.goto_action.setToolTip(
            "What happens at the \"Go to cue\" cue:\n"
            "  Go and play — it plays (when this cue ends with ↓, or at the same time with ⇊)\n"
            "  Go and wait — the GO marker goes there and waits for GO\n"
            "                (with ↓: when this cue ends by itself; until then GO\n"
            "                 still fires the next cue in the list)")
        self.goto_info = QLabel("")
        set_role(self.goto_info, "dim")
        self.stop_target = QLineEdit()
        self.stop_target.setPlaceholderText("everything")
        self.stop_target.setFixedWidth(90)
        self.stop_target.setToolTip("Leave empty to stop everything that is playing,\n"
                                    "or type a cue number to stop just that cue (or group).")
        self.stop_info = QLabel("")
        set_role(self.stop_info, "dim")
        self.stop_row = QWidget()
        sr = QHBoxLayout(self.stop_row)
        sr.setContentsMargins(0, 0, 0, 0)
        self.lbl_target = QLabel("Stops cue #")
        sr.addWidget(self.lbl_target)
        sr.addWidget(self.stop_target)
        sr.addWidget(self.stop_info, 1)
        self.stop_row.hide()

        # Network / MIDI cue panel: what it sends
        def combo():
            c = QComboBox()
            c.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            return c

        def spin(lo, hi, tip=""):
            b = QSpinBox()
            b.setRange(lo, hi)
            b.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            b.setToolTip(tip)
            return b
        self.net_dev = combo()
        self.net_dev.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.net_dev.setToolTip("Where it goes: the devices are listed in Show ▸ Network Devices")
        self.net_cmd = combo()
        self.net_cmd.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.lbl_na, self.net_a = QLabel("Cue #"), QLineEdit()
        self.lbl_nb, self.net_b = QLabel("List #"), QLineEdit()
        for e in (self.net_a, self.net_b):
            e.setMaximumWidth(80)
        self.net_b.setPlaceholderText("current")
        self.net_text = QLineEdit()
        self.net_text.setPlaceholderText("/address argument argument…   e.g.  /eos/chan/1/at 50")
        self.net_devs_btn = QPushButton("Devices…")
        self.net_devs_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.net_devs_btn.clicked.connect(lambda: self.main.edit_network_devices())
        self.net_box = QWidget()
        nb = QHBoxLayout(self.net_box)
        nb.setContentsMargins(0, 0, 0, 0)
        for w in (QLabel("Send to"), self.net_dev, self.net_cmd, self.lbl_na, self.net_a,
                  self.lbl_nb, self.net_b):
            nb.addWidget(w)
        nb.addWidget(self.net_text, 4)
        nb.addStretch(1)
        nb.addWidget(self.net_devs_btn)

        self.midi_msg = combo()
        for key, label in showcontrol.MIDI_MESSAGES.items():
            self.midi_msg.addItem(label, key)
        self.lbl_mch, self.midi_ch = QLabel("Channel"), spin(1, 16)
        self.lbl_mnum, self.midi_num = QLabel("Program"), spin(0, 127, "0–127. Some devices count "
                                                                     "programs from 1: then type one less.")
        self.lbl_mval, self.midi_val = QLabel("Value"), spin(0, 127)
        self.lbl_mdev, self.midi_dev = QLabel("Device ID"), spin(0, 127, "The desk's MSC device ID "
                                                                         "(127 = all devices)")
        self.lbl_mcue, self.midi_cue = QLabel("Cue #"), QLineEdit()
        self.lbl_mlist, self.midi_list = QLabel("List #"), QLineEdit()
        for e in (self.midi_cue, self.midi_list):
            e.setMaximumWidth(80)
        self.midi_cue.setPlaceholderText("next")
        self.midi_list.setPlaceholderText("current")
        self.midi_hex = QLineEdit()
        self.midi_hex.setPlaceholderText("bytes in hex, e.g.  B0 14 7F")
        self.midi_box = QWidget()
        mb = QHBoxLayout(self.midi_box)
        mb.setContentsMargins(0, 0, 0, 0)
        for w in (QLabel("Send"), self.midi_msg, self.lbl_mch, self.midi_ch, self.lbl_mnum,
                  self.midi_num, self.lbl_mval, self.midi_val, self.lbl_mdev, self.midi_dev,
                  self.lbl_mcue, self.midi_cue, self.lbl_mlist, self.midi_list):
            mb.addWidget(w)
        mb.addWidget(self.midi_hex, 1)
        mb.addStretch()

        self.send_btn = QPushButton("▶  Send now")
        self.send_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.send_btn.setToolTip("Send it right now, to test (doesn't move the GO marker)")
        self.send_btn.clicked.connect(lambda: self.cue and self.main._send_now(self.cue))
        self.send_info = QLabel("")
        self.send_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.send_row = QWidget()
        sv = QVBoxLayout(self.send_row)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.addWidget(self.net_box)
        sv.addWidget(self.midi_box)
        sl = QHBoxLayout()
        sl.addWidget(self.send_btn)
        sl.addWidget(self.send_info, 1)
        sv.addLayout(sl)
        self.send_row.hide()
        self._send_widgets = [self.net_dev, self.net_cmd, self.net_a, self.net_b, self.net_text,
                              self.midi_msg, self.midi_ch, self.midi_num, self.midi_val,
                              self.midi_dev, self.midi_cue, self.midi_list, self.midi_hex,
                              self.net_devs_btn]

        # triggers: a hotkey and / or a MIDI message fire this cue
        self.hotkey = QKeySequenceEdit()
        self.hotkey.setMaximumSequenceLength(1)
        self.hotkey.setClearButtonEnabled(True)
        self.hotkey.setMaximumWidth(140)
        self.hotkey.setToolTip("Click here and press a key (F2–F12, a letter, a number, with Shift or "
                               "Alt if you like).\nThat key then fires this cue, wherever the GO "
                               "marker is.")
        self.midi_trig = QLabel("—")
        set_role(self.midi_trig, "dim")
        self.learn_btn = QPushButton("Learn")
        self.learn_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.learn_btn.setToolTip("Click, then play the note / press the pad or button on your MIDI "
                                  "device:\nthat message will fire this cue.")
        self.unlearn_btn = QToolButton()
        self.unlearn_btn.setText("✕")
        self.unlearn_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.unlearn_btn.setToolTip("No MIDI trigger")
        self.trig_row = QWidget()
        tr = QHBoxLayout(self.trig_row)
        tr.setContentsMargins(0, 0, 0, 0)
        tr.addWidget(QLabel("Hotkey"))
        tr.addWidget(self.hotkey)
        tr.addSpacing(14)
        tr.addWidget(QLabel("MIDI"))
        tr.addWidget(self.learn_btn)
        tr.addWidget(self.unlearn_btn)
        tr.addWidget(self.midi_trig, 1)
        self.cart_box = QCheckBox("In cart")
        self.cart_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cart_box.setToolTip("Put this cue on a button in the Cart window (Show ▸ Cart):\n"
                                 "a pad of sound effects you can fire at any time, without\n"
                                 "moving the GO marker. Click a playing button to stop it.")
        self.armed_box = QCheckBox("Armed")
        self.armed_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.armed_box.setToolTip("Untick to disarm: GO, hotkeys and triggers pass over this cue\n"
                                  "without playing it (its ↓ and ⇊ still carry on). ▶ Play still\n"
                                  "auditions it. Handy to leave a cue out for one rehearsal.")
        tr.addWidget(self.cart_box)
        tr.addWidget(self.armed_box)

        # group panel: how its cues play
        self.group_mode = QComboBox()
        self.group_mode.addItem("All together", "all")
        self.group_mode.addItem("One after another (playlist)", "playlist")
        self.group_mode.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.group_mode.setToolTip(
            "All together: GO starts every cue in the group (each after its own delay).\n"
            "One after another: GO plays the first cue, and each next one starts\n"
            "when the one before it ends. Drag a cue right in the timeline for a gap.")
        self.loop_count = QSpinBox()
        self.loop_count.setRange(1, 99)
        self.loop_count.setPrefix("×")
        self.loop_count.setSpecialValueText("off")       # 1 = the list plays once
        self.loop_count.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.loop_count.setMinimumWidth(70)
        self.loop_count.setToolTip("How many times the whole list plays, then the playlist ends.\n"
                                   "off = once, ×2 = twice, ×3 = three times… (arrows or type a number)")
        self.loop_box = QCheckBox("Forever")
        self.loop_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.loop_box.setToolTip("Start again from the top after the last cue, until it's stopped")
        self.shuffle_box = QCheckBox("Shuffle")
        self.shuffle_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.shuffle_box.setToolTip("Play the cues in a random order (a new order each time round)")
        self.group_info = QLabel("")
        set_role(self.group_info, "dim")
        self.group_row = QWidget()
        gr = QHBoxLayout(self.group_row)
        gr.setContentsMargins(0, 0, 0, 0)
        gr.addWidget(QLabel("Plays"))
        gr.addWidget(self.group_mode)
        gr.addSpacing(8)
        gr.addWidget(QLabel("Loop"))
        gr.addWidget(self.loop_count)
        gr.addWidget(self.loop_box)
        gr.addSpacing(8)
        gr.addWidget(self.shuffle_box)
        gr.addWidget(self.group_info, 1)
        self.group_row.hide()
        self._group_row_layout = gr

        self.route_label = QLabel("Output")
        self.route = QComboBox()
        self.route.setMinimumWidth(150)
        self.route.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.route_all = QPushButton("Use for all audio cues")

        self.wave = WaveformView()
        self.zoom_out_btn = QToolButton()
        self.zoom_out_btn.setText("−")
        self.zoom_out_btn.setToolTip("Zoom out (Ctrl+wheel on the waveform).\n"
                                     "When zoomed in, Shift+wheel (or the wheel) moves along the file.")
        self.zoom_in_btn = QToolButton()
        self.zoom_in_btn.setText("+")
        self.zoom_in_btn.setToolTip("Zoom in, around the green point (Ctrl+wheel: around the mouse).\n"
                                    "When zoomed in, Shift+wheel (or the wheel) moves along the file.")
        self.zoom_fit_btn = QToolButton()
        self.zoom_fit_btn.setText("Fit")
        self.zoom_fit_btn.setToolTip("Show the whole file")
        self.zoom_label = QLabel("Whole file")
        set_role(self.zoom_label, "dim")
        for b in (self.zoom_out_btn, self.zoom_in_btn, self.zoom_fit_btn):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.zoom_out_btn.clicked.connect(lambda: self.wave.zoom_by(1 / 1.6))
        self.zoom_in_btn.clicked.connect(lambda: self.wave.zoom_by(1.6))
        self.zoom_fit_btn.clicked.connect(self.wave.fit)
        self.wave.viewChanged.connect(self._view_changed)
        self.timeline = GroupTimeline()
        tl_scroll = QScrollArea()
        tl_scroll.setWidgetResizable(True)
        tl_scroll.setFrameShape(QFrame.Shape.NoFrame)
        tl_scroll.setWidget(self.timeline)
        self.tl_scroll = tl_scroll
        # all the group's cues at once, with their waveforms, lanes as tall as there is room;
        # zoom in (−, +, Fit, Ctrl+wheel) to line them up
        self.tl_zoom = TimelineZoom(self.timeline, tl_scroll, self, fit_lanes=True)
        self._tl_group: str | None = None
        self.preview = QLabel()
        self.preview.setFixedSize(256, 144)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setObjectName("preview")
        self.preview.setToolTip("The frame at the green point (or at the start marker)")
        self.preview_caption = QLabel("")
        set_role(self.preview_caption, "dim")
        self.preview_caption.setWordWrap(True)
        self.preview_caption.setFixedWidth(256)
        self.preview_box = QWidget()
        pv = QVBoxLayout(self.preview_box)
        pv.setContentsMargins(6, 0, 0, 0)
        pv.addWidget(self.preview)
        pv.addWidget(self.preview_caption)
        pv.addStretch()
        self.preview_box.hide()
        self._preview_t: float | None = None
        self._thumb_cache: dict = {}            # path -> [QImage]
        page = QWidget()
        pl = QHBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(self.wave, 1)
        pl.addWidget(self.preview_box)
        self.view_stack = QStackedWidget()
        self.view_stack.addWidget(page)
        self.view_stack.addWidget(tl_scroll)
        self.play_btn = QPushButton("▶  Play")
        self.play_btn.setToolTip("Plays this cue without moving the GO position.\n"
                                 "Starts from the green listening point if you clicked the waveform.")
        self.stop_btn = QPushButton("■  Stop it")
        self.marker_btn = QPushButton("◆  Marker")
        self.marker_btn.setToolTip("Add a marker (M): where the red playhead is while the cue plays\n"
                                   "(tap it on the beat), otherwise at the green point.\n"
                                   "Right-click the waveform for more: add here, rename, delete.")
        self.pin_box = QCheckBox("Pin at top")
        self.pin_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.pin_box.setToolTip("While this cue plays, the waveform strip at the top of the window\n"
                                "stays on it until it ends, even when other cues start after it.\n"
                                "(Without a pin, the strip shows the earliest cue still playing.)")
        self.timeline_btn = QPushButton("Timeline window…")
        self.timeline_btn.setToolTip("Open this group in its own big, resizable window\n"
                                     "(on a second screen, say): the same timeline (Ctrl+Shift+T)")
        self.timeline_btn.clicked.connect(lambda: self.main.open_timeline())
        for b in (self.play_btn, self.stop_btn, self.replace_btn, self.reset_btn, self.route_all,
                  self.marker_btn, self.timeline_btn):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        for s in (self.start, self.end, self.fade_in, self.fade_out, self.delay):
            s.setFixedWidth(130)
        self.level.setFixedWidth(100)
        self.level_slider.setMaximumWidth(420)

        g = QGridLayout(self)
        g.setContentsMargins(10, 8, 10, 8)
        g.addWidget(QLabel("Cue #"), 0, 0)
        g.addWidget(self.number, 0, 1)
        g.addWidget(QLabel("Name"), 0, 2)
        g.addWidget(self.name, 0, 3, 1, 3)
        cf = QHBoxLayout()
        cf.setSpacing(4)
        cf.addWidget(self.color)
        cf.addWidget(self.flag_btn)
        g.addLayout(cf, 0, 6)
        fr = QHBoxLayout()
        fr.setSpacing(4)
        fr.addWidget(self.file_label, 1)
        for w_ in (self.zoom_out_btn, self.zoom_in_btn, self.zoom_fit_btn, self.zoom_label):
            fr.addWidget(w_)
        g.addLayout(fr, 1, 0, 1, 6)
        g.addWidget(self.replace_btn, 1, 6)
        g.addWidget(self.stop_row, 1, 0, 1, 7)
        g.addWidget(self.send_row, 1, 0, 1, 7)
        g.addWidget(self.group_row, 1, 0, 1, 7)

        self.level_label = QLabel("Level")
        g.addWidget(self.level_label, 2, 0)
        lv = QHBoxLayout()
        lv.addWidget(self.level_slider, 1)
        lv.addWidget(self.level)
        lv.addSpacing(8)
        lv.addWidget(self.auto_box)
        lv.addWidget(self.auto_label)
        g.addLayout(lv, 2, 1, 1, 4)
        rt = QHBoxLayout()
        rt.addStretch()
        rt.addWidget(self.route_label)
        rt.addWidget(self.route)
        rt.addWidget(self.route_all)
        g.addLayout(rt, 2, 5, 1, 2)
        self.lbl_start, self.lbl_end = QLabel("Start"), QLabel("End")
        self.lbl_fi, self.lbl_fo = QLabel("Fade in"), QLabel("Fade out")
        self.lbl_delay = QLabel("Delay")
        g.addWidget(self.lbl_start, 3, 0)
        g.addWidget(self.start, 3, 1)
        g.addWidget(self.lbl_end, 3, 2)
        g.addWidget(self.end, 3, 3)
        g.addWidget(self.reset_btn, 3, 4)
        g.addWidget(self.lbl_fi, 4, 0)
        g.addWidget(self.fade_in, 4, 1)
        g.addWidget(self.lbl_fo, 4, 2)
        g.addWidget(self.fade_out, 4, 3)
        dl = QHBoxLayout()
        dl.addWidget(self.lbl_delay)
        dl.addWidget(self.delay)
        g.addLayout(dl, 4, 4)
        for w_ in self.tl_zoom.widgets():
            self._group_row_layout.addWidget(w_)
        self._group_row_layout.addSpacing(8)
        self._group_row_layout.addWidget(self.timeline_btn)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(self.pin_box)
        btns.addWidget(self.marker_btn)
        btns.addWidget(self.play_btn)
        btns.addWidget(self.stop_btn)
        g.addLayout(btns, 3, 5, 1, 2)
        th = QHBoxLayout()
        th.addWidget(self.lbl_then)
        th.addWidget(self.then_combo)
        th.addWidget(self.lbl_wait)
        th.addWidget(self.then_wait)
        th.addSpacing(18)
        th.addWidget(self.lbl_goto)
        th.addWidget(self.goto)
        th.addWidget(self.goto_action)
        th.addWidget(self.goto_info, 1)
        g.addWidget(self.lbl_shape, 5, 0)
        g.addWidget(self.shape, 5, 1)
        vr = QHBoxLayout()
        vr.addWidget(self.vamp_box)
        vr.addWidget(self.vamp_from)
        vr.addWidget(self.lbl_vamp_to)
        vr.addWidget(self.vamp_to)
        vr.addWidget(self.devamp_btn)
        vr.addStretch()
        vr.addWidget(self.fade_others_box)
        vr.addWidget(self.fade_others_time)
        g.addLayout(vr, 5, 2, 1, 5)
        g.addLayout(th, 6, 0, 1, 7)
        g.addWidget(self.view_stack, 7, 0, 1, 7)
        self.lbl_notes = QLabel("Notes")
        g.addWidget(self.lbl_notes, 8, 0, Qt.AlignmentFlag.AlignTop)
        g.addWidget(self.notes, 8, 1, 1, 6)
        self.lbl_trig = QLabel("Triggers")
        g.addWidget(self.lbl_trig, 9, 0)
        g.addWidget(self.trig_row, 9, 1, 1, 6)
        g.setRowStretch(7, 1)
        g.setColumnStretch(5, 1)
        # what a group's panel hides (it only has name, level, timeline)
        self.media_only = [self.file_label, self.replace_btn, self.route_label, self.route,
                           self.route_all, self.lbl_start, self.start, self.lbl_end, self.end,
                           self.reset_btn, self.lbl_fi, self.fade_in, self.lbl_fo,
                           self.fade_out, self.lbl_delay, self.delay, self.marker_btn,
                           self.pin_box, self.zoom_out_btn, self.zoom_in_btn, self.zoom_fit_btn,
                           self.zoom_label]
        # audio cues only: fade shape and vamp
        self.audio_only = [self.lbl_shape, self.shape, self.vamp_box, self.vamp_from,
                           self.lbl_vamp_to, self.vamp_to, self.devamp_btn,
                           self.fade_others_box, self.fade_others_time]

        self.group_mode.activated.connect(self._group_opts_changed)
        self.shape.activated.connect(self._shape_changed)
        self.fade_others_box.clicked.connect(self._fade_others_changed)
        self.fade_others_time.valueChanged.connect(self._fade_others_changed)
        self.vamp_box.clicked.connect(self._vamp_toggled)
        self.vamp_from.valueChanged.connect(self._vamp_edited)
        self.vamp_to.valueChanged.connect(self._vamp_edited)
        self.devamp_btn.clicked.connect(lambda: self.cue and self.main.devamp(self.cue))
        self.cart_box.clicked.connect(self._cart_changed)
        self.armed_box.clicked.connect(lambda on: self.cue and self.main.set_armed([self.cue], on))
        self.net_dev.activated.connect(self._net_dev_changed)
        self.net_cmd.activated.connect(self._send_edited)
        self.midi_msg.activated.connect(self._send_edited)
        for e in (self.net_a, self.net_b, self.net_text, self.midi_cue, self.midi_list, self.midi_hex):
            e.editingFinished.connect(self._send_edited)
        for b in (self.midi_ch, self.midi_num, self.midi_val, self.midi_dev):
            b.valueChanged.connect(self._send_edited)
        self.hotkey.editingFinished.connect(self._hotkey_edited)
        self.hotkey.keySequenceChanged.connect(lambda _s: self._hotkey_edited())
        self.learn_btn.clicked.connect(self._learn_midi)
        self.unlearn_btn.clicked.connect(lambda: self.cue and self.main.set_midi_trigger(self.cue, ""))
        self.loop_box.clicked.connect(self._group_opts_changed)
        self.loop_count.valueChanged.connect(self._group_opts_changed)
        self.shuffle_box.clicked.connect(self._group_opts_changed)
        self.color.activated.connect(self._color_changed)
        self.flag_btn.clicked.connect(self._flag_changed)
        self.notes.textChanged.connect(self._notes_changed)
        self.number.editingFinished.connect(self._text_edited)
        self.name.editingFinished.connect(self._text_edited)
        self.level_slider.valueChanged.connect(lambda v: self.level.setValue(v / 2))
        self.level.valueChanged.connect(self._level_changed)
        self.auto_box.toggled.connect(self._auto_toggled)
        for s in (self.start, self.end, self.fade_in, self.fade_out):
            s.valueChanged.connect(self._times_edited)
        self.delay.valueChanged.connect(self._delay_edited)
        self.then_combo.activated.connect(self._then_changed)
        self.then_wait.valueChanged.connect(self._then_wait_changed)
        self.goto.editingFinished.connect(self._goto_edited)
        self.stop_target.editingFinished.connect(self._stop_target_edited)
        self.stop_target.textChanged.connect(self._stop_preview)
        self.goto.textChanged.connect(self._goto_preview)
        self.goto_action.activated.connect(self._goto_action_changed)
        self.timeline.delayChanged.connect(self._timeline_delay)
        self.timeline.slid.connect(self._timeline_slid)
        self.timeline.endTrimmed.connect(lambda cid, end: self.main.set_lane_end(cid, end))
        self.timeline.cueClicked.connect(lambda cid: self.main.select_cue(cid))
        self.timeline.lanePicked.connect(lambda cid: self.main.lane_picked(cid))
        self.timeline.laneMenu.connect(lambda cid, where: self.main.lane_menu(cid, where))
        self.timeline.rowChanged.connect(lambda cid, other: self.main.move_lane_to_row(cid, other))
        self.timeline.fadesChanged.connect(lambda cid, fi, fo: self.main.set_lane_fades(cid, fi, fo))
        self.timeline.slipped.connect(lambda cid, start, end: self.main.set_lane_slip(cid, start, end))
        self.timeline.notice.connect(lambda msg: self.main.flash(msg))
        self.timeline.seekRequested.connect(
            lambda t: self.cue and self.cue.is_group and self.main.play_group_from(self.cue, t))
        self.timeline.playFrom.connect(
            lambda t: self.cue and self.cue.is_group and self.main.play_group_from(self.cue, t))
        self.wave.trimsChanged.connect(self._wave_edited)
        self.wave.markersChanged.connect(self._markers_dragged)
        self.wave.markerEdit.connect(self.edit_marker)
        self.wave.menuRequested.connect(self._wave_menu)
        self.wave.volumeChanged.connect(self._volume_dragged)
        self.wave.pointEdit.connect(self.edit_volume_point)
        self.marker_btn.clicked.connect(lambda: self.add_marker())
        self.pin_box.clicked.connect(self._pin_changed)
        self.wave.cursorMoved.connect(self._cursor_moved)
        self.wave.playFrom.connect(
            lambda t: self.cue and self.main.fire(self.cue, from_pos=t, audition=True))
        self.reset_btn.clicked.connect(self._reset)
        self.replace_btn.clicked.connect(lambda: self.main.replace_file(self.cue))
        self.play_btn.clicked.connect(self._play)
        self.stop_btn.clicked.connect(lambda: self.cue and self.main.stop_cue(self.cue))
        self.route.activated.connect(self._route_changed)
        self.route_all.clicked.connect(lambda: self.cue and self.main.route_to_all(self.cue))
        self.set_cue(None)

    # ------------------------------------------------------------ Network / MIDI cues

    def _fill_send(self):
        c = self.cue
        p = c.params
        if c.kind == "network":
            self.net_box.show()
            self.midi_box.hide()
            self.net_dev.clear()
            for d in self.main.show_.network:
                label = showcontrol.DEVICE_TYPES.get(d.get("type"), ("",))[0]
                self.net_dev.addItem(f"{d['name']}  ({label})", d["name"])
            i = self.net_dev.findData(p.get("device", ""))
            if i < 0 and p.get("device"):
                self.net_dev.addItem(f"{p['device']} (not in the device list)", p["device"])
                i = self.net_dev.count() - 1
            if self.net_dev.count() == 0:
                self.net_dev.addItem("No devices yet: click Devices…", "")
                i = 0
            self.net_dev.setCurrentIndex(max(0, i))
            self._fill_net_commands()
            key = "cue" if p.get("cmd") == "fire" else "num"
            self.net_a.setText(str(p.get(key, "")))
            self.net_b.setText(str(p.get("list", "")))
            self.net_text.setText(p.get("text", ""))
        else:
            self.net_box.hide()
            self.midi_box.show()
            self.midi_msg.setCurrentIndex(max(0, self.midi_msg.findData(p.get("msg", "pc"))))
            self.midi_ch.setValue(int(p.get("ch", 1)))
            self.midi_num.setValue(int(p.get("num", 0)))
            self.midi_val.setValue(int(p.get("val", 127)))
            self.midi_dev.setValue(int(p.get("dev", 1)))
            self.midi_cue.setText(str(p.get("cue", "")))
            self.midi_list.setText(str(p.get("list", "")))
            self.midi_hex.setText(p.get("hex", ""))
        self._send_fields()

    def _device(self):
        return showcontrol.find_device(self.main.show_, self.net_dev.currentData() or "")

    def _fill_net_commands(self):
        dev = self._device()
        kind = dev.get("type", "osc") if dev else "osc"
        self.net_cmd.clear()
        for key, label in showcontrol.NET_COMMANDS.get(kind, {}).items():
            self.net_cmd.addItem(label, key)
        i = self.net_cmd.findData(self.cue.params.get("cmd", "")) if self.cue else -1
        self.net_cmd.setCurrentIndex(max(0, i))

    def _send_fields(self):
        """Show only the boxes the chosen command / message needs, and what it will send."""
        c = self.cue
        if c is None or not c.is_send:
            return
        if c.kind == "network":
            dev = self._device()
            kind = dev.get("type", "osc") if dev else "osc"
            cmd = self.net_cmd.currentData() or "custom"
            a = {("eos", "fire"): "Cue #", ("eos", "macro"): "Macro #", ("x32", "scene"): "Scene #",
                 ("wing", "item"): "Show item #"}.get((kind, cmd))
            self.lbl_na.setText(a or "")
            for w in (self.lbl_na, self.net_a):
                w.setVisible(bool(a))
            self.net_a.setToolTip({"Scene #": "00 to 99, as numbered on the X32 / M32",
                                   "Show item #": "Its number in the show list open on the Wing\n"
                                                  "(a show must be open on the console)"}.get(a, ""))
            for w in (self.lbl_nb, self.net_b):
                w.setVisible(kind == "eos" and cmd == "fire")
            self.net_text.setVisible(cmd == "custom")
        else:
            m = self.midi_msg.currentData()
            plain = m in ("pc", "note", "noteoff", "cc")
            for w in (self.lbl_mch, self.midi_ch, self.lbl_mnum, self.midi_num):
                w.setVisible(plain)
            self.lbl_mnum.setText({"pc": "Program", "cc": "Controller"}.get(m, "Note"))
            for w in (self.lbl_mval, self.midi_val):
                w.setVisible(m in ("note", "cc"))
            self.lbl_mval.setText("Velocity" if m == "note" else "Value")
            msc_ = m.startswith("msc_")
            for w in (self.lbl_mdev, self.midi_dev, self.lbl_mcue, self.midi_cue,
                      self.lbl_mlist, self.midi_list):
                w.setVisible(msc_)
            self.midi_hex.setVisible(m == "hex")
        what, err = self.main._send_preview(c)
        if err:
            self.send_info.setText(tint("error", err))
        else:
            where = ""
            if c.kind == "midi":
                where = "" if self.main.settings.midi_out else \
                    "  " + tint("warn", "(no MIDI output chosen yet: File ▸ Settings)")
            elif (dev := self._device()) is not None:
                where = f"  ({dev.get('host')}:{dev.get('port')})"
            self.send_info.setText(f"Sends <b>{what}</b>{where}")

    def _net_dev_changed(self, _i):
        if self._loading or self.cue is None:
            return
        self._fill_net_commands()
        self._send_edited()

    def _send_edited(self, *_):
        c = self.cue
        if self._loading or c is None or not c.is_send:
            return
        p = dict(c.params)
        if c.kind == "network":
            p["device"] = self.net_dev.currentData() or ""
            p["cmd"] = self.net_cmd.currentData() or "custom"
            if p["cmd"] == "fire":
                p["cue"] = self.net_a.text().strip()
            else:
                p["num"] = self.net_a.text().strip()
            p["list"] = self.net_b.text().strip()
            p["text"] = self.net_text.text().strip()
        else:
            p.update(msg=self.midi_msg.currentData(), ch=self.midi_ch.value(),
                     num=self.midi_num.value(), val=self.midi_val.value(),
                     dev=self.midi_dev.value(), cue=self.midi_cue.text().strip(),
                     list=self.midi_list.text().strip(), hex=self.midi_hex.text().strip())
        if p != c.params:
            old_auto = control_auto_name(c, self.main.show_)
            c.params = p
            if c.name in ("", old_auto):
                c.name = control_auto_name(c, self.main.show_)
                self.name.setText(c.name)
            self.edited.emit(c, False)
        self._send_fields()

    # ------------------------------------------------------------ triggers

    def fill_triggers(self):
        from PySide6.QtGui import QKeySequence
        c = self.cue
        was = self._loading
        self._loading = True
        self.hotkey.setKeySequence(QKeySequence(c.hotkey if c else ""))
        self.midi_trig.setText(midi.describe_trigger(c.midi_trigger) if c and c.midi_trigger
                               else "none")
        self.unlearn_btn.setVisible(bool(c and c.midi_trigger))
        self._loading = was

    def _hotkey_edited(self):
        from PySide6.QtGui import QKeySequence
        c = self.cue
        if self._loading or c is None:
            return
        text = self.hotkey.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        if text != c.hotkey and not self.main.set_hotkey(c, text):
            self.fill_triggers()                        # refused: show the old one again
        elif text:
            self.main.tree.setFocus()                   # done: the key works straight away

    def _learn_midi(self):
        c = self.cue
        if c is None:
            return
        if self.main.midi_learn(lambda trig, cue=c: self.main.set_midi_trigger(cue, trig),
                                f"cue {c.number}"):
            self.midi_trig.setText("listening… play a note or press a button")

    def _play(self):
        if self.cue is not None and self.cue.is_group and self.timeline.cursor is not None:
            self.main.play_group_from(self.cue, self.timeline.cursor, audition=True)
        elif self.cue is not None:
            from_pos = self.wave.cursor if self.cue.has_media else None
            self.main.fire(self.cue, from_pos=from_pos, audition=True)

    def _then_changed(self, _index):
        if self._loading or self.cue is None:
            return
        self.main.set_then(self.cue, self.then_combo.currentData())

    def _then_wait_changed(self, *_):
        if self._loading or self.cue is None:
            return
        self.cue.then_wait = round(self.then_wait.value(), 3)
        self.edited.emit(self.cue, False)

    def _control_changed(self, change):
        """Apply a change to a Stop / Fade cue, keeping its automatic name up to date."""
        c = self.cue
        old_auto = control_auto_name(c)
        change(c)
        if c.name in ("", old_auto):
            c.name = control_auto_name(c)
            self.name.setText(c.name)
        self.edited.emit(c, False)
        self._stop_preview(self.stop_target.text())

    def _stop_target_edited(self):
        if self._loading or self.cue is None or not self.cue.is_control:
            return
        value = self.stop_target.text().strip()
        if value != self.cue.stop_target:
            self._control_changed(lambda c: setattr(c, "stop_target", value))
        self._stop_preview(value)

    def _stop_preview(self, text: str):
        t = text.strip()
        c = self.cue
        if c is None:
            return
        fade = f"{c.fade_out:g} s fade" if c.fade_out else "no fade"
        if c.kind in ("memo", "wait"):
            self.stop_info.setText("")
            return
        if c.kind == "start":
            target = self.main.find_cue(t, numbers_only=True) if t else None
            if not t:
                self.stop_info.setText(tint("error", "Type the number of the cue to start"))
            elif target is None:
                self.stop_info.setText(tint("error", f"No cue {t}"))
            elif target is c:
                self.stop_info.setText(tint("error", "A Start cue can't start itself"))
            else:
                self.stop_info.setText(f"→ {target.number}  {target.name} (as if GO fired it)")
            return
        if c.kind == "devamp":
            if not t:
                self.stop_info.setText("(every cue that is vamping)")
                return
            target = self.main.find_cue(t, numbers_only=True)
            if target is None:
                self.stop_info.setText(tint("error", f"No cue {t}"))
            elif not target.has_vamp:
                self.stop_info.setText(tint("error", f"Cue {t} has no vamp (set one in its panel)"))
            else:
                self.stop_info.setText(f"→ {target.number}  {target.name}: plays on to its end")
            return
        if c.is_fade:
            lvl = "silence" if c.fade_level <= -60 else f"{c.fade_level:g} dB"
            if not t:
                self.stop_info.setText(tint("error", "Type the number of the cue to fade"))
                return
            target = self.main.find_cue(t, numbers_only=True)
            if target is None or not (target.has_media or target.is_group):
                self.stop_info.setText(tint("error", f"No cue {t} to fade"))
            else:
                self.stop_info.setText(f"→ {target.number}  {target.name}: to {lvl} over {c.fade_out:g} s")
            return
        if not t:
            self.stop_info.setText(f"(everything playing when this cue is fired, {fade})")
            return
        target = self.main.find_cue(t, numbers_only=True)
        if target is None:
            self.stop_info.setText(tint("error", f"No cue {t}"))
        else:
            self.stop_info.setText(f"→ {target.number}  {target.name}  ({fade})")

    def _goto_edited(self):
        if self._loading or self.cue is None:
            return
        value = self.goto.text().strip()
        if value != self.cue.goto:
            self.cue.goto = value
            self.edited.emit(self.cue, False)

    def _goto_action_changed(self, _index):
        if self._loading or self.cue is None:
            return
        self.main.set_goto_action(self.cue, self.goto_action.currentData())

    def _fill_goto_action(self):
        c = self.cue
        if c is None:
            return
        wait = c.then == "none" or (c.then == "follow" and c.goto_wait)
        self.goto_action.setCurrentIndex(1 if wait else 0)
        self.goto_action.setEnabled(bool(self.goto.text().strip()) and not self.main.show_mode)

    def _goto_preview(self, text: str):
        t = text.strip()
        self.goto_action.setEnabled(bool(t) and not self.main.show_mode)
        if not t:
            self.goto_info.setText("(the next cue in the list)")
            return
        target = self.main.find_cue(t, numbers_only=True)
        if target is None:
            self.goto_info.setText(tint("error", f"No cue {t}: "
                                        "the show would continue with the next cue"))
        elif self.cue is not None and target is self.cue:
            self.goto_info.setText("→ this cue again (with ↓ it loops until stopped)")
        else:
            g = self.main.show_.parent_of(target.id)
            where = f" (group {g.number})" if g is not None else ""
            self.goto_info.setText(f"→ {target.number}  {target.name}{where}")

    def _fill_then(self):
        c = self.cue
        top = c is not None and self.main.show_.parent_of(c.id) is None
        for w in (self.lbl_then, self.then_combo, self.lbl_wait, self.then_wait,
                  self.lbl_goto, self.goto, self.goto_action, self.goto_info):
            w.setVisible(top)
        if not top:
            return
        self.then_combo.setCurrentIndex(max(0, self.then_combo.findData(c.then)))
        self.then_wait.setValue(c.then_wait)
        self.goto.setText(c.goto)
        self._goto_preview(c.goto)
        self._fill_goto_action()
        follow = c.then == "follow"
        self.lbl_wait.setEnabled(follow)
        self.then_wait.setEnabled(follow)

    def _delay_edited(self, *_):
        if self._loading or self.cue is None:
            return
        self.cue.delay = round(self.delay.value(), 3)
        self.edited.emit(self.cue, False)

    def _timeline_delay(self, cue_id, value):
        self.main.set_lane_delay(cue_id, value, self.timeline.lanes)

    def _timeline_slid(self, cue_id, value, start):
        self.main.set_lane_slide(cue_id, value, start, self.timeline.lanes)

    def reflect_delay(self, cue: Cue):
        """Show a delay changed elsewhere (a timeline drag) without reloading the panel."""
        was = self._loading
        self._loading = True
        self.delay.setValue(cue.delay)
        self._loading = was

    def _group_opts_enable(self):
        c = self.cue
        pl = c is not None and c.is_playlist
        locked = self.main.show_mode
        self.loop_box.setEnabled(pl and not locked)
        self.loop_count.setEnabled(pl and not locked and not (c is not None and c.loop))
        self.shuffle_box.setEnabled(pl and not locked)
        if c is None or not c.is_group:
            return
        if pl:
            info = "each cue starts when the one before it ends"
            passes = playlist_passes(c)
            if passes is None:
                info += ", then from the top again, until stopped"
            elif passes > 1:
                info += f"; the whole list plays {passes} times"
            self.timeline.empty_text = ("This playlist is empty.\n"
                                        "Drop audio or video files on it in the list (or drag cues onto it).")
            self.timeline.setToolTip("The cues play from top to bottom. Drag a cue right for a gap before it.\n"
                                     "Click a cue to edit it. Hold Shift for fine steps.\n"
                                     "Ctrl+wheel (or − / + / Fit above) zooms in; Shift+wheel slides it\n"
                                     "left or right.")
        else:
            info = "GO starts every cue, each after its own delay"
            self.timeline.empty_text = ("This group is empty.\n"
                                        "Drag cues onto it in the list, or drop audio/video files on it.")
            self.timeline.setToolTip("Drag a cue left or right to change when it starts: it snaps to the\n"
                                     "other cues and their markers (Shift: fine steps, no snapping).\n"
                                     "Drag its left or right edge to trim it. Drag it up or down onto another\n"
                                     "row to put it there, or below the last row for a row of its own.\n"
                                     "← / → nudge the selected cue by 10 ms (Shift: 1 ms).\n"
                                     "Ctrl+wheel (or − / + / Fit above) zooms in; Shift+wheel slides it\n"
                                     "left or right.")
        self.group_info.setText(info)

    def _group_opts_changed(self, *_):
        c = self.cue
        if self._loading or c is None or not c.is_group:
            return
        c.group_mode = self.group_mode.currentData()
        c.loop = self.loop_box.isChecked()
        c.loop_count = self.loop_count.value()
        c.shuffle = self.shuffle_box.isChecked()
        self.set_cue(c)                                  # labels, timeline layout
        self.edited.emit(c, False)

    def refresh_timeline(self):
        """Redraw the group's lanes from its cues. A playlist's cues sit end to end."""
        g = self.cue
        if g is None or not g.is_group:
            return
        self.timeline.set_lanes(self.main.group_lanes(g, waves=True))
        self.tl_zoom.apply()                             # lanes as tall as there is room

    # ------------------------------------------------------------ markers

    def _marker_cue(self, quiet: bool = False) -> Cue | None:
        c = self.cue
        if c is None or not c.has_media or not self.duration or not self.wave.loaded:
            if not quiet:
                self.main.flash("Markers go on audio and video cues: select one first.", error=True)
            return None
        return c

    def _store_markers(self, c: Cue, markers: list, what: str = ""):
        c.markers = clean_markers(markers)
        if c is self.cue:
            self.wave.set_markers(c.markers)
        self.edited.emit(c, False)
        if what:
            self.main.flash(what)

    def add_marker(self, t: float | None = None) -> bool:
        """A new marker at t; by default at the playhead while the cue plays (so M can be
        tapped on the beat), otherwise at the green point."""
        if self.main._edit_blocked():
            return False
        c = self._marker_cue()
        if c is None:
            return False
        if t is None:
            if self.wave.play_pos is not None:
                t = c.start + self.wave.play_pos
            elif self.wave.cursor is not None:
                t = self.wave.cursor
            else:
                self.main.flash("Click the waveform where the marker goes (or play the cue), "
                                "then press M.", error=True)
                return False
        t = round(min(max(0.0, t), self.duration), 3)
        if any(abs(m["t"] - t) < 0.01 for m in c.markers):
            self.main.flash(f"There is already a marker at {fmt_time(t)}.")
            return False
        markers = c.markers + [{"t": t, "name": ""}]
        n = sorted(m["t"] for m in markers).index(t) + 1
        self._store_markers(c, markers, f"Marker {n} at {fmt_time(t)}. "
                                        "Double-click it to name it; drag it to move it.")
        return True

    def edit_marker(self, index: int):
        """Type a marker's exact time and its name."""
        c = self._marker_cue()
        if c is None or not (0 <= index < len(self.wave.markers)) or self.main._edit_blocked():
            return
        m = self.wave.markers[index]
        num = self.wave.marker_numbers().get(index, index + 1)
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Marker {num}")
        form = QFormLayout(dlg)
        when = QDoubleSpinBox()
        when.setRange(0.0, float(self.duration))
        when.setDecimals(3)
        when.setSingleStep(0.1)
        when.setSuffix(" s")
        when.setValue(float(m["t"]))
        when.setToolTip("Seconds from the start of the file")
        name = QLineEdit(m.get("name", ""))
        name.setPlaceholderText(f"{num} (a name, e.g. \"Lights: blackout\")")
        form.addRow("Time in the file", when)
        form.addRow("Name", name)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        name.setFocus()
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        markers = [dict(x) for x in self.wave.markers]
        markers[index] = {"t": round(when.value(), 3), "name": name.text().strip()}
        self._store_markers(c, markers)

    def delete_marker(self, index: int):
        c = self._marker_cue()
        if c is None or not (0 <= index < len(self.wave.markers)) or self.main._edit_blocked():
            return
        num = self.wave.marker_numbers().get(index, index + 1)
        markers = [dict(x) for k, x in enumerate(self.wave.markers) if k != index]
        self._store_markers(c, markers, f"Marker {num} deleted (Ctrl+Z brings it back).")

    def delete_all_markers(self):
        c = self._marker_cue()
        if c is None or not c.markers or self.main._edit_blocked():
            return
        n = len(c.markers)
        self._store_markers(c, [], f"{n} marker{'s' if n > 1 else ''} deleted (Ctrl+Z brings them back).")

    def _markers_dragged(self, markers: list):
        c = self.cue
        if c is None or not c.has_media:
            return
        c.markers = clean_markers(markers)
        self.edited.emit(c, False)

    # ------------------------------------------------------------ volume points

    @staticmethod
    def _point_text(pt: dict) -> str:
        db = pt["db"]
        level = "silent" if db <= VOLUME_FLOOR else "0 dB" if db >= 0 else f"{db:.1f} dB"
        return f"{level} at {fmt_time(pt['t'])}"

    def _volume_cue(self) -> Cue | None:
        c = self.cue
        if c is None or c.kind != "audio" or not self.duration or not self.wave.loaded:
            return None
        return c

    def _store_points(self, c: Cue, points: list, what: str = ""):
        c.volume_points = clean_volume_points(points)
        if c is self.cue:
            self.wave.set_volume_points(c.volume_points)
        self.main.volume_live(c)
        self.edited.emit(c, False)
        if what:
            self.main.flash(what)

    def _volume_dragged(self, points: list):
        """A point added (double-click) or dragged in the waveform."""
        c = self._volume_cue()
        if c is None:
            return
        added = len(points) == len(c.volume_points) + 1
        c.volume_points = clean_volume_points(points)
        self.main.volume_live(c)
        self.edited.emit(c, False)
        if added:
            self.main.flash("Volume point added. Drag it up or down for its level, left or right "
                            "to move it; double-click it to type a level, right-click to delete it.")

    def add_volume_point(self, t: float) -> bool:
        """A volume point at `t` seconds in the file, on the line where it is now."""
        if self.main._edit_blocked():
            return False
        c = self._volume_cue()
        if c is None:
            return False
        if self.wave.add_point(t) < 0:
            self.main.flash(f"There is already a volume point at {fmt_time(t)}.")
            return False
        return True

    def add_volume_region(self, t: float, between: tuple | None = None) -> bool:
        """Four volume points for a region, as in Mixbus: the line between the middle two
        is then dragged down (or up) to set the region's volume, and the ramps follow.
        `between`: the region's ends (two markers); else it starts at t, about a fifth
        of what's in view long (2 to 30 s), inside the trims."""
        if self.main._edit_blocked():
            return False
        c = self._volume_cue()
        if c is None:
            return False
        wv = self.wave
        if between is not None:
            a, d = between
            ramp = min(1.0, (d - a) / 4)
        else:
            v0, v1 = wv._view()
            width = min(30.0, max(2.0, 0.2 * (v1 - v0)))
            ramp = min(1.5, max(0.2, 0.1 * width))
            a, d = t, t + width
            if d > wv.end:                                # near the end: it ends at the end trim
                a, d = max(wv.start, wv.end - width), wv.end
            a = max(a, wv.start)
        if not wv.add_region(a, d, ramp):
            self.main.flash("No room for a volume region there: it would run into other volume "
                            "points (or the cue is too short). Delete them or try elsewhere.",
                            error=True)
            return False
        self.main.flash(f"Volume region from {fmt_time(a)} to {fmt_time(d)}: drag the line between "
                        "its two middle points down (or up) to set its volume; drag a point to "
                        "change a ramp.", ms=10000)
        return True

    def edit_volume_point(self, index: int):
        """Type a volume point's level (dB) and its time in the file."""
        c = self._volume_cue()
        if c is None or not (0 <= index < len(c.volume_points)) or self.main._edit_blocked():
            return
        pt = c.volume_points[index]
        dlg = QDialog(self)
        dlg.setWindowTitle("Volume point")
        form = QFormLayout(dlg)
        level = QDoubleSpinBox()
        level.setRange(VOLUME_FLOOR, 0.0)
        level.setDecimals(1)
        level.setSingleStep(1.0)
        level.setSuffix(" dB")
        level.setSpecialValueText("silent")              # shown at −60 dB
        level.setValue(float(pt["db"]))
        level.setToolTip("0 dB = the cue's own level (the top of the waveform); −60 = silent")
        when = QDoubleSpinBox()
        lo = c.volume_points[index - 1]["t"] + 0.01 if index > 0 else 0.0
        hi = (c.volume_points[index + 1]["t"] - 0.01 if index + 1 < len(c.volume_points)
              else float(self.duration))
        when.setRange(lo, max(lo, hi))
        when.setDecimals(3)
        when.setSingleStep(0.1)
        when.setSuffix(" s")
        when.setValue(float(pt["t"]))
        when.setToolTip("Seconds from the start of the file (between the points before and after it)")
        form.addRow("Level", level)
        form.addRow("Time in the file", when)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        delete = bb.addButton("Delete point", QDialogButtonBox.ButtonRole.DestructiveRole)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        delete.clicked.connect(lambda: dlg.done(2))
        form.addRow(bb)
        level.setFocus()
        level.selectAll()
        res = dlg.exec()
        if res == 2:
            self.delete_volume_point(index)
            return
        if res != QDialog.DialogCode.Accepted:
            return
        points = [dict(x) for x in c.volume_points]
        points[index] = {"t": round(when.value(), 3), "db": round(level.value(), 1)}
        self._store_points(c, points)

    def delete_volume_point(self, index: int):
        c = self._volume_cue()
        if c is None or not (0 <= index < len(c.volume_points)) or self.main._edit_blocked():
            return
        what = self._point_text(c.volume_points[index])
        points = [dict(x) for k, x in enumerate(c.volume_points) if k != index]
        self._store_points(c, points, f"Volume point ({what}) deleted (Ctrl+Z brings it back).")

    def delete_all_volume_points(self):
        c = self._volume_cue()
        if c is None or not c.volume_points or self.main._edit_blocked():
            return
        n = len(c.volume_points)
        self._store_points(c, [], f"{n} volume point{'s' if n > 1 else ''} deleted "
                                  "(Ctrl+Z brings them back).")

    def _wave_menu(self, t: float, index: int, point: int, where):
        c = self.cue
        if c is None or not c.has_media:
            return
        m = QMenu(self)
        on_point = c.kind == "audio" and 0 <= point < len(c.volume_points)
        if on_point and not self.main.show_mode:
            what = self._point_text(c.volume_points[point])
            m.addAction(f"Volume point ({what}): set level / time…",
                        lambda: self.edit_volume_point(point))
            m.addAction("Delete this volume point", lambda: self.delete_volume_point(point))
            m.addSeparator()
        if index >= 0 and not self.main.show_mode:
            num = self.wave.marker_numbers().get(index, index + 1)
            label = self.wave.markers[index].get("name") or str(num)
            m.addAction(f"Rename / move marker “{label}”…", lambda: self.edit_marker(index))
            m.addAction(f"Delete marker “{label}”", lambda: self.delete_marker(index))
            m.addSeparator()
        mt = self.wave.markers[index]["t"] if index >= 0 else t
        m.addAction(f"Play from {fmt_time(mt)}",
                    lambda: (self.wave.set_cursor(mt),
                             self.main.fire(c, from_pos=mt, audition=True)))
        if not self.main.show_mode:
            m.addAction(f"Add marker here ({fmt_time(t)})", lambda: self.add_marker(t))
            a = m.addAction("Delete all markers", self.delete_all_markers)
            a.setEnabled(bool(c.markers))
            if c.kind == "audio":
                m.addSeparator()
                if not on_point:
                    m.addAction(f"Add volume point here ({fmt_time(t)})",
                                lambda: self.add_volume_point(t))
                    m.addAction(f"Add a volume region here (4 points, from {fmt_time(t)})",
                                lambda: self.add_volume_region(t))
                    marks = c.marker_times()
                    before = [x for x in marks if x <= t]
                    after = [x for x in marks if x > t]
                    if before and after:
                        m.addAction("Add a volume region between the markers around here",
                                    lambda: self.add_volume_region(t, (before[-1], after[0])))
                a = m.addAction("Delete all volume points", self.delete_all_volume_points)
                a.setEnabled(bool(c.volume_points))
                m.addSeparator()
                start = c.vamp_from if c.has_vamp else None
                end = c.vamp_to if c.has_vamp else None
                m.addAction(f"Vamp from here ({fmt_time(mt)})",
                            lambda: self.set_vamp(mt, end if end is not None and end > mt + 0.05
                                                  else mt + 4.0))
                m.addAction(f"Vamp back from here ({fmt_time(mt)})",
                            lambda: self.set_vamp(start if start is not None and start < mt - 0.05
                                                  else max(c.start, mt - 4.0), mt))
                marks = c.marker_times()
                before = [x for x in marks if x <= t]
                after = [x for x in marks if x > t]
                if before and after:
                    m.addAction("Vamp between the markers around here",
                                lambda: self.set_vamp(before[-1], after[0]))
                if c.has_vamp:
                    m.addAction("No vamp", lambda: self.set_vamp(None, None))
        self.main.add_copy_actions(m, c)
        m.exec(where)

    def _shape_changed(self, _i):
        c = self.cue
        if self._loading or c is None or c.kind != "audio":
            return
        c.fade_shape = self.shape.currentData()
        self.edited.emit(c, False)

    def _fade_others_changed(self, *_a):
        c = self.cue
        if self._loading or c is None or c.kind != "audio":
            return
        c.fade_others = self.fade_others_box.isChecked()
        c.fade_others_time = float(self.fade_others_time.value())
        self.fade_others_time.setEnabled(c.fade_others and not self.main.show_mode)
        self.edited.emit(c, False)

    def _fill_vamp(self):
        c = self.cue
        was, self._loading = self._loading, True
        on = c is not None and c.has_vamp
        self.vamp_box.setChecked(on)
        maxv = self.duration if self.duration else 86400.0
        for w_ in (self.vamp_from, self.vamp_to):
            w_.setMaximum(maxv)
        self.vamp_from.setValue(c.vamp_from or 0.0 if c is not None else 0.0)
        self.vamp_to.setValue(c.vamp_to or 0.0 if c is not None else 0.0)
        for w_ in (self.vamp_from, self.lbl_vamp_to, self.vamp_to):
            w_.setEnabled(on and not self.main.show_mode)
        self.devamp_btn.setEnabled(on)
        self.wave.set_vamp(c.vamp_from, c.vamp_to) if on else self.wave.set_vamp(None, None)
        self._loading = was

    def set_vamp(self, t0: float | None, t1: float | None):
        """Set (or with None, clear) the selected audio cue's vamp loop."""
        c = self.cue
        if c is None or c.kind != "audio" or self.main._edit_blocked():
            return
        if t0 is not None and t1 is not None:
            end = c.effective_end(self.duration)
            t0 = max(c.start, t0)
            if end is not None:
                t1 = min(end, t1)
            if t1 - t0 < 0.05:
                self.main.flash("The vamp loop needs 'to' after 'from' (at least 0.05 s).",
                                error=True)
                self._fill_vamp()
                return
        c.vamp_from = None if t0 is None else round(t0, 3)
        c.vamp_to = None if t1 is None else round(t1, 3)
        self._fill_vamp()
        self.edited.emit(c, False)

    def _vamp_toggled(self, on):
        c = self.cue
        if self._loading or c is None or c.kind != "audio":
            return
        if not on:
            self.set_vamp(None, None)
            return
        # a first guess: around the green point between two markers, else the first two
        # markers, else 4 s from the green point (or the start)
        marks = c.marker_times()
        here = self.wave.cursor if self.wave.cursor is not None else c.start
        before = [m for m in marks if m <= here]
        after = [m for m in marks if m > here]
        if before and after:
            t0, t1 = before[-1], after[0]
        elif len(marks) >= 2:
            t0, t1 = marks[0], marks[1]
        else:
            t0 = here
            t1 = here + 4.0
        self.set_vamp(t0, t1)

    def _vamp_edited(self, *_):
        if self._loading or self.cue is None or not self.vamp_box.isChecked():
            return
        self.set_vamp(self.vamp_from.value(), self.vamp_to.value())

    def _cart_changed(self, on):
        c = self.cue
        if self._loading or c is None:
            return
        if self.main._edit_blocked():
            self.cart_box.setChecked(c.cart)
            return
        c.cart = bool(on)
        self.edited.emit(c, False)
        self.main.refresh_cart()

    def _pin_changed(self, on):
        c = self.cue
        if self._loading or c is None or not c.has_media:
            return
        c.pin = bool(on)
        self.edited.emit(c, False)

    def _cursor_moved(self, t):
        """Clicked the waveform / filmstrip: if this cue is playing, jump there now."""
        c = self.cue
        if c is None:
            return
        if c.kind == "video":
            self.show_preview(t)
            if self.main.video.is_playing(c.id):
                end = c.effective_end(self.duration)
                t = max(c.start, min(t, (end - 0.05) if end else t))
                self.main.video.seek(c.id, t)
        elif self.main.audio_playing(c.id):
            self.main.fire(c, from_pos=t, audition=c.id in self.main._auditioning)

    # ---------------------------------------------------------------- video editor

    def _thumbs_for(self, path: str):
        from PySide6.QtGui import QImage
        if path not in self._thumb_cache:
            vis = self.main.media.visuals.get(path)
            if vis is None:
                return []
            self._thumb_cache[path] = [QImage.fromData(b) for b in vis.thumbs]
        return self._thumb_cache[path]

    def _set_preview_image(self, img):
        from PySide6.QtGui import QPixmap
        if img is None or img.isNull():
            return
        pm = QPixmap.fromImage(img).scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)
        self.preview.setPixmap(pm)

    def show_preview(self, t: float):
        """Show the frame at time t: the nearest thumbnail now, the exact frame when it's ready."""
        c = self.cue
        if c is None or c.kind != "video":
            return
        self._preview_t = round(max(0.0, t), 3)
        vis = self.main.media.visuals.get(c.path)
        thumbs = self._thumbs_for(c.path)
        if vis and thumbs:
            i = min(range(len(vis.times)), key=lambda j: abs(vis.times[j] - t))
            self._set_preview_image(thumbs[i])
        if vis is not None:
            self.main.media.request_frame(c.path, self._preview_t)

    def _frame_ready(self, path: str, t: float, data: bytes):
        from PySide6.QtGui import QImage
        c = self.cue
        if c is not None and c.path == path and self._preview_t == t:
            self._set_preview_image(QImage.fromData(data))

    def _show_video(self):
        """The video editor: filmstrip + soundtrack with trims and fades, and a preview."""
        from PySide6.QtGui import QImage
        c = self.cue
        mm = self.main.media
        is_still = c.path.lower().endswith(tuple(STILL_EXTS))
        where = "in a window" if self.main.video.is_windowed(c.screen) else f"full screen on screen {c.screen + 1}"
        self.preview_caption.setText(f"{'Still image' if is_still else 'Video'}: plays {where}")
        self.preview_box.show()
        self.preview.clear()
        self.preview.setText("")
        if not self.main.video.available:
            self.wave.clear("Video is not available: install libmpv (see README)")
            return
        if mm.state(c) == "error":
            self.wave.clear(f"Can't use this file: {mm.errors.get(c.path, '')}")
            return
        if is_still:
            self.wave.clear("Still image: it shows until it's stopped (Esc, STOP or a Stop cue).\n"
                            "Fade in sets how it appears; Stop fades set how it goes.")
            self._set_preview_image(QImage(c.path))
            return
        vis = mm.visuals.get(c.path)
        if vis is None:
            mm.request_visual(c)
        dur = self.duration or (vis.duration if vis else None)
        if not dur:
            err = mm.visual_errors.get(c.path)
            self.wave.clear(err or "Reading the video…")
            self.preview.setText("…")
            return
        self.duration = dur
        thumbs = self._thumbs_for(c.path) if vis else []
        self.wave.set_video(thumbs, vis.times if vis else [], vis.peaks if vis else None, dur)
        err = mm.visual_errors.get(c.path)
        if err:
            self.preview.setText(err)
        self._push_wave()
        self.show_preview(self.wave.cursor if self.wave.cursor is not None else c.start)

    def fill_route(self):
        """Fill the output (audio) or screen (video) picker for this cue."""
        c = self.cue
        self.route.blockSignals(True)
        self.route.clear()
        if c is None or not c.has_media:
            self.route.blockSignals(False)
            return
        if c.kind == "audio":
            self.route_label.setText("Output")
            self.route_all.setText("Use for all audio cues")
            choices = output_choices(self.main.engine.channels)
            for label, value in choices:
                self.route.addItem(label, value)
            i = self.route.findData(c.output)
            if i < 0:   # saved on a bigger interface
                self.route.addItem(f"Out {output_label(c.output)} (not available)", c.output)
                i = self.route.count() - 1
        else:
            self.route_label.setText("Screen")
            self.route_all.setText("Use for all video cues")
            for label, value in screen_choices():
                self.route.addItem(label, value)
            i = self.route.findData(c.screen)
            if i < 0:
                self.route.addItem(f"Screen {c.screen + 1} (not connected: plays in a window)", c.screen)
                i = self.route.count() - 1
        self.route.setCurrentIndex(i)
        self.route.blockSignals(False)

    def _route_changed(self, _index):
        c = self.cue
        if c is None or self._loading:
            return
        value = self.route.currentData()
        if c.kind == "audio":
            c.output = value
        else:
            c.screen = int(value)
            where = "in a window" if self.main.video.is_windowed(c.screen) else f"full screen on screen {c.screen + 1}"
            self.preview_caption.setText(f"Plays {where}")
        self.edited.emit(c, False)

    # ---------------------------------------------------------------- load

    def _view_changed(self, v0: float, v1: float):
        z = self.wave.zoom
        if z <= 1.001:
            self.zoom_label.setText("Whole file")
        else:
            self.zoom_label.setText(f"×{z:.1f}   {fmt_time(v0).split('.')[0]}–{fmt_time(v1).split('.')[0]}")

    def restyle(self):
        """A new look: redraw the icons in the color and Then menus, and the pictures."""
        for i in range(self.color.count()):
            self.color.setItemIcon(i, color_swatch(self.color.itemData(i)))
        for i in range(self.then_combo.count()):
            self.then_combo.setItemIcon(i, then_icon(self.then_combo.itemData(i)))
        self.flag_btn.setFont(theme.font(3))
        self.wave.update()
        self.timeline.update()

    def set_cue(self, cue: Cue | None):
        self._set_cue(cue)
        self._loading = True
        self.color.setCurrentIndex(max(0, self.color.findData(cue.color if cue else "")))
        self.flag_btn.setChecked(bool(cue and cue.flagged))
        if cue is None or self.notes.toPlainText() != cue.notes:
            self.notes.setPlainText(cue.notes if cue else "")
        self._loading = False
        self.apply_lock()

    # widgets that change the show (Show Mode turns them off)
    def _edit_widgets(self):
        return [self.number, self.name, self.color, self.level_slider, self.level, self.auto_box,
                self.start, self.end, self.fade_in, self.fade_out, self.delay, self.reset_btn,
                self.then_combo, self.then_wait, self.goto, self.goto_action, self.stop_target,
                self.group_mode, self.loop_box, self.loop_count, self.shuffle_box,
                self.hotkey, self.learn_btn, self.unlearn_btn, *self._send_widgets,
                self.route,
                self.route_all, self.replace_btn, self.marker_btn, self.pin_box,
                self.shape, self.vamp_box, self.vamp_from, self.vamp_to, self.cart_box,
                self.fade_others_box, self.fade_others_time]

    def apply_lock(self):
        """Show Mode: look but don't touch. ▶ Play / Stop, the flag and the
        green listening point still work."""
        locked = self.main.show_mode
        if locked:
            for w in self._edit_widgets():
                w.setEnabled(False)
        self.notes.setReadOnly(locked)
        self.wave.locked = locked
        self.timeline.locked = locked

    def _color_changed(self, _index):
        if self._loading or self.cue is None:
            return
        self.main.set_color([self.cue], self.color.currentData() or "")

    def _flag_changed(self, on):
        if self._loading or self.cue is None:
            return
        self.main.set_flag([self.cue], bool(on))

    def _notes_changed(self):
        if self._loading or self.cue is None or self.notes.isReadOnly():
            return
        self.cue.notes = self.notes.toPlainText()
        self.main.notes_edited(self.cue)       # light: no panel reload while typing

    def _set_cue(self, cue: Cue | None):
        if cue is not self.cue:
            self.wave.set_cursor(None)          # listening point belongs to one cue
            self.timeline.set_cursor(None)
        self.cue = cue
        self._loading = True
        self.fill_route()
        enabled = cue is not None
        for w in self.findChildren(QWidget):
            if w is not self.wave and w is not self.timeline:
                w.setEnabled(enabled)
        is_group = cue is not None and cue.is_group
        is_stop = cue is not None and cue.is_stop
        is_fade = cue is not None and cue.is_fade
        is_control = cue is not None and cue.is_control
        kind = cue.kind if cue is not None else ""
        has_target = kind in ("stop", "fade", "start", "devamp")
        has_time = kind in ("stop", "fade", "wait")
        is_send = cue is not None and cue.is_send
        for w in self.media_only:
            w.setVisible(not is_group and not is_control and not is_send)
        for w in self.audio_only:
            w.setVisible(kind == "audio")
        if is_send:
            for w in (self.lbl_delay, self.delay):
                w.setVisible(True)
        self.send_row.setVisible(is_send)
        if is_control:
            for w in (self.lbl_delay, self.delay):
                w.setVisible(True)
            for w in (self.lbl_fo, self.fade_out):
                w.setVisible(has_time)
        for w in (self.level_label, self.level_slider, self.level):
            w.setVisible(not is_send and (not is_control or is_fade))
        for w in (self.auto_box, self.auto_label):
            w.setVisible(kind == "audio")
        self.play_btn.setVisible(not is_control and not is_send)
        self.stop_row.setVisible(has_target)
        self.group_row.setVisible(is_group)
        self.lbl_target.setText(CONTROL_LABELS.get(kind, ("", "Stops cue #"))[1] or "Cue #")
        self.stop_target.setPlaceholderText("everything" if kind in ("stop", "devamp") else "cue #")
        self.lbl_fo.setText("Fade time" if is_fade else "Wait time" if kind == "wait"
                            else "Fade out")
        self.armed_box.setChecked(bool(cue is None or cue.armed))
        self.cart_box.setChecked(bool(cue is not None and cue.cart))
        for w in (self.cart_box, self.armed_box):
            w.setVisible(cue is not None and self.main.show_.parent_of(cue.id) is None)
        self.preview_box.setVisible(cue is not None and cue.kind == "video")
        self.view_stack.setCurrentIndex(1 if is_group else 0)
        is_pl = cue is not None and cue.is_playlist
        self.level_label.setText("Playlist level" if is_pl else "Group level" if is_group
                                 else "Fade to" if is_fade else "Level")
        self.level_slider.setToolTip(
            f"Raises or lowers every cue in the {'playlist' if is_pl else 'group'} together"
            if is_group else "")
        self.fill_triggers()
        self.wave.set_markers(cue.markers if cue is not None and cue.has_media else [])
        self.wave.set_volume_points(cue.volume_points if kind == "audio" else [],
                                    enabled=kind == "audio")
        if kind != "audio":
            self.wave.set_vamp(None, None)
        self.pin_box.setChecked(bool(cue is not None and cue.pin))
        if cue is None:
            self.number.clear()
            self.name.clear()
            self.file_label.setText("No cue selected")
            self.wave.clear("Drag audio or video files into the cue list to begin")
            self._loading = False
            return
        mm = self.main.media
        self.number.setText(cue.number)
        self.name.setText(cue.name)
        shown_level = cue.fade_level if cue.is_fade else cue.level_db
        self.level.setValue(shown_level)
        self.level_slider.setValue(int(round(shown_level * 2)))
        self.fill_auto()
        self._fill_then()
        if is_group:
            self.group_mode.setCurrentIndex(1 if cue.is_playlist else 0)
            self.loop_box.setChecked(cue.loop)
            self.loop_count.setValue(max(1, cue.loop_count))
            self.shuffle_box.setChecked(cue.shuffle)
            self._group_opts_enable()
            self.timeline.selected = None
            self.refresh_timeline()
            if cue.id != self._tl_group:                 # another group: show all of it
                self._tl_group = cue.id
                self.tl_zoom.set(1.0)
            else:
                self.tl_zoom.refresh_buttons()           # (everything was just enabled above)
            self._loading = False
            return
        if is_send:
            self.duration = None
            self.delay.setValue(cue.delay)
            self._fill_send()
            if cue.kind == "network":
                self.wave.clear("Network cue: when it's fired, it sends an OSC message over the network:\n"
                                "fire a cue on the lighting desk, recall a scene on the mixer…\n"
                                "The devices (IP address, port) are in Show ▸ Network Devices.")
            else:
                self.wave.clear("MIDI cue: when it's fired, it sends a MIDI message to the MIDI output\n"
                                "chosen in File ▸ Settings ▸ Show control: a program change for a mixer\n"
                                "scene, MSC GO for a lighting desk, a note…")
            self._loading = False
            return
        if is_control:
            self.duration = None
            self.fade_out.setValue(cue.fade_out)
            self.delay.setValue(cue.delay)
            self.stop_target.setText(cue.stop_target)
            self._stop_preview(cue.stop_target)
            if is_fade:
                self.wave.clear("Fade cue: when it's fired, the cue it targets changes level while it plays\n"
                                "(walk-in music down under a voice, then another Fade cue to bring it back).\n"
                                "Fade to -60 dB = silent but still playing; use a Stop cue to stop it.")
            elif kind == "memo":
                self.wave.clear("Memo cue: it plays nothing. Use it for a note in the cue list\n"
                                "(\"Standby: curtain\", \"Act 2\"): GO stops on it and shows its notes.\n"
                                "With ↓ or ⇊ the show carries straight on past it.")
            elif kind == "wait":
                self.wave.clear("Wait cue: it plays nothing but takes its Wait time.\n"
                                "Put ↓ on it to start the next cue that many seconds later:\n"
                                "a pause in a chain of cues without changing their own delays.")
            elif kind == "start":
                self.wave.clear("Start cue: when it's fired, it starts another cue, the same way GO\n"
                                "would (its delay, ↓ and ⇊), without moving the GO marker.\n"
                                "Use it to start a cue from somewhere else in the list.")
            elif kind == "devamp":
                self.wave.clear("Devamp cue: a cue that is vamping (looping a section) stops looping\n"
                                "and plays on to its end. Leave the cue # empty for every cue that vamps.\n"
                                "Set the vamp on an audio cue: its panel's Vamp box, or right-click its waveform.")
            else:
                self.wave.clear("Stop cue: when it's fired, it fades out and stops what's playing.\n"
                                "Set the fade time, and a cue number to stop just one cue.")
            self._loading = False
            return
        self.duration = mm.duration(cue)
        self.file_label.setText(cue.path)
        self.delay.setValue(cue.delay)
        maxv = self.duration if self.duration else 86400.0
        self.start.setMaximum(maxv)
        self.end.setMaximum(maxv)
        self.start.setValue(cue.start)
        self.end.setValue(cue.end if cue.end is not None else 0.0)
        self.fade_in.setValue(cue.fade_in)
        self.fade_out.setValue(cue.fade_out)
        self.shape.setCurrentIndex(max(0, self.shape.findData(cue.fade_shape)))
        self.fade_others_box.setChecked(cue.fade_others)
        self.fade_others_time.setValue(cue.fade_others_time)
        self.fade_others_time.setEnabled(cue.fade_others and not self.main.show_mode)
        self._fill_vamp()
        is_still = cue.path.lower().endswith(tuple(STILL_EXTS))
        for w in (self.start, self.end, self.reset_btn):
            w.setEnabled(not is_still)
        self.fade_out.setEnabled(not is_still)

        state = mm.state(cue)
        if cue.kind == "audio":
            if state == "ready":
                a = mm.audio[cue.path]
                self.wave.set_audio(a.peaks, a.duration, a.wave, a.data, a.rate)
                self._push_wave()
            elif state == "error":
                self.wave.clear(f"Can't use this file: {mm.errors.get(cue.path, '')}")
            else:
                self.wave.clear("Loading…")
        else:
            self._show_video()
        self._loading = False

    def _push_wave(self):
        c = self.cue
        if c is None or not self.duration:
            return
        end = c.effective_end(self.duration)
        self.wave.set_trims(c.start, end, c.fade_in, c.fade_out)

    # --------------------------------------------------------------- edits

    def _text_edited(self):
        if self._loading or self.cue is None:
            return
        self.cue.number = self.number.text().strip()
        self.cue.name = self.name.text().strip()
        self.edited.emit(self.cue, False)

    def fill_auto(self):
        """The Auto box and the gain Auto level gives this audio cue."""
        cue = self.cue
        if cue is None or cue.kind != "audio":
            return
        was, self._loading = self._loading, True
        self.auto_box.setChecked(cue.auto_level)
        self._loading = was
        text, tip = self.main.auto_level_text(cue)
        self.auto_label.setText(text)
        self.auto_label.setToolTip(tip)
        self.auto_box.setToolTip(tip)

    def _auto_toggled(self, on):
        if self._loading or self.cue is None:
            return
        self.cue.auto_level = bool(on)
        self.fill_auto()
        self.edited.emit(self.cue, True)

    def _level_changed(self, v):
        if self._loading or self.cue is None:
            return
        self.level_slider.blockSignals(True)
        self.level_slider.setValue(int(round(v * 2)))
        self.level_slider.blockSignals(False)
        if self.cue.is_fade:
            self._control_changed(lambda c: setattr(c, "fade_level", float(v)))
            return
        self.cue.level_db = float(v)
        self.edited.emit(self.cue, True)

    def _times_edited(self, *_):
        if self._loading or self.cue is None:
            return
        c = self.cue
        if c.is_control:                    # Stop / Fade / Wait cues only have their time
            if c.kind == "wait":
                self._control_changed(lambda c_: setattr(c_, "fade_out",
                                                         round(self.fade_out.value(), 2)))
                return
            c.fade_out = round(self.fade_out.value(), 2)
            self._stop_preview(self.stop_target.text())
            self.edited.emit(c, False)
            return
        dur = self.duration
        start = self.start.value()
        end = self.end.value() or None
        if end is not None and dur is not None and end >= dur - 0.001:
            end = None
        eff_end = end if end is not None else dur
        if eff_end is not None and start > eff_end - MIN_LEN:
            start = max(0.0, eff_end - MIN_LEN)
        length = (eff_end - start) if eff_end is not None else None
        fi, fo = self.fade_in.value(), self.fade_out.value()
        if length is not None and fi + fo > length:
            if self.sender() is self.fade_in:
                fi = max(0.0, length - fo)
            else:
                fo = max(0.0, length - fi)
        c.start, c.end, c.fade_in, c.fade_out = start, end, fi, fo
        self._reflect_values()
        self._push_wave()
        self.edited.emit(c, False)

    def _wave_edited(self, start, end, fi, fo):
        c = self.cue
        if c is None:
            return
        if c.kind == "video":
            old_end = c.effective_end(self.duration)
            if abs(start - c.start) > 1e-6:
                self.show_preview(start)
            elif old_end is not None and abs(end - old_end) > 1e-6:
                self.show_preview(max(start, end - 0.04))
        c.start = start
        c.end = None if (self.duration and end >= self.duration - 0.001) else end
        c.fade_in, c.fade_out = fi, fo
        self._reflect_values()
        self.edited.emit(c, False)

    def _reflect_values(self):
        c = self.cue
        self._loading = True
        self.start.setValue(c.start)
        self.end.setValue(c.end if c.end is not None else 0.0)
        self.fade_in.setValue(c.fade_in)
        self.fade_out.setValue(c.fade_out)
        self._loading = False

    def _reset(self):
        if self.cue is None:
            return
        self.cue.start, self.cue.end = 0.0, None
        self.set_cue(self.cue)
        self.edited.emit(self.cue, False)


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.s = settings
        inner = QWidget()
        form = QFormLayout(inner)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        self.look = QComboBox()
        for k, (_title, looks) in enumerate(theme.groups()):
            if k:
                self.look.insertSeparator(self.look.count())
            for key in looks:
                self.look.addItem(theme.name_of(key), key)
        self.look.setCurrentIndex(max(0, self.look.findData(settings.look)))
        self.look.setToolTip("Dark: the usual look.\n"
                             "Booth: nothing bright on screen, for a dark booth.\n"
                             "High contrast: black and white, thick borders, an easy-to-read font.\n"
                             "Then the color themes, dark ones first.\n"
                             "View ▸ Look ▸ Browse Themes shows a picture of each one.")
        self.text_size = QComboBox()
        for pct in theme.TEXT_SIZES:
            self.text_size.addItem(f"{pct} %", pct)
        self.text_size.setCurrentIndex(max(0, self.text_size.findData(settings.text_scale)))
        self.text_size.setToolTip("Makes all the text bigger: View ▸ Bigger Text (Ctrl+=) or "
                                  "Smaller Text (Ctrl+-) do the same")
        look_row = QHBoxLayout()
        look_row.addWidget(self.look, 1)
        look_row.addSpacing(12)
        look_row.addWidget(QLabel("Text size"))
        look_row.addWidget(self.text_size)
        form.addRow("Look", look_row)

        self.device = QComboBox()
        self.device.addItem("System default", "")
        sd = get_sd()
        if sd is not None:
            try:
                apis = sd.query_hostapis()
                for d in sd.query_devices():
                    if d["max_output_channels"] >= 2:
                        api = apis[d["hostapi"]]["name"]
                        self.device.addItem(f"{d['name']}  ({api})", d["name"])
            except Exception:
                pass
        i = self.device.findData(settings.audio_device)
        self.device.setCurrentIndex(max(0, i))
        form.addRow("Audio output", self.device)

        self.channels = QComboBox()
        for n in (2, 4, 6, 8, 10, 12, 16, 24, 32):
            self.channels.addItem(f"{n} outputs", n)
        self.channels.setCurrentIndex(max(0, self.channels.findData(settings.channels)))
        self.channels.setToolTip("How many outputs of your interface to use. Each cue picks its output\n"
                                 "in the cue panel. Keep 2 for \"System default\".")
        form.addRow("Outputs to use", self.channels)

        self.audition = QComboBox()
        self.audition.addItem("The show output (no separate audition)", "")
        for label, value in output_choices(max(2, settings.channels)):
            if value == "1+2":
                continue
            self.audition.addItem(f"Show interface, {label.lower()}", f"outs:{value}")
        if sd is not None:
            try:
                for d in sd.query_devices():
                    if d["max_output_channels"] >= 2 and d["name"] != settings.audio_device:
                        self.audition.addItem(f"Another device: {d['name']}", f"device:{d['name']}")
            except Exception:
                pass
        i = self.audition.findData(settings.audition)
        if i < 0 and settings.audition:
            self.audition.addItem(f"{settings.audition} (not available now)", settings.audition)
            i = self.audition.count() - 1
        self.audition.setCurrentIndex(max(0, i))
        self.audition.setToolTip("Where ▶ Play (auditioning a cue while you edit) is heard.\n"
                                 "GO always plays to the show output. Pick your headphone outputs here,\n"
                                 "so previewing a cue during the show never reaches the house.")
        form.addRow("Audition (▶ Play)", self.audition)

        self.rate = QComboBox()
        for r in (44100, 48000, 96000):
            self.rate.addItem(f"{r} Hz", r)
        self.rate.setCurrentIndex(max(0, self.rate.findData(settings.rate)))
        form.addRow("Sample rate", self.rate)

        self.block = QComboBox()
        for b in (128, 256, 512, 1024, 2048):
            self.block.addItem(f"{b} samples ({b / 48:.1f} ms)", b)
        self.block.setCurrentIndex(max(0, self.block.findData(settings.blocksize)))
        self.block.setToolTip("Smaller = GO responds faster. Larger = safer on slow computers.")
        form.addRow("Buffer size", self.block)

        self.stop_fade = QDoubleSpinBox()
        self.stop_fade.setRange(0, 10)
        self.stop_fade.setSingleStep(0.5)
        self.stop_fade.setSuffix(" s")
        self.stop_fade.setValue(settings.stop_fade)
        form.addRow("Stop All (Esc) fade", self.stop_fade)

        self.fade_go = QDoubleSpinBox()
        self.fade_go.setRange(0, 10)
        self.fade_go.setSingleStep(0.5)
        self.fade_go.setSuffix(" s")
        self.fade_go.setValue(settings.fade_go)
        self.fade_go.setToolTip("Shift + the GO key (or Shift+click GO): everything playing fades out\n"
                                "over this time while the next cue starts.")
        form.addRow("Fade && GO (Shift+GO) fade", self.fade_go)

        self.fade_others_new = QCheckBox("on, fading over")
        self.fade_others_new.setChecked(settings.fade_others_new)
        self.fade_others_time = QDoubleSpinBox()
        self.fade_others_time.setRange(0, 30)
        self.fade_others_time.setSingleStep(0.5)
        self.fade_others_time.setSuffix(" s")
        self.fade_others_time.setValue(settings.fade_others_time)
        tip = ("New audio cues start with \"Fade out other audio\" ticked: when one starts, any\n"
               "other audio already playing fades out over this time and stops. Each cue has its\n"
               "own box and time in its panel (untick it for sound effects that play over music).\n"
               "This only sets what new cues start with; cues already in a show keep theirs.")
        for w_ in (self.fade_others_new, self.fade_others_time):
            w_.setToolTip(tip)
        fo_row = QHBoxLayout()
        fo_row.addWidget(self.fade_others_new)
        fo_row.addWidget(self.fade_others_time)
        fo_row.addStretch()
        form.addRow("New audio cues fade out other audio", fo_row)

        self.pause_fade = QDoubleSpinBox()
        self.pause_fade.setRange(0, 5)
        self.pause_fade.setSingleStep(0.1)
        self.pause_fade.setDecimals(1)
        self.pause_fade.setSuffix(" s")
        self.pause_fade.setValue(settings.pause_fade)
        self.pause_fade.setToolTip("P (or the PAUSE button): what's playing fades out over this time\n"
                                   "and holds its place; P again fades it back in, from the same spot.")
        form.addRow("Pause (P) fade", self.pause_fade)

        self.double_go = QDoubleSpinBox()
        self.double_go.setRange(0, 2)
        self.double_go.setSingleStep(0.1)
        self.double_go.setSuffix(" s")
        self.double_go.setValue(settings.double_go)
        self.double_go.setToolTip("A second GO within this time is ignored (protects against double-taps)")
        form.addRow("Double-GO protection", self.double_go)

        self.go_key = QComboBox()
        for value, (label, _q, _m) in GO_KEYS.items():
            self.go_key.addItem(label, value)
        self.go_key.setCurrentIndex(max(0, self.go_key.findData(settings.go_key)))
        self.go_key.setToolTip("The key that fires the next cue. Esc always stops everything.\n"
                               "Page Down is what most presentation clickers send.")
        form.addRow("GO key", self.go_key)

        self.advance = QCheckBox("When the cue at the GO marker finishes, move the marker to the next cue")
        self.advance.setChecked(settings.advance_on_end)
        form.addRow("Stand by", self.advance)
        self.go_stays = QCheckBox("While editing (not in Show Mode), GO plays the cue at the marker "
                                  "and the marker stays on it; GO again stops it")
        self.go_stays.setChecked(settings.edit_go_stays)
        self.go_stays.setToolTip("Handy while trimming or sliding a cue: Space plays it, Space stops "
                                 "it, without jumping to the next one.\nIn Show Mode, GO always "
                                 "moves on to the next cue.")
        form.addRow("", self.go_stays)

        self.keep_black = QCheckBox("Keep a black screen up between video cues\n"
                                    "(with a projector, so the audience never sees the desktop)")
        self.keep_black.setChecked(settings.video_keep_black)
        form.addRow("Video", self.keep_black)
        self.windowed = QCheckBox("Show video in a window instead of full screen (for testing;\n"
                                  "the Screen picked for each cue is used only in full screen)")
        self.windowed.setChecked(settings.video_windowed)
        self.windowed.setToolTip("Off by itself as soon as a second screen is connected, on with a\n"
                                 "single monitor (so the video doesn't cover the cue list), until\n"
                                 "you change it here.")
        form.addRow("", self.windowed)

        # ---- the decoded-audio cache
        self.cache_info = QLabel()
        self.cache_info.setWordWrap(True)
        self.cache_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.cache_info.setToolTip("Every audio file is decoded once into a large uncompressed copy, "
                                   "so GO is instant\nand memory stays low. The copies are shared by "
                                   "all shows. A file is decoded again\nwhen it changes or when the "
                                   "sample rate changes; the old copy stays until it's removed.")
        form.addRow("Disk cache", self.cache_info)
        cache_row = QHBoxLayout()
        reveal = QPushButton({"darwin": "Show in Finder", "win32": "Show in Explorer"}
                             .get(sys.platform, "Open folder"))
        reveal.clicked.connect(self._reveal_cache)
        self.cache_btn = QPushButton("Clear cache…")
        self.cache_btn.setToolTip("Delete the decoded copies, except the ones the open show uses.\n"
                                  "Other shows' files are decoded again when they are next opened.")
        self.cache_btn.clicked.connect(self._clear_cache)
        cache_row.addWidget(reveal)
        cache_row.addWidget(self.cache_btn)
        cache_row.addStretch(1)
        form.addRow("", cache_row)
        self.cache_limit = QComboBox()
        self.cache_limit.addItem("No limit", 0)
        for gb in (2, 5, 10, 20, 50, 100):
            self.cache_limit.addItem(f"{gb} GB", gb)
        i = self.cache_limit.findData(settings.cache_limit_gb)
        if i < 0:
            self.cache_limit.addItem(f"{settings.cache_limit_gb} GB", settings.cache_limit_gb)
            i = self.cache_limit.count() - 1
        self.cache_limit.setCurrentIndex(i)
        self.cache_limit.setToolTip("Past this size, the copies that haven't been used for the longest "
                                    "are deleted\n(they are decoded again if a show needs them). "
                                    "The open show's files are always kept.")
        form.addRow("Cache size limit", self.cache_limit)
        self._show_cache_size()

        # ---- show control: MIDI and OSC
        head = QLabel("Show control (MIDI and OSC)")
        f = head.font()
        f.setBold(True)
        head.setFont(f)
        form.addRow(head)
        self.midi_in = QComboBox()
        self.midi_out = QComboBox()
        for box, ports, saved in ((self.midi_in, midi.list_ports(False), settings.midi_in),
                                  (self.midi_out, midi.list_ports(True), settings.midi_out)):
            box.addItem("None", "")
            for pid, name in ports:
                box.addItem(name, pid)
            i = box.findData(saved)
            if i < 0 and saved:
                box.addItem(f"{saved} (not connected now)", saved)
                i = box.count() - 1
            box.setCurrentIndex(max(0, i))
        self.midi_in.setToolTip("MIDI coming in: a pedal, a keyboard, a console… fires GO, STOP "
                                "or the cues you teach it")
        self.midi_out.setToolTip("Where MIDI cues send their messages (a USB MIDI interface "
                                 "to the desk or the mixer)")
        form.addRow("MIDI input", self.midi_in)
        form.addRow("MIDI output", self.midi_out)
        self._trig = {"go": settings.midi_go, "stop": settings.midi_stop}
        self.trig_labels = {}
        for key, label in (("go", "GO from MIDI"), ("stop", "STOP from MIDI")):
            row = QHBoxLayout()
            lab = QLabel()
            self.trig_labels[key] = lab
            learn = QPushButton("Learn")
            learn.clicked.connect(lambda _=False, k=key: self._learn(k))
            clear = QToolButton()
            clear.setText("✕")
            clear.clicked.connect(lambda _=False, k=key: self._set_trig(k, ""))
            row.addWidget(learn)
            row.addWidget(clear)
            row.addWidget(lab, 1)
            form.addRow(label, row)
            self._set_trig(key, self._trig[key])
        msc_row = QHBoxLayout()
        self.msc_follow = QCheckBox("Follow MSC from the lighting desk: its GO cue N fires cue N here")
        self.msc_follow.setChecked(settings.msc_follow)
        self.msc_dev = QSpinBox()
        self.msc_dev.setRange(0, 127)
        self.msc_dev.setValue(settings.msc_device)
        self.msc_dev.setPrefix("device ")
        self.msc_dev.setToolTip("Only MSC for this device ID (127 = any)")
        msc_row.addWidget(self.msc_follow, 1)
        msc_row.addWidget(self.msc_dev)
        form.addRow("", msc_row)
        osc_row = QHBoxLayout()
        self.osc_in = QCheckBox("Listen for OSC remote control on UDP port")
        self.osc_in.setChecked(settings.osc_in)
        self.osc_port = QSpinBox()
        self.osc_port.setRange(1024, 65535)
        self.osc_port.setValue(settings.osc_port)
        osc_row.addWidget(self.osc_in, 1)
        osc_row.addWidget(self.osc_port)
        form.addRow("OSC in", osc_row)
        self.follow_eos = QCheckBox("Follow Eos: when Eos fires cue N, fire cue N here")
        self.follow_eos.setChecked(settings.follow_eos)
        form.addRow("", self.follow_eos)
        ip = local_ip()
        hint = QLabel(f"Same commands as QLab: /go, /stop, /panic, /cue/N/start, /cue/N/stop, "
                      f"/playhead/N.<br>This computer's address: <b>{ip}</b>. In Eos (Setup ▸ System ▸ "
                      f"Show Control ▸ OSC): OSC TX on, TX IP {ip}, TX port = the port above.")
        hint.setTextFormat(Qt.TextFormat.RichText)
        hint.setWordWrap(True)
        set_role(hint, "dim")
        form.addRow("", hint)
        self.allow = QLineEdit(settings.osc_allow)
        self.allow.setPlaceholderText("anyone on the network   (e.g. 192.168.1.20, 192.168.1.0/24)")
        self.allow.setToolTip("Only these addresses can control the show over OSC and the web "
                              "remote.\nOne or more IP addresses or ranges, separated by commas. "
                              "Empty = anyone on the network.\nThis computer itself is always allowed.")
        form.addRow("Accept control from", self.allow)

        head = QLabel("Web remote and stage display")
        f = head.font()
        f.setBold(True)
        head.setFont(f)
        form.addRow(head)
        web_row = QHBoxLayout()
        self.remote_on = QCheckBox("Serve the remote and stage display on port")
        self.remote_on.setChecked(settings.remote_on)
        self.remote_port = QSpinBox()
        self.remote_port.setRange(1024, 65535)
        self.remote_port.setValue(settings.remote_port)
        web_row.addWidget(self.remote_on, 1)
        web_row.addWidget(self.remote_port)
        form.addRow("Web remote", web_row)
        self.remote_pin = QLineEdit(settings.remote_pin)
        self.remote_pin.setPlaceholderText("no PIN (anyone allowed above can use it)")
        self.remote_pin.setMaxLength(12)
        self.remote_pin.setToolTip("A PIN the phone asks for once. The stage display takes it in "
                                   "its address: /stage?pin=…")
        form.addRow("PIN", self.remote_pin)
        web_hint = QLabel(f"On a phone or tablet on the same network, open "
                          f"<b>http://{ip}:{settings.remote_port}/</b> for GO / STOP / PAUSE and "
                          f"the Cart, or <b>/stage</b> on any screen for a big clock, what's "
                          f"playing, what's next and its notes. Show ▸ Web Remote and Stage "
                          f"Display shows a QR code the phone's camera opens the remote from.")
        web_hint.setTextFormat(Qt.TextFormat.RichText)
        web_hint.setWordWrap(True)
        set_role(web_hint, "dim")
        form.addRow("", web_hint)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        bb.setContentsMargins(10, 4, 10, 10)
        outer.addWidget(bb)
        self.resize(inner.sizeHint().width() + 40,
                    min(inner.sizeHint().height() + 70, int(QApplication.primaryScreen()
                                                            .availableGeometry().height() * 0.9)))

    def _set_trig(self, key: str, trig: str):
        self._trig[key] = trig
        self.trig_labels[key].setText(midi.describe_trigger(trig) if trig else "none")

    def _learn(self, key: str):
        main = self.parent()
        port = self.midi_in.currentData() or ""
        if port != self.s.midi_in:                     # learn from the input picked here
            self.s.midi_in = port
            main._setup_control()
        if main.midi_learn(lambda trig, k=key: self._set_trig(k, trig),
                           "GO" if key == "go" else "STOP"):
            self.trig_labels[key].setText("listening… play a note or press a button")

    def _show_cache_size(self):
        d = media_mod.cache_dir()
        try:
            size, n = media_mod.cache_size()
        except OSError:
            size, n = 0, 0
        home = str(Path.home())
        where = str(d)
        if where.startswith(home + os.sep):
            where = "~" + where[len(home):]
        self.cache_info.setText(f"{human_bytes(size)} in {n} decoded file{'s' if n != 1 else ''}\n{where}")

    def _reveal_cache(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(media_mod.cache_dir())))

    def _in_use_keys(self) -> set:
        media = getattr(self.parent(), "media", None)
        if media is None:
            return set()
        return media_mod.keys_in_use(media.in_use(), media.rate)

    def _clear_cache(self):
        size, _n = media_mod.cache_size()
        if QMessageBox.question(
                self, "Clear cache",
                f"Delete the decoded copies ({human_bytes(size)})?\n\nThe open show's files are kept. "
                f"Other shows' files are decoded again the next time they are opened, which can take "
                f"a while for long tracks.") != QMessageBox.StandardButton.Yes:
            return
        freed = media_mod.clear_cache(self._in_use_keys())
        self._show_cache_size()
        QMessageBox.information(self, "Clear cache", f"Freed {human_bytes(freed)}.")

    def apply(self) -> tuple[bool, bool]:
        """Save; return (audio_changed, rate_changed)."""
        s = self.s
        look = (self.look.currentData(), self.text_size.currentData())
        self.look_changed = (s.look, s.text_scale) != look
        s.look, s.text_scale = look
        old = (s.audio_device, s.rate, s.blocksize, s.channels)
        self.audition_changed = s.audition != (self.audition.currentData() or "")
        s.audio_device = self.device.currentData()
        s.rate = self.rate.currentData()
        s.blocksize = self.block.currentData()
        s.channels = self.channels.currentData()
        s.audition = self.audition.currentData() or ""
        s.stop_fade = self.stop_fade.value()
        s.fade_go = self.fade_go.value()
        s.fade_others_new = self.fade_others_new.isChecked()
        s.fade_others_time = self.fade_others_time.value()
        s.pause_fade = self.pause_fade.value()
        s.double_go = self.double_go.value()
        s.advance_on_end = self.advance.isChecked()
        s.edit_go_stays = self.go_stays.isChecked()
        s.go_key = self.go_key.currentData()
        s.video_keep_black = self.keep_black.isChecked()
        s.cache_limit_gb = self.cache_limit.currentData() or 0
        if self.windowed.isChecked() != s.video_windowed:    # only a real change is kept
            s.video_windowed = self.windowed.isChecked()
        before = (s.midi_in, s.midi_out, s.osc_in, s.osc_port, s.remote_on, s.remote_port,
                  s.remote_pin)
        s.midi_in = self.midi_in.currentData() or ""
        s.midi_out = self.midi_out.currentData() or ""
        s.midi_go, s.midi_stop = self._trig["go"], self._trig["stop"]
        s.msc_follow = self.msc_follow.isChecked()
        s.msc_device = self.msc_dev.value()
        s.osc_in = self.osc_in.isChecked()
        s.osc_port = self.osc_port.value()
        s.follow_eos = self.follow_eos.isChecked()
        s.osc_allow = self.allow.text().strip()
        s.remote_on = self.remote_on.isChecked()
        s.remote_port = self.remote_port.value()
        s.remote_pin = self.remote_pin.text().strip()
        self.control_changed = before != (s.midi_in, s.midi_out, s.osc_in, s.osc_port,
                                          s.remote_on, s.remote_port, s.remote_pin)
        new = (s.audio_device, s.rate, s.blocksize, s.channels)
        return old != new, old[1] != new[1]


# ======================================================================
# Main window
# ======================================================================

def local_ip() -> str:
    """This computer's address on the network (no traffic is sent)."""
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.connect(("10.255.255.255", 1))
            return sk.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def qr_pixmap(matrix: list[list[bool]], module_px: int = 6, dpr: float = 1.0):
    """A QR code (rows of dark / light modules) as a crisp black-on-white
    picture with the 4-module quiet zone scanners need, whatever the look."""
    from PySide6.QtGui import QImage, QPixmap
    quiet = 4
    n = len(matrix) + 2 * quiet
    img = QImage(n, n, QImage.Format.Format_RGB32)
    img.fill(0xFFFFFFFF)
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                img.setPixel(x + quiet, y + quiet, 0xFF000000)
    side = round(n * module_px * max(1.0, dpr))
    pix = QPixmap.fromImage(img.scaled(side, side, Qt.AspectRatioMode.IgnoreAspectRatio,
                                       Qt.TransformationMode.FastTransformation))
    pix.setDevicePixelRatio(max(1.0, dpr))
    return pix


class NetworkDialog(QDialog):
    """Show ▸ Network Devices: the desks and mixers Network cues send to."""

    COLS = ["Name", "Type", "IP address", "Port"]

    def __init__(self, devices: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Network Devices")
        self.resize(760, 380)
        v = QVBoxLayout(self)
        tip = QLabel(
            "The lighting desks, mixers and other OSC devices your Network cues send to. "
            "They're saved with the show.<br>"
            "<b>Eos</b>: Setup ▸ System ▸ Show Control ▸ OSC: OSC RX on, and the RX port here (often 8000). "
            "<b>X32 / M32</b>: port 10023. <b>Wing</b>: port 2223, with a show open on the console.")
        tip.setWordWrap(True)
        set_role(tip, "dim")
        v.addWidget(tip)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 220)
        self.table.setColumnWidth(2, 150)
        self.table.setColumnWidth(3, 80)
        self.table.verticalHeader().hide()
        v.addWidget(self.table, 1)
        for d in devices:
            self._add_row(d)
        row = QHBoxLayout()
        add = QPushButton("Add device")
        add.clicked.connect(lambda: self._add_row({"name": "", "type": "eos", "host": "", "port": 8000},
                                                  edit=True))
        rem = QPushButton("Remove")
        rem.clicked.connect(self._remove)
        test = QPushButton("Send test")
        test.setToolTip("Sends a harmless message to the selected device. "
                        "The X32 and the Wing answer it.")
        test.clicked.connect(self._test)
        self.result = QLabel("")
        self.result.setWordWrap(True)
        for w in (add, rem, test):
            row.addWidget(w)
        row.addWidget(self.result, 1)
        v.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _add_row(self, d: dict, edit: bool = False):
        r = self.table.rowCount()
        self.table.insertRow(r)
        name = QTableWidgetItem(d.get("name", ""))
        name.setData(Qt.ItemDataRole.UserRole, d.get("name", ""))      # the name it had
        self.table.setItem(r, 0, name)
        kind = QComboBox()
        for key, (label, _port) in showcontrol.DEVICE_TYPES.items():
            kind.addItem(label, key)
        kind.setCurrentIndex(max(0, kind.findData(d.get("type", "osc"))))
        kind.setProperty("was", d.get("type", "osc"))
        kind.currentIndexChanged.connect(lambda _i, k=kind: self._type_changed(k))
        self.table.setCellWidget(r, 1, kind)
        self.table.setItem(r, 2, QTableWidgetItem(d.get("host", "")))
        self.table.setItem(r, 3, QTableWidgetItem(str(d.get("port", ""))))
        if edit:
            self.table.setCurrentCell(r, 0)
            self.table.editItem(name)

    def _type_changed(self, combo):
        for r in range(self.table.rowCount()):
            if self.table.cellWidget(r, 1) is combo:
                old = showcontrol.DEVICE_TYPES[combo.property("was")][1]
                port = self.table.item(r, 3)
                if port.text().strip() in ("", str(old)):          # keep a port the user typed
                    port.setText(str(showcontrol.DEVICE_TYPES[combo.currentData()][1]))
                combo.setProperty("was", combo.currentData())

    def _remove(self):
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def _row(self, r: int) -> dict:
        kind = self.table.cellWidget(r, 1).currentData()
        try:
            port = int(self.table.item(r, 3).text().strip())
        except ValueError:
            port = showcontrol.DEVICE_TYPES[kind][1]
        name = self.table.item(r, 0).text().strip()
        if not name:
            name = showcontrol.DEVICE_TYPES[kind][0].split()[-1] if kind != "osc" else "OSC device"
        return {"name": name, "type": kind, "host": self.table.item(r, 2).text().strip(), "port": port}

    def devices(self) -> list:
        out, seen = [], set()
        for r in range(self.table.rowCount()):
            d = self._row(r)
            base, k = d["name"], 2
            while d["name"].lower() in seen:                       # names must be unique
                d["name"] = f"{base} {k}"
                k += 1
            seen.add(d["name"].lower())
            out.append(d)
        return out

    def renamed(self) -> dict:
        devs = self.devices()
        out = {}
        for r, d in enumerate(devs):
            was = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
            if was and was != d["name"]:
                out[was] = d["name"]
        return out

    def _test(self):
        r = self.table.currentRow()
        if r < 0:
            self.result.setText("Select a device first.")
            return
        d = self._row(r)
        if not d["host"]:
            self.result.setText(tint("error", "Type its IP address first."))
            return
        msgs = showcontrol.test_message(d)
        if not msgs:
            self.result.setText("Nothing to test for this type: try a Network cue's ▶ Send now.")
            return
        try:
            reply = osc.send(d["host"], d["port"], msgs,
                             wait_reply=1.0 if d["type"] in ("x32", "wing") else 0.0)
        except OSError as e:
            self.result.setText(tint("error", f"Can't send: {e.strerror or e}"))
            return
        if d["type"] == "eos":
            self.result.setText("Sent /eos/ping. Eos only answers to its own OSC TX address; "
                                "check its diagnostics tab to see it arrive.")
        elif reply:
            self.result.setText(tint("ok", f"✓ {d['name']} answered."))
        else:
            self.result.setText(tint("error", "No answer: check the IP address, the "
                                     "port, and that this computer is on the same network."))

    def _ok(self):
        for r in range(self.table.rowCount()):
            host = self.table.item(r, 2).text().strip()
            if host and not re.fullmatch(r"[A-Za-z0-9.\-:]+", host):
                self.result.setText(tint("error", f"“{host}” isn't an IP address."))
                return
        self.accept()


class ControlBridge(QObject):
    """Hands MIDI and OSC from their listening threads to the main thread."""
    midi = Signal(object)
    osc = Signal(str, list, str)
    remote = Signal(str)


class CheckDialog(QDialog):
    """Show ▸ Check Show: what will go wrong in the show. Double-click a line to go to the cue."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Check Show")
        self.resize(820, 420)
        v = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        f = self.summary.font()
        f.setBold(True)
        self.summary.setFont(f)
        v.addWidget(self.summary)
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["", "Cue", "What to fix"])
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setColumnWidth(0, 34)
        self.list.setColumnWidth(1, 200)
        self.list.header().setStretchLastSection(True)
        self.list.itemDoubleClicked.connect(self._go)
        self.list.itemActivated.connect(self._go)
        v.addWidget(self.list, 1)
        hint = QLabel("Double-click a line to select that cue.  ✖ will go wrong in the show  ·  "
                      "⚠ worth checking  ·  ⚑ flagged by you")
        set_role(hint, "dim")
        v.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        again = bb.addButton("Check Again", QDialogButtonBox.ButtonRole.ActionRole)
        again.clicked.connect(self.main._run_checks)
        bb.rejected.connect(self.close)
        v.addWidget(bb)

    def fill(self):
        self.list.clear()
        probs = self.main.problems
        flagged = [c for c in self.main.show_.all_cues() if c.flagged]
        for p in probs:
            err = p.severity == "error"
            it = QTreeWidgetItem(["✖" if err else "⚠", p.where, p.text])
            it.setForeground(0, QBrush(theme.col("error" if err else "warn")))
            it.setToolTip(2, p.text)
            it.setData(0, ROLE_ID, p.cue_id)
            self.list.addTopLevelItem(it)
        for c in flagged:
            note = c.notes.strip().splitlines()[0] if c.notes.strip() else ""
            it = QTreeWidgetItem(["⚑", f"{c.number}  {c.name}".strip(),
                                  "Flagged" + (f": {note}" if note else "")])
            it.setForeground(0, QBrush(theme.col("warn")))
            it.setData(0, ROLE_ID, c.id)
            self.list.addTopLevelItem(it)
        errs = sum(p.severity == "error" for p in probs)
        warns = len(probs) - errs
        if not probs:
            text, color = "✓ No problems found.", "ok"
        else:
            parts = []
            if errs:
                parts.append(f"{errs} problem{'s' if errs > 1 else ''} that will go wrong in the show")
            if warns:
                parts.append(f"{warns} thing{'s' if warns > 1 else ''} worth checking")
            text, color = ", ".join(parts) + ".", "error" if errs else "warn"
        if flagged:
            text += f"   {len(flagged)} flagged cue{'s' if len(flagged) > 1 else ''}."
        self.summary.setText(text)
        set_role(self.summary, color)

    def _go(self, item, _col=0):
        cid = item.data(0, ROLE_ID)
        if cid:
            self.main.select_cue(cid)


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.show_ = Show()
        self.items: dict[str, QTreeWidgetItem] = {}
        self._running: set[str] = set()
        self.updates: UpdateChecker | None = None     # made by the first Check for Updates
        self._top_running: dict[str, bool] = {}      # top-level cue id -> was stopping
        self._pending: dict[str, QTimer] = {}         # video cues waiting out a delay
        self._group_started: dict[str, float] = {}
        self._playlists: dict[str, dict] = {}         # playlist id -> its run (order, position…)
        self._stop_requested: set[str] = set()       # stopped by hand: don't treat as "finished"
        self._fired_at: dict[str, float] = {}        # main-list cue id -> when it was last fired
        self._stop_runs: dict[str, tuple] = {}       # stop cue id -> (start, fade length)
        self._starting: set[str] = set()             # Start cues firing their target right now
        self._armed: set[str] = set()                # started by GO/auto: ↓ and ⇊ apply
        self._followed: dict[str, float] = {}        # ↓ scheduled: no new ↓ for this cue before…
        self._auto_fired: set[str] = set()           # started by ↓ or ⇊, not by GO itself
        self._auditioning: set[str] = set()          # cue ids playing to the audition output
        self._strip_seen: dict[str, float] = {}      # playing cue id -> when it started (strip)
        self._pause_t0: float | None = None          # Pause: when it was pressed (None = not paused)
        self._paused_ids: set[str] = set()           # cues held by the pause
        self._held: dict[str, float] = {}            # cue id -> when it was paused on its own
        self._pending_left: dict[str, float] = {}    # paused cues still in their delay -> time left
        self.timeline_win: TimelineWindow | None = None
        self.aud_engine: AudioEngine | None = None   # audition on another sound device
        self._audio_missing = ""                      # the chosen show output isn't connected
        self._stall_seen = False                      # the sound card stopped (banner is up)
        self.show_mode = settings.show_mode           # editing locked during the show
        self.midi_in = None                           # midi.Input / midi.Output, when chosen
        self.midi_out = None
        self.osc_server = None
        self._learn = None                            # MIDI learn: callback for the next message
        self._sent: dict[str, tuple] = {}             # send cue id -> (time, ok, what)
        self._load_at: dict[str, float] = {}          # Load to time: cue id -> seconds in
        self._vamp_live: set[str] = set()             # cues started with a vamp, not devamped yet
        self._countdown: tuple | None = None          # (ends at, monotonic; label) for the stage display
        self.undo_go = UndoGo(self)                   # UNDO: take back the last GO / STOP for a few s
        self.cart_win = None
        self.theme_win = None
        self.remote = None                            # the web remote / stage display server
        self._hotkeys: dict[str, str] = {}            # "F5" -> cue id
        self._midi_map: dict[str, str] = {}           # "note:1:60" -> cue id
        self.bridge = ControlBridge(self)
        self.bridge.midi.connect(self._on_midi)
        self.bridge.osc.connect(self._on_osc)
        self.bridge.remote.connect(self._on_remote)
        self.problems: list = []                      # from Check Show
        self.check_dlg = None
        self.check_timer = QTimer(self)
        self.check_timer.setSingleShot(True)
        self.check_timer.setInterval(700)
        self.check_timer.timeout.connect(self._run_checks)
        self.last_go = 0.0
        self.last_esc = 0.0
        self._screen_warned = False
        self._screens_seen = len(QApplication.screens())   # the most connected so far
        self._screens_lost: list[int] = []            # video screens unplugged since (banner is up)
        self.history = History()
        self._clipboard: list = []               # Edit ▸ Copy: copies of cues, for Paste
        self.undo_timer = QTimer(self)           # quick bursts of edits = one undo step
        self.undo_timer.setSingleShot(True)
        self.undo_timer.setInterval(400)
        self.undo_timer.timeout.connect(self._commit_undo)

        self.media = MediaManager(settings.rate)
        self.media.cache_limit = settings.cache_limit_gb * 1000 ** 3
        self.media.changed.connect(self._media_changed)
        self.media.visualReady.connect(self._visual_ready)
        self.engine = self._make_engine(start=False)    # opened once the window is up
        self.video = VideoOutput(self)
        self._configure_video()
        self.video.keyPressed.connect(
            lambda k: self.go() if k == "go" else self.fade_go() if k == "fadego"
            else self.toggle_pause() if k == "pause" else self.stop_all())
        self.video.wantFocus.connect(self.take_focus)
        self.video.error.connect(lambda m: self.flash(m, error=True))
        self.video.cueEnded.connect(self._video_closed)
        self.video.blackChanged.connect(lambda on: self.black_act.setChecked(on))

        if theme.version() == 0:                 # started without app.apply_look (a script)
            theme.apply(QApplication.instance(), settings.look, settings.text_scale)
        self._build_ui()
        self._build_menus()
        self._undo_changed()
        self._build_tools()
        self._restyle()
        self._apply_go_key()
        self._update_banner()
        self._apply_show_mode()

        self.ui_timer = QTimer(self)
        self.ui_timer.setInterval(50)
        self.ui_timer.timeout.connect(self._tick)
        self.ui_timer.start()
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setSingleShot(True)
        self.autosave_timer.setInterval(1200)
        self.autosave_timer.timeout.connect(self.autosave)
        self.resize(1200, 820)
        self._fit_width()                     # (the top row may need more than 1200 px)
        self._update_title()
        self._init_show_defaults()
        self.audio_seconds = 0.0
        self._reset_history()
        QTimer.singleShot(0, self._start_audio)

    def _make_engine(self, start: bool = True) -> AudioEngine:
        s = self.settings
        e = AudioEngine(rate=s.rate, blocksize=s.blocksize,
                        device=self._show_device() if start else None,
                        channels=s.channels)
        if start:
            e.start()
            self._configure_video_audio()
            if hasattr(self, "meter"):
                self.meter.set_channels(e.channels)
                self._fit_width()
        return e

    def _start_audio(self):
        """Open the sound card after the window is on screen (can take a moment)."""
        if self.engine.started:
            return
        self.statusBar().showMessage("Starting audio…")
        # Draw just the status bar. Not QApplication.processEvents(): this runs in
        # the event loop's first pass, and on macOS pumping events here, before
        # the app has finished launching, left the window without its menu bar
        # and deaf to clicks and keys for minutes (it never became the active app).
        self.statusBar().repaint()
        t0 = time.perf_counter()
        self.engine.device = self._show_device()
        self.engine.start()
        self.audio_seconds = time.perf_counter() - t0
        self._configure_video_audio()
        self.meter.set_channels(self.engine.channels)
        self._fit_width()                     # more outputs: a wider meter
        self._setup_audition()
        self._setup_control()
        self._update_banner()
        self.inspector.fill_route()
        self.statusBar().showMessage(f"Audio: {self.engine.device_name}", 4000)

    def _show_device(self):
        """The PortAudio index of the show output chosen in Settings (None = the
        system default). Notes it when that device isn't connected, so the
        window can say the sound went to the system default instead."""
        name = self.settings.audio_device
        dev = resolve_device(name)
        self._audio_missing = name if name and dev is None else ""
        return dev

    def _configure_video_audio(self):
        """Video soundtracks follow the audio settings: the show output, and the
        audition device for the ▶ Play preview window."""
        a = self.settings.audition
        aud = a[len("device:"):] if a.startswith("device:") else ""
        show = "" if self._audio_missing else self.settings.audio_device
        self.video.set_audio_devices(show, aud or show)

    def _forget_unused_media(self, show) -> None:
        """A new show is in: let go of the old show's decoded audio and video frames."""
        self.media.prune(show)
        self.media.trim_cache()
        keep = {c.path for c in show.media_cues()}
        cache = self.inspector._thumb_cache
        for path in [p for p in cache if p not in keep]:
            del cache[path]

    def reconnect_audio(self):
        """File ▸ Reconnect Audio Output: find the sound devices again and reopen them."""
        self.undo_go.forget()
        self._stop_requested.update(self._top_running)
        self.engine.stop()
        if self.aud_engine is not None:
            self.aud_engine.stop()
            self.aud_engine = None
        rescan_devices()                      # only allowed with every stream closed
        self.engine = self._make_engine()
        self._stall_seen = False
        self._setup_audition()
        self._update_banner()
        self.inspector.fill_route()
        self.flash(f"Audio output: {self.engine.device_name}",
                   error=bool(self.engine.error or self._audio_missing))

    # ------------------------------------------------------------ audition

    def _setup_audition(self):
        """Open the audition device, if audition goes to another sound device."""
        if self.aud_engine is not None:
            self.aud_engine.stop()
            self.aud_engine = None
        a = self.settings.audition
        if a.startswith("device:"):
            dev = resolve_device(a[len("device:"):])
            e = AudioEngine(rate=self.settings.rate, blocksize=self.settings.blocksize,
                            device=dev, channels=2)
            e.start()
            if e.silent or dev is None:
                self.flash(f"The audition device isn't available ({a[len('device:'):]}); "
                           "▶ Play goes to the show output.", error=True, ms=10000)
                e.stop()
            else:
                self.aud_engine = e
        self._update_play_labels()
        self.check_timer.start()

    def audition_on(self) -> bool:
        a = self.settings.audition
        return a.startswith("outs:") or (a.startswith("device:") and self.aud_engine is not None)

    def _engines(self) -> list:
        return [self.engine] + ([self.aud_engine] if self.aud_engine is not None else [])

    def volume_live(self, cue: Cue) -> None:
        """A cue's volume points changed: if it's playing, it follows them at once."""
        for eng in self._engines():
            eng.set_volume(cue.id, cue.volume_line())

    def audio_playing(self, cue_id: str) -> bool:
        return any(e.is_playing(cue_id) for e in self._engines())

    def _update_play_labels(self):
        on = self.audition_on()
        if hasattr(self, "inspector"):
            self.inspector.play_btn.setText("🎧  Audition" if on else "▶  Play")
            self.inspector.play_btn.setToolTip(
                ("Plays this cue to the audition output (headphones), not the house.\n" if on else
                 "Plays this cue without moving the GO position.\n") +
                "Starts from the green point if you clicked the waveform.")
        if hasattr(self, "a_play"):
            self.a_play.setText("Audition Selected Cue" if on else "Play Selected Cue")
            self.a_play.setToolTip("Audition the selected cue (headphones)  (Ctrl+P)" if on
                                   else "Play the selected cue (doesn't move GO)  (Ctrl+P)")

    def _configure_video(self):
        s = self.settings
        self.video.configure(s.video_windowed, s.video_keep_black, len(QApplication.screens()),
                             GO_KEYS[s.go_key][2])

    def _apply_go_key(self):
        label = GO_KEYS[self.settings.go_key][0].split(" (")[0]
        self.go_btn.setToolTip(f"Fire the next cue ({label}).\n"
                               f"Shift+click or Shift+{label}: fade out what's playing and GO.")
        self.next_caption.setText(f"{label} = GO  ·  Shift+{label} = Fade & GO")
        self.go_btn.set_key(label)
        self.fade_go_btn.set_key(f"Shift+{label}")
        self.fade_go_btn.setToolTip(
            f"Fade & GO (Shift+{label}): everything playing fades out "
            f"({self.settings.fade_go:.1f} s, set in Settings) while the next cue starts.")
        self.go_act.setText(f"GO\t{label}")
        self.fade_go_act.setText(f"Fade && GO\tShift+{label}")
        self._configure_video()

    def _init_show_defaults(self):
        if self.show_.default_screen is None:
            self.show_.default_screen = self.settings.video_screen

    # ------------------------------------------------------------- layout

    def _build_ui(self):
        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(8, 8, 8, 4)

        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setObjectName("banner")
        self.banner.hide()
        v.addWidget(self.banner)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.go_btn = BigButton("GO", "goBtn", "Fire the next cue", 190)
        self.fade_go_btn = BigButton("FADE\n& GO", "fadeGoBtn", "Fade & GO", 110, size=16)
        self.stop_btn = BigButton("STOP", "stopBtn", "Stop everything with a fade (Esc). "
                                  "Press Esc twice to stop instantly.", 140)
        self.stop_btn.set_key("Esc")
        self.pause_btn = BigButton("PAUSE", "pauseBtn", "Pause everything playing (P): a quick "
                                   "fade, then it holds its place. P again carries on.", 130, size=19)
        self.pause_btn.set_key("P")
        self.undo_btn = BigButton("UNDO", "undoBtn", "", 92, size=16)
        self.undo_btn.set_key("⌫")
        self.undo_btn.setEnabled(False)
        self.undo_btn.clicked.connect(self.undo_last_go)
        self._undo_timer = QTimer(self)
        self._undo_timer.setInterval(100)
        self._undo_timer.timeout.connect(self._undo_tick)
        self.go_btn.clicked.connect(self._go_clicked)
        self.stop_btn.clicked.connect(self.stop_all)
        self.pause_btn.clicked.connect(self.toggle_pause)
        self.fade_go_btn.clicked.connect(self.fade_go)
        top.addWidget(self.go_btn)
        top.addWidget(self.fade_go_btn)
        top.addWidget(self.stop_btn)
        top.addWidget(self.pause_btn)
        top.addWidget(self.undo_btn)

        # NOW PLAYING: a VIDEO lane (one row per screen) and an AUDIO lane (one row per
        # cue), the playing strip leading its cue's lane, each row with Pause/Fade/Stop;
        # then other cues running (Stop, Fade, Wait cues)
        self.now_box = QFrame()
        self.now_box.setObjectName("nowBox")
        nb = QVBoxLayout(self.now_box)
        nb.setContentsMargins(14, 8, 14, 10)
        nb.setSpacing(4)
        cap_row = QHBoxLayout()
        self.now_caption = QLabel("▶  NOW PLAYING")
        self.now_caption.setObjectName("nowCap")
        self.now_clock = QLabel("")                  # the countdown, if one runs
        self.now_clock.setProperty("role", "dim")
        self.now_clock.setToolTip("The countdown (Tools ▸ Countdown)")
        cap_row.addWidget(self.now_caption)
        cap_row.addStretch()
        cap_row.addWidget(self.now_clock)
        self.playing_strip = PlayingStrip()
        self.now_lanes = NowLanes(self.playing_strip)
        self.now_lanes.action.connect(self._lane_action)
        self.running_label = QLabel("")
        self.running_label.setObjectName("nowOthers")
        self.running_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.running_label.hide()
        nb.addLayout(cap_row)
        nb.addWidget(self.now_lanes)
        nb.addWidget(self.running_label)
        nb.addStretch()

        # STANDBY: what GO fires next
        self.sb_box = QFrame()
        self.sb_box.setObjectName("sbBox")
        sbl = QVBoxLayout(self.sb_box)
        sbl.setContentsMargins(14, 8, 14, 10)
        sbl.setSpacing(3)
        head = QHBoxLayout()
        self.sb_caption = QLabel("→  STANDBY")
        self.sb_caption.setObjectName("sbCap")
        self.next_caption = QLabel("")
        self.next_caption.setObjectName("sbHint")
        self.next_caption.setWordWrap(True)          # narrow window or big text: two lines
        self.next_caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        head.addWidget(self.sb_caption, 0, Qt.AlignmentFlag.AlignTop)
        head.addSpacing(12)
        head.addWidget(self.next_caption, 1)
        self.next_label = QLabel("—")
        self.next_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.next_notes = QLabel("")
        self.next_notes.setWordWrap(True)
        self.next_notes.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.next_notes.setToolTip("The notes of the cue on standby")
        self.next_notes.hide()
        self.next_details = QLabel("")
        self.next_details.setObjectName("sbDetails")
        self.next_details.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sbl.addLayout(head)
        sbl.addWidget(self.next_label)
        sbl.addWidget(self.next_notes)
        sbl.addWidget(self.next_details)
        sbl.addStretch()

        for box in (self.now_box, self.sb_box):       # always half and half
            box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            box.setMinimumWidth(240)
        top.addWidget(self.now_box, 1)
        top.addWidget(self.sb_box, 1)
        self.meter = Meter()
        self.meter.set_channels(self.engine.channels)
        top.addWidget(self.meter)
        v.addLayout(top)

        self.tools_row = QHBoxLayout()          # filled in by _build_tools()
        self.tools_row.setSpacing(4)
        self.tools_row.setContentsMargins(0, 4, 0, 2)
        v.addLayout(self.tools_row)

        self.tree = CueTree()
        self.tree.currentItemChanged.connect(self._current_changed)
        self.tree.filesDropped.connect(self.add_files)
        self.tree.orderChanged.connect(self._order_from_tree)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemClicked.connect(self._item_clicked)
        self.tree.itemDoubleClicked.connect(
            lambda *_: None if self.show_mode else self.inspector.name.setFocus())

        self.inspector = Inspector(self)
        self.media.frameReady.connect(self.inspector._frame_ready)
        self.inspector.edited.connect(self._cue_edited)

        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.tree)
        # the cue panel, and in its bottom right corner what the video output shows
        low = QWidget()
        lh = QHBoxLayout(low)
        lh.setContentsMargins(0, 0, 0, 0)
        lh.setSpacing(8)
        lh.addWidget(self.inspector, 4)
        self.video_box = VideoOutBox(self.video, self._cue_label)
        self.video_box.set_rate(self.settings.preview_rate)
        self.video_box.setMinimumWidth(210)
        self.video_box.setMaximumWidth(320)
        self.video_box.rateChanged.connect(lambda r: setattr(self.settings, "preview_rate", r))
        lh.addWidget(self.video_box, 1, Qt.AlignmentFlag.AlignBottom)
        self.video_box.setVisible(self.video.can_preview and self.settings.preview_box)
        split.addWidget(low)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        # drag the line between the list and the cue panel to give a group's timeline room
        # (its lanes grow with it); where it was left is kept for next time
        state = self.settings.q.value("ui/main_split")
        if isinstance(state, QByteArray) and not state.isEmpty():
            split.restoreState(state)
        split.splitterMoved.connect(
            lambda *_: self.settings.q.setValue("ui/main_split", split.saveState()))
        self.split = split
        v.addWidget(split, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage("Ready. Drag audio or video files into the cue list.")

    def _build_menus(self):
        mb = self.menuBar()

        def act(menu, text, slot, shortcut=None):
            a = QAction(text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.triggered.connect(slot)
            menu.addAction(a)
            return a

        m = mb.addMenu("&File")
        act(m, "New Show", self.new_show, "Ctrl+N")
        act(m, "Open Show…", lambda: self.open_show(), "Ctrl+O")
        self.a_save = act(m, "Save", self.save, "Ctrl+S")
        act(m, "Save As…", self.save_as, "Ctrl+Shift+S")
        m.addSeparator()
        act(m, "Import QLab Workspace…", lambda: self.import_qlab())
        act(m, "Export Cue Sheet…", lambda: self.export_cue_sheet())
        self.a_findmedia = act(m, "Find Missing Media…", lambda: self.find_missing_media())
        m.addSeparator()
        self.a_settings = act(m, "Settings…", self.open_settings, "Ctrl+,")
        # Keep Settings in the File menu on a Mac too: by default Qt moves it to the
        # application menu, but the app's messages and the README all say
        # File ▸ Settings. A Mac gets a second one there, where Mac users look for it.
        self.a_settings.setMenuRole(QAction.MenuRole.NoRole)
        if sys.platform == "darwin":
            # Qt gives this one its Cmd+, itself: no shortcut here, or it would clash.
            # (Its name in the menu comes from app.name_mac_settings_item.)
            self.a_app_settings = act(m, "Settings…", self.open_settings)
            self.a_app_settings.setMenuRole(QAction.MenuRole.PreferencesRole)
        self.a_reconnect = act(m, "Reconnect Audio Output", self.reconnect_audio)
        self.a_reconnect.setToolTip("Looks for sound devices again (one plugged in since the app "
                                    "started) and reopens the outputs chosen in Settings")
        m.addSeparator()
        self.a_quit = act(m, "Quit", self.close, "Ctrl+Q")
        if sys.platform == "darwin":
            # Qt would move Quit out of File into the application menu. Keep it here,
            # and add a second one for Qt to move, so both close the window the same
            # way. That one gets its Cmd+Q from Qt: no shortcut here, or it would clash.
            self.a_quit.setMenuRole(QAction.MenuRole.NoRole)
            self.a_app_quit = act(m, "Quit Open Cue Player", self.close)
            self.a_app_quit.setMenuRole(QAction.MenuRole.QuitRole)

        m = mb.addMenu("&Edit")
        self.a_undo = act(m, "Undo", self.undo, "Ctrl+Z")
        self.a_redo = act(m, "Redo", self.redo, "Ctrl+Shift+Z")
        self.a_redo.setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        m.addSeparator()
        self.a_copy = act(m, "Copy Cue", lambda: self.copy_cues(), "Ctrl+C")
        self.a_paste = act(m, "Paste Cue (after the selected cue)", lambda: self.paste_cues(), "Ctrl+V")
        self.a_dup = act(m, "Duplicate Cue", lambda: self.duplicate_cues(), "Ctrl+D")

        m = mb.addMenu("&Cue")
        self.a_add = act(m, "Add Audio / Video Files…", self.add_files_dialog, "Ctrl+I")
        self.a_stopcue = act(m, "Add Stop Cue", self.add_stop_cue, "Ctrl+T")
        self.a_fadecue = act(m, "Add Fade Cue", self.add_fade_cue, "Ctrl+Shift+F")
        self.a_netcue = act(m, "Add Network Cue (OSC: Eos, X32, Wing…)", self.add_network_cue,
                            "Ctrl+Shift+N")
        self.a_midicue = act(m, "Add MIDI Cue", self.add_midi_cue, "Ctrl+Shift+M")
        more = m.addMenu("Add Other Cue")
        self.a_memocue = act(more, "Memo Cue (a note, plays nothing)",
                             lambda: self.add_control_cue("memo"))
        self.a_waitcue = act(more, "Wait Cue (takes time, for ↓ chains)",
                             lambda: self.add_control_cue("wait"))
        self.a_startcue = act(more, "Start Cue (starts another cue)",
                              lambda: self.add_control_cue("start"))
        self.a_devampcue = act(more, "Devamp Cue (ends a vamp loop)",
                               lambda: self.add_control_cue("devamp"))
        self.a_delete = act(m, "Delete Cue", self.delete_cue, "Delete")
        m.addSeparator()
        self.a_marker = act(m, "Add Marker (at the playhead or the green point)",
                            lambda: self.inspector.add_marker(), "M")
        m.addSeparator()
        self.a_up = act(m, "Move Up", lambda: self.move_cue(-1), "Ctrl+Up")
        self.a_down = act(m, "Move Down", lambda: self.move_cue(1), "Ctrl+Down")
        m.addSeparator()
        self.a_group = act(m, "Group Selected Cues", lambda: self.group_selected(), "Ctrl+G")
        self.a_ungroup = act(m, "Ungroup", self.ungroup, "Ctrl+Shift+G")
        self.a_playlist = act(m, "New Playlist", lambda: self.new_playlist(), "Ctrl+Shift+P")
        m.addSeparator()
        self.a_renumber = act(m, "Renumber All Cues", self.renumber)

        m = mb.addMenu("&Show")
        self.go_act = act(m, "GO", self.go)
        self.fade_go_act = act(m, "Fade && GO", self.fade_go)
        act(m, "Stop All (fade)\tEsc", self.stop_all)
        act(m, "Stop All Instantly\tEsc Esc", self.panic)
        self.pause_act = act(m, "Pause / Resume\tP", self.toggle_pause)
        self.undo_act = act(m, "Undo Last GO / STOP\tBackspace", self.undo_last_go)
        self.undo_act.setEnabled(False)
        self.a_goto = act(m, "Go to Cue…", self.focus_jump, "Ctrl+J")
        self.a_timeline = act(m, "Timeline Window…", lambda: self.open_timeline(), "Ctrl+Shift+T")
        self.a_cart = act(m, "Cart (sound effects pad)…", lambda: self.open_cart(), "Ctrl+Shift+K")
        self.a_loadtime = act(m, "Load to Time…", lambda: self.load_to_time(), "Ctrl+Shift+L")
        self.a_countdown = act(m, "Countdown on the Stage Display…", self.set_countdown)
        self.a_remote = act(m, "Web Remote and Stage Display…", self.open_remote_info)
        m.addSeparator()
        self.a_play = act(m, "Play Selected Cue",
                          lambda: self._selected() and self.fire(self._selected(), audition=True), "Ctrl+P")
        m.addSeparator()
        self.black_act = act(m, "Black Screen on Video Screens", self.toggle_black, "Ctrl+B")
        self.black_act.setCheckable(True)
        m.addSeparator()
        self.a_auto = act(m, "Auto Level (same loudness for every audio cue)",
                          lambda: self.set_auto_level(self.a_auto.isChecked()))
        self.a_auto.setCheckable(True)
        tm = m.addMenu("Auto Level Target")
        self.auto_target_acts = {}
        group = QActionGroup(self)
        for db in media_mod.AUTO_TARGETS:
            a = act(tm, f"{db:+.0f} dB" if db else "0 dB",
                    lambda _=False, v=db: self.set_auto_target(v))
            a.setCheckable(True)
            group.addAction(a)
            self.auto_target_acts[db] = a
        m.addSeparator()
        self.a_netdev = act(m, "Network Devices…", self.edit_network_devices)
        self.a_check = act(m, "Check Show…", self.open_check, "Ctrl+K")
        self.a_lock = act(m, "Show Mode (Lock Editing)", self.toggle_show_mode, "Ctrl+L")
        self.a_lock.setCheckable(True)

        m = mb.addMenu("&View")
        lm = m.addMenu("Look")
        self.look_acts, self.size_acts = {}, {}
        group = QActionGroup(self)
        self.a_themes = act(lm, "Browse Themes…", self.open_themes)
        for _title, looks in theme.groups():
            lm.addSeparator()
            for key in looks:
                a = act(lm, theme.name_of(key), lambda _=False, k=key: self.set_look(k))
                a.setCheckable(True)
                group.addAction(a)
                self.look_acts[key] = a
        sm = m.addMenu("Text Size")
        group = QActionGroup(self)
        for pct in theme.TEXT_SIZES:
            a = act(sm, f"{pct} %", lambda _=False, v=pct: self.set_look(pct=v))
            a.setCheckable(True)
            group.addAction(a)
            self.size_acts[pct] = a
        a = act(m, "Bigger Text", lambda: self.step_text(1), "Ctrl+=")
        a.setShortcuts([QKeySequence("Ctrl+="), QKeySequence("Ctrl++")])
        act(m, "Smaller Text", lambda: self.step_text(-1), "Ctrl+-")
        if self.video.can_preview:
            m.addSeparator()
            self.a_preview = act(m, "Video Output Preview", self._preview_shown)
            self.a_preview.setCheckable(True)
            self.a_preview.setChecked(self.settings.preview_box)
        if sys.platform != "darwin":                  # the Mac menu bar has no room for it
            mb.setCornerWidget(self._look_bar(), Qt.Corner.TopRightCorner)

        m = mb.addMenu("&Help")
        act(m, "Keyboard Shortcuts", self.show_shortcuts, "F1")
        self.a_updates = act(m, "Check for Updates…", self.check_updates)
        # On a Mac it belongs in the application menu, near About (Qt moves it there).
        self.a_updates.setMenuRole(QAction.MenuRole.ApplicationSpecificRole)
        act(m, "About", self.about)

    def _preview_shown(self):
        on = self.a_preview.isChecked()
        self.settings.preview_box = on
        self.video_box.setVisible(on)

    def _cue_label(self, cue_id: str) -> str:
        cue = self.show_.find(cue_id)
        return f"{cue.number}  {cue.name}".strip() if cue is not None else ""

    def _check_screens(self):
        """A screen that video cues use was unplugged: say so until it is back."""
        n = len(QApplication.screens())
        self._screens_seen = max(self._screens_seen, n)
        lost = []
        in_window = self.settings._get("video/windowed_chosen", False, bool) and \
            self.settings.video_windowed
        if n < self._screens_seen and not in_window:
            lost = sorted({c.screen for c in self.show_.all_cues()
                           if c.kind == "video" and n <= c.screen < self._screens_seen})
        if lost != self._screens_lost:
            self._screens_lost = lost
            self._update_banner()

    def _look_bar(self) -> QWidget:
        """Look and text size, at the right of the menu bar: quick to change mid-show
        (house lights down: Booth). None of it takes the keyboard (Space is GO)."""
        bar = QWidget(self.menuBar())
        self.look_bar = bar
        h = QHBoxLayout(bar)
        h.setContentsMargins(0, 2, 8, 2)
        h.setSpacing(4)
        lab = QLabel("Look")
        set_role(lab, "dim")
        h.addWidget(lab)
        self.look_btns = {}
        for key, label in theme.BUILT_IN.items():
            b = QToolButton()
            b.setText(label)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setToolTip(f"{label} look  (View ▸ Look)")
            b.clicked.connect(lambda _=False, k=key: self.set_look(k))
            h.addWidget(b)
            self.look_btns[key] = b
        self.themes_btn = QToolButton()                # lit while a color theme is in use
        self.themes_btn.setText("Themes…")
        self.themes_btn.setCheckable(True)
        self.themes_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.themes_btn.setToolTip("Color themes, with a picture of each  (View ▸ Look ▸ Browse Themes)")
        self.themes_btn.clicked.connect(self.open_themes)
        h.addWidget(self.themes_btn)
        h.addSpacing(10)
        lab = QLabel("Text")
        set_role(lab, "dim")
        h.addWidget(lab)
        self.size_btn = QToolButton()
        self.size_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.size_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.size_btn.setToolTip("Text size  (Ctrl+= bigger, Ctrl+- smaller)")
        menu = QMenu(self.size_btn)
        for pct in theme.TEXT_SIZES:
            menu.addAction(f"{pct} %", lambda v=pct: self.set_look(pct=v))
        self.size_btn.setMenu(menu)
        h.addWidget(self.size_btn)
        return bar

    def open_themes(self):
        """View ▸ Look ▸ Browse Themes."""
        from opencue.themepicker import ThemePicker
        if hasattr(self, "themes_btn"):                # (the click itself toggled the button)
            self.themes_btn.setChecked(theme.current() not in theme.BUILT_IN)
        if self.theme_win is None:
            self.theme_win = ThemePicker(self)
        self.theme_win.open()

    def set_look(self, look: str | None = None, pct: int | None = None):
        """Switch the look and/or the text size, right away (it's saved for next time)."""
        look = theme.valid(look or self.settings.look)
        pct = theme.valid_scale(pct if pct is not None else self.settings.text_scale)
        self.settings.look, self.settings.text_scale = look, pct
        theme.apply(QApplication.instance(), look, pct)
        self._restyle()
        self.flash(f"Look: {theme.name_of(look)}, text {pct} %")

    def _fit_width(self) -> None:
        """Make the window wide enough for its top row (GO … UNDO, NOW PLAYING and
        STANDBY at their narrowest, the meter), with a little room to spare, never
        wider than the screen. Without this the window could open narrower than
        that row (1200 px asked, about 1260 needed), and the meter was drawn over
        the STANDBY box until the window was resized. The meter widens once the
        sound card's outputs are known, and bigger text widens the buttons."""
        if self.isMaximized() or self.isFullScreen():
            return
        need = self.minimumSizeHint().width() + theme.px(160)
        scr = self.screen() or QApplication.primaryScreen()
        if scr is not None:
            need = min(need, scr.availableGeometry().width())
        if self.width() < need:
            self.resize(need, self.height())

    def step_text(self, step: int):
        sizes = list(theme.TEXT_SIZES)
        i = sizes.index(theme.scale()) if theme.scale() in sizes else 0
        self.set_look(pct=sizes[max(0, min(len(sizes) - 1, i + step))])

    def _restyle(self):
        """After a change of look or text size: the fonts set by hand, the icons,
        the colors of the rows and the pictures."""
        for key, a in self.look_acts.items():
            a.setChecked(key == theme.current())
        for pct, a in self.size_acts.items():
            a.setChecked(pct == theme.scale())
        for key, b in getattr(self, "look_btns", {}).items():
            b.setChecked(key == theme.current())
        if hasattr(self, "themes_btn"):
            self.themes_btn.setChecked(theme.current() not in theme.BUILT_IN)
        if self.theme_win is not None:
            self.theme_win.restyle()
        if hasattr(self, "size_btn"):
            self.size_btn.setText(f"{theme.scale()} %")
        self.go_btn.restyle()
        self.fade_go_btn.restyle()
        self.stop_btn.restyle()
        self.pause_btn.restyle()
        self.undo_btn.restyle()
        QTimer.singleShot(0, self._fit_width)    # bigger text: a wider top row
        cap = theme.font(-1, bold=True)
        cap.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 110)
        self.now_caption.setFont(cap)
        self.sb_caption.setFont(cap)
        self.next_caption.setFont(theme.font(-1, bold=True))
        self.next_label.setFont(theme.font(size=19, bold=True))
        self.next_notes.setFont(theme.font(0.5))
        self.next_details.setFont(theme.font(-1, mono=True))
        self.running_label.setFont(theme.font(-0.5))
        self.now_clock.setFont(theme.font(-1))
        self.playing_strip.restyle()
        self.now_lanes.restyle()
        self.meter.restyle()
        self.video_box.restyle()
        self.tree.restyle()
        for icon, b in self.tool_buttons.items():
            b.defaultAction().setIcon(tool_icon(icon))
            b.setIconSize(QSize(theme.px(20), theme.px(20)))
            b.setFixedSize(theme.px(34), theme.px(32))
        self.inspector.restyle()
        for cue in self.show_.all_cues():
            self._refresh_row(cue)
        if self.timeline_win is not None:
            self.timeline_win.restyle()
        self.update()

    def _build_tools(self):
        """The row of small buttons under GO / STOP: everyday cue work (no Delete, on purpose)."""
        from PySide6.QtWidgets import QToolButton
        tools = [
            (self.a_undo, "undo", "Undo"),
            (self.a_redo, "redo", "Redo"),
            None,
            (self.a_add, "add", "Add audio / video files"),
            (self.a_stopcue, "stop", "Add a Stop cue"),
            (self.a_fadecue, "fade", "Add a Fade cue (change a playing cue's level)"),
            (self.a_netcue, "network", "Add a Network cue: fire an Eos cue, recall an X32 / Wing scene…"),
            (self.a_midicue, "midi", "Add a MIDI cue: program change, note, MSC GO…"),
            None,
            (self.a_up, "up", "Move the cue up"),
            (self.a_down, "down", "Move the cue down"),
            None,
            (self.a_group, "group", "Group the selected cues"),
            (self.a_ungroup, "ungroup", "Ungroup"),
            (self.a_playlist, "playlist", "New playlist: its cues play one after another"),
            None,
            (self.a_goto, "goto", "Go to cue…"),
            (self.a_play, "play", "Play the selected cue (doesn't move GO)"),
            (self.black_act, "black", "Black screen on the video screens"),
            None,
            (self.a_check, "check", "Check Show: missing files, bad cue numbers…"),
            (self.a_lock, "lock", "Show Mode: lock editing for the show"),
            (self.a_settings, "settings", "Settings"),
        ]
        self.tool_buttons = {}
        for t in tools:
            if t is None:
                self.tools_row.addSpacing(8)
                continue
            action, icon, tip = t
            action.setIcon(tool_icon(icon))
            b = QToolButton()
            b.setDefaultAction(action)
            b.setProperty("tool", True)
            b.setIconSize(QSize(theme.px(20), theme.px(20)))
            b.setFixedSize(theme.px(34), theme.px(32))
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)        # Space must never "click" a tool
            keys = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
            action.setToolTip(f"{tip}  ({keys})" if keys else tip)
            self.tools_row.addWidget(b)
            self.tool_buttons[icon] = b
        self.tools_row.addSpacing(8)
        self.problem_badge = QPushButton("")
        self.problem_badge.setObjectName("problemBadge")
        self.problem_badge.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.problem_badge.setCursor(Qt.CursorShape.PointingHandCursor)
        self.problem_badge.clicked.connect(self.open_check)
        self.problem_badge.hide()
        self.tools_row.addWidget(self.problem_badge)
        self.mode_chip = QLabel("🔒 SHOW MODE")
        self.mode_chip.setObjectName("modeChip")
        self.mode_chip.setToolTip("Editing is locked. GO, STOP and ▶ Play work as usual.\n"
                                  "Ctrl+L (or the padlock) unlocks it.")
        self.mode_chip.hide()
        self.tools_row.addWidget(self.mode_chip)
        self.tools_row.addStretch()
        self._build_mode_toggle()
        self._update_undo_actions()

    def _build_mode_toggle(self):
        """Edit | Show switch at the right of the footer (status bar)."""
        box = QWidget()
        box.setObjectName("modeToggle")
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 2, 6, 2)
        row.setSpacing(0)
        self.mode_edit_btn = QPushButton("✎ Edit")
        self.mode_show_btn = QPushButton("🔒 Show")
        self.mode_edit_btn.setProperty("seg", "left")
        self.mode_show_btn.setProperty("seg", "right")
        self.mode_edit_btn.setToolTip("Edit Mode: cues can be changed, moved and deleted")
        self.mode_show_btn.setToolTip("Show Mode: lock editing for the show  (Ctrl+L)")
        for b in (self.mode_edit_btn, self.mode_show_btn):
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)   # Space must stay GO
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            row.addWidget(b)
        self.mode_edit_btn.clicked.connect(lambda: self.set_show_mode(False))
        self.mode_show_btn.clicked.connect(lambda: self.set_show_mode(True))
        self.statusBar().addPermanentWidget(box)
        self._sync_mode_toggle()

    def _sync_mode_toggle(self):
        if not hasattr(self, "mode_show_btn"):
            return
        on = self.show_mode
        self.mode_show_btn.setChecked(on)
        self.mode_edit_btn.setChecked(not on)

    # ------------------------------------------------------------- helpers

    def flash(self, msg: str, error: bool = False, ms: int = 6000):
        sb = self.statusBar()
        if sb.property("error") != error:
            sb.setProperty("error", error)
            sb.style().unpolish(sb)
            sb.style().polish(sb)
        self.statusBar().showMessage(msg, ms)

    def take_focus(self):
        self.raise_()
        self.activateWindow()
        if not isinstance(QApplication.focusWidget(), TEXT_INPUTS):
            self.tree.setFocus()

    def _selected(self) -> Cue | None:
        """The cue being edited (can be a cue inside a group)."""
        item = self.tree.currentItem()
        return self.show_.find(item.data(0, ROLE_ID)) if item else None

    def _standby_item(self):
        """The list row GO fires: the selected row, or its group."""
        item = self.tree.currentItem()
        if item is not None and item.parent() is not None:
            return item.parent()
        return item

    def _standby(self) -> Cue | None:
        item = self._standby_item()
        return self.show_.find(item.data(0, ROLE_ID)) if item else None

    def select_cue(self, cue_id: str):
        item = self.items.get(cue_id)
        if item is not None:
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)

    # ------------------------------------------------------------ group timelines

    def group_lanes(self, g: Cue, waves: bool = False) -> list:
        """The lanes of a group's timeline. A playlist's cues sit end to end.
        `waves`: also hand over each cue's waveform (the Timeline window draws it)."""
        lanes = []
        t = 0.0
        for k, ch in enumerate(g.children, 1):
            dur = self.media.duration(ch)
            length = ch.play_length(dur)
            marks, peaks, src, norm = [], None, None, False
            vol = [{"t": p["t"] - ch.start, "db": p["db"]} for p in ch.volume_points] \
                if ch.kind == "audio" else []
            room = 0.0                     # how much of its start sliding past GO may cut
            if ch.has_media and length is not None and not ch.path.lower().endswith(tuple(STILL_EXTS)):
                room = max(0.0, round(length - max(MIN_KEEP, ch.fade_in + ch.fade_out), 3))
            if ch.has_media:
                end = ch.effective_end(dur)
                marks = [(m["t"] - ch.start, m.get("name", "")) for m in ch.markers
                         if m["t"] >= ch.start and (end is None or m["t"] <= end)]
                if waves and dur:
                    if ch.kind == "audio":
                        a = self.media.audio.get(ch.path)
                        peaks = a.peaks if a else None
                    elif not ch.path.lower().endswith(tuple(STILL_EXTS)):
                        vis = self.media.visuals.get(ch.path)
                        if vis is None:
                            self.media.request_visual(ch)
                        peaks, norm = (vis.peaks if vis else None), True
                    src = (dur, ch.start, end)
            if g.is_playlist:
                lanes.append(Lane(ch.id, f"{k}. {ch.name}", ch.kind, t + ch.delay, length,
                                  ch.fade_in, ch.fade_out, base=t, markers=marks, peaks=peaks,
                                  src=src, normalize=norm, start=ch.start, cut_room=room,
                                  file_dur=dur if room or length else None,
                                  fade_shape=ch.fade_shape if ch.kind == "audio" else "linear",
                                  level_db=ch.level_db, volume=vol))
                t += ch.delay + (length if length is not None else 3.0)
            else:
                lanes.append(Lane(ch.id, f"{ch.number}  {ch.name}".strip(), ch.kind, ch.delay,
                                  length, ch.fade_in, ch.fade_out, markers=marks, peaks=peaks,
                                  src=src, normalize=norm, start=ch.start, cut_room=room,
                                  file_dur=dur if room or length else None, row_key=ch.row_id,
                                  fade_shape=ch.fade_shape if ch.kind == "audio" else "linear",
                                  level_db=ch.level_db, volume=vol))
        return lanes

    def _span(self, cue: Cue) -> tuple[float, float]:
        """The stretch of time a cue of a group takes after GO (a still image: to the end)."""
        if not cue.has_media:
            return cue.delay, cue.delay                   # network, MIDI…: a moment
        length = cue.play_length(self._duration(cue))
        return cue.delay, (math.inf if length is None else cue.delay + length)

    def _row_mates(self, g: Cue, cue: Cue) -> list:
        """The other cues of group `g` on `cue`'s row (Cue.row_id)."""
        if not cue.row_id:
            return []
        return [c for c in g.children if c is not cue and c.row_id == cue.row_id]

    def move_lane_to_row(self, cue_id: str, other_id: str):
        """A lane was dragged onto another row of its group's timeline: it shares
        the row of the cue `other_id`, or (other_id "") gets a row of its own at
        the bottom. In the cue list it moves next to its new row-mates, in time
        order, so the list reads like the timeline (row-mates listed out of time
        order, after a delay was typed in, are put right too). See
        join_row. Playing doesn't change."""
        child = self.show_.find(cue_id)
        g = self.show_.parent_of(cue_id)
        if child is None or g is None or g.is_playlist or self._edit_blocked():
            return
        what = f"Cue {child.number}" if child.number else "The cue"
        other = self.show_.find(other_id) if other_id else None
        if other_id and (other is None or other is child or self.show_.parent_of(other_id) is not g):
            return
        if other is not None:
            if not other.row_id:
                other.row_id = new_row_id()
            child.row_id = other.row_id
            g.children[:] = join_row(g.children, child)
            msg = f"{what} now shares a row with cue {other.number}." if other.number else \
                f"{what} now shares a row."
        else:
            child.row_id = ""
            g.children.remove(child)
            g.children.append(child)
            msg = f"{what} has a row of its own."
        self._move_item(g, child)
        for c in g.children:                              # and any that were put in time order
            self._move_item(g, c)                         # (from the top: those above are in place)
        self.flash(msg)
        self._cue_edited(child, False)

    def own_row(self, cue: Cue):
        """Right-click ▸ Give it a row of its own: drawn on its own row, just under
        the one it was on."""
        if self._edit_blocked() or not cue.row_id:
            return
        cue.row_id = ""
        self.flash(f"Cue {cue.number} has a row of its own." if cue.number else
                   "The cue has a row of its own.")
        self._cue_edited(cue, False)

    def _move_item(self, g: Cue, child: Cue):
        """Put a cue's row in the list where it now is among its group's cues."""
        parent = self.items.get(g.id)
        item = self.items.get(child.id)
        if parent is None or item is None or parent.indexOfChild(item) == g.children.index(child):
            return
        current = self.tree.currentItem() is item
        picked = item.isSelected()
        parent.takeChild(parent.indexOfChild(item))
        parent.insertChild(g.children.index(child), item)
        if current:
            self.tree.setCurrentItem(item)
        item.setSelected(picked)

    def set_lane_delay(self, cue_id: str, value: float, lanes: list):
        """A bar was dragged in a timeline: its start -> the cue's delay
        (in a playlist, the gap after the cue above)."""
        child = self.show_.find(cue_id)
        if child is None or self.show_mode:
            return
        g = self.show_.parent_of(cue_id)
        if g is not None and g.is_playlist:
            base = next((ln.base for ln in lanes if ln.cue_id == cue_id), 0.0)
            value = round(max(0.0, value - base), 3)
        child.delay = value
        if self.inspector.cue is child:
            self.inspector.reflect_delay(child)
        self._cue_edited(child, False)

    def set_lane_slide(self, cue_id: str, value: float, start: float, lanes: list):
        """A bar was slid past GO (or nudged): its start on the timeline -> the cue's
        delay, and how much of its beginning is cut -> its Start trim."""
        child = self.show_.find(cue_id)
        if child is None or self.show_mode or not child.has_media:
            return
        dur = self.media.duration(child)
        end = child.effective_end(dur)
        if end is not None:
            start = min(start, end - max(MIN_KEEP, child.fade_in + child.fade_out))
        child.start = round(max(0.0, start), 3)
        g = self.show_.parent_of(cue_id)
        if g is not None and g.is_playlist:
            base = next((ln.base for ln in lanes if ln.cue_id == cue_id), 0.0)
            value = value - base
        child.delay = round(max(0.0, value), 3)
        if self.inspector.cue is child:
            self.inspector.reflect_delay(child)
            self.inspector._reflect_values()
            self.inspector._push_wave()
        self._cue_edited(child, False)

    def set_lane_end(self, cue_id: str, end):
        """A bar's right edge was dragged in a timeline: the cue's End (None = the file's end)."""
        child = self.show_.find(cue_id)
        if child is None or self.show_mode or not child.has_media:
            return
        if end is not None:
            end = round(max(child.start + max(MIN_KEEP, child.fade_in + child.fade_out), end), 3)
        child.end = end
        if self.inspector.cue is child:
            self.inspector._reflect_values()
            self.inspector._push_wave()
        self._cue_edited(child, False)

    def set_lane_fades(self, cue_id: str, fade_in: float, fade_out: float):
        """A fade square was dragged in a timeline: the cue's fade in and fade out."""
        child = self.show_.find(cue_id)
        if child is None or self.show_mode or not child.has_media:
            return
        fade_in, fade_out = max(0.0, round(fade_in, 3)), max(0.0, round(fade_out, 3))
        length = child.play_length(self.media.duration(child))
        if length is not None and fade_in + fade_out > length:
            fade_out = max(0.0, round(length - fade_in, 3))
        child.fade_in, child.fade_out = fade_in, fade_out
        if self.inspector.cue is child:
            self.inspector._reflect_values()
            self.inspector._push_wave()
        self._cue_edited(child, False)

    def set_lane_slip(self, cue_id: str, start: float, end):
        """Ctrl+drag in a timeline: the sound slid inside the bar (new Start and End,
        same length)."""
        child = self.show_.find(cue_id)
        if child is None or self.show_mode or not child.has_media:
            return
        child.start = round(max(0.0, start), 3)
        child.end = None if end is None else round(end, 3)
        if self.inspector.cue is child:
            self.inspector._reflect_values()
            self.inspector._push_wave()
        self._cue_edited(child, False)

    def set_lane_level(self, cue: Cue, db: float):
        """Right-click a lane ▸ Level: the cue's level, heard at once if it's playing."""
        if self.show_mode or not cue.has_media:
            return
        cue.level_db = max(-60.0, min(6.0, round(db, 1)))
        if self.inspector.cue is cue:
            self.inspector.set_cue(cue)
        self._cue_edited(cue, True)

    def set_lane_shape(self, cue: Cue, shape: str):
        """Right-click a lane ▸ Fade shape."""
        if self._edit_blocked() or cue.kind != "audio" or shape not in FADE_SHAPES:
            return
        cue.fade_shape = shape
        if self.inspector.cue is cue:
            self.inspector.set_cue(cue)
        self._cue_edited(cue, False)

    def _level_action(self, m: QMenu, cue: Cue) -> None:
        """A level slider in a lane's right-click menu (heard while it's dragged)."""
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(24, 4, 12, 4)
        row.addWidget(QLabel("Level"))
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(-120, 12)                       # half-dB steps, as in the cue panel
        slider.setValue(int(round(cue.level_db * 2)))
        slider.setMinimumWidth(160)
        value = QLabel()
        value.setMinimumWidth(64)

        def show(v):
            value.setText("silent" if v <= -120 else f"{v / 2:+.1f} dB")
        show(slider.value())
        slider.valueChanged.connect(show)
        slider.valueChanged.connect(lambda v: self.set_lane_level(cue, v / 2))
        row.addWidget(slider, 1)
        row.addWidget(value)
        act = QWidgetAction(m)
        act.setDefaultWidget(box)
        m.addAction(act)

    def _group_of(self, cue: Cue | None) -> Cue | None:
        if cue is None:
            return None
        return cue if cue.is_group else self.show_.parent_of(cue.id)

    def open_timeline(self):
        """Show ▸ Timeline Window: the selected group (or the selected cue's group), big."""
        g = self._group_of(self._selected())
        if g is None and (self.timeline_win is None or self.timeline_win.group() is None):
            self.flash("Select a group (or a cue in a group) first: the Timeline window shows "
                       "a group's cues side by side.", error=True)
            return
        if self.timeline_win is None:
            self.timeline_win = TimelineWindow(self)
        if g is not None:
            self.timeline_win.show_group(g)
        self.timeline_win.show()
        self.timeline_win.raise_()
        self.timeline_win.activateWindow()

    def _tl_visible(self) -> bool:
        return self.timeline_win is not None and self.timeline_win.isVisible()

    def _tl_refresh(self):
        if self._tl_visible():
            self.timeline_win.refresh()

    def _tl_follow(self, cue: Cue | None):
        """The Timeline window follows the cue list (and keeps its group otherwise)."""
        if not self._tl_visible():
            return
        g = self._group_of(cue)
        if g is not None:
            if cue is g:
                self.timeline_win.timeline.selected = None    # the group's own row: no lane picked
            self.timeline_win.show_group(g)
        else:
            self.timeline_win.refresh()

    def keys_here(self) -> bool:
        """GO and Esc work in this window, the Timeline window, the Cart and the Themes window."""
        aw = QApplication.activeWindow()
        return aw is self or (aw is not None and aw in (self.timeline_win, self.cart_win, self.theme_win))

    # ------------------------------------------------------------ cart

    def open_cart(self):
        """Show ▸ Cart: a pad of buttons for the cues ticked "In cart"."""
        from opencue.cart import CartWindow
        if self.cart_win is None:
            self.cart_win = CartWindow(self)
        self.cart_win.refresh()
        self.cart_win.show()
        self.cart_win.raise_()
        self.cart_win.activateWindow()

    def refresh_cart(self):
        if self.cart_win is not None and self.cart_win.isVisible():
            self.cart_win.refresh()

    def cart_press(self, cue_id: str):
        """A cart button: plays its cue (like its hotkey: GO marker stays put), or
        stops it if it's playing."""
        cue = self.show_.find(cue_id)
        if cue is None:
            return
        if cue.id in self._running or cue.id in self._pending:
            self.stop_cue(cue, 0.3)
            return
        if not cue.armed:
            self.flash(f"Cue {cue.number} is disarmed (right-click it ▸ Arm).", error=True)
            return
        self.trigger_cue(cue)

    # ------------------------------------------------------------ load to time

    def load_to_time(self, cue: Cue | None = None):
        """Show ▸ Load to Time: the next GO on this cue (default: the one on standby)
        starts it that far in, everything lined up as if it had been playing.
        For rehearsals: run Act 2's underscore from the middle."""
        cue = cue or self._standby()
        if cue is not None:
            cue = self.show_.parent_of(cue.id) or cue
        if cue is None or not (cue.has_media or cue.is_group):
            self.flash("Select an audio or video cue, or a group, to load to a time.", error=True)
            return
        from PySide6.QtWidgets import QInputDialog
        length = (group_length(cue, self._duration) if cue.is_group
                  else cue.play_length(self._duration(cue)))
        now = self._load_at.get(cue.id)
        text, ok = QInputDialog.getText(
            self, "Load to time",
            f"Cue {cue.number} {cue.name}: start how far in, at its next GO?\n"
            f"Minutes:seconds, e.g. 1:30 (it's {fmt_len(length)} long). Empty = from the top.",
            text=fmt_time(now).split(".")[0] if now else "")
        if not ok:
            return
        self.set_load_time(cue, parse_time(text) if text.strip() else None)

    def set_load_time(self, cue: Cue, t: float | None) -> bool:
        if t is None or t <= 0:
            self._load_at.pop(cue.id, None)
            self.flash(f"Cue {cue.number} plays from the top again.")
        else:
            length = (group_length(cue, self._duration) if cue.is_group
                      else cue.play_length(self._duration(cue)))
            if length is not None and t >= length:
                self.flash(f"Cue {cue.number} is only {fmt_len(length)} long.", error=True)
                return False
            self._load_at[cue.id] = float(t)
            key = GO_KEYS[self.settings.go_key][0].split(" (")[0]
            self.flash(f"Loaded cue {cue.number} at {fmt_time(t).split('.')[0]}: the next "
                       f"{key} on it starts there.")
        self._refresh_row(cue)
        return True

    # ------------------------------------------------------------ stage display

    def set_countdown(self):
        """Show ▸ Countdown: a timer the stage display (and the window) shows,
        e.g. intermission. Empty or 0 clears it."""
        from PySide6.QtWidgets import QInputDialog
        label = self._countdown[1] if self._countdown else "Intermission"
        text, ok = QInputDialog.getText(
            self, "Countdown", "Minutes (and a name after them, e.g. “15 Intermission”).\n"
            "Shown big on the stage display and in the window. Empty = no countdown.",
            text=f"15 {label}")
        if not ok:
            return
        parts = text.strip().split(None, 1)
        mins = parse_time(parts[0]) if parts else None
        if not mins:
            self._countdown = None
            self.flash("Countdown cleared.")
            return
        secs = mins * 60 if ":" not in parts[0] else mins
        self._countdown = (time.monotonic() + secs, parts[1] if len(parts) > 1 else "Countdown")
        self.flash(f"Countdown: {self._countdown[1]}, {fmt_time(secs).split('.')[0]}.")

    def countdown_left(self) -> tuple[str, float] | None:
        if self._countdown is None:
            return None
        return self._countdown[1], max(0.0, self._countdown[0] - time.monotonic())

    def open_remote_info(self):
        """Show ▸ Web Remote and Stage Display: the addresses, or how to turn it on."""
        self.remote_info_box().exec()

    def remote_info_box(self) -> QMessageBox:
        """The box Show ▸ Web Remote and Stage Display opens: the addresses, and
        while the remote runs, a QR code a phone's camera opens it from."""
        s = self.settings
        ip = local_ip()
        qr_note = ""
        qr = None
        if s.remote_on and self.remote is not None:
            from opencue.remote import qr_matrix, remote_url
            if ip.startswith("127."):
                qr_note = ("This computer isn't on a network right now: connect it to the "
                           "same network as the phone, then open this again.<br><br>")
            else:
                matrix = qr_matrix(remote_url(ip, s.remote_port, s.remote_pin))
                if matrix is None:
                    qr_note = ("(The QR code needs the segno package: run.sh or run.bat "
                               "installs it the next time it starts.)<br><br>")
                else:
                    qr = qr_pixmap(matrix, 6, self.devicePixelRatioF())
                    qr_note = ("<b>On a phone:</b> point its camera at the code to open the "
                               "remote. Then Share ▸ <i>Add to Home Screen</i> (iPhone) or "
                               "⋮ ▸ <i>Add to Home screen</i> (Android) gives it an icon like "
                               "an app." + (" The code has the PIN in it: the phone won't "
                                            "ask for it." if s.remote_pin else "")
                               + "<br><br>")
        if not s.remote_on:
            text = ("The web remote is off. Turn it on in File ▸ Settings ▸ Web remote.<br><br>"
                    "Then any phone, tablet or computer on the same network can open:<br>"
                    f"• <b>http://{ip}:{s.remote_port}/</b>: GO, STOP, PAUSE, Fade &amp; GO, "
                    "standby up and down, what's playing and what's next, and the Cart's "
                    "buttons. Once it's on, this box shows a QR code for the phone's camera.<br>"
                    f"• <b>http://{ip}:{s.remote_port}/stage</b>: a stage display with a big "
                    "clock, the time left, what's next and its notes, and the countdown")
        else:
            pin = f"?pin={s.remote_pin}" if s.remote_pin else ""
            running = self.remote is not None
            text = ((f"Remote: <b>http://{ip}:{s.remote_port}/</b><br>"
                     f"Stage display: <b>http://{ip}:{s.remote_port}/stage{pin}</b><br><br>")
                    + qr_note
                    + ("" if running else "<span>It couldn't start: is another program using "
                       "that port? Pick another in File ▸ Settings.</span><br><br>")
                    + ("Only these addresses are let in: " + s.osc_allow
                       + (", with the PIN." if s.remote_pin else ".") if s.osc_allow
                       else "Anyone on this network who has the PIN can use it." if s.remote_pin
                       else "Anyone on this network can use it. Set a PIN, or limit it to some "
                            "addresses, in File ▸ Settings."))
        box = QMessageBox(self)
        box.setWindowTitle("Web remote and stage display")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(text)
        if qr is not None:
            box.setIconPixmap(qr)
        if s.remote_on and self.remote is not None:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            b = box.addButton("Open the stage display here", QMessageBox.ButtonRole.ActionRole)
            b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(
                f"http://127.0.0.1:{s.remote_port}/stage" +
                (f"?pin={s.remote_pin}" if s.remote_pin else ""))))
        box.addButton(QMessageBox.StandardButton.Ok)
        return box

    def _on_remote(self, name: str):
        """A button on the web remote (runs on the main thread)."""
        if name == "go":
            self.go()
        elif name == "fadego":
            self.fade_go()
        elif name == "stop":
            self.stop_all()
        elif name == "panic":
            self.panic()
        elif name == "pause":
            self.toggle_pause()
        elif name == "devamp":
            self.devamp(None)
        elif name.startswith("cart:"):
            from opencue.cart import cart_cues
            cid = name[len("cart:"):]
            if any(c.id == cid for c in cart_cues(self.show_)):   # only cues in the Cart
                self.cart_press(cid)
        elif name in ("next", "prev"):
            item = self._standby_item()
            row = self.tree.indexOfTopLevelItem(item) if item is not None else -1
            row = row + 1 if name == "next" else (row - 1 if row >= 0 else self.tree.topLevelItemCount() - 1)
            if 0 <= row < self.tree.topLevelItemCount():
                nxt = self.tree.topLevelItem(row)
                self.tree.setCurrentItem(nxt)
                self.tree.scrollToItem(nxt)
        self._remote_state(force=True)

    def _remote_state(self, st: dict | None = None, force: bool = False):
        """What the web remote and stage display show (read from their thread)."""
        if self.remote is None:
            return
        now = time.monotonic()
        if not force and now - getattr(self, "_remote_t", 0.0) < 0.2:
            return
        self._remote_t = now
        st = self._statuses() if st is None else st
        playing = []
        for c in self.show_.cues:
            if c.id not in st:
                continue
            el, length, stopping = st[c.id]
            if c.is_control or c.is_send:
                continue
            if self._is_paused(c.id):
                t = "paused"
            elif el < 0:
                t = f"in {-el:.0f} s"
            elif self._vamping(c):
                t = "⟲ vamping"
            elif length:
                t = "−" + fmt_time(max(0.0, length - el)).split(".")[0]
            else:
                t = fmt_time(el).split(".")[0]
            playing.append({"number": c.number, "name": c.name, "time": t,
                            "left": (length - el) if length else None, "fading": stopping})
        sb = self._standby()
        cd = self.countdown_left()
        from opencue.cart import button_line, cart_cues
        cart = []
        for c in cart_cues(self.show_):
            line, state = button_line(c, st.get(c.id), verb="tap", hotkey=False)
            cart.append({"id": c.id, "number": c.number, "name": c.name, "line": line,
                         "state": state, "color": CUE_COLORS.get(c.color, ("", None))[1]})
        self.remote.state = {
            "show": self.show_.name, "show_mode": self.show_mode, "paused": self.paused,
            "playing": playing,
            "standby": ({"number": sb.number, "name": sb.name, "notes": sb.notes.strip()[:600]}
                        if sb is not None else None),
            "countdown": {"label": cd[0], "left": cd[1]} if cd else None,
            "cart": cart,
        }

    def _typing(self) -> bool:
        return isinstance(QApplication.focusWidget(), TEXT_INPUTS)

    def _update_title(self):
        mode = "  [SHOW MODE]" if self.show_mode else ""
        self.setWindowTitle(f"{self.show_.name}{mode} — {APP_NAME}")

    def _update_banner(self):
        msgs = []
        for i in self._screens_lost:
            msgs.append(f"⚠ Screen {i + 1} was disconnected, and video cues play on it. "
                        "Check its cable and power.")
        if self._stall_seen:
            msgs.append(f"⚠ The audio output ({self.engine.device_name}) stopped: was it unplugged "
                        "or switched off? Connect it again, then File ▸ Reconnect Audio Output.")
        elif self._audio_missing:
            msgs.append(f"⚠ The audio output “{self._audio_missing}” isn't connected, so the sound "
                        "goes to the system default. Connect it, then File ▸ Reconnect Audio Output.")
        if self.engine.error:
            msgs.append(f"⚠ No sound: {self.engine.error}. Open File ▸ Settings to choose an audio output.")
        elif self.engine.warning:
            msgs.append(f"⚠ {self.engine.warning} Check \"Outputs to use\" in File ▸ Settings.")
        if self.engine.silent is False and self.engine.underruns > 20:
            msgs.append("⚠ Audio dropouts detected. Try a larger buffer size in Settings.")
        self.banner.setText("\n".join(msgs))
        self.banner.setVisible(bool(msgs))

    def _changed(self):
        self.autosave_timer.start()
        self.undo_timer.start()
        self.a_undo.setEnabled(not self.show_mode)
        self.check_timer.start()

    # ------------------------------------------------------------ undo / redo

    def _commit_undo(self):
        self.undo_timer.stop()
        self.history.commit(self.show_.snapshot())
        self._update_undo_actions()

    def _reset_history(self):
        self.undo_timer.stop()
        self.history.reset(self.show_.snapshot())
        self._update_undo_actions()

    def _update_undo_actions(self):
        u, r = self.history.undo_label(), self.history.redo_label()
        self.a_undo.setEnabled(bool(u) or self.undo_timer.isActive())
        self.a_redo.setEnabled(bool(r))
        self.a_undo.setText(f"Undo {u}" if u else "Undo")
        self.a_redo.setText(f"Redo {r}" if r else "Redo")
        self.a_undo.setToolTip(f"Undo: {u}  (Ctrl+Z)" if u else "Undo  (Ctrl+Z)")
        self.a_redo.setToolTip(f"Redo: {r}  (Ctrl+Shift+Z)" if r else "Redo  (Ctrl+Shift+Z)")
        if self.show_mode:
            self.a_undo.setEnabled(False)
            self.a_redo.setEnabled(False)

    def _finish_typing(self):
        """Leave a half-typed field so its text counts before undoing."""
        if isinstance(QApplication.focusWidget(), TEXT_INPUTS):
            self.tree.setFocus()

    def undo(self):
        if self._edit_blocked():
            return
        self._finish_typing()
        self._commit_undo()
        if not self.history.can_undo():
            self.flash("Nothing to undo.")
            return
        state, label = self.history.undo()
        self._restore(state)
        self.flash(f"Undid: {label}")

    def redo(self):
        if self._edit_blocked():
            return
        self._finish_typing()
        self._commit_undo()
        if not self.history.can_redo():
            self.flash("Nothing to redo.")
            return
        state, label = self.history.redo()
        self._restore(state)
        self.flash(f"Redid: {label}")

    def _restore(self, state: str):
        """Put the show back to a saved state (playing cues keep playing)."""
        sel = self.tree.currentItem()
        sel_id = sel.data(0, ROLE_ID) if sel is not None else None
        self.show_ = Show.from_snapshot(state, self.show_.file)
        self._populate(select_id=sel_id)
        self._tl_refresh()
        self._update_undo_actions()
        self.autosave_timer.start()

    # ------------------------------------------------------------ cue list

    def _make_item(self, cue: Cue) -> QTreeWidgetItem:
        item = QTreeWidgetItem()
        item.setData(0, ROLE_ID, cue.id)
        item.setData(0, ROLE_KIND, cue.kind)
        flags = (Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled |
                 Qt.ItemFlag.ItemIsDragEnabled)
        if cue.is_group:
            flags |= Qt.ItemFlag.ItemIsDropEnabled        # cues can be dropped into a group
            self._bold_group(item)
        item.setFlags(flags)
        item.setTextAlignment(C_NUM, Qt.AlignmentFlag.AlignCenter)
        item.setTextAlignment(C_OUT, Qt.AlignmentFlag.AlignCenter)
        for c in (C_LEN, C_FI, C_FO, C_LEVEL):
            item.setTextAlignment(c, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.items[cue.id] = item
        for ch in cue.children:
            item.addChild(self._make_item(ch))
        self._refresh_row(cue)
        return item

    def _bold_group(self, item):
        f = item.font(C_NAME)
        f.setBold(True)
        for c in (C_NUM, C_NAME):
            item.setFont(c, f)

    def _duration(self, cue: Cue):
        return self.media.duration(cue)

    def _refresh_row(self, cue: Cue):
        self._refresh_row_body(cue)
        if not cue.armed and cue.id not in self._running:
            item = self.items.get(cue.id)
            if item is not None:
                self._set_status(item, "⊘ Disarmed: GO passes over it", TXT_DIM)
        self._decorate_row(cue)
        if self._standby() is cue:
            self._update_next_details()

    def _decorate_row(self, cue: Cue):
        """Color strip (first column), ⚑ flag and ✎ notes mark on the name."""
        item = self.items.get(cue.id)
        if item is None:
            return
        hexc = CUE_COLORS.get(cue.color, ("", None))[1]
        if item.data(0, ROLE_COLOR) != hexc:
            item.setData(0, ROLE_COLOR, hexc)
            self.tree.viewport().update()              # a group's bracket has its color
        if cue.id not in self._running:
            item.setBackground(C_PLAYHEAD, QBrush(QColor(hexc)) if hexc else QBrush())
        name = (("⊘ " if not cue.armed else "") + ("⚑ " if cue.flagged else "") + cue.name
                + ("   ✎" if cue.notes.strip() else ""))
        item.setText(C_NAME, name)
        f = item.font(C_NAME)
        if f.strikeOut() != (not cue.armed):
            f.setStrikeOut(not cue.armed)
            item.setFont(C_NAME, f)
        tip = cue.name
        if not cue.armed:
            tip += "\n⊘ Disarmed: GO passes over it"
        if cue.flagged:
            tip += "\n⚑ Flagged"
        if cue.notes.strip():
            notes = cue.notes.strip()
            tip += "\n\n" + (notes[:600] + "…" if len(notes) > 600 else notes)
        item.setToolTip(C_NAME, tip)

    def _refresh_row_body(self, cue: Cue):
        item = self.items.get(cue.id)
        if item is None:
            return
        item.setText(C_NUM, cue.number)
        item.setText(C_NAME, cue.name)
        self._refresh_then(cue, item)
        level = "silent" if cue.level_db <= -60 else f"{cue.level_db:+.1f} dB" if cue.level_db else "0 dB"
        item.setText(C_LEVEL, level)
        if cue.kind == "audio":
            auto = self.auto_gain(cue)
            item.setToolTip(C_LEVEL, f"Auto level adds {auto[0]:+.1f} dB" if auto else "")
        if cue.is_fade:
            target = cue.stop_target.strip()
            lvl = "silent" if cue.fade_level <= -60 else f"{cue.fade_level:+.1f} dB"
            item.setText(C_TYPE, "Fade")
            item.setText(C_OUT, f"→{target}" if target else "?")
            item.setToolTip(C_OUT, f"Fades cue {target}" if target else "Set the cue to fade")
            item.setText(C_LEN, fmt_len(cue.fade_out))
            item.setText(C_FI, "")
            item.setText(C_FO, f"{cue.fade_out:.1f} s" if cue.fade_out else "")
            item.setText(C_LEVEL, f"→ {lvl}")
            if cue.id not in self._running:
                tc = self.find_cue(target, numbers_only=True) if target else None
                text, color = f"Fades cue {target} to {lvl} over {cue.fade_out:g} s", TXT_DIM
                if not target:
                    text, color = "Set which cue it fades", TXT_ERROR
                elif tc is None or not (tc.has_media or tc.is_group):
                    text, color = f"No cue {target} to fade", TXT_ERROR
                self._set_status(item, text, color)
            return
        if cue.kind in ("memo", "wait", "start", "devamp"):
            target = cue.stop_target.strip()
            item.setText(C_TYPE, CONTROL_LABELS[cue.kind][0])
            item.setText(C_OUT, f"→{target}" if target and cue.kind in ("start", "devamp")
                         else "All" if cue.kind == "devamp" else "")
            item.setText(C_LEN, fmt_len(cue.fade_out) if cue.kind == "wait" else "")
            for col in (C_FI, C_FO, C_LEVEL):
                item.setText(col, "")
            if cue.id not in self._running:
                text, color = self._control_status(cue)
                if not cue.armed:
                    text, color = "⊘ Disarmed", TXT_DIM
                self._set_status(item, text, color)
            return
        if cue.is_send:
            item.setText(C_TYPE, "Network" if cue.kind == "network" else "MIDI")
            if cue.kind == "network":
                dev = showcontrol.find_device(self.show_, cue.params.get("device", ""))
                item.setText(C_OUT, dev["name"] if dev else "?")
                item.setToolTip(C_OUT, f"{dev.get('host', '?')}:{dev.get('port', '')}" if dev
                                else "Choose a device in the cue panel")
            else:
                item.setText(C_OUT, "MIDI")
                item.setToolTip(C_OUT, "The MIDI output chosen in File ▸ Settings")
            for col in (C_LEN, C_FI, C_FO, C_LEVEL):
                item.setText(col, "")
            if cue.id not in self._running:
                what, err = self._send_preview(cue)
                text, color = (err, TXT_ERROR) if err else (f"Sends {what}", TXT_DIM)
                sent = self._sent.get(cue.id)
                if sent and not err:
                    when = time.strftime("%H:%M:%S", time.localtime(sent[0]))
                    text = (f"Sent {when} ✓  {what}" if sent[1] else f"Not sent {when}: {sent[2]}")
                    color = TXT_DIM if sent[1] else TXT_ERROR
                self._set_status(item, text, color)
            return
        if cue.is_stop:
            target = cue.stop_target.strip()
            item.setText(C_TYPE, "Stop")
            item.setText(C_OUT, f"→{target}" if target else "All")
            item.setToolTip(C_OUT, f"Stops cue {target}" if target else "Stops everything that is playing")
            item.setText(C_LEN, fmt_len(cue.fade_out))
            item.setText(C_FI, "")
            item.setText(C_FO, f"{cue.fade_out:.1f} s" if cue.fade_out else "")
            item.setText(C_LEVEL, "")
            if cue.id not in self._running:
                what = f"cue {target}" if target else "everything"
                how = f"with a {cue.fade_out:g} s fade" if cue.fade_out else "instantly"
                text = f"Stops {what} {how}"
                color = TXT_DIM
                if target and self.find_cue(target, numbers_only=True) is None:
                    text, color = f"No cue {target} to stop", TXT_ERROR
                self._set_status(item, text, color)
            return
        if cue.is_group:
            pl = cue.is_playlist
            item.setText(C_TYPE, "Playlist" if pl else "Group")
            item.setText(C_OUT, "")
            passes = playlist_passes(cue) if pl else 1
            one = group_length(cue, self._duration)
            if passes is None:
                item.setText(C_LEN, fmt_len(one) + " ⟳")
                item.setToolTip(C_LEN, "One time through; it loops until stopped")
            elif passes > 1:
                item.setText(C_LEN, fmt_len(one * passes if one is not None else None) + f" ×{passes}")
                item.setToolTip(C_LEN, f"All {passes} times through ({fmt_len(one)} each)")
            else:
                item.setText(C_LEN, fmt_len(one))
                item.setToolTip(C_LEN, "")
            item.setText(C_FI, "")
            item.setText(C_FO, "")
            if cue.id not in self._running:
                states = [self.media.state(ch) for ch in cue.children]
                n = len(cue.children)
                if not n:
                    text, color = ("Empty playlist" if pl else "Empty group"), TXT_DIM
                elif "error" in states:
                    text, color = f"{states.count('error')} cue(s) have a problem", TXT_ERROR
                elif "loading" in states:
                    text, color = "Loading…", TXT_DIM
                elif pl:
                    how = ", shuffled" if cue.shuffle else ""
                    passes = playlist_passes(cue)
                    how += (", loops forever" if passes is None
                            else f", plays {passes} times" if passes > 1 else "")
                    text, color = f"{n} cue{'s' if n > 1 else ''}, one after another{how}", TXT_DIM
                else:
                    text, color = f"{n} cue{'s' if n > 1 else ''}, all start on GO", TXT_DIM
                self._set_status(item, text, color)
            return
        dur = self.media.duration(cue)
        is_still = cue.path.lower().endswith(tuple(STILL_EXTS))
        item.setText(C_TYPE, "Still" if is_still else cue.kind.capitalize())
        if cue.kind == "audio":
            item.setText(C_OUT, output_label(cue.output))
            item.setToolTip(C_OUT, f"Plays on output {output_label(cue.output)}")
        else:
            item.setText(C_OUT, f"Scr {cue.screen + 1}")
            item.setToolTip(C_OUT, f"Plays on screen {cue.screen + 1}")
        item.setText(C_LEN, "∞" if is_still else fmt_len(cue.play_length(dur)))
        item.setText(C_FI, f"{cue.fade_in:.1f} s" if cue.fade_in else "")
        item.setText(C_FO, f"{cue.fade_out:.1f} s" if cue.fade_out else "")
        if cue.id not in self._running:
            state = self.media.state(cue)
            if cue.kind == "video" and not self.video.available:
                text, color = "⚠ Video not available", TXT_ERROR
            elif state == "error":
                text, color = "⚠ " + self.media.errors.get(cue.path, "Error"), TXT_ERROR
            elif state == "loading":
                text, color = "Loading…", TXT_DIM
            elif state == "ready":
                text = "→ Standby" if item is self._standby_item() else "○ Ready"
                text += f" · starts +{cue.delay:g} s" if cue.delay else ""
                if cue.id in self._load_at:
                    text += f" · loaded at {fmt_time(self._load_at[cue.id]).split('.')[0]}"
                if cue.has_vamp:
                    text += " · ⟲ vamps"
                color = TXT_DIM
            else:
                text, color = "", TXT_DIM
            if not cue.armed:
                text, color = "⊘ Disarmed", TXT_DIM
            self._set_status(item, text, color)

    def _control_status(self, cue: Cue) -> tuple[str, str]:
        """The Status words of a Memo / Wait / Start / Devamp cue that isn't running."""
        t = cue.stop_target.strip()
        if cue.kind == "memo":
            return ("Memo: " + cue.notes.strip().splitlines()[0][:60]) if cue.notes.strip() \
                else "Memo (plays nothing)", TXT_DIM
        if cue.kind == "wait":
            return f"Waits {cue.fade_out:g} s", TXT_DIM
        target = self.find_cue(t, numbers_only=True) if t else None
        if cue.kind == "start":
            if not t:
                return "Set which cue it starts", TXT_ERROR
            if target is None:
                return f"No cue {t} to start", TXT_ERROR
            return f"Starts cue {t} {target.name}", TXT_DIM
        if not t:
            return "Devamps every cue that vamps", TXT_DIM
        if target is None:
            return f"No cue {t} to devamp", TXT_ERROR
        if not target.has_vamp:
            return f"Cue {t} has no vamp", TXT_ERROR
        return f"Cue {t} plays on to its end", TXT_DIM

    def _set_status(self, item, text: str, kind: str):
        """The Status cell of a cue that isn't playing: its words, colored by `kind`
        (TXT_DIM, TXT_ERROR…). High contrast also puts errors on a red cell."""
        item.setText(C_STATUS, text)
        item.setToolTip(C_STATUS, text)
        if kind == TXT_ERROR and theme.hx("error_cell_bg"):
            item.setForeground(C_STATUS, QBrush(theme.col("error_cell_fg")))
            item.setBackground(C_STATUS, QBrush(theme.col("error_cell_bg")))
        else:
            item.setForeground(C_STATUS, QBrush(theme.col(kind)))
            item.setBackground(C_STATUS, QBrush())

    def _refresh_then(self, cue: Cue, item):
        """The ● / ↓ / ⇊ icon after the name (main-list cues only)."""
        from PySide6.QtGui import QIcon
        if self.show_.parent_of(cue.id) is not None:
            item.setIcon(C_THEN, QIcon())
            item.setText(C_THEN, "")
            item.setToolTip(C_THEN, "")
            return
        item.setIcon(C_THEN, then_icon(cue.then))
        wait = cue.then == "follow" and cue.then_wait > 0
        goto = cue.goto.strip()
        waits = goto and cue.then == "follow" and cue.goto_wait
        parts = ([f"→{goto}" + (" wait" if waits else "")] if goto else []) + \
                ([f"+{cue.then_wait:g}s"] if wait else [])
        item.setText(C_THEN, " ".join(parts))
        if goto:
            tip = {"none": f"After GO, the GO marker jumps to cue {goto} and waits for GO",
                   "follow": (f"When it ends, the GO marker goes to cue {goto} and waits for GO"
                              if waits else f"When it ends, cue {goto} plays"),
                   "continue": f"Cue {goto} plays at the same time"}[cue.then]
        else:
            tip = THEN_LABELS[cue.then]
        if wait:
            tip += f", {cue.then_wait:g} s after it ends"
        item.setToolTip(C_THEN, tip + "\nClick the icon to change; set \"Go to cue #\" in the cue panel")

    def _item_clicked(self, item, column):
        if column == C_THEN and item.parent() is None and not self._edit_blocked():
            cue = self.show_.find(item.data(0, ROLE_ID))
            if cue is None:
                return
            rect = self.tree.visualItemRect(item)
            x = self.tree.header().sectionPosition(C_THEN) - self.tree.header().offset()
            pos = self.tree.viewport().mapToGlobal(rect.bottomLeft())
            pos.setX(self.tree.viewport().mapToGlobal(rect.topLeft()).x() + x)
            self._then_menu(cue).exec(pos)

    def _then_menu(self, cue: Cue) -> QMenu:
        m = QMenu(self)
        for mode in THEN_MODES:
            a = m.addAction(then_icon(mode), THEN_LABELS[mode])
            a.setCheckable(True)
            a.setChecked(cue.then == mode)
            a.triggered.connect(lambda _=False, md=mode: self.set_then(cue, md))
        return m

    def set_then(self, cue: Cue, mode: str):
        if self._edit_blocked():
            return
        cue.then = mode
        self._refresh_row(cue)
        if self.inspector.cue is cue:
            self.inspector.set_cue(cue)
        nxt = self._next_top(cue)
        if mode != "none" and nxt is None and not cue.goto.strip():
            self.flash("This is the last cue, so there's no next cue to start yet.")
        self._changed()

    def set_goto_action(self, cue: Cue, action: str):
        """Go to cue #: "play" it or "wait" on it. Then is changed when it has to be:
        ● always waits, ⇊ always plays together, ↓ does either when this cue ends."""
        if self._edit_blocked():
            return
        goto = cue.goto.strip()
        if action == "play" and cue.then == "none":
            cue.then, cue.goto_wait = "follow", False
            self.flash(f"Then set to ↓: cue {goto} plays when this cue ends.")
        elif action == "wait" and cue.then == "continue":
            cue.then = "none"
            self.flash(f"Then set to ●: after GO, the GO marker goes to cue {goto} and waits.")
        elif cue.then == "follow":
            cue.goto_wait = action == "wait"
            self.flash(f"When this cue ends, the GO marker goes to cue {goto} and waits for GO."
                       if cue.goto_wait else f"When this cue ends, cue {goto} plays.")
        self._refresh_row(cue)
        if self.inspector.cue is cue:
            self.inspector.set_cue(cue)
        self._changed()

    def _waits_at_end(self, cue: Cue) -> bool:
        """↓ + Go to cue # + "Go and wait": the jump happens when the cue ends."""
        return cue.then == "follow" and cue.goto_wait and bool(cue.goto.strip())

    def _next_top(self, cue: Cue) -> Cue | None:
        try:
            i = self.show_.cues.index(cue)
        except ValueError:
            return None
        return self.show_.cues[i + 1] if i + 1 < len(self.show_.cues) else None

    def _refresh_with_group(self, cue: Cue):
        """Refresh a cue's row and, if it's inside a group, the group's row and timeline."""
        self._refresh_row(cue)
        g = self.show_.parent_of(cue.id)
        if g is not None:
            self._refresh_row(g)
            if self.inspector.cue is g:
                self.inspector.refresh_timeline()
        self._tl_refresh()

    def _populate(self, select_id: str | None = None):
        self._init_show_defaults()
        self._sync_auto_menu()
        self.tree.clear()
        self.items.clear()
        self._running.clear()                 # rows are new: the next tick repaints what's playing
        for cue in self.show_.cues:
            item = self._make_item(cue)
            self.tree.addTopLevelItem(item)
            if cue.is_group:
                item.setExpanded(True)
        for cue in self.show_.media_cues():
            self.media.request(cue)
        if select_id and select_id in self.items:
            self.tree.setCurrentItem(self.items[select_id])
        elif self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        else:
            self._current_changed(None, None)
        self.rebuild_triggers()
        self.check_timer.start()

    def _order_from_tree(self):
        """After a drag in the list: rebuild the show (and groups) from the rows."""
        by_id = {c.id: c for c in self.show_.all_cues()}
        new = []
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            cue = by_id.get(item.data(0, ROLE_ID))
            if cue is None:
                continue
            if cue.is_group:
                cue.children = [by_id[item.child(k).data(0, ROLE_ID)] for k in range(item.childCount())
                                if item.child(k).data(0, ROLE_ID) in by_id]
            new.append(cue)
        self.show_.cues = new
        for cue in self.show_.all_cues():
            self._refresh_row(cue)
        self._current_changed(self.tree.currentItem(), None)
        self._changed()

    def _current_changed(self, cur, _prev):
        standby = self._standby_item()
        was = getattr(self, "_standby_shown", None)
        for cue in self.show_.all_cues():
            it = self.items.get(cue.id)
            if it is not None:
                it.setText(C_PLAYHEAD, "▶" if it is standby else "")
                if (it is standby or cue.id == was) and cue.id not in self._running:
                    self._refresh_row_body(cue)          # "→ Standby" moves with the marker
        self._standby_shown = standby.data(0, ROLE_ID) if standby is not None else None
        cue = self._selected()
        self.inspector.set_cue(cue)
        sb = self._standby()
        if sb is None:
            self.next_label.setText("— end of cue list —")
            set_role(self.next_label, "dim")
        else:
            label = f"{sb.number}  {sb.name}".strip()
            if sb.is_group:
                kind = "playlist" if sb.is_playlist else "group"
                label += f"   ({kind} of {len(sb.children)})"
            self.next_label.setText(label)
            set_role(self.next_label, "")
        self._update_next_notes()
        self._tl_follow(cue)

    def _update_next_notes(self):
        sb = self._standby()
        text = sb.notes.strip() if sb is not None else ""
        if len(text) > 280:
            text = text[:280].rstrip() + "…"
        self.next_notes.setText(text)
        self.next_notes.setVisible(bool(text))
        self._update_next_details()

    def _update_next_details(self):
        """The line under the STANDBY name: type · output · length · fades."""
        item = self._standby_item()
        if item is None:
            self.next_details.setText("")
            return
        parts = [item.text(C_TYPE), item.text(C_OUT), item.text(C_LEN).replace(" ⟳", "")]
        if item.text(C_FI):
            parts.append("fade in " + item.text(C_FI))
        if item.text(C_FO):
            parts.append("fade out " + item.text(C_FO))
        self.next_details.setText("  ·  ".join(x for x in parts if x))

    def _media_changed(self, path: str):
        self.check_timer.start()
        for cue in self.show_.media_cues():
            if cue.path == path:
                self._refresh_with_group(cue)
        sel = self._selected()
        if sel is not None and not sel.is_group and sel.path == path:
            self.inspector.set_cue(sel)

    def _visual_ready(self, path: str):
        sel = self._selected()
        if sel is not None and sel.kind == "video" and sel.path == path:
            self.inspector.set_cue(sel)
        self._tl_refresh()

    # ------------------------------------------------------------ auto level

    def auto_gain(self, cue: Cue) -> tuple[float, str] | None:
        """What Auto level does to an audio cue: (dB, what held a boost back: "",
        "peaks" or "max"), or None when it doesn't apply (off, not audio, not measured yet)."""
        if cue.kind != "audio" or not self.show_.auto_level or not cue.auto_level:
            return None
        asset = self.media.audio.get(cue.path)
        if asset is None or asset.loudness is None:
            return None
        return media_mod.auto_gain(asset.loudness, asset.peak, self.show_.auto_target)

    def _auto_db(self, cue: Cue) -> float:
        auto = self.auto_gain(cue)
        return auto[0] if auto else 0.0

    def auto_level_text(self, cue: Cue) -> tuple[str, str]:
        """Short text for the cue panel, and its tooltip."""
        ref = media_mod.AUTO_REFERENCE_LUFS + self.show_.auto_target
        how = ("Auto level brings every audio cue to the same loudness "
               f"({ref:.0f} LUFS with the target at {self.show_.auto_target:+.0f} dB). "
               "The Level setting adds on top.")
        if not self.show_.auto_level:
            return ("off", "Auto level is off for this show: Show ▸ Auto Level turns it on.\n"
                    + how + "\nUntick Auto to keep this cue as recorded.")
        if not cue.auto_level:
            return ("as recorded", "This cue plays as recorded: Auto level leaves it alone.\n" + how)
        asset = self.media.audio.get(cue.path)
        if asset is None:
            return ("measuring…", how)
        if asset.loudness is None:
            return ("as recorded", "Couldn't measure this file's loudness (is it silent?), "
                    "so it plays as recorded.")
        gain, held = media_mod.auto_gain(asset.loudness, asset.peak, self.show_.auto_target)
        tip = (f"This file measures {asset.loudness:.1f} LUFS. Auto level plays it at "
               f"{ref:.0f} LUFS: {gain:+.1f} dB.\n")
        want = ref - asset.loudness
        if held == "peaks":
            tip += (f"It would need {want:+.1f} dB, but its peaks would clip, so the boost stops at "
                    f"{gain:+.1f} dB. Pick a lower Auto Level Target (Show menu) so every cue "
                    "has room, or raise its Level yourself.\n")
        elif held == "max":
            tip += (f"It would need {want:+.1f} dB; Auto level boosts "
                    f"{media_mod.AUTO_MAX_BOOST_DB:.0f} dB at most. Raise its Level for the rest.\n")
        tip += "The Level setting adds on top. Untick Auto to keep this cue as recorded."
        mark = {"peaks": " (peaks)", "max": " (max)"}.get(held, "")
        return (f"{gain:+.1f} dB{mark}", tip)

    def _sync_auto_menu(self):
        if not hasattr(self, "a_auto"):              # menus not built yet
            return
        self.a_auto.setChecked(self.show_.auto_level)
        target = min(media_mod.AUTO_TARGETS, key=lambda v: abs(v - self.show_.auto_target))
        for db, a in self.auto_target_acts.items():
            a.setChecked(db == target)

    def set_auto_level(self, on: bool):
        if self._edit_blocked():
            self._sync_auto_menu()
            return
        self.show_.auto_level = bool(on)
        self._auto_changed()
        self.flash("Auto level on: audio cues play at the same loudness." if on else
                   "Auto level off: audio cues play as recorded.")

    def set_auto_target(self, db: float):
        if self._edit_blocked():
            self._sync_auto_menu()
            return
        self.show_.auto_target = float(db)
        self._auto_changed()
        on = "" if self.show_.auto_level else " (Auto level is off: Show ▸ Auto Level turns it on)"
        self.flash(f"Auto level target: {db:+.0f} dB{on}")

    def _auto_changed(self):
        """New Auto level settings: playing audio cues change level now, rows and panel update."""
        self._sync_auto_menu()
        for cue in self.show_.all_cues():
            if cue.kind != "audio":
                continue
            g = self.show_.parent_of(cue.id)
            extra = g.level_db if g is not None else 0.0
            for eng in self._engines():
                if eng.is_playing(cue.id):
                    eng.set_level(cue.id, cue.level_db + extra + self._auto_db(cue))
            self._refresh_row(cue)
        self.inspector.fill_auto()
        self._changed()

    def _cue_edited(self, cue: Cue, level_only: bool):
        self._refresh_with_group(cue)
        g = self.show_.parent_of(cue.id)
        extra = g.level_db if g is not None else 0.0
        if level_only:
            if cue.id in self._playlists:
                self._playlists[cue.id]["db"] = cue.level_db
            if cue.is_group:
                for ch in cue.children:
                    for eng in self._engines():
                        eng.set_level(ch.id, ch.level_db + cue.level_db + self._auto_db(ch))
                    self.video.set_level(ch.id, ch.level_db + cue.level_db)
            else:
                for eng in self._engines():
                    eng.set_level(cue.id, cue.level_db + extra + self._auto_db(cue))
                self.video.set_level(cue.id, cue.level_db + extra)
        if self._standby() is cue:
            self._current_changed(self.tree.currentItem(), None)
        self._changed()

    def _context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None:
            return
        if item not in self.tree.selectedItems():
            self.tree.setCurrentItem(item)
        cue = self.show_.find(item.data(0, ROLE_ID))
        in_group = self.show_.parent_of(cue.id) is not None
        m = QMenu(self)
        m.addAction("Play playlist" if cue.is_playlist else "Play group" if cue.is_group
                    else f"Run this {CONTROL_LABELS[cue.kind][0]} cue" if cue.is_control
                    else "Play this cue",
                    lambda: self.fire(cue, audition=True))
        m.addAction("Stop", lambda: self.stop_cue(cue))
        if self._vamping(cue):
            m.addAction("⟲  Devamp now (play on to the end)", lambda: self.devamp(cue))
        if not in_group and (cue.has_media or cue.is_group):
            m.addAction("Load to time…", lambda: self.load_to_time(cue))
        m.addSeparator()
        picked = self._selected_cues()
        flag_on = not all(c.flagged for c in picked)
        m.addAction("⚑  Flag" if flag_on else "⚑  Remove flag",
                    lambda: self.set_flag(picked, flag_on))
        arm_on = not all(c.armed for c in picked)
        m.addAction("Arm" if arm_on else "⊘  Disarm (GO passes over it)",
                    lambda: self.set_armed(picked, arm_on))
        m.addAction("Copy\tCtrl+C", lambda: self.copy_cues())
        if self.show_mode:
            m.addSeparator()
            m.addAction("Show Mode is on: Ctrl+L to edit", self.toggle_show_mode)
            m.exec(self.tree.viewport().mapToGlobal(pos))
            return
        colors = m.addMenu("Color")
        for value, (label, _hex) in CUE_COLORS.items():
            a = colors.addAction(color_swatch(value), label)
            a.setCheckable(True)
            a.setChecked(all(c.color == value for c in picked))
            a.triggered.connect(lambda _=False, v=value: self.set_color(picked, v))
        if self._clipboard:
            m.addAction("Paste after this cue\tCtrl+V", lambda: self.paste_cues())
        m.addAction("Duplicate\tCtrl+D", lambda: self.duplicate_cues())
        m.addSeparator()
        if cue.has_media:
            m.addAction("Replace file…", lambda: self.replace_file(cue))
            if cue.kind == "audio":
                m.addAction("Reverse (play it backwards)", lambda: self.reverse_cue(cue))
        m.addAction("Move up", lambda: self.move_cue(-1))
        m.addAction("Move down", lambda: self.move_cue(1))
        if not in_group:
            sub = self._then_menu(cue)
            sub.setTitle("Then…")
            m.addMenu(sub)
        m.addSeparator()
        if cue.is_group:
            m.addAction("Ungroup", self.ungroup)
        elif in_group:
            g = self.show_.parent_of(cue.id)
            m.addAction(f"Take out of {'playlist' if g.is_playlist else 'group'}",
                        lambda: self.take_out_of_group(cue))
        elif cue.has_media:
            m.addAction("Group selected cues", lambda: self.group_selected())
            m.addAction("Make a playlist of the selected cues",
                        lambda: self.group_selected(playlist=True))
        m.addSeparator()
        m.addAction("Delete playlist" if cue.is_playlist else "Delete group" if cue.is_group
                    else "Delete cue", self.delete_cue)
        m.exec(self.tree.viewport().mapToGlobal(pos))

    # ------------------------------------------------------- color, flag, notes

    def _selected_cues(self) -> list:
        cues = [self.show_.find(i.data(0, ROLE_ID)) for i in self.tree.selectedItems()]
        cues = [c for c in cues if c is not None]
        sel = self._selected()
        if sel is not None and sel not in cues:
            cues.append(sel)
        return cues

    def set_color(self, cues: list, color: str):
        if self._edit_blocked():
            return
        for c in cues:
            c.color = color
            self._decorate_row(c)
        if self.inspector.cue in cues:
            self.inspector.set_cue(self.inspector.cue)
        self._changed()

    def set_flag(self, cues: list, on: bool):
        """Flag = "come back to this". Allowed in Show Mode (mark it during a run)."""
        for c in cues:
            c.flagged = on
            self._decorate_row(c)
        if self.inspector.cue in cues:
            self.inspector.flag_btn.setChecked(on)
        self._changed()
        if self.check_dlg is not None and self.check_dlg.isVisible():
            self.check_dlg.fill()

    def set_armed(self, cues: list, on: bool):
        """Arm / disarm: a disarmed cue is passed over by GO and triggers. Allowed in
        Show Mode, like the flag (leave a cue out mid-rehearsal)."""
        for c in cues:
            c.armed = bool(on)
            self._refresh_row(c)
        if self.inspector.cue in cues:
            self.inspector.armed_box.setChecked(bool(on))
        what = "Armed" if on else "Disarmed: GO, hotkeys and triggers pass over"
        names = ", ".join(c.number or c.name for c in cues[:4]) + ("…" if len(cues) > 4 else "")
        self.flash(f"{what} {names}.", ms=4000)
        self._changed()
        self.refresh_cart()

    def notes_edited(self, cue: Cue):
        self._decorate_row(cue)
        if self._standby() is cue:
            self._update_next_notes()
        self._changed()

    # ------------------------------------------------------------ show mode

    def _edit_blocked(self) -> bool:
        if self.show_mode:
            self.flash("Show Mode is on: editing is locked. Ctrl+L (or the padlock) unlocks it.",
                       error=True)
            return True
        return False

    def toggle_show_mode(self):
        self.set_show_mode(not self.show_mode)

    def set_show_mode(self, on: bool, ask: bool = True):
        if on == self.show_mode:
            self.a_lock.setChecked(on)
            self._sync_mode_toggle()
            return
        if not on and ask:
            r = QMessageBox.question(
                self, "Leave Show Mode?",
                "Unlock editing?\n\nCues can then be changed, moved and deleted again.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                self.a_lock.setChecked(True)
                self._sync_mode_toggle()
                return
        if on:
            self._finish_typing()
            self._commit_undo()
        self.show_mode = on
        self.settings.show_mode = on
        self._apply_show_mode()
        if on:
            self._run_checks()
            errs = [p for p in self.problems if p.severity == "error"]
            msg = "Show Mode on: editing is locked. GO, STOP and ▶ Play work as usual."
            if errs:
                msg += f"  Check Show found {len(errs)} problem{'s' if len(errs) > 1 else ''}: click ⚠."
            self.flash(msg, error=bool(errs), ms=8000)
        else:
            self.flash("Show Mode off: editing unlocked.")

    def _apply_show_mode(self):
        on = self.show_mode
        for a in (self.a_add, self.a_stopcue, self.a_fadecue, self.a_netcue, self.a_midicue,
                  self.a_delete, self.a_up, self.a_down, self.a_group, self.a_ungroup,
                  self.a_playlist, self.a_renumber, self.a_settings, self.a_findmedia,
                  self.a_netdev, self.a_marker, self.a_memocue, self.a_waitcue,
                  self.a_startcue, self.a_devampcue):
            a.setEnabled(not on)
        self.a_lock.setChecked(on)
        self.a_lock.setText("Leave Show Mode (Unlock Editing)" if on else "Show Mode (Lock Editing)")
        self.a_lock.setToolTip("Show Mode is on: click to unlock editing  (Ctrl+L)" if on
                               else "Show Mode: lock editing for the show  (Ctrl+L)")
        self.tree.set_locked(on)
        self.mode_chip.setVisible(on)
        self._sync_mode_toggle()
        self._update_undo_actions()
        self._update_title()
        self.inspector.set_cue(self._selected())
        self._tl_refresh()

    # ------------------------------------------------------------ check show

    def _run_checks(self):
        self.check_timer.stop()
        eng = self.engine
        channels = eng.channels if eng.started and not eng.silent else None
        self.problems = check_show(
            self.show_, self.media.duration, errors=self.media.errors, channels=channels,
            screen_count=len(QApplication.screens()), windowed=self.settings.video_windowed,
            video_ok=self.video.available, midi_out=self.midi_out is not None)
        self._update_problem_badge()
        if self.check_dlg is not None and self.check_dlg.isVisible():
            self.check_dlg.fill()

    def _update_problem_badge(self):
        b = self.problem_badge
        if not self.problems:
            b.hide()
            return
        errs = sum(p.severity == "error" for p in self.problems)
        b.setText(f"⚠ {len(self.problems)}")
        b.setProperty("sev", "error" if errs else "warn")
        b.style().unpolish(b)
        b.style().polish(b)
        lines = [f"{p.where}: {p.text}" for p in self.problems[:8]]
        if len(self.problems) > 8:
            lines.append(f"… and {len(self.problems) - 8} more")
        b.setToolTip("Check Show (Ctrl+K), click for the list:\n" + "\n".join(lines))
        b.show()

    def open_check(self):
        self._run_checks()
        if self.check_dlg is None:
            self.check_dlg = CheckDialog(self)
        self.check_dlg.fill()
        self.check_dlg.show()
        self.check_dlg.raise_()
        self.check_dlg.activateWindow()

    # ------------------------------------------------------------ editing

    def _target_after_current(self) -> tuple:
        """(group id or None, index) for new cues: after the selection."""
        item = self.tree.currentItem()
        if item is None:
            return None, self.tree.topLevelItemCount()
        if self.tree.is_group_item(item):
            return item.data(0, ROLE_ID), item.childCount()
        parent = item.parent()
        if parent is not None:
            return parent.data(0, ROLE_ID), parent.indexOfChild(item) + 1
        return None, self.tree.indexOfTopLevelItem(item) + 1

    def add_files_dialog(self):
        if self._edit_blocked():
            return
        exts = " ".join(f"*{e}" for e in sorted(media_mod_exts()))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add audio or video files", str(Path.home()),
            f"Media files ({exts});;All files (*)")
        if paths:
            group_id, row = self._target_after_current()
            self.add_files(paths, group_id, row)

    def add_fade_cue(self):
        """A Fade cue after the selected cue, aimed at the nearest cue above it that plays."""
        if self._edit_blocked():
            return
        sb = self._standby_item()
        row = self.tree.indexOfTopLevelItem(sb) + 1 if sb is not None else self.tree.topLevelItemCount()
        target = ""
        for c in reversed(self.show_.cues[:row]):
            if c.has_media or c.is_group:
                target = c.number
                break
        cue = Cue(kind="fade", number=self.show_.next_number(), fade_out=3.0, fade_level=-20.0,
                  stop_target=target)
        cue.name = control_auto_name(cue)
        self.show_.cues.insert(row, cue)
        self.tree.insertTopLevelItem(row, self._make_item(cue))
        self.tree.setCurrentItem(self.items[cue.id])
        self.flash(f"Added a Fade cue for cue {target or '?'}: set its level and time below. "
                   "It changes the level of that cue while it plays.")
        self._changed()

    def add_stop_cue(self):
        """A Stop cue after the selected cue (in the main list, never inside a group)."""
        if self._edit_blocked():
            return
        sb = self._standby_item()
        row = self.tree.indexOfTopLevelItem(sb) + 1 if sb is not None else self.tree.topLevelItemCount()
        cue = Cue(kind="stop", number=self.show_.next_number(),
                  fade_out=self.settings.stop_fade)
        cue.name = control_auto_name(cue)
        self.show_.cues.insert(row, cue)
        self.tree.insertTopLevelItem(row, self._make_item(cue))
        self.tree.setCurrentItem(self.items[cue.id])
        self.flash("Added a Stop cue: it fades out everything playing. Set its fade, "
                   "or a cue number to stop just that cue, in the panel below.")
        self._changed()

    def add_control_cue(self, kind: str):
        """A Memo, Wait, Start or Devamp cue after the selected cue (main list only)."""
        if self._edit_blocked():
            return
        sb = self._standby_item()
        row = self.tree.indexOfTopLevelItem(sb) + 1 if sb is not None else self.tree.topLevelItemCount()
        cue = Cue(kind=kind, number=self.show_.next_number())
        if kind == "wait":
            cue.fade_out, cue.then = 5.0, "follow"
        elif kind == "start":
            nxt = self.show_.cues[row] if row < len(self.show_.cues) else None
            cue.stop_target = nxt.number if nxt is not None else ""
        elif kind == "devamp":
            for c in reversed(self.show_.cues[:row]):     # the nearest cue above that vamps
                if c.has_vamp or (c.is_group and any(ch.has_vamp for ch in c.children)):
                    cue.stop_target = c.number
                    break
        cue.name = control_auto_name(cue)
        self.show_.cues.insert(row, cue)
        self.tree.insertTopLevelItem(row, self._make_item(cue))
        self.tree.setCurrentItem(self.items[cue.id])
        self.flash({
            "memo": "Added a Memo cue: it plays nothing. Type its name and notes below.",
            "wait": "Added a Wait cue (5 s, with ↓): the next cue starts when its time is up.",
            "start": "Added a Start cue: type the number of the cue it starts, below.",
            "devamp": "Added a Devamp cue: the cue it names stops looping its vamp and plays on.",
        }[kind])
        self._changed()

    def _child_number(self, group: Cue) -> str:
        used = {c.number for c in group.children}
        k = len(group.children) + 1
        while f"{group.number}.{k}" in used:
            k += 1
        return f"{group.number}.{k}" if group.number else ""

    # ------------------------------------------------------------ copy / paste

    def _picked_lane(self) -> Cue | None:
        """The lane highlighted in a group's timeline (the cue panel's or the
        Timeline window's) while the group itself is selected in the list.
        Dragging a lane highlights it without selecting it in the list, and
        Copy / Paste / Duplicate must act on what the operator sees picked."""
        g = self._selected()
        if g is None or not g.is_group:
            return None
        timelines = []
        if self.inspector.cue is g:
            timelines.append(self.inspector.timeline)
        if self._tl_visible() and self.timeline_win.group() is g:
            timelines.append(self.timeline_win.timeline)
        fw = QApplication.focusWidget()
        timelines.sort(key=lambda tl: tl is not fw)       # the one in use first
        for tl in timelines:
            if tl.selected and any(c.id == tl.selected for c in g.children):
                return self.show_.find(tl.selected)
        return None

    def lane_picked(self, cue_id: str) -> None:
        """A lane pressed in the cue panel's timeline or the Timeline window is
        highlighted in both, so Copy / Paste / Duplicate never act on an older pick."""
        g = self.show_.parent_of(cue_id)
        if g is None:
            return
        for tl in self._group_timelines(g):
            tl.selected = cue_id
            tl.update()

    def _group_timelines(self, g: Cue) -> list:
        out = [self.inspector.timeline] if self.inspector.cue is g else []
        if self._tl_visible() and self.timeline_win.group() is g:
            out.append(self.timeline_win.timeline)
        return out

    def add_copy_actions(self, m: QMenu, cue: Cue) -> None:
        """Copy / Paste / Duplicate at the end of a right-click menu about `cue`
        (its waveform, its lane in a group's timeline). Paste and Duplicate
        are left out in Show Mode, like the other edits."""
        m.addSeparator()
        which = f"cue {cue.number}" if cue.number else "this cue"
        m.addAction(f"Copy {which}\tCtrl+C", lambda: self.copy_cues([cue]))
        if not self.show_mode:
            if self._clipboard:
                n = len(self._clipboard)
                what = "the copied cue" if n == 1 else f"the {n} copied cues"
                m.addAction(f"Paste {what} after it\tCtrl+V", lambda: self.paste_cues(after=cue))
            m.addAction(f"Duplicate {which}\tCtrl+D", lambda: self.duplicate_cues([cue]))
            if cue.kind == "audio":
                m.addAction("Reverse (play it backwards)", lambda: self.reverse_cue(cue))

    def lane_menu(self, cue_id: str, where) -> None:
        """Right-click on a lane in a group's timeline (cue panel or Timeline
        window): Copy / Paste / Duplicate for that lane's cue."""
        cue = self.show_.find(cue_id)
        g = self.show_.parent_of(cue_id)
        if cue is None or g is None:
            return
        if self._selected() is g:
            for tl in self._group_timelines(g):          # the lane right-clicked is the one picked
                tl.selected = cue_id
                tl.update()
        else:
            self.select_cue(cue_id)                      # the list follows the lane
        m = QMenu(self)
        m.addAction("Play this cue", lambda: self.fire(cue, audition=True))
        if self._row_mates(g, cue) and not self.show_mode and not g.is_playlist:
            m.addAction("Give it a row of its own", lambda: self.own_row(cue))
        if cue.has_media and not self.show_mode:
            m.addSeparator()
            self._level_action(m, cue)
            if cue.kind == "audio":
                shapes = m.addMenu("Fade shape")
                for value, label in FADE_SHAPES.items():
                    a = shapes.addAction(label, lambda v=value: self.set_lane_shape(cue, v))
                    a.setCheckable(True)
                    a.setChecked(cue.fade_shape == value)
        self.add_copy_actions(m, cue)
        m.exec(where)

    def _cues_to_copy(self) -> list:
        """The selected cues in list order. A cue inside a selected group comes
        with its group, so it isn't counted twice. With just a group selected
        and one of its lanes highlighted in its timeline: that lane's cue."""
        picked = {c.id for c in self._selected_cues()}
        lane = self._picked_lane()
        if lane is not None and picked <= {self._selected().id}:
            return [lane]
        out = []
        for c in self.show_.cues:
            if c.id in picked:
                out.append(c)
            elif c.is_group:
                out += [ch for ch in c.children if ch.id in picked]
        return out

    def copy_cues(self, cues: list | None = None) -> int:
        """Edit ▸ Copy (Ctrl+C): the selected cues (or `cues`: a right-click menu's
        cue) go on the app's own clipboard, as they are now. Works in Show Mode
        too (it changes nothing)."""
        cues = self._cues_to_copy() if cues is None else cues
        if not cues:
            self.flash("Select a cue to copy.")
            return 0
        self._clipboard = [copy.deepcopy(c) for c in cues]
        n = len(cues)
        self.flash(f"Copied {'cue ' + cues[0].number if n == 1 else f'{n} cues'}. Ctrl+V pastes "
                   "after the selected cue; Ctrl+D duplicates without copying.")
        return n

    def paste_cues(self, after: Cue | None = None) -> list:
        """Edit ▸ Paste (Ctrl+V): new copies of the clipboard's cues, after the
        selected cue (or `after`), in its group if it's in one."""
        if not self._clipboard:
            self.flash("Nothing to paste yet: select a cue and press Ctrl+C (Copy) first.")
            return []
        if after is not None:
            return self._insert_copies(self._clipboard, after, stay=self._stay_for(after))
        lane = self._picked_lane()                # after the highlighted lane, in its group
        if lane is not None:
            return self._insert_copies(self._clipboard, lane, stay=self._selected())
        return self._insert_copies(self._clipboard, self._selected())

    def _stay_for(self, cue: Cue) -> Cue | None:
        """The group to keep on screen when copies of `cue` go in: its own group,
        if that group's timeline is what's being shown (the group selected)."""
        g = self.show_.parent_of(cue.id)
        return g if g is not None and self._selected() is g else None

    def duplicate_cues(self, cues: list | None = None) -> list:
        """Edit ▸ Duplicate (Ctrl+D): a copy of the selected cues (or `cues`)
        right after them. Cues picked in different groups each stay in their own:
        the copies go after the last one picked there. The clipboard stays as it was."""
        self._finish_typing()                 # a half-typed name counts first
        if cues:
            return self._insert_copies(cues, cues[-1], stay=self._stay_for(cues[-1]))
        lane = self._picked_lane()
        cues = self._cues_to_copy()
        if not cues:
            self.flash("Select a cue to duplicate.")
            return []
        places: dict = {}                     # the group's id (None: the main list) -> its cues
        for c in cues:
            parent = self.show_.parent_of(c.id)
            places.setdefault(parent.id if parent is not None else None, []).append(c)
        stay = self._selected() if lane is not None and cues == [lane] else None
        made = []
        for picked in places.values():
            made += self._insert_copies(picked, picked[-1], stay=stay)
        if made and len(places) > 1:
            self._select_copies(made)
            self.flash(f"Duplicated {len(made)} cues, each in its own group or list.")
        return made

    def _select_copies(self, made: list):
        self.tree.clearSelection()
        self.tree.setCurrentItem(self.items[made[0].id])
        for c in made:
            self.items[c.id].setSelected(True)

    def _copy_row(self, group: Cue, src: Cue, cue: Cue) -> None:
        """A copy going into `group` (cues start together): the copy of a cue of that
        same group goes on its original's row in the timeline, after it, when there's
        room there; otherwise it gets a row of its own. (A copy from another group
        keeps the row it shared there with the other cues copied with it.)"""
        orig = self.show_.find(src.id)
        if orig is None or self.show_.parent_of(orig.id) is not group:
            return
        span = self._span(cue)
        if any(spans_clash(*span, *self._span(c)) for c in [orig] + self._row_mates(group, orig)):
            cue.row_id = ""
            return
        if not orig.row_id:
            orig.row_id = new_row_id()
        cue.row_id = orig.row_id

    def _insert_copies(self, sources: list, after: Cue | None, stay: Cue | None = None) -> list:
        """Put fresh copies of `sources` after the cue `after` (or at the end).
        A copy keeps everything (file, trims, fades, level, markers, notes…) but
        gets a new number, and no hotkey or MIDI trigger: one key never fires
        two cues. In a group whose cues start together, a copy of a cue from
        that same group starts where the copied cues end: on top of the
        original it would only sound louder. Slide it from there.
        `stay`: the group whose timeline was being worked in. It stays shown,
        with the new copy highlighted there, ready to drag or nudge."""
        if self._edit_blocked():
            return []
        group, row, note = None, len(self.show_.cues), ""
        if after is not None:
            parent = self.show_.parent_of(after.id)
            if parent is not None and not any(c.is_group or c.is_control for c in sources):
                group, row = parent, parent.children.index(after) + 1
            elif parent is not None:
                row = self.show_.cues.index(parent) + 1
                what = ("a group" if any(c.is_group for c in sources)
                        else f"a {CONTROL_LABELS[next(c.kind for c in sources if c.is_control)][0]} cue")
                note = f" (after the group: {what} can't go inside a group)"
            else:
                row = self.show_.cues.index(after) + 1
        container = group.children if group is not None else self.show_.cues
        shift = 0.0
        if group is not None and not group.is_playlist:
            spans = []
            for c in sources:
                if self.show_.parent_of(c.id) is group:      # the original is in this group
                    length = c.play_length(self._duration(c)) if c.has_media else 0.0
                    if length is None:
                        spans = []
                        break
                    spans.append((c.delay, c.delay + length))
            if spans:
                shift = max(e for _s, e in spans) - min(s for s, _e in spans)
        parent_item = self.items.get(group.id) if group is not None else None
        made = []
        for src in sources:
            cue = copy.deepcopy(src)
            cue.id = Cue(kind=cue.kind).id
            cue.number = self._child_number(group) if group is not None else self.show_.next_number()
            cue.hotkey = cue.midi_trigger = ""
            if group is not None:
                cue.delay = round(cue.delay + shift, 3)
            if group is not None and not group.is_playlist:
                self._copy_row(group, src, cue)
            elif group is None:
                cue.row_id = ""
            for k, ch in enumerate(cue.children, 1):          # a group's cues get theirs too
                ch.id = Cue(kind=ch.kind).id
                ch.number = f"{cue.number}.{k}" if cue.number else ch.number
                ch.hotkey = ch.midi_trigger = ""
            container.insert(row, cue)
            item = self._make_item(cue)
            if parent_item is not None:
                parent_item.insertChild(row, item)
                parent_item.setExpanded(True)
            else:
                self.tree.insertTopLevelItem(row, item)
                item.setExpanded(cue.is_group)
            for c in [cue] + list(cue.children):
                if c.has_media:
                    self.media.request(c)
            made.append(cue)
            row += 1
        if group is not None:
            self._refresh_row(group)
        if stay is not None and stay is group:
            self.tree.setCurrentItem(self.items[stay.id])
            self.inspector.refresh_timeline()
            self._tl_refresh()
            for tl in self._group_timelines(stay):
                tl.selected = made[-1].id
                tl.update()
        else:
            self._select_copies(made)
        n = len(made)
        what = f"cue {made[0].number}" if n == 1 else f"{n} cues ({made[0].number}–{made[-1].number})"
        later = f", starting {shift:.1f} s later" if shift > 0 else ""
        self.flash(f"Pasted {what}{later}{note}.")
        self._changed()
        return made

    # ------------------------------------------------------------ reverse

    def _reverse_folder(self) -> Path:
        """Where reversed audio goes: the show's media folder, or (show not saved
        yet) the app's data folder. Saving copies it into the show like any file.
        Never the cache: clearing the cache must not lose a cue's sound."""
        d = self.show_.media_dir or (data_dir() / "reversed")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def reverse_cue(self, cue: Cue) -> bool:
        """Right-click ▸ Reverse: the part the cue plays (between its trims) is
        written backwards to a new file, and the cue plays that file. It is FLAC,
        or a 32-bit float WAV if the sound goes above full scale: FLAC can't hold
        that, and the cue's level may bring it back down. The original file is
        never changed; Ctrl+Z goes back. Fades, level, delay stay; markers and the
        vamp are mirrored; Reverse again plays it forwards."""
        if self._edit_blocked() or cue is None or cue.kind != "audio":
            return False
        asset = self.media.audio.get(cue.path)
        if asset is None:
            self.flash(f"Cue {cue.number} is still loading: try Reverse again in a moment.",
                       error=True)
            return False
        dur = asset.duration
        start = min(max(0.0, cue.start), dur)
        end = cue.effective_end(dur) or dur
        s, e = int(round(start * asset.rate)), int(round(end * asset.rate))
        if e - s < 2:
            self.flash(f"Cue {cue.number} plays nothing to reverse.", error=True)
            return False
        folder = self._reverse_folder()
        stem = Path(cue.path).stem
        ext, fmt, sub = (("wav", "WAV", "FLOAT") if asset.peak > 1.0 else ("flac", "FLAC", "PCM_24"))
        dest = folder / f"{stem}-reversed.{ext}"
        n = 2
        while dest.exists():
            dest = folder / f"{stem}-reversed-{n}.{ext}"
            n += 1
        import numpy as np
        import soundfile as sf
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            with sf.SoundFile(str(dest), "w", asset.rate, asset.data.shape[1],
                              format=fmt, subtype=sub) as f:
                pos = e
                while pos > s:                           # from the end, a block at a time
                    a = max(s, pos - REVERSE_BLOCK)
                    f.write(np.ascontiguousarray(asset.data[a:pos][::-1]))
                    pos = a
        except Exception as exc:                         # disk full, no permission…
            try:
                dest.unlink()
            except OSError:
                pass
            self.flash(f"Could not write the reversed sound: {exc}", error=True)
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self.stop_cue(cue, 0.05)
        length = end - start
        cue.path, cue.start, cue.end = str(dest), 0.0, None
        cue.markers = clean_markers([dict(m, t=round(end - float(m["t"]), 3)) for m in cue.markers
                                     if start <= float(m.get("t", -1)) <= end])
        if cue.volume_points:                            # the volume line, mirrored too
            pts = [dict(p, t=round(end - float(p["t"]), 3)) for p in cue.volume_points
                   if start < float(p["t"]) < end]
            if any(not start < float(p["t"]) < end for p in cue.volume_points):
                for at in (start, end):                  # what a point past a trim held: kept
                    pts.append({"t": round(end - at, 3),
                                "db": gain_db(volume_at(cue.volume_points, at))})
            cue.volume_points = clean_volume_points(pts)
        if cue.has_vamp:
            lo, hi = end - cue.vamp_to, end - cue.vamp_from
            cue.vamp_from, cue.vamp_to = (max(0.0, round(lo, 3)), min(length, round(hi, 3)))
        else:
            cue.vamp_from = cue.vamp_to = None
        suffix = " (reversed)"
        cue.name = cue.name[:-len(suffix)] if cue.name.endswith(suffix) else cue.name + suffix
        self.media.request(cue)
        self._refresh_with_group(cue)
        if self.inspector.cue is cue or self.inspector.cue is self.show_.parent_of(cue.id):
            self.inspector.set_cue(self.inspector.cue)
        self._tl_refresh()
        self.flash(f"Cue {cue.number} now plays backwards ({fmt_len(length)}). The original file "
                   "isn't changed: Ctrl+Z goes back.")
        self._changed()
        return True

    def add_files(self, paths: list, group_id, row: int):
        if self._edit_blocked():
            return
        files = []
        for p in paths:
            if os.path.isdir(p):
                files += sorted(str(f) for f in Path(p).iterdir() if f.is_file())
            else:
                files.append(p)
        group = self.show_.find(group_id) if group_id else None
        container = group.children if group is not None else self.show_.cues
        parent_item = self.items.get(group_id) if group is not None else None
        added, skipped = [], []
        was_empty = not self.show_.cues
        for p in files:
            kind = kind_for_path(p)
            if kind is None:
                skipped.append(Path(p).name)
                continue
            try:
                path = self.show_.import_media(p)
            except OSError as exc:
                self.flash(f"Could not copy {Path(p).name}: {exc}", error=True)
                continue
            number = self._child_number(group) if group is not None else self.show_.next_number()
            cue = Cue(kind=kind, path=path, number=number, name=Path(p).stem,
                      output=self.show_.default_output, screen=self.show_.default_screen or 0)
            if kind == "audio":
                cue.fade_others = self.settings.fade_others_new
                cue.fade_others_time = self.settings.fade_others_time
            container.insert(row, cue)
            item = self._make_item(cue)
            if parent_item is not None:
                parent_item.insertChild(row, item)
                parent_item.setExpanded(True)
            else:
                self.tree.insertTopLevelItem(row, item)
            self.media.request(cue)
            added.append(cue)
            row += 1
        if group is not None:
            self._refresh_row(group)
        if was_empty and added:
            self.tree.setCurrentItem(self.items[added[0].id])
        self._current_changed(self.tree.currentItem(), None)
        if added and any(c.kind == "video" for c in added) and not self.video.available:
            self.flash("Video cues need libmpv. See the README to install it.", error=True, ms=10000)
        elif skipped:
            self.flash(f"Skipped (not audio or video): {', '.join(skipped[:5])}", error=True)
        elif added:
            where = f" to group {group.number} {group.name}" if group is not None else ""
            self.flash(f"Added {len(added)} cue{'s' if len(added) > 1 else ''}{where}.")
        if added:
            self._changed()

    def delete_cue(self):
        if self._edit_blocked():
            return
        cue = self._selected()
        if cue is None:
            return
        if cue.is_group and cue.children:
            text = (f"Delete group {cue.number} “{cue.name}” and the {len(cue.children)} cue(s) in it?\n"
                    "(Use Ungroup to keep the cues. Media files are not deleted.)")
        else:
            text = f"Delete cue {cue.number} “{cue.name}”?\n(The media file is not deleted.)"
        if QMessageBox.question(self, "Delete", text) != QMessageBox.StandardButton.Yes:
            return
        self.stop_cue(cue, fade=0.0)
        item = self.items[cue.id]
        parent = item.parent()
        below = self.tree.itemBelow(item) if parent is not None else None
        container = self.show_.container_of(cue.id)
        index = container.index(cue)
        container.remove(cue)
        for c in [cue] + list(cue.children):
            self.items.pop(c.id, None)
        if parent is not None:
            parent.removeChild(item)
            g = self.show_.find(parent.data(0, ROLE_ID))
            if g is not None:
                self._refresh_row(g)
            nxt = below if below is not None and below.parent() is parent else parent
        else:
            self.tree.takeTopLevelItem(index)
            n = self.tree.topLevelItemCount()
            nxt = self.tree.topLevelItem(min(index, n - 1)) if n else None
        if nxt is not None:
            self.tree.setCurrentItem(nxt)
        self._current_changed(self.tree.currentItem(), None)
        self._changed()

    def move_cue(self, delta: int):
        if self._edit_blocked():
            return
        item = self.tree.currentItem()
        if item is None:
            return
        parent = item.parent()
        if parent is not None:
            row = parent.indexOfChild(item)
            if not 0 <= row + delta < parent.childCount():
                return
            parent.takeChild(row)
            parent.insertChild(row + delta, item)
        else:
            row = self.tree.indexOfTopLevelItem(item)
            if not 0 <= row + delta < self.tree.topLevelItemCount():
                return
            expanded = item.isExpanded()
            self.tree.takeTopLevelItem(row)
            self.tree.insertTopLevelItem(row + delta, item)
            item.setExpanded(expanded)
        self.tree.setCurrentItem(item)
        self._order_from_tree()

    def new_playlist(self):
        """The "Pl" button: a playlist from the selected cues, or an empty one
        (then pick the files that go in it)."""
        if self._edit_blocked():
            return
        group = self.group_selected(playlist=True)
        if group is None or group.children:
            return
        exts = " ".join(f"*{e}" for e in sorted(media_mod_exts()))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add audio or video files to the playlist", str(Path.home()),
            f"Media files ({exts});;All files (*)")
        if paths:
            self.add_files(sorted(paths), group.id, 0)
            self.tree.setCurrentItem(self.items[group.id])
            self.flash(f"Playlist {group.number}: {len(group.children)} cue(s), they play one after "
                       "another. Type a name for it, then press Enter.")
        else:
            self.flash(f"Empty playlist {group.number}: drop audio or video files on it in the list.")

    def group_selected(self, playlist: bool = False):
        """Put the selected cues (in the main list) into a new group (or playlist)."""
        if self._edit_blocked():
            return None
        picked = [self.show_.find(i.data(0, ROLE_ID)) for i in self.tree.selectedItems()
                  if i.parent() is None]
        picked = [c for c in picked if c is not None and c.has_media]
        cur = self._standby()
        if not picked and cur is not None and cur.has_media:
            picked = [cur]
        if picked:
            order = {c.id: k for k, c in enumerate(self.show_.cues)}
            picked.sort(key=lambda c: order[c.id])
            index = order[picked[0].id]
            number = picked[0].number
        else:                                   # nothing to group: make an empty one
            index = (self.show_.cues.index(cur) + 1) if cur is not None else len(self.show_.cues)
            number = self.show_.next_number()
        group = Cue(kind="group", number=number, name="Playlist" if playlist else "Group",
                    group_mode="playlist" if playlist else "all")
        for k, c in enumerate(picked, 1):
            self.show_.cues.remove(c)
            c.number = f"{number}.{k}" if number else c.number
            group.children.append(c)
        self.show_.cues.insert(index, group)
        self._populate(select_id=group.id)
        self.inspector.name.setFocus()
        self.inspector.name.selectAll()
        what = "playlist" if playlist else "group"
        self.flash(f"Made {what} {number} with {len(picked)} cue(s). Type a name for it, then press Enter.")
        self._changed()
        return group

    def ungroup(self):
        if self._edit_blocked():
            return
        g = self._standby()
        if g is None or not g.is_group:
            self.flash("Select a group (or a cue in it) to ungroup.")
            return
        self.stop_cue(g, fade=0.0)
        index = self.show_.cues.index(g)
        self.show_.cues[index:index + 1] = g.children
        first = g.children[0].id if g.children else None
        self._populate(select_id=first)
        self.flash(f"Ungrouped {g.number} {g.name}.")
        self._changed()

    def take_out_of_group(self, cue: Cue):
        if self._edit_blocked():
            return
        g = self.show_.parent_of(cue.id)
        if g is None:
            return
        self.stop_cue(cue, fade=0.0)
        g.children.remove(cue)
        self.show_.cues.insert(self.show_.cues.index(g) + 1, cue)
        self._populate(select_id=cue.id)
        self._changed()

    def renumber(self):
        if self._edit_blocked():
            return
        if QMessageBox.question(self, "Renumber", "Number all cues 1, 2, 3… in list order?\n"
                                "(Cues in a group get 3.1, 3.2…)") != QMessageBox.StandardButton.Yes:
            return
        for i, cue in enumerate(self.show_.cues, 1):
            cue.number = str(i)
            self._refresh_row(cue)
            for k, ch in enumerate(cue.children, 1):
                ch.number = f"{i}.{k}"
                self._refresh_row(ch)
        self._current_changed(self.tree.currentItem(), None)
        self._changed()

    def replace_file(self, cue: Cue | None):
        if self._edit_blocked():
            return
        if cue is None or not cue.has_media:
            return
        p, _ = QFileDialog.getOpenFileName(self, "Replace file", str(Path(cue.path).parent))
        if not p:
            return
        kind = kind_for_path(p)
        if kind is None:
            self.flash("That file is not audio or video.", error=True)
            return
        self.stop_cue(cue, fade=0.0)
        cue.path = self.show_.import_media(p)
        cue.kind = kind
        cue.start, cue.end = 0.0, None
        self.items[cue.id].setData(0, ROLE_KIND, kind)
        self.media.request(cue, force=True)
        self._refresh_with_group(cue)
        self.inspector.set_cue(cue)
        self._changed()

    # ------------------------------------------------------------- playback

    def go(self):
        now = time.monotonic()
        if now - self.last_go < self.settings.double_go:
            return
        self.last_go = now
        item = self._standby_item()
        if item is None:
            self.flash("End of the cue list. Click a cue to set what GO fires next.")
            return
        cue = self.show_.find(item.data(0, ROLE_ID))
        if cue is not None and self._go_stays():
            st = self._statuses().get(cue.id)
            if st is not None and not st[2]:           # playing (or waiting): this GO stops it
                self.stop_cue(cue, EDIT_STOP_FADE)
                key = GO_KEYS[self.settings.go_key][0].split(" (")[0]
                self.flash(f"Stopped {cue.number} {cue.name}. {key} plays it again.".replace("  ", " "))
                return
        began = cue is not None and self.undo_go.begin(
            f"GO on {cue.number} {cue.name}".replace("  ", " ").strip(), self._go_fade(cue))
        try:
            last, _ = self._fire_from_list(item)
            if not self._go_stays():
                self._advance_from(last)
        finally:
            if began:
                self.undo_go.end()

    def _go_stays(self) -> bool:
        """Editing with "GO stays on the cue" on: the marker doesn't move on."""
        return self.settings.edit_go_stays and not self.show_mode

    def _go_fade(self, cue: Cue) -> float:
        """How long what this GO stops takes to fade (UNDO's clock): "Fade out other
        audio" if the cue has it, else the quick fade of a cue started again."""
        fades = [c.fade_others_time for c in (cue, *cue.children)
                 if c.kind == "audio" and c.fade_others]
        return max(fades) if fades else 0.03

    def fade_go(self):
        """Shift + GO key: everything playing fades out (the Fade & GO time in
        Settings) while the cue at the GO marker starts, a crossfade."""
        if time.monotonic() - self.last_go < self.settings.double_go:
            return
        sb = self._standby()
        began = sb is not None and self.undo_go.begin(
            f"Fade & GO on {sb.number} {sb.name}".replace("  ", " ").strip(), self.settings.fade_go)
        try:
            if sb is not None:
                fade = self.settings.fade_go
                if self._running:
                    self.flash(f"Fade & GO: what was playing fades out over {fade:.1f} s.")
                self._stop_everything(fade)
            self.go()
        finally:
            if began:
                self.undo_go.end()

    def _go_clicked(self):
        """The GO button: Shift+click is Fade & GO."""
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.fade_go()
        else:
            self.go()

    def _next_item(self, item, warn: bool = True):
        """The main-list row that comes after this one: its "Go to cue" target
        if it has one, otherwise the next row (None at the end of the list)."""
        cue = self.show_.find(item.data(0, ROLE_ID)) if item is not None else None
        if cue is not None and cue.goto.strip() and not self._waits_at_end(cue):
            target = self.find_cue(cue.goto, numbers_only=True)
            if target is not None:
                top = self.show_.parent_of(target.id) or target   # a cue in a group -> the group
                return self.items.get(top.id)
            if warn:
                self.flash(f"Cue {cue.number}: there's no cue {cue.goto.strip()} to go to, "
                           "so the show continues with the next cue.", error=True)
        row = self.tree.indexOfTopLevelItem(item)
        if 0 <= row < self.tree.topLevelItemCount() - 1:
            return self.tree.topLevelItem(row + 1)
        return None

    def _fire_from_list(self, item, extra_delay: float = 0.0, auto: bool = False):
        """Fire a main-list cue the way GO does, then any cues it carries along
        with ⇊ (start the next at the same time). Returns (last row fired, ids)."""
        fired = []
        while item is not None:
            cue = self.show_.find(item.data(0, ROLE_ID))
            if cue is None or cue.id in fired:      # ⇊ chains never go round in a circle
                break
            self.fire(cue, honor_delay=True, extra_delay=extra_delay)
            self._armed.add(cue.id)                 # GO-started: its ↓ / ⇊ apply
            # a new run starts after extra_delay: its own ↓ can't be due before then
            self._followed[cue.id] = time.monotonic() + extra_delay
            if auto or fired:
                self._auto_fired.add(cue.id)
            fired.append(cue.id)
            if cue.then != "continue":
                break
            nxt = self._next_item(item)
            if nxt is None or nxt.data(0, ROLE_ID) in fired:
                break
            item = nxt
        return item, fired

    def _follow(self, cue: Cue, delay: float):
        """↓ — start the cue after this one (or its "Go to cue"), `delay` seconds from now."""
        item = self.items.get(cue.id)
        if item is None or item.parent() is not None:
            return
        if self._waits_at_end(cue):
            self._standby_on_goto(cue, delay)
            return
        target = self._next_item(item)
        if target is None:
            return
        standby = self._standby_item()
        standby_id = standby.data(0, ROLE_ID) if standby is not None else None
        last, fired = self._fire_from_list(target, extra_delay=delay, auto=True)
        if standby_id in fired:                     # the marker was on a cue that now plays
            self._advance_from(last)

    def _standby_on_goto(self, cue: Cue, delay: float):
        """↓ + "Go and wait": the cue ended by itself, so the GO marker goes to its
        Go to cue (after the ↓ wait, if any) and waits for GO."""
        target = self.find_cue(cue.goto, numbers_only=True)
        if target is None:
            self.flash(f"Cue {cue.number}: there's no cue {cue.goto.strip()} to go to.", error=True)
            return
        top = self.show_.parent_of(target.id) or target
        key = GO_KEYS[self.settings.go_key][0].split(" (")[0]

        def go_there():
            item = self.items.get(top.id)
            if item is None:
                return
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
            self.flash(f"Cue {cue.number} ended: standing by on {top.number} {top.name}. "
                       f"Press {key} to play it.")
        if delay > 0.01:
            QTimer.singleShot(int(delay * 1000), go_there)
        else:
            go_there()

    # ------------------------------------------------------------ go to cue

    def focus_jump(self):
        if not hasattr(self, "jump_box"):
            self.jump_box = JumpDialog(self)
        self.jump_box.open_box()

    def find_cue(self, text: str, numbers_only: bool = False) -> Cue | None:
        """A cue by its number (main list first, then inside groups),
        or by a piece of its name if only one cue matches."""
        t = text.strip().lower()
        if not t:
            return None
        for cue in self.show_.cues:
            if cue.number.strip().lower() == t:
                return cue
        for cue in self.show_.all_cues():
            if cue.number.strip().lower() == t:
                return cue
        if numbers_only:
            return None
        named = [c for c in self.show_.all_cues() if t in c.name.lower()]
        return named[0] if len(named) == 1 else None

    def jump_preview_text(self, text: str) -> str:
        cue = self.find_cue(text)
        if not text.strip():
            return ""
        if cue is None:
            return tint("error", f"No cue “{text.strip()}”")
        g = self.show_.parent_of(cue.id)
        where = f" (in group {g.number})" if g is not None else ""
        return f"→ {cue.number}  {cue.name}{where}"

    def jump(self, text: str, play: bool) -> bool:
        """Go to cue: stand by on it (play=False) or play it now. False if not found."""
        cue = self.find_cue(text)
        if cue is None:
            self.flash(f"No cue “{text.strip()}”." if text.strip() else "Type a cue number first.",
                       error=True)
            return False
        item = self.items[cue.id]
        group = self.show_.parent_of(cue.id)
        key = GO_KEYS[self.settings.go_key][0].split(" (")[0]
        if play:
            self.last_go = time.monotonic()
            if group is not None:                      # a cue inside a group: just that cue
                self.fire(cue)
                self.flash(f"Playing {cue.number} {cue.name} (from group {group.number}).")
            else:
                last, _ = self._fire_from_list(item)
                if not self._go_stays():
                    self._advance_from(last)
                self.flash(f"Playing {cue.number} {cue.name}.")
        else:
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
            if group is not None:
                self.flash(f"Cue {cue.number} is in group {group.number}: {key} plays the whole group.")
            else:
                self.flash(f"Standing by on {cue.number} {cue.name}. Press {key} to play it.")
        self.activateWindow()
        self.tree.setFocus()
        return True

    def _advance_from(self, item):
        """Move the GO marker to the cue after this one (or its "Go to cue")."""
        nxt = self._next_item(item, warn=False)
        if nxt is not None:
            self.tree.setCurrentItem(nxt)
            self.tree.scrollToItem(nxt)
        else:
            self.tree.clearSelection()
            self.tree.setCurrentIndex(QModelIndex())
            self._current_changed(None, None)

    def fire(self, cue: Cue, from_pos: float | None = None, honor_delay: bool = False,
             extra_delay: float = 0.0, audition: bool = False) -> bool:
        """Play a cue. A group plays all its cues, each after its own delay.
        ▶ Play on a single cue starts it straight away; GO honours its delay.
        `extra_delay` pushes the whole thing later (used by auto-follow)."""
        top = self.show_.parent_of(cue.id) or cue
        self.undo_go.note_fired(cue, top)
        gone_by = honor_delay or extra_delay > 0       # GO, ↓, ⇊ or a trigger (not ▶ Play)
        if gone_by and not (cue.armed and top.armed):
            if top is cue:                             # passes over: ↓ still carries on after it
                self._stop_runs[cue.id] = (time.monotonic() + extra_delay, 0.05)
            return True
        loaded = (self._load_at.pop(cue.id, None)        # GO or a trigger, not a ↓ landing here
                  if gone_by and top is cue and extra_delay <= 0 else None)
        if loaded is not None:
            self._refresh_row(cue)
            if cue.is_group:
                self._fired_at[cue.id] = time.monotonic()
                return self.play_group_from(cue, loaded, audition=False)
            if cue.has_media:
                from_pos, honor_delay, extra_delay = cue.start + loaded, False, 0.0
        self._stop_requested.discard(top.id)
        if self._pause_t0 is not None:              # fired again during the pause: it plays
            self._paused_ids -= {top.id, cue.id, *(c.id for c in top.children)}
        for cid in (top.id, cue.id, *(c.id for c in top.children)):
            self._held.pop(cid, None)               # fired again while paused on its own: it plays
        self._fired_at[top.id] = time.monotonic()
        if extra_delay == 0.0 and not honor_delay and top is cue:
            self._armed.discard(top.id)             # ▶ Play: an audition, no auto-follow
        if cue.is_control:
            delay = (cue.delay if honor_delay else 0.0) + extra_delay
            return self._fire_stop(cue, delay)
        if cue.is_send:
            delay = (cue.delay if honor_delay else 0.0) + extra_delay
            return self._fire_send(cue, delay)
        if cue.is_group:
            if not cue.children:
                what = "Playlist" if cue.is_playlist else "Group"
                self.flash(f"{what} {cue.number} is empty.", error=True)
                return False
            if cue.is_playlist:
                return self._start_playlist(cue, extra_delay, audition)
            self._playlists.pop(cue.id, None)
            self._group_started[cue.id] = time.monotonic() + extra_delay
            if audition and self.audition_on():
                self._auditioning.add(cue.id)
            else:
                self._auditioning.discard(cue.id)
            ok = True
            for ch in cue.children:
                ok = self._fire_one(ch, None, ch.delay + extra_delay, cue.level_db,
                                    restart=extra_delay <= 0, audition=audition) and ok
            return ok
        g = self.show_.parent_of(cue.id)
        extra = g.level_db if g is not None else 0.0
        delay = (cue.delay if honor_delay else 0.0) + extra_delay
        return self._fire_one(cue, from_pos, delay, extra, restart=extra_delay <= 0,
                              audition=audition)

    # ------------------------------------------------------------ show control

    def _setup_control(self):
        """Open the MIDI ports and the OSC listener chosen in Settings."""
        self._close_control()
        s = self.settings
        problems = []
        if s.midi_in:
            try:
                self.midi_in = midi.Input(s.midi_in, lambda m: self.bridge.midi.emit(bytes(m)))
            except OSError as e:
                problems.append(f"MIDI input: {e.strerror or e}")
        if s.midi_out:
            try:
                self.midi_out = midi.Output(s.midi_out)
            except OSError as e:
                problems.append(f"MIDI output: {e.strerror or e}")
        if s.osc_in:
            try:
                self.osc_server = osc.Server(s.osc_port, lambda a, args, ip:
                                             self.bridge.osc.emit(a, list(args), ip))
            except OSError as e:
                problems.append(f"OSC port {s.osc_port}: {e.strerror or e}")
        if s.remote_on:
            from opencue.remote import RemoteServer
            try:
                self.remote = RemoteServer(
                    s.remote_port, lambda name: self.bridge.remote.emit(name), pin=s.remote_pin,
                    allowed=lambda ip, allow=s.osc_allow: showcontrol.ip_allowed(ip, allow))
                self._remote_state(force=True)
            except OSError as e:
                problems.append(f"web remote port {s.remote_port}: {e.strerror or e}")
        if problems:
            self.flash("Show control: " + "; ".join(problems) + ". Check File ▸ Settings.",
                       error=True, ms=10000)
        self.rebuild_triggers()
        self.check_timer.start()

    def _close_control(self):
        for port in (self.midi_in, self.midi_out, self.osc_server, self.remote):
            if port is not None:
                port.close()
        self.midi_in = self.midi_out = self.osc_server = self.remote = None

    def rebuild_triggers(self):
        """Hotkeys and MIDI triggers -> cue ids (the first cue wins a duplicate)."""
        self._hotkeys, self._midi_map = {}, {}
        for c in self.show_.all_cues():
            if c.hotkey and c.hotkey not in self._hotkeys:
                self._hotkeys[c.hotkey] = c.id
            if c.midi_trigger and c.midi_trigger not in self._midi_map:
                self._midi_map[c.midi_trigger] = c.id

    def midi_learn(self, callback, what: str = "this"):
        """The next note / control / program change that arrives goes to callback."""
        if self.midi_in is None:
            self.flash("Choose a MIDI input first (File ▸ Settings ▸ Show control).", error=True)
            return False
        self._learn = callback
        self.flash(f"Listening: press the key, pad or button for {what} on your MIDI device… "
                   "(it waits 15 s)", ms=15000)
        QTimer.singleShot(15000, lambda cb=callback: self._learn_timeout(cb))
        return True

    def _learn_timeout(self, cb):
        if self._learn is cb:
            self._learn = None
            self.flash("MIDI learn: nothing arrived.", error=True)

    def _on_midi(self, msg: bytes):
        trig = midi.trigger_of(msg)
        if self._learn is not None:
            if trig:
                cb, self._learn = self._learn, None
                cb(trig)
                self.flash(f"Learned: {midi.describe_trigger(trig)}")
            return
        s = self.settings
        if trig:
            if trig == s.midi_go:
                self.go()
                return
            if trig == s.midi_stop:
                self.stop_all()
                return
            cue = self.show_.find(self._midi_map.get(trig, ""))
            if cue is not None:
                self.trigger_cue(cue, f"MIDI {midi.describe_trigger(trig)}")
            return
        m = midi.parse_msc(msg)
        if m is not None and s.msc_follow:
            dev, command, cue_no, _lst = m
            if dev != 127 and s.msc_device != 127 and dev != s.msc_device:
                return
            if command in ("go", "fire"):
                if not cue_no:
                    self.go()
                    return
                cue = self.find_cue(cue_no, numbers_only=True)
                if cue is not None:
                    self.trigger_cue(cue, f"MSC GO {cue_no}")
            elif command == "stop":
                self.stop_all()

    def _on_osc(self, address: str, args: list, sender: str):
        """QLab-style remote control: /go, /stop, /panic, /cue/N/start, /cue/N/stop,
        /playhead/N (or /select/N); and, if asked, follow Eos cues."""
        if not showcontrol.ip_allowed(sender, self.settings.osc_allow):
            now = time.monotonic()
            if now - getattr(self, "_osc_refused_t", 0.0) > 10:   # say so, but not for every packet
                self._osc_refused_t = now
                self.flash(f"OSC from {sender} ignored: it isn't in File ▸ Settings ▸ "
                           "Accept control from.", error=True)
            return
        parts = [p for p in address.split("/") if p]
        if not parts:
            return
        head = parts[0].lower()
        if head == "go" and len(parts) == 1:
            self.go()
        elif head == "stop" and len(parts) == 1:
            self.stop_all()
        elif head == "panic" and len(parts) == 1:
            self.panic()
        elif head == "cue" and len(parts) == 3:
            cue = self.find_cue(parts[1], numbers_only=True)
            if cue is None:
                return
            if parts[2].lower() in ("start", "go"):
                self.trigger_cue(cue, f"OSC from {sender}")
            elif parts[2].lower() == "stop":
                self.stop_cue(cue, self.settings.stop_fade)
            elif parts[2].lower() == "devamp":
                self.devamp(cue)
        elif head == "devamp" and len(parts) == 1:
            self.devamp(None)
        elif head == "pause" and len(parts) == 1:
            self.pause_show()
        elif head == "resume" and len(parts) == 1:
            self.resume_show()
        elif head in ("playhead", "select") and len(parts) == 2:
            cue = self.find_cue(parts[1], numbers_only=True)
            if cue is not None:
                self.select_cue((self.show_.parent_of(cue.id) or cue).id)
        elif (head == "eos" and self.settings.follow_eos and len(parts) >= 6
              and parts[1:3] == ["out", "event"] and parts[3] == "cue" and parts[-1] == "fire"):
            cue = self.find_cue(parts[-2], numbers_only=True)   # /eos/out/event/cue/<list>/<cue>/fire
            if cue is not None:
                self.trigger_cue(cue, f"Eos cue {parts[-2]}")

    def trigger_cue(self, cue: Cue, source: str = ""):
        """A hotkey, MIDI or OSC trigger: fire this cue the way GO would (delay, ↓, ⇊),
        without moving the GO marker."""
        top = self.show_.parent_of(cue.id)
        if top is None:
            item = self.items.get(cue.id)
            if item is None:
                return
            self._fire_from_list(item)
        else:
            self.fire(cue, honor_delay=True)
        if source:
            self.flash(f"{source} ▸ cue {cue.number} {cue.name}".strip(), ms=3000)

    def set_hotkey(self, cue: Cue, text: str) -> bool:
        """Give a cue its hotkey ('' clears it). Refuses keys that already do something."""
        from PySide6.QtGui import QKeySequence
        if self._edit_blocked():
            return False
        text = text.strip()
        if text:
            seq = QKeySequence(text)
            if seq.isEmpty():
                return False
            combo = seq[0]
            mods = combo.keyboardModifiers()
            if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
                self.flash("Ctrl combinations belong to the menus: pick a key, F-key, or Shift/Alt + key.",
                           error=True)
                return False
            if combo.key() in RESERVED_KEYS or combo.key() in GO_KEYS[self.settings.go_key][1] or \
                    (combo.key() == Qt.Key.Key_P and not mods):
                self.flash(f"{seq.toString()} already does something in the app: pick another key.",
                           error=True)
                return False
            text = hotkey_text(combo)
            other = self.show_.find(self._hotkeys.get(text, ""))
            if other is not None and other is not cue:
                self.flash(f"{text} is already the hotkey of cue {other.number} {other.name}.",
                           error=True)
                return False
        if cue.hotkey != text:
            cue.hotkey = text
            self.rebuild_triggers()
            self._changed()
        return True

    def set_midi_trigger(self, cue: Cue, trigger: str):
        if self._edit_blocked():
            return
        other = self.show_.find(self._midi_map.get(trigger, "")) if trigger else None
        if other is not None and other is not cue:
            self.flash(f"{midi.describe_trigger(trigger)} already fires cue {other.number} "
                       f"{other.name}. Clear it there first.", error=True)
            return
        if cue.midi_trigger != trigger:
            cue.midi_trigger = trigger
            self.rebuild_triggers()
            self._changed()
        if self.inspector.cue is cue:
            self.inspector.fill_triggers()

    def _send_preview(self, cue: Cue) -> tuple[str, str]:
        """(what it sends, '') or ('', what's wrong) for a Network / MIDI cue."""
        try:
            if cue.kind == "network":
                dev = showcontrol.find_device(self.show_, cue.params.get("device", ""))
                if dev is None:
                    return "", ("Add a network device: Show ▸ Network Devices" if not self.show_.network
                                else "Choose a network device in the cue panel")
                msgs = showcontrol.build_network(dev, cue.params)
                text = "; ".join(osc.to_text(a, args) for a, args in msgs)
                if not dev.get("host"):
                    return "", f"{dev['name']} has no IP address (Show ▸ Network Devices)"
                return f"{text} → {dev['name']}", ""
            data = showcontrol.build_midi(cue.params)
            return " ".join(midi.to_hex(d) for d in data), ""
        except ValueError as e:
            return "", str(e)[:1].upper() + str(e)[1:]

    def _send_now(self, cue: Cue) -> bool:
        what, err = self._send_preview(cue)
        try:
            if err:
                raise ValueError(err)
            if cue.kind == "network":
                dev = showcontrol.find_device(self.show_, cue.params.get("device", ""))
                port = int(dev.get("port") or showcontrol.DEVICE_TYPES.get(dev.get("type"), ("", 53000))[1])
                osc.send(dev["host"], port, showcontrol.build_network(dev, cue.params))
            else:
                if self.midi_out is None:
                    raise ValueError("no MIDI output: choose one in File ▸ Settings ▸ Show control")
                for data in showcontrol.build_midi(cue.params):
                    self.midi_out.send(data)
        except (ValueError, OSError) as e:
            why = e.strerror if isinstance(e, OSError) and e.strerror else str(e)
            self._sent[cue.id] = (time.time(), False, why)
            self.flash(f"Cue {cue.number} {cue.name}: not sent: {why}", error=True)
            self._refresh_row(cue)
            return False
        self._sent[cue.id] = (time.time(), True, what)
        self._refresh_row(cue)
        self.undo_go.note_sent(cue)                  # (UNDO can't take it back: it says so)
        return True

    def _fire_send(self, cue: Cue, delay: float) -> bool:
        """A Network / MIDI cue: send its message (after its delay)."""
        self._cancel_pending(cue.id)

        def run():
            self._pending.pop(cue.id, None)
            self._send_now(cue)
            self._stop_runs[cue.id] = (time.monotonic(), 0.05)   # so ↓ can follow it
        if delay > 0:
            t = QTimer(self)
            t.setSingleShot(True)
            t.timeout.connect(run)
            t.setProperty("due", time.monotonic() + delay)
            self._pending[cue.id] = t
            t.start(int(delay * 1000))
        else:
            run()
        return True

    def _add_send_cue(self, kind: str, params: dict):
        sb = self._standby_item()
        row = self.tree.indexOfTopLevelItem(sb) + 1 if sb is not None else self.tree.topLevelItemCount()
        cue = Cue(kind=kind, number=self.show_.next_number(), params=params)
        cue.name = control_auto_name(cue, self.show_)
        self.show_.cues.insert(row, cue)
        self.tree.insertTopLevelItem(row, self._make_item(cue))
        self.tree.setCurrentItem(self.items[cue.id])
        self._changed()
        return cue

    def add_network_cue(self):
        """A Network cue: sends OSC to a lighting desk, a mixer or any OSC device."""
        if self._edit_blocked():
            return
        if not self.show_.network:
            self.flash("First, tell the show where your desk or mixer is.")
            self.edit_network_devices()
            if not self.show_.network:
                return
        dev = self.show_.network[0]
        cmd = next(iter(showcontrol.NET_COMMANDS.get(dev.get("type", "osc"), {"custom": ""})))
        self._add_send_cue("network", {"device": dev["name"], "cmd": cmd, "cue": "", "list": "",
                                       "num": "", "text": ""})
        self.flash("Added a Network cue. Choose what it sends in the panel below; "
                   "▶ Send now tries it.")

    def add_midi_cue(self):
        """A MIDI cue: sends a program change, note, CC or MSC GO to the MIDI output."""
        if self._edit_blocked():
            return
        self._add_send_cue("midi", {"msg": "pc", "ch": 1, "num": 0, "val": 127, "dev": 1,
                                    "cue": "", "list": "", "hex": ""})
        if not self.settings.midi_out:
            self.flash("Added a MIDI cue. Choose the MIDI output in File ▸ Settings ▸ Show control.")
        else:
            self.flash("Added a MIDI cue. Choose what it sends in the panel below.")

    def edit_network_devices(self):
        if self._edit_blocked():
            return
        dlg = NetworkDialog(self.show_.network, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.show_.network = dlg.devices()
        renamed = dlg.renamed()                            # keep cues pointing at a renamed device
        for c in self.show_.all_cues():
            if c.kind == "network" and c.params.get("device") in renamed:
                c.params = dict(c.params, device=renamed[c.params["device"]])
        for c in self.show_.all_cues():
            if c.is_send:
                self._refresh_row(c)
        if self.inspector.cue is not None:
            self.inspector.set_cue(self.inspector.cue)
        self._changed()

    # ------------------------------------------------------------ playlists

    def _start_playlist(self, g: Cue, extra_delay: float, audition: bool) -> bool:
        """GO on a playlist: play its first cue; _run_playlists starts each next one
        exactly when the one before ends (+ its gap)."""
        kids = list(g.children)
        if g.shuffle:
            random.shuffle(kids)
        if extra_delay <= 0:                          # GO again: start over from the top
            for ch in g.children:
                if ch is not kids[0]:
                    self._cancel_pending(ch.id)
                    for eng in self._engines():
                        eng.stop_cue(ch.id, 0.05)
                    self.video.stop(0.05, cue_id=ch.id)
        self._group_started[g.id] = time.monotonic() + extra_delay
        if audition and self.audition_on():
            self._auditioning.add(g.id)
        else:
            self._auditioning.discard(g.id)
        self._playlists[g.id] = {"order": [c.id for c in kids], "pos": -1, "db": g.level_db,
                                 "audition": audition, "hold": 0.0, "last": False, "pass": 1}
        return self._playlist_next(g, extra_delay)

    def _playlist_next(self, g: Cue, delay: float) -> bool:
        """Start the playlist's next cue `delay` seconds from now (plus its own gap).
        A cue that can't play is skipped. False when there was nothing left to play."""
        run = self._playlists.get(g.id)
        if run is None:
            return False
        tried = 0
        while tried < len(run["order"]):
            pos = run["pos"] + 1
            if pos >= len(run["order"]):
                passes = playlist_passes(g)
                if passes is not None and run["pass"] >= passes:
                    run["last"] = True                 # let the last cue play out
                    return False
                run["pass"] += 1
                order = [c.id for c in g.children]
                if g.shuffle:
                    prev = run["order"][run["pos"]] if run["order"] else None
                    random.shuffle(order)
                    if len(order) > 1 and order[0] == prev:   # no track twice in a row
                        order[0], order[-1] = order[-1], order[0]
                run["order"], pos = order, 0
            run["pos"] = pos
            tried += 1
            nxt = self.show_.find(run["order"][pos])
            if nxt is None or self.show_.parent_of(nxt.id) is not g:
                continue
            wait = max(0.0, delay) + nxt.delay
            run["hold"] = time.monotonic() + wait + 0.05
            if self._fire_one(nxt, None, wait, run["db"], restart=wait <= 0,
                              audition=run["audition"]):
                return True
        self._playlists.pop(g.id, None)
        return False

    def _run_playlists(self, st: dict):
        """Each tick: shortly before a playlist's cue ends, start the next one on time."""
        now = time.monotonic()
        for gid, run in list(self._playlists.items()):
            g = self.show_.find(gid)
            if g is None or not g.is_playlist or not g.children:
                self._playlists.pop(gid, None)
                continue
            if now < run["hold"] or self._is_paused(gid):
                continue
            cid = run["order"][run["pos"]] if 0 <= run["pos"] < len(run["order"]) else None
            cur = st.get(cid) if cid else None
            if cur is None and cid and self.video.is_playing(cid):
                continue                              # a video still opening
            if cur is None:                           # ended (length unknown) or never started
                if run["last"] or not self._playlist_next(g, 0.0):
                    self._playlists.pop(gid, None)
                continue
            el, length, stopping = cur
            if run["last"] or stopping or length is None or el < 0 or cid in self._vamp_live:
                continue
            remaining = length - el
            if remaining <= self.FOLLOW_LOOKAHEAD:
                self._playlist_next(g, max(0.0, remaining))

    def play_group_from(self, g: Cue, t: float, audition: bool | None = None) -> bool:
        """The red line in a group's timeline: start the group (or playlist) `t` seconds
        in, or, if it's already running, jump it there. `audition` None keeps how it's
        running now (a stopped group plays like ▶ Play)."""
        if not g.is_group or not g.children:
            return False
        running = g.id in self._running
        if audition is None:
            audition = (g.id in self._auditioning) if running else True
        if not running:                               # a fresh start, like ▶ Play: no ↓ after
            self._stop_requested.discard(g.id)
            self._fired_at[g.id] = time.monotonic()
            self._armed.discard(g.id)
        if audition and self.audition_on():
            self._auditioning.add(g.id)
        else:
            self._auditioning.discard(g.id)
        now = time.monotonic()
        self._group_started[g.id] = now - t

        def silence(ch):
            self._cancel_pending(ch.id)
            for eng in self._engines():
                eng.stop_cue(ch.id, 0.03)
            self.video.stop(0.03, cue_id=ch.id)

        if g.is_playlist:
            kids = list(g.children)
            base, k = 0.0, len(kids) - 1
            for i, ch in enumerate(kids):             # same layout as the timeline's bars
                length = ch.play_length(self._duration(ch))
                span = ch.delay + (length if length is not None else 3.0)
                if t < base + span:
                    k = i
                    break
                base += span
            else:                                     # past the end: the last cue
                last_len = kids[-1].play_length(self._duration(kids[-1]))
                base -= kids[-1].delay + (last_len if last_len is not None else 3.0)
            ch = kids[k]
            offset = max(0.0, t - base)
            for other in kids:
                if other is not ch:
                    silence(other)
            old = self._playlists.get(g.id)
            db = old["db"] if old is not None else g.level_db
            done = (old["pass"] - 1) if old is not None else 0   # times through already played
            one = group_length(g, self._duration)
            if done and one:
                self._group_started[g.id] = now - (done * one + t)
            if offset < ch.delay:                     # in the gap before it
                wait, from_pos = ch.delay - offset, None
            else:
                wait = 0.0
                length = ch.play_length(self._duration(ch))
                into = offset - ch.delay
                if length is not None:
                    into = min(into, max(0.0, length - 0.1))
                from_pos = None if length is None else ch.start + into
            self._playlists[g.id] = {"order": [c.id for c in kids], "pos": k, "db": db,
                                     "audition": audition, "hold": now + wait + 0.05,
                                     "last": False, "pass": done + 1}
            return self._fire_one(ch, from_pos, wait, db, restart=True, audition=audition)

        ok = False                                    # all together: each cue where it is at t
        for ch in g.children:
            length = ch.play_length(self._duration(ch))
            if t < ch.delay:
                ok = self._fire_one(ch, None, ch.delay - t, g.level_db, restart=True,
                                    audition=audition) or ok
            elif length is None or t < ch.delay + length:
                fp = None if length is None else ch.start + (t - ch.delay)
                ok = self._fire_one(ch, fp, 0.0, g.level_db, restart=True, audition=audition) or ok
            else:
                silence(ch)                           # already over at this point
        return ok

    def _group_pos(self, g: Cue, st: dict) -> float | None:
        """Where the red line goes in a group's timeline: seconds since GO, or for a
        playlist, the spot in the bar of the cue that is sounding (right even shuffled)."""
        if g.id not in st:
            return None
        if not g.is_playlist:
            return st[g.id][0]
        run = self._playlists.get(g.id)
        if run is None or not (0 <= run["pos"] < len(run["order"])):
            return None
        order, pos = run["order"], run["pos"]
        cid = order[pos]
        if cid in st and st[cid][0] < 0 and pos > 0 and order[pos - 1] in st:
            cid = order[pos - 1]                      # the one before still sounds
        if cid not in st:
            return None
        base = 0.0
        for ch in g.children:
            if ch.id == cid:
                return base + ch.delay + st[cid][0]
            length = ch.play_length(self._duration(ch))
            base += ch.delay + (length if length is not None else 3.0)
        return None

    def _playlist_text(self, g: Cue, st: dict) -> str | None:
        """'▶ 2/5  Song name  1:02  −2:31' for a running playlist's row."""
        run = self._playlists.get(g.id)
        if run is None or not (0 <= run["pos"] < len(run["order"])):
            return None
        # the cue now sounding: the previous one while the next still waits
        pos = run["pos"]
        cid = run["order"][pos]
        if cid in st and st[cid][0] < 0 and pos > 0 and run["order"][pos - 1] in st:
            pos -= 1
            cid = run["order"][pos]
        cue = self.show_.find(cid)
        if cue is None or cid not in st:
            return None
        el, length, stopping = st[cid]
        n = len(run["order"])
        passes = playlist_passes(g)
        if passes is None:
            n = f"{n} · loop {run['pass']}"
        elif passes > 1:
            n = f"{n} · loop {run['pass']}/{passes}"
        if el < 0:
            return f"{pos + 1}/{n} {cue.name} in {-el:.1f} s"
        rem = f"  −{fmt_time(length - el).split('.')[0]}" if length else ""
        mark = "Fading out " if stopping else "▶ "
        return f"{mark}{pos + 1}/{n}  {cue.name}  {fmt_time(el).split('.')[0]}{rem}"

    def _run_fade(self, cue: Cue, target_txt: str, fade: float):
        """A Fade cue: bring a playing cue (or a whole group) to a new level."""
        target = self.find_cue(target_txt, numbers_only=True) if target_txt else None
        if target is None or not (target.has_media or target.is_group):
            what = f"cue {target_txt}" if target_txt else "a cue (set its target)"
            self.flash(f"Fade cue {cue.number}: there's no {what} to fade.", error=True)
            return
        level = cue.fade_level
        if target.id in self._playlists:
            self._playlists[target.id]["db"] = level   # the next cues start at this level
        if target.is_group:
            pairs = [(ch, ch.level_db + level) for ch in target.children]
        else:
            g = self.show_.parent_of(target.id)
            pairs = [(target, level + (g.level_db if g is not None else 0.0))]
        for c, db in pairs:
            for eng in self._engines():
                eng.fade_to(c.id, db + self._auto_db(c), fade)
            self.video.fade_to(c.id, db, fade)

    def _fire_stop(self, cue: Cue, delay: float) -> bool:
        """A Stop cue: fade out and stop what is playing at its GO (everything, or
        one cue) — never cues that start after it."""
        mark_t = time.monotonic()
        mark_serial = self.engine.last_serial + 1
        earlier_pending = [cid for cid in self._pending if cid != cue.id]
        self._cancel_pending(cue.id)

        def run():
            self._pending.pop(cue.id, None)
            fade = max(0.0, cue.fade_out)
            target_txt = cue.stop_target.strip()
            if cue.kind == "memo":
                fade = 0.0
            elif cue.kind == "wait":
                pass                                  # it just takes its time (↓ follows after it)
            elif cue.kind == "start":
                fade = 0.0
                target = self.find_cue(target_txt, numbers_only=True) if target_txt else None
                if target is None or target is cue:
                    self.flash(f"Start cue {cue.number}: there's no cue {target_txt or '(set one)'} "
                               "to start.", error=True)
                elif cue.id in self._starting:
                    # Start cues that start each other (3 starts 4, 4 starts 3), with
                    # no pre-wait between them, would go round forever: stop here.
                    self.flash(f"Start cue {cue.number}: these Start cues start each other "
                               "in a circle, so it stopped here.", error=True)
                else:
                    self._starting.add(cue.id)
                    try:
                        self.trigger_cue(target)
                    finally:
                        self._starting.discard(cue.id)
            elif cue.kind == "devamp":
                fade = 0.0
                target = self.find_cue(target_txt, numbers_only=True) if target_txt else None
                if target_txt and target is None:
                    self.flash(f"Devamp cue {cue.number}: there's no cue {target_txt}.", error=True)
                else:
                    self.devamp(target)
            elif cue.is_fade:
                self._run_fade(cue, target_txt, fade)
            elif target_txt:
                target = self.find_cue(target_txt, numbers_only=True)
                if target is None:
                    self.flash(f"Stop cue {cue.number}: there's no cue {target_txt} to stop.", error=True)
                else:
                    self.stop_cue(target, fade)
            else:
                for cid in earlier_pending:
                    self._cancel_pending(cid)
                self.engine.stop_older(mark_serial, fade)
                self.video.stop_older(mark_t, fade)
                for tid in list(self._armed) + list(self._top_running):
                    if self._fired_at.get(tid, 0.0) < mark_t and tid != cue.id:
                        self._armed.discard(tid)
                        self._stop_requested.add(tid)
                        self._playlists.pop(tid, None)
            # shows as "running" for the length of its fade, so ↓ can follow it
            self._stop_runs[cue.id] = (time.monotonic(), max(fade, 0.05))

        if delay > 0:
            t = QTimer(self)
            t.setSingleShot(True)
            t.timeout.connect(run)
            t.setProperty("due", time.monotonic() + delay)
            self._pending[cue.id] = t
            t.start(int(delay * 1000))
        else:
            run()
        return True

    def _fire_one(self, cue: Cue, from_pos, delay: float, extra_db: float,
                  restart: bool = True, audition: bool = False) -> bool:
        if not cue.armed and not audition:
            return True                               # disarmed: GO passes over it
        if cue.is_send:                               # a Network / MIDI cue inside a group
            if audition:                              # ▶ Play never sends to the desk or mixer
                self._sent[cue.id] = (time.time(), False, "not sent while auditioning")
                self._refresh_row(cue)
                return True
            return self._fire_send(cue, delay)
        level = cue.level_db + extra_db
        self._cancel_pending(cue.id)
        audition = audition and self.audition_on()
        if audition:
            self._auditioning.add(cue.id)
        else:
            self._auditioning.discard(cue.id)
        if cue.kind == "audio":
            asset = self.media.audio.get(cue.path)
            if asset is None:
                state = self.media.state(cue)
                why = "is still loading" if state == "loading" else \
                    f"can't play: {self.media.errors.get(cue.path, 'file not loaded')}"
                self.flash(f"Cue {cue.number} {why}", error=True)
                return False
            engine, outs = self.engine, parse_output(cue.output)
            if audition:
                a = self.settings.audition
                if a.startswith("device:"):
                    engine, outs = self.aud_engine, ((0, 1) if len(outs) == 2 else (0,))
                else:
                    outs = parse_output(a[len("outs:"):])
                    if max(outs) >= engine.channels:
                        # never fall back to the house speakers for an audition
                        self._auditioning.discard(cue.id)
                        self.flash(f"Audition is set to output {a[len('outs:'):]}, but only "
                                   f"{engine.channels} outputs are open, so it wasn't played. "
                                   "Check File ▸ Settings (Outputs to use / Audition).", error=True)
                        return False
            for other in self._engines():           # a cue plays in one place at a time
                if other is not engine and other.is_playing(cue.id):
                    other.stop_cue(cue.id, 0.03)
            level += self._auto_db(cue)
            vamp = (cue.vamp_from, cue.vamp_to) if cue.has_vamp else None
            ok = engine.play(cue.id, asset, cue.start, cue.end, level,
                             cue.fade_in, cue.fade_out, outs=outs,
                             from_pos=from_pos, delay=delay, restart=restart,
                             shape=cue.fade_shape, vamp=vamp, volume=cue.volume_line())
            if vamp is not None and (from_pos is None or from_pos < cue.vamp_to):
                self._vamp_live.add(cue.id)
            else:
                self._vamp_live.discard(cue.id)
            if not ok:
                self.flash(f"Cue {cue.number}: output {output_label(cue.output)} isn't available "
                           f"on this audio device, so it played on 1+2.", error=True)
            if cue.fade_others and not audition:
                self._fade_others_when_starts(cue, delay)
            return True
        if not self.video.available:
            self.flash("Video is not available: install libmpv (see README).", error=True)
            return False
        if not os.path.isfile(cue.path):
            self.flash(f"Cue {cue.number}: file not found.", error=True)
            return False
        self._configure_video()
        if (not self.settings.video_windowed and self.video.is_windowed(cue.screen)
                and not self._screen_warned):
            self._screen_warned = True
            self.flash(f"Screen {cue.screen + 1} is not connected, so the video plays in a window.",
                       error=True, ms=10000)
        elif (self.settings.video_windowed and not audition and len(QApplication.screens()) > 1
              and not self._screen_warned):
            self._screen_warned = True
            self.flash("Video plays in a window (testing: File ▸ Settings ▸ Video), so the "
                       "Screen picked for the cue isn't used. Untick it for full screen.", ms=12000)

        screen = -1 if audition else cue.screen      # audition: a small preview window

        def start():
            self._pending.pop(cue.id, None)
            self.video.play(cue.id, cue.path, screen, cue.start, cue.end, level,
                            cue.fade_in, cue.fade_out, from_pos=from_pos)
        if delay > 0:
            t = QTimer(self)
            t.setSingleShot(True)
            t.timeout.connect(start)
            t.setProperty("due", time.monotonic() + delay)
            self._pending[cue.id] = t
            t.start(int(delay * 1000))
        else:
            start()
        return True

    def _fade_others_when_starts(self, cue: Cue, delay: float):
        """An audio cue with "Fade out other audio": when it starts (after its delay),
        the audio that was already playing before it was fired fades out and stops.
        Cues fired with it (its group, a ⇊ chain) and cues fired after it are left alone."""
        fired_t = time.monotonic()
        top = self.show_.parent_of(cue.id) or cue

        def run(waited: bool):
            if top.id in self._stop_requested or (waited and not self.engine.is_playing(cue.id)):
                return                                # stopped before it started
            fade = max(0.0, cue.fade_others_time)
            done = set()
            for cid, st in list(self.engine.status().items()):
                if cid == cue.id or st.stopping or st.elapsed < 0 or cid in self._auditioning:
                    continue
                other = self.show_.find(cid)
                if other is None:
                    continue
                other_top = self.show_.parent_of(cid) or other
                if other_top.id == top.id or other_top.id in done:
                    continue
                if self._fired_at.get(other_top.id, 0.0) >= fired_t - 0.05:
                    continue                          # fired with this GO, or after it
                if other_top is other or other_top.is_playlist:
                    done.add(other_top.id)            # stops for good: no ↓, no next track
                    self._stop_requested.add(other_top.id)
                    self._armed.discard(other_top.id)
                    self._playlists.pop(other_top.id, None)
                self.engine.stop_cue(cid, fade)
            # (a song in a plain group fades out; the rest of its group carries on)

        if delay > 0:
            QTimer.singleShot(int(delay * 1000), lambda: run(True))
        else:
            run(False)

    def _cancel_pending(self, cue_id: str | None = None):
        for cid in list(self._pending):
            if cue_id is None or cid == cue_id:
                self.undo_go.note_cancelled(cid, self._pending[cid])
                self._pending.pop(cid).stop()
                self._pending_left.pop(cid, None)

    def route_to_all(self, cue: Cue):
        """'Use for all audio/video cues' in the cue panel."""
        if self._edit_blocked():
            return
        if cue.kind == "audio":
            self.show_.default_output = cue.output
            targets = [c for c in self.show_.media_cues() if c.kind == "audio"]
            for c in targets:
                c.output = cue.output
            what = f"output {output_label(cue.output)}"
        else:
            self.show_.default_screen = cue.screen
            targets = [c for c in self.show_.media_cues() if c.kind == "video"]
            for c in targets:
                c.screen = cue.screen
            what = f"screen {cue.screen + 1}"
        for c in targets:
            self._refresh_row(c)
        kind = "audio" if cue.kind == "audio" else "video"
        self.flash(f"All {len(targets)} {kind} cues now play on {what} (new {kind} cues too).")
        self._changed()

    def stop_cue(self, cue: Cue | None, fade: float = 0.2):
        if cue is None:
            return
        top = self.show_.parent_of(cue.id) or cue
        self._stop_requested.add(top.id)
        self._armed.discard(top.id)                  # stopped by hand: no auto-follow
        self._playlists.pop(top.id, None)            # a playlist stops for good
        if cue.is_control or cue.is_send:
            self._cancel_pending(cue.id)
            self._stop_runs.pop(cue.id, None)
            return
        group = cue if cue.is_group else (top if top.is_playlist else None)
        for c in (group.children if group is not None else [cue]):
            self._cancel_pending(c.id)
            for eng in self._engines():
                eng.stop_cue(c.id, fade)
            self.video.stop(fade, cue_id=c.id)

    # ------------------------------------------------------------ pause

    @property
    def paused(self) -> bool:
        return self._pause_t0 is not None

    def toggle_pause(self):
        if self.paused:
            self.resume_show()
        else:
            self.pause_show()

    def pause_show(self):
        """Pause: everything playing fades out (Settings: Pause fade) and holds its place,
        cues still in their delay wait too. GO still plays the next cue meanwhile."""
        if self.paused:
            return
        st = {cid: v for cid, v in self._statuses().items() if cid not in self._held}
        if not st:
            self.flash("Nothing is playing to pause.")
            return
        fade = self.settings.pause_fade
        now = time.monotonic()
        self._pause_t0 = now
        self._paused_ids = set(st)
        for eng in self._engines():
            eng.pause_all(fade)
        self.video.pause_all(fade)
        self._pending_left = {}
        for cid, t in self._pending.items():          # cues waiting out a delay wait longer
            self._pending_left[cid] = max(0.0, t.property("due") - now)
            t.stop()
        self._update_pause_ui()
        key = GO_KEYS[self.settings.go_key][0].split(" (")[0]
        self.flash(f"Paused. P (or RESUME) carries on from the same spot; {key} still plays "
                   "the next cue; Esc stops everything.", ms=10000)

    def resume_show(self):
        if not self.paused:
            return
        now = time.monotonic()
        held = now - self._pause_t0
        fade = self.settings.pause_fade
        for eng in self._engines():
            eng.resume_all(fade, keep=self._held)    # cues paused on their own stay paused
        self.video.resume_all(fade, keep=self._held)
        ids = self._paused_ids
        for d in (self._group_started, self._fired_at, self._strip_seen):
            for cid in ids & set(d):
                d[cid] += held                        # their clocks stood still
        for cid in ids & set(self._followed):
            if self._followed[cid] > self._pause_t0:
                self._followed[cid] += held
        for cid in ids & set(self._stop_runs):
            t0, length = self._stop_runs[cid]
            self._stop_runs[cid] = (t0 + held, length)
        for gid in ids & set(self._playlists):
            run = self._playlists[gid]
            if run.get("hold", 0.0) > self._pause_t0:
                run["hold"] += held
        for cid, left in self._pending_left.items():
            t = self._pending.get(cid)
            if t is not None:
                t.setProperty("due", now + left)
                t.start(max(0, int(left * 1000)))
        self._clear_pause()
        self.flash(f"Resumed (after {fmt_time(held).split('.')[0]}).")

    def toggle_cue_pause(self, cue: Cue | None):
        """The ⏸ on a NOW PLAYING row: pause this one cue, or carry on with it."""
        if cue is None:
            return
        if self._is_paused(cue.id):
            self.resume_cue(cue)
        else:
            self.pause_cue(cue)

    def pause_cue(self, cue: Cue):
        """Pause one playing audio or video cue: it fades out (Settings: Pause fade)
        and holds its place. Everything else plays on."""
        if not cue.has_media or cue.id in self._held or self._is_paused(cue.id):
            return
        st = self._statuses().get(cue.id)
        if st is None or st[0] < 0:
            return
        fade = self.settings.pause_fade
        if cue.kind == "video":
            if not self.video.pause_cue(cue.id, fade):
                return
        else:
            for eng in self._engines():
                eng.pause_cue(cue.id, fade)
        self._held[cue.id] = time.monotonic()
        self.flash(f"Paused {cue.number} {cue.name}. ▶ on its NOW PLAYING row carries on.")

    def resume_cue(self, cue: Cue):
        """Carry on with one paused cue (paused on its own, or by the big PAUSE)."""
        now = time.monotonic()
        if cue.id in self._held:
            t0 = self._held.pop(cue.id)
        elif self._pause_t0 is not None and cue.id in self._paused_ids:
            t0 = self._pause_t0
            self._paused_ids.discard(cue.id)
        else:
            return
        held = now - t0
        fade = self.settings.pause_fade
        if cue.kind == "video":
            self.video.resume_cue(cue.id, fade)
        else:
            for eng in self._engines():
                eng.resume_cue(cue.id, fade)
        for d in (self._fired_at, self._strip_seen):
            if cue.id in d:
                d[cue.id] += held                      # its clock stood still
        if self._followed.get(cue.id, 0.0) > t0:
            self._followed[cue.id] += held
        if self.paused and not (self._paused_ids & set(self._statuses())):
            self._clear_pause()                        # nothing else was held by the pause

    def _lane_action(self, cid: str, what: str):
        """A button on a NOW PLAYING row (or a click on the row)."""
        cue = self.show_.find(cid)
        if cue is None:
            return
        if what == "pause":
            self.toggle_cue_pause(cue)
        elif what == "fade":
            self.stop_cue(cue, self.settings.fade_go)
            self.flash(f"Fading out {cue.number} {cue.name} ({self.settings.fade_go:.1f} s).")
        elif what == "stop":
            self.stop_cue(cue, self.settings.stop_fade)
        elif what == "stop_now":
            self.stop_cue(cue, 0.0)
        elif what == "select":
            item = self.items.get(cid)
            if item is not None:
                self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)

    def _clear_pause(self):
        self._pause_t0 = None
        self._paused_ids = set()
        self._pending_left = {}
        self._update_pause_ui()

    def _is_paused(self, cid: str) -> bool:
        if cid in self._held:
            return True
        if not self.paused or cid not in self._paused_ids:
            return False
        if cid in self._pending_left:
            return True
        if any(eng.is_paused(cid) for eng in self._engines()) or self.video.is_paused(cid):
            return True
        cue = self.show_.find(cid)
        return bool(cue is not None and (cue.is_group or cue.is_control))

    def _update_pause_ui(self):
        on = self.paused
        self.pause_btn.word.setText("RESUME" if on else "PAUSE")
        self.pause_btn.setAccessibleName("Resume" if on else "Pause")
        self.pause_btn.setToolTip(
            "Paused: P (or this button) carries on from the same spot, fading back in." if on else
            "Pause everything playing (P): a quick fade, then it holds its place. P again carries on.")
        if self.pause_btn.property("paused") != on:
            self.pause_btn.setProperty("paused", on)
            for w in [self.pause_btn, *self.pause_btn.findChildren(QLabel)]:
                w.style().unpolish(w)
                w.style().polish(w)
        self.pause_act.setText("Resume\tP" if on else "Pause\tP")
        self.now_caption.setText("⏸  PAUSED" if on else "▶  NOW PLAYING")

    def stop_all(self):
        now = time.monotonic()
        if now - self.last_esc < 1.0:
            self.panic()
            return
        self.last_esc = now
        fade = self.settings.stop_fade
        began = self.undo_go.begin("STOP", fade)
        try:
            self._stop_everything(fade)
        finally:
            if began:
                self.undo_go.end()
        if self._running:
            self.flash(f"Stopping everything ({fade:.1f} s fade). Press Esc again to stop instantly.")

    def panic(self, undoable: bool = True):
        """Stop everything instantly (Esc twice). After a STOP, UNDO takes back both.
        `undoable` False: a new show is coming, nothing to go back to."""
        began = undoable and self.undo_go.begin("STOP", 0.0, merge=True)
        try:
            self._stop_everything(0.0)
        finally:
            if began:
                self.undo_go.end()
        if not undoable:
            self.undo_go.forget()
        self.last_esc = 0.0
        self.flash("Stopped instantly.")

    # ------------------------------------------------------------ UNDO

    def _go_marker_id(self) -> str | None:
        cur = self.tree.currentItem()
        return cur.data(0, ROLE_ID) if cur is not None else None

    def undo_last_go(self):
        """UNDO (Backspace): take back the last GO, Fade & GO or STOP, for a few seconds."""
        msg = self.undo_go.undo()
        if msg is None:
            self.flash(f"Nothing to undo. UNDO takes back the last GO or STOP for "
                       f"{UNDO_WINDOW:.0f} seconds.")
            return
        self.flash(msg, error="Already sent" in msg, ms=10000 if "Already sent" in msg else 6000)

    def _undo_changed(self):
        """The UNDO button: lit with its countdown while there is something to undo."""
        on = self.undo_go.available()
        if on and not self._undo_timer.isActive():
            self._undo_timer.start()
        btn = self.undo_btn
        if btn.property("live") != on:
            btn.setProperty("live", on)
            for wdg in [btn, *btn.findChildren(QLabel)]:
                wdg.style().unpolish(wdg)
                wdg.style().polish(wdg)
        btn.setEnabled(on)
        self.undo_act.setEnabled(on)
        left = self.undo_go.left()
        btn.set_key(f"⌫  {int(left) + 1} s" if on else "⌫")
        rec = self.undo_go.rec
        btn.setToolTip(f"Undo {rec.what} ({int(left) + 1} s left): Backspace" if on and rec else
                       f"UNDO (Backspace): for {UNDO_WINDOW:.0f} seconds after a GO or STOP, "
                       "take it back: what it started stops, what it stopped carries on "
                       "from where it was, and the GO marker goes back.")

    def _undo_tick(self):
        if self.undo_go.rec is not None and not self.undo_go.available():
            self.undo_go.forget()                     # time's up: let the stopped sound go
        if not self.undo_go.available():
            self._undo_timer.stop()
        self._undo_changed()

    def _stop_everything(self, fade: float):
        """Stop every cue (audio, video, playlists, cues still waiting to start)
        with this fade. Nothing stopped here triggers its ↓ auto-follow."""
        self._stop_requested.update(self._top_running)
        self._armed.clear()
        self._cancel_pending()
        self._stop_runs.clear()
        self._playlists.clear()
        for eng in self._engines():
            eng.stop_all(fade)
        self.video.stop(fade)
        self._held.clear()
        self._clear_pause()

    def _video_closed(self, cue_id: str):
        """A video window was closed by hand: treat it like stopping that cue."""
        cue = self.show_.find(cue_id)
        if cue is None:
            return
        top = self.show_.parent_of(cue_id) or cue
        self._stop_requested.add(top.id)
        self._armed.discard(top.id)
        self._playlists.pop(top.id, None)
        self.flash(f"Video {cue.number} {cue.name} closed from its window.")

    def toggle_black(self):
        """Put a black screen up on every screen this show uses (or take it down)."""
        on = self.black_act.isChecked()
        self._configure_video()
        screens = {c.screen for c in self.show_.media_cues() if c.kind == "video"}
        screens.add(self.show_.default_screen or 0)
        self.video.set_black(on, sorted(screens))

    def _statuses(self) -> dict:
        """cue id -> (elapsed, length, stopping) for everything running or waiting.
        Groups get one entry summing up their cues."""
        st = {}
        for eng in reversed(self._engines()):      # the show engine wins if a cue is in both
            st.update({cid: (v.elapsed, v.length, v.stopping) for cid, v in eng.status().items()})
        st.update(self.video.status())
        now = time.monotonic()
        held = self._paused_ids if self._pause_t0 is not None else set()

        def clock(cid):                                    # paused: time stands still
            return self._pause_t0 if cid in held else now
        for cid, t in self._pending.items():               # video and stop cues still in their delay
            if cid in self._pending_left:
                st[cid] = (-self._pending_left[cid], None, False)
            else:
                st[cid] = (now - t.property("due"), None, False)
        for cid, (t0, length) in list(self._stop_runs.items()):
            if clock(cid) - t0 >= length:
                del self._stop_runs[cid]
            else:
                st[cid] = (clock(cid) - t0, length, False)
        for g in self.show_.cues:
            if not g.is_group:
                continue
            kids = [st[ch.id] for ch in g.children if ch.id in st]
            run = self._playlists.get(g.id)
            if kids or run is not None:
                started = self._group_started.get(g.id, now)
                length = group_length(g, self._duration)
                if g.is_playlist and length is not None:
                    passes = playlist_passes(g)
                    length = None if passes is None else length * passes
                st[g.id] = (clock(g.id) - started, length, bool(kids) and all(k[2] for k in kids))
        return st

    def _status_text(self, el, length, stopping, cue=None) -> str:
        if el < 0:
            return f"◷ Waiting {-el:.1f} s"
        if cue is not None and cue.is_stop:
            return "Stopping…" if length and length > 0.06 else "Stopped"
        if cue is not None and cue.is_fade:
            return f"Fading… {max(0.0, (length or 0) - el):.1f} s" if length and length > 0.06 else "Faded"
        if cue is not None and cue.is_send:
            return "Sent" if self._sent.get(cue.id, (0, True))[1] else "Not sent"
        if cue is not None and cue.kind == "wait":
            return f"◷ Waiting… {max(0.0, (length or 0) - el):.1f} s"
        if cue is not None and cue.kind in ("memo", "start", "devamp"):
            return {"memo": "Memo", "start": "Started", "devamp": "Devamped"}[cue.kind]
        if cue is not None and self._vamping(cue):
            return f"⟲ Vamping {fmt_time(el).split('.')[0]}  (Devamp to play on)"
        rem = f" / −{fmt_time(length - el).split('.')[0]}" if length else ""
        return ("↘ Fading out " if stopping else "▶ Playing ") + fmt_time(el).split(".")[0] + rem

    def _vamping(self, cue: Cue) -> bool:
        """The cue (or a cue in this group) is looping its vamp right now."""
        ids = [c.id for c in cue.children] if cue.is_group else [cue.id]
        return any(cid in self._vamp_live and any(e.is_vamping(cid) for e in self._engines())
                   for cid in ids)

    def devamp(self, target: Cue | None = None):
        """Stop the vamp loop of a cue (a group: its cues; None: every cue): it plays on
        to its end, and its ↓ then follows as usual."""
        if target is None:
            ids = None
        elif target.is_group:
            ids = [c.id for c in target.children]
        else:
            ids = [target.id]
        for eng in self._engines():
            if ids is None:
                eng.devamp(None)
            else:
                for cid in ids:
                    eng.devamp(cid)
        if ids is None:
            self._vamp_live.clear()
        else:
            self._vamp_live.difference_update(ids)

    def _tick(self):
        st = self._statuses()
        self._check_screens()
        self.video_box.refresh()
        if self.paused and not (self._paused_ids & set(st)):
            self._clear_pause()                       # everything it held has stopped
        self._run_playlists(st)
        now_running = set(st)
        lines = []
        for cid in now_running | self._running:
            item = self.items.get(cid)
            cue = self.show_.find(cid)
            if item is None or cue is None:
                continue
            if cid in st:
                el, length, stopping = st[cid]
                aud = cid in self._auditioning
                text = (self._playlist_text(cue, st) if cue.is_playlist else None) or \
                    self._status_text(el, length, stopping, cue)
                paused = self._is_paused(cid)
                if paused:
                    text = "⏸ Paused" + (f" · {text}" if text and not text.startswith("▶") else
                                         text[1:].replace(" Playing", "") if text else "")
                item.setText(C_STATUS, ("🎧 " if aud else "") + text)
                waiting = el < 0
                state = "wait" if (waiting or paused) else "fade" if stopping else "aud" if aud else "play"
                bg, fg = QBrush(theme.col(state + "_bg")), QBrush(theme.col(state + "_fg"))
                bold = self.tree.font()
                bold.setBold(True)
                for c in range(len(COLS)):
                    item.setForeground(c, fg)
                    item.setFont(c, bold)
                    if c == C_PLAYHEAD and cue.color:
                        continue                            # keep the color strip
                    item.setBackground(c, bg)
                if item.parent() is None and not cue.has_media and not cue.is_group:
                    # summary lines for main-list cues the lanes don't show (Stop, Fade, Wait…)
                    if paused:
                        what = "paused"
                    elif waiting:
                        what = f"in {-el:.1f} s"
                    elif stopping:
                        what = "fading"
                    elif length:
                        what = f"{fmt_time(length - el).split('.')[0]} left"
                    else:
                        what = fmt_time(el).split('.')[0]
                    mark = "⏸" if paused else "🎧" if aud else "◷" if waiting else "↘" if stopping else "▶"
                    lines.append(f"{mark} {cue.number}  {cue.name[:40]}  ·  {what}")
            else:
                for c in range(len(COLS)):
                    item.setBackground(c, QBrush())
                    item.setForeground(c, QBrush())
                    item.setData(c, Qt.ItemDataRole.FontRole, None)
                if cue.is_group:
                    self._bold_group(item)                  # its name stays bold after it plays
        stopped = self._running - now_running
        self._running = now_running
        for cid in stopped:
            self._held.pop(cid, None)
        self._vamp_live -= stopped
        for cid in stopped:
            cue = self.show_.find(cid)
            if cue is not None:
                self._refresh_row(cue)
        self._check_finished(st)
        self._auditioning -= stopped                 # after _check_finished: it needs to know
        cd = self.countdown_left()
        if cd is not None:
            if cd[1] <= 0 and not getattr(self, "_countdown_said", False):
                self._countdown_said = True
                self.flash(f"⏱ {cd[0]}: time's up.", ms=10000)
            elif cd[1] > 0:
                self._countdown_said = False
        clock = "" if cd is None else (f"⏱ {cd[0]}  ·  {fmt_time(cd[1]).split('.')[0]} left"
                                       if cd[1] > 0 else f"⏱ {cd[0]}  ·  time's up")
        if clock != self.now_clock.text():
            self.now_clock.setText(clock)
        others = "\n".join(lines[:3]) + (f"\n… and {len(lines) - 3} more" if len(lines) > 3 else "")
        if others != self.running_label.text():
            self.running_label.setText(others)
            self.running_label.setVisible(bool(others))
        self.meter.set_levels(self.engine.peak)
        sel = self._selected()
        self.inspector.wave.set_play_pos(
            st[sel.id][0] if sel and sel.id in st and sel.has_media and st[sel.id][0] >= 0 else None)
        if sel is not None and sel.is_group:
            self.inspector.timeline.set_play_pos(self._group_pos(sel, st))
        self._update_strip(st)
        if self.cart_win is not None and self.cart_win.isVisible():
            sig = tuple(c.id for c in self.show_.cues if c.cart)
            if sig != tuple(self.cart_win.buttons):
                self.cart_win.refresh()
            self.cart_win.update_states(st)
        self._remote_state(st)
        if self._tl_visible():
            g = self.timeline_win.group()
            self.timeline_win.set_play_pos(self._group_pos(g, st) if g is not None else None)
        if self.engine.underruns > 20 and not self.banner.isVisible():
            self._update_banner()
        if self.engine.stalled != self._stall_seen:
            self._stall_seen = not self._stall_seen
            self._update_banner()

    def _now_entries(self, st: dict) -> list[NowEntry]:
        """Every audio and video cue playing (or waiting out its delay), for the
        NOW PLAYING lanes: video by screen, audio oldest first."""
        now = time.monotonic()
        out = []
        for c in self.show_.all_cues():
            if not c.has_media or c.id not in st:
                continue
            el, length, stopping = st[c.id]
            state = ("paused" if self._is_paused(c.id) else "wait" if el < 0 else
                     "fade" if stopping else "vamp" if self._vamping(c) else "play")
            video = c.kind == "video"
            screen = c.screen if c.screen is not None else (self.show_.default_screen or 0)
            out.append(NowEntry(
                id=c.id, kind="video" if video else "audio", number=c.number,
                name=c.name or os.path.basename(c.path or ""), elapsed=el, length=length,
                state=state, where=f"Screen {screen + 1}" if video else "",
                audition=c.id in self._auditioning, pinned=c.pin))
        seen = self._strip_seen
        out.sort(key=lambda e: (e.where, seen.get(e.id, now - e.elapsed)))   # waiting: last
        return out

    def _update_strip(self, st: dict):
        """The NOW PLAYING lanes, and the playing strip: a pinned cue that plays, else
        the earliest cue still playing (show cues before ▶ Play auditions)."""
        now = time.monotonic()
        for cid in [c for c in self._strip_seen if c not in st]:
            del self._strip_seen[cid]
        playing = []
        for c in self.show_.all_cues():
            if not c.has_media or c.id not in st or st[c.id][0] < 0:
                continue
            self._strip_seen.setdefault(c.id, now - st[c.id][0])
            playing.append(c)
        entries = self._now_entries(st)
        if not playing:
            self.playing_strip.clear()
            self.now_lanes.update_entries(entries, None)
            return
        c = min(playing, key=lambda x: (not x.pin, x.id in self._auditioning, self._strip_seen[x.id]))
        self.now_lanes.update_entries(entries, next((e for e in entries if e.id == c.id), None))
        dur = self.media.duration(c)
        peaks, norm = None, False
        if c.kind == "audio":
            a = self.media.audio.get(c.path)
            peaks = a.peaks if a else None
        else:
            vis = self.media.visuals.get(c.path)
            peaks, norm = (vis.peaks if vis else None), True
        self.playing_strip.show_cue(c.id, f"{c.number}  {c.name}".strip(), peaks, dur, c.start,
                                    c.effective_end(dur), c.marker_times(), norm, c.pin)
        el, length, stopping = st[c.id]
        self.playing_strip.set_progress(el, length, stopping, len(playing) - 1, self._vamping(c))

    FOLLOW_LOOKAHEAD = 0.35     # seconds: schedule ↓ this early so the next cue starts on time

    def _check_finished(self, st: dict):
        """Watch main-list cues end: run ↓ auto-follows, and stand by on the next cue."""
        # ↓: shortly before a GO-started cue ends, start the next one exactly at its
        # end (+ wait). The audio engine times the start to the sample.
        now = time.monotonic()
        for c in self.show_.cues:
            if (c.then != "follow" or c.id not in st or c.id not in self._armed
                    or self._followed.get(c.id, 0.0) > now or c.id in self._stop_requested
                    or self._waits_at_end(c)              # those act once the cue has ended
                    or self._is_paused(c.id)):            # paused: its end isn't coming
                continue
            el, length, stopping = st[c.id]
            if stopping or length is None or self._vamping(c):   # vamping: its end isn't coming
                continue
            remaining = length - el
            if remaining <= self.FOLLOW_LOOKAHEAD:
                self._follow(c, max(0.0, remaining) + c.then_wait)
                # this run is done with ↓ (set after _follow: a cue looping onto itself
                # must not be followed again while its old run plays out)
                self._followed[c.id] = max(self._followed.get(c.id, 0.0),
                                           now + max(0.0, remaining) + 0.1)

        now_top = {c.id: st[c.id][2] for c in self.show_.cues if c.id in st}
        old_top = self._top_running
        ended = [cid for cid, was_stopping in old_top.items()
                 if cid not in now_top and not was_stopping and cid not in self._stop_requested
                 and cid not in self._auditioning]            # auditions never move GO
        gone = set(old_top) - set(now_top)            # runs that are over (ended or stopped)
        self._top_running = now_top
        self._stop_requested &= set(now_top)          # forget stops of cues that are over
        jumped = False
        for cid in ended:                             # ended with no known length: follow now
            c = self.show_.find(cid)
            if (c is not None and c.then == "follow" and cid in self._armed
                    and self._followed.get(cid, 0.0) <= now):
                jumped = jumped or self._waits_at_end(c)
                self._follow(c, c.then_wait)
                self._followed[cid] = max(self._followed.get(cid, 0.0), now + 0.1)
        for cid in gone:
            self._armed.discard(cid)
            self._followed.pop(cid, None)
            self._auto_fired.discard(cid)
            self._auditioning.discard(cid)

        if not ended or jumped or not self.settings.advance_on_end or self._typing() \
                or self._go_stays():
            return
        if self.inspector.wave._drag or self.inspector.timeline._drag is not None:
            return
        item = self._standby_item()
        if item is not None and item.data(0, ROLE_ID) in ended:
            self._advance_from(item)
            # skip cues that ↓ or ⇊ already started
            for _ in range(len(self.show_.cues)):
                nxt = self._standby_item()
                if nxt is None or nxt.data(0, ROLE_ID) not in self._auto_fired \
                        or nxt.data(0, ROLE_ID) not in now_top:
                    break
                self._advance_from(nxt)

    # ------------------------------------------------------------ show files

    def _confirm_discard(self) -> bool:
        """Before replacing an unsaved show. False = user cancelled."""
        if self.show_.file is not None or not self.show_.cues:
            return True
        r = QMessageBox.question(
            self, "Save show?", "This show has never been saved. Save it first?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
            QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Cancel:
            return False
        if r == QMessageBox.StandardButton.Save:
            return self.save_as()
        untitled_autosave().unlink(missing_ok=True)
        return True

    def new_show(self):
        if not self._confirm_discard():
            return
        self.panic(undoable=False)
        self.show_ = Show()
        self._suggested_name = None
        self._forget_unused_media(self.show_)
        self._populate()
        self._update_title()
        self._reset_history()

    def open_show(self, file: str | None = None) -> bool:
        if file is None:
            if not self._confirm_discard():
                return False
            start = self.settings.last_show or str(Path.home())
            file, _ = QFileDialog.getOpenFileName(self, "Open show", str(Path(start).parent),
                                                  f"Open Cue shows (*{SHOW_EXT})")
            if not file:
                return False
        try:
            show = Show.read(file)
        except Exception as exc:                    # noqa: BLE001
            QMessageBox.warning(self, "Open show", f"Could not open {file}:\n{exc}")
            return False
        self.panic(undoable=False)
        self.show_ = show
        self._suggested_name = None
        self._forget_unused_media(show)
        self._populate()
        self.settings.last_show = show.file
        self._update_title()
        self._reset_history()
        missing = [c for c in show.media_cues() if not os.path.isfile(c.path)]
        if missing:
            self.flash(f"{len(missing)} media file(s) are missing (shown in red).", error=True, ms=10000)
        else:
            self.flash(f"Opened {show.name}.")
        return True

    def import_qlab(self, path: str | None = None, media_dirs: list | None = None,
                    list_index: int | None = None, quiet: bool = False) -> bool:
        """File ▸ Import QLab Workspace: turn a .qlab4/.qlab5 file into a new show."""
        from PySide6.QtWidgets import QInputDialog
        from opencue.qlab import QLabError, convert, read_workspace
        if not quiet and not self._confirm_discard():
            return False
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self, "Import a QLab workspace", str(Path.home()),
                "QLab workspaces (*.qlab3 *.qlab4 *.qlab5 *.qlab5backup);;All files (*)")
            if not path:
                return False
        try:
            ws = read_workspace(path)
        except (QLabError, OSError) as exc:
            QMessageBox.warning(self, "Import QLab workspace", str(exc))
            return False
        if list_index is None:
            list_index = 0
            if len(ws.lists) > 1 and not quiet:
                names = [f"{n}  ({len(c)} cues)" for n, c in ws.lists]
                choice, ok = QInputDialog.getItem(self, "Import QLab workspace",
                                                  "This workspace has several cue lists. Import which one?",
                                                  names, 0, False)
                if not ok:
                    return False
                list_index = names.index(choice)
        dirs = list(media_dirs or [])
        result = convert(ws, list_index, dirs)
        if result.missing and not quiet:
            n_media = sum(1 for _ in result.show.media_cues())
            r = QMessageBox.question(
                self, "Find the media",
                f"{len(result.missing)} of the {n_media} sound/video files weren't found next to the "
                "workspace.\n\nChoose the folder that holds them? Open Cue Player looks for each "
                "file by name, in that folder and its subfolders.")
            if r == QMessageBox.StandardButton.Yes:
                folder = QFileDialog.getExistingDirectory(self, "Folder with the show's media",
                                                          str(Path(path).parent))
                if folder:
                    result = convert(ws, list_index, dirs + [folder])
        self.panic(undoable=False)
        self.show_ = result.show
        self._suggested_name = ws.name
        self._forget_unused_media(result.show)
        self._populate()
        self._update_title()
        self._changed()
        self._reset_history()
        summary = (f"Imported {result.imported} cues from “{ws.name}” (QLab {ws.version}).")
        if not quiet:
            box = QMessageBox(self)
            box.setWindowTitle("Import QLab workspace")
            box.setIcon(QMessageBox.Icon.Information)
            box.setText(summary)
            info = []
            if result.missing:
                info.append(f"{len(result.missing)} file(s) still not found (shown in red): "
                            "use File ▸ Find Missing Media, or Replace file on each cue.")
            info.append("Use File ▸ Save As to make a show folder: it copies the media into it.")
            box.setInformativeText("\n\n".join(info))
            details = result.report + [f"Missing file: {m}" for m in result.missing]
            if details:
                box.setDetailedText("\n".join(details))
            box.exec()
        else:
            self.flash(summary)
        self.last_import = result
        return True

    def export_cue_sheet(self, path: str | None = None) -> bool:
        """File ▸ Export Cue Sheet: the cue list as a printable page (.html, open it in a
        browser and print or save as PDF) or a spreadsheet (.csv)."""
        from opencue import cuesheet
        if path is None:
            start = str((self.show_.folder or Path.home()) / f"{self.show_.name} cue sheet.html")
            path, _f = QFileDialog.getSaveFileName(
                self, "Export cue sheet", start,
                "Printable page (*.html);;Spreadsheet (*.csv)")
            if not path:
                return False
        rows = cuesheet.rows(self.show_, self._duration,
                             lambda c: self._send_preview(c)[0] or self._send_preview(c)[1])
        if Path(path).suffix.lower() not in (".html", ".htm", ".csv"):
            path += ".html"
        text = (cuesheet.to_csv(rows) if path.lower().endswith(".csv")
                else cuesheet.to_html(rows, self.show_.name))
        try:
            Path(path).write_text(text, encoding="utf-8-sig" if path.lower().endswith(".csv")
                                  else "utf-8")
        except OSError as e:
            self.flash(f"Couldn't write the cue sheet: {e.strerror or e}", error=True)
            return False
        self.flash(f"Cue sheet saved: {path}" + ("  (open it in a web browser to print it)"
                                                 if not path.lower().endswith(".csv") else ""),
                   ms=8000)
        return True

    def find_missing_media(self, folder: str | None = None) -> int:
        """Point at a folder; every cue whose file is missing is looked up there by name."""
        if self._edit_blocked():
            return 0
        from opencue.qlab import MediaFinder
        missing = [c for c in self.show_.media_cues() if not os.path.isfile(c.path)]
        if not missing:
            if folder is None:
                QMessageBox.information(self, "Find missing media", "No files are missing.")
            return 0
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self, "Folder with the missing media", str(Path.home()))
            if not folder:
                return 0
        finder = MediaFinder(Path(folder), [])
        fixed = 0
        for c in missing:
            found = finder.find([c.path])
            if found:
                c.path = self.show_.import_media(found)
                self.media.request(c, force=True)
                self._refresh_with_group(c)
                fixed += 1
        self.inspector.set_cue(self._selected())
        self.flash(f"Found {fixed} of {len(missing)} missing file(s).", error=fixed < len(missing))
        if fixed:
            self._changed()
        return fixed

    def restore_untitled(self) -> bool:
        f = untitled_autosave()
        if not f.exists():
            return False
        try:
            show = Show.read(str(f))
        except Exception:                           # noqa: BLE001
            return False
        if not show.cues:
            return False
        r = QMessageBox.question(self, "Restore show?",
                                 f"An unsaved show with {len(show.cues)} cue(s) was found from last time. Restore it?")
        if r != QMessageBox.StandardButton.Yes:
            f.unlink(missing_ok=True)
            return False
        show.file = None
        self.show_ = show
        self._populate()
        self._update_title()
        self._reset_history()
        return True

    def save(self) -> bool:
        if self.show_.file is None:
            return self.save_as()
        try:
            self.show_.write()
        except OSError as exc:
            QMessageBox.warning(self, "Save", f"Could not save:\n{exc}")
            return False
        self.flash(f"Saved {self.show_.file}")
        return True

    def save_as(self) -> bool:
        base = Path(self.settings.last_show).parent.parent if self.settings.last_show else \
            Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)) / "Shows"
        chosen, _ = QFileDialog.getSaveFileName(
            self, "Save show as (a folder with this name will be created)",
            str(base / (getattr(self, "_suggested_name", None) if self.show_.file is None
                        and getattr(self, "_suggested_name", None) else
                        self.show_.name.replace("Untitled show", "My Show"))),
            f"Open Cue show (*{SHOW_EXT})")
        if not chosen:
            return False
        file = make_show_file(chosen)
        if Path(file).exists() and file != self.show_.file:
            if QMessageBox.question(self, "Replace?", f"{file} already exists. Replace it?") \
                    != QMessageBox.StandardButton.Yes:
                return False
        self._commit_undo()
        old_file = self.show_.file
        self.show_.file = file
        errors = []
        moved = {}
        for cue in self.show_.media_cues():
            if os.path.isfile(cue.path):
                try:
                    new_path = self.show_.import_media(cue.path)
                except OSError as exc:
                    errors.append(f"{Path(cue.path).name}: {exc}")
                    continue
                if new_path != cue.path:
                    moved[cue.path] = new_path
                    cue.path = new_path
                    self.media.request(cue)
        self.history.remap_paths(moved)      # undo keeps pointing at the show's own copies
        try:
            self.show_.write()
        except OSError as exc:
            self.show_.file = old_file
            QMessageBox.warning(self, "Save", f"Could not save:\n{exc}")
            return False
        if old_file is None:
            untitled_autosave().unlink(missing_ok=True)
        self.settings.last_show = file
        self._update_title()
        self.inspector.set_cue(self._selected())
        if errors:
            QMessageBox.warning(self, "Save", "Some media could not be copied:\n" + "\n".join(errors[:10]))
        self.flash(f"Saved to {Path(file).parent} (media copied into its media folder)")
        return True

    def autosave(self):
        try:
            if self.show_.file:
                self.show_.write()
            elif self.show_.cues:
                self.show_.write(str(untitled_autosave()), relative=False)
            else:
                return
            self.statusBar().showMessage(f"Autosaved {time.strftime('%H:%M:%S')}", 3000)
        except OSError as exc:
            self.flash(f"Autosave failed: {exc}", error=True)

    # ------------------------------------------------------------ dialogs

    def open_settings(self):
        if self._edit_blocked():
            return
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        audio_changed, rate_changed = dlg.apply()
        self.media.cache_limit = self.settings.cache_limit_gb * 1000 ** 3
        if audio_changed:
            self.undo_go.forget()
            self._stop_requested.update(self._top_running)
            self.engine.stop()
            self.engine = self._make_engine()
            if rate_changed:
                self.media.set_rate(self.settings.rate)
                for cue in self.show_.media_cues():
                    self.media.request(cue)
                    self._refresh_with_group(cue)
            self._stall_seen = False
            self._update_banner()
            self.flash(f"Audio output: {self.engine.device_name}", error=bool(self.engine.error))
        if audio_changed or dlg.audition_changed:
            self._setup_audition()          # the show output keeps playing if only this changed
            self._configure_video_audio()
        if dlg.control_changed or (self.settings.midi_in and self.midi_in is None) or \
                (self.settings.osc_in and self.osc_server is None):
            self._setup_control()
        self._screen_warned = False
        self._apply_go_key()
        if dlg.look_changed:
            self.set_look()
        self.inspector.set_cue(self._selected())

    def show_shortcuts(self):
        QMessageBox.information(self, "Keyboard shortcuts", (
            f"{GO_KEYS[self.settings.go_key][0].split(' (')[0]} — GO (fire the cue at the ▶ marker; "
            "press again for the next one)\n"
            f"Shift+{GO_KEYS[self.settings.go_key][0].split(' (')[0]} — Fade & GO: what's playing fades out "
            f"({self.settings.fade_go:.1f} s, set in Settings) while the next cue starts\n"
            "Esc — Stop all, with a fade\n"
            f"P — Pause everything playing ({self.settings.pause_fade:.1f} s fade, set in Settings); "
            "P again resumes\n"
            "Esc twice — Stop all instantly\n"
            f"Backspace — UNDO the last GO, Fade & GO or STOP (for {UNDO_WINDOW:.0f} s after it)\n"
            "Up / Down — choose what GO fires next\n"
            "Ctrl+P — play the selected cue without moving\n"
            "Ctrl+I — add files (or drag them into the list)\n"
            "Ctrl+Up / Ctrl+Down — move the selected cue\n"
            "Ctrl+wheel — zoom a waveform or a group's timeline    "
            "Shift+wheel — slide it left or right\n"
            "Ctrl+G — group the selected cues    Ctrl+Shift+G — ungroup\n"
            "Delete — delete the selected cue\n"
            "Ctrl+C / Ctrl+V — copy the selected cue(s), paste after the selected cue    "
            "Ctrl+D — duplicate\n"
            "Ctrl+S — save    Ctrl+O — open    Ctrl+N — new show\n\n"
            "Ctrl+Z — undo an edit    Ctrl+Shift+Z or Ctrl+Y — redo\n"
            "Ctrl+T — add a Stop cue (fades out what's playing)\n"
            "Ctrl+B — black screen on the video screens, on/off\n"
            "Ctrl+Shift+F — add a Fade cue (changes a playing cue's level)\n"
            "Ctrl+Shift+P — new playlist (its cues play one after another)\n"
            "Ctrl+Shift+N — add a Network cue (Eos, X32, Wing, any OSC)\n"
            "Ctrl+Shift+M — add a MIDI cue\n"
            "A cue's own hotkey (set in its panel) fires that cue\n"
            "Ctrl+K — Check Show (missing files, bad cue numbers…)\n"
            "Ctrl+L — Show Mode: lock editing for the show, on/off\n"
            "Ctrl+Shift+T — Timeline window: a group's cues side by side, big\n"
            "Ctrl+Shift+K — Cart: a pad of buttons for the cues ticked “In cart”\n"
            "Ctrl+Shift+L — Load to time: the next GO starts the standby cue partway in\n"
            "Ctrl+= / Ctrl+- — bigger / smaller text (View ▸ Look: Dark, Booth, High contrast, themes)\n"
            "M — add a marker to the selected cue (at the playhead while it plays,\n"
            "      otherwise at the green point)\n\n"
            "The GO key and Esc also work when a video window has focus.\n"
            "Change the GO key in File ▸ Settings.\n\n"
            "Then (the icon after a cue's name, click it to change):\n"
            "  ● just this cue   ↓ when it ends, start the next   ⇊ start the next together\n\n"
            "In the waveform:\n"
            "  click — set the green listening point (▶ Play starts there;\n"
            "          if the cue is playing, it jumps there)\n"
            "  double-click — play from that point\n"
            "  drag the yellow markers — trim start and end\n"
            "  drag the white squares — set the fades\n"
            "  pink lines are your markers: click one to listen from it, drag it to move it,\n"
            "  double-click it to name it; right-click to add or delete markers\n"
            "  audio: double-click the white line to add a volume point; drag a point up / down\n"
            "  for its level, left / right to move it (Shift: fine); double-click it to type a\n"
            "  level; right-click to add or delete points, or a region (4 points)\n"
            "  drag the line between two points — move both up / down together (a region)"))

    def about(self):
        QMessageBox.about(self, APP_NAME, (
            f"<b>{APP_NAME}</b> {__version__} — prototype<br><br>"
            "A simple, free cue player for theater, cabaret and schools.<br>"
            f"Audio output: {self.engine.device_name or 'default'} at {self.engine.rate} Hz<br>"
            f"Video: {'libmpv available' if self.video.available else 'not available (install libmpv)'}<br><br>"
            f"Python {sys.version.split()[0]}<br>"
            f"Start-up: {getattr(self, 'startup_report', '')}"))

    def check_updates(self):
        if self.updates is None:
            self.updates = UpdateChecker(self)
            self.updates.found.connect(self._update_answer)
            self.updates.failed.connect(self._update_failed)
        if self.updates.check():
            self.flash("Checking for updates…", ms=15000)

    def _show_going_on(self) -> bool:
        """No window may open now: it would take the GO key and Esc."""
        return bool(self.show_mode or self._running or self._pending
                    or QApplication.activeModalWidget() is not None)

    def _update_answer(self, latest: str):
        newer = is_newer(latest, __version__)
        title = f"Version {latest} is available." if newer else "No newer version."
        if self._show_going_on():
            self.flash(f"{title} You have {__version__}.", ms=15000)
            return
        self.flash(title)
        box = QMessageBox(QMessageBox.Icon.Information, "Check for Updates", title, parent=self)
        text = f"You have {__version__}. The newest release is {latest}."
        page = None
        if newer:
            text += f"\n\n{how_to_update()}"
            page = box.addButton("Open Releases Page", QMessageBox.ButtonRole.ActionRole)
        box.setInformativeText(text)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Close))
        box.exec()
        if page is not None and box.clickedButton() is page:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl(RELEASES_PAGE))

    def _update_failed(self, why: str):
        self.flash(f"Could not check for updates. {why}", error=True, ms=15000)

    # ------------------------------------------------------------ closing

    def closeEvent(self, e):
        if self._running:
            if QMessageBox.question(self, "Quit", "Cues are playing. Quit anyway?") \
                    != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
        if not self._confirm_discard():
            e.ignore()
            return
        if self.show_.file:
            try:
                self.show_.write()
            except OSError:
                pass
        if self.timeline_win is not None:
            self.timeline_win.close()
        self.ui_timer.stop()
        self._close_control()
        self.engine.stop()
        if self.aud_engine is not None:
            self.aud_engine.stop()
        self.video.close()
        self.media.shutdown()
        e.accept()


def media_mod_exts():
    from opencue.model import AUDIO_EXTS, VIDEO_EXTS
    return AUDIO_EXTS | VIDEO_EXTS


# ======================================================================
# Keys: Space and Esc work everywhere except while typing in a field
# ======================================================================

class KeyFilter(QObject):
    TYPING = TEXT_INPUTS

    def __init__(self, window: MainWindow):
        super().__init__(window)
        self.w = window

    def eventFilter(self, obj, ev):
        if ev.type() != QEvent.Type.KeyPress:
            return False
        key = ev.key()
        go_keys = GO_KEYS[self.w.settings.go_key][1]
        if key == Qt.Key.Key_P and key not in go_keys and not (
                ev.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):
            if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None \
                    or not self.w.keys_here() or isinstance(QApplication.focusWidget(), self.TYPING) \
                    or isinstance(QApplication.focusWidget(), QKeySequenceEdit):
                return False
            if not ev.isAutoRepeat():
                self.w.toggle_pause()
            return True
        if key == Qt.Key.Key_Backspace and key not in go_keys and not (
                ev.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):
            if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None \
                    or not self.w.keys_here() or isinstance(QApplication.focusWidget(), self.TYPING) \
                    or isinstance(QApplication.focusWidget(), QKeySequenceEdit):
                return False                   # Backspace in a field deletes text
            if not ev.isAutoRepeat():
                self.w.undo_last_go()          # UNDO: take back the last GO / STOP
            return True
        if key not in go_keys and key != Qt.Key.Key_Escape:
            return self._hotkey(ev)
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            return False                       # dialogs and menus keep their keys
        if not self.w.keys_here():
            return False
        if ev.isAutoRepeat():
            return True                        # holding the key never fires twice
        if key in go_keys:
            mods = ev.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            shift = mods == Qt.KeyboardModifier.ShiftModifier
            if mods != Qt.KeyboardModifier.NoModifier and not shift:
                return False
            if isinstance(QApplication.focusWidget(), self.TYPING):
                return False                   # typing a cue name
            if shift:
                self.w.fade_go()               # Shift+GO: fade out what plays, then GO
            else:
                self.w.go()
            return True
        fw = QApplication.focusWidget()
        if isinstance(fw, JumpField):
            fw.clear()                         # Esc in "go to cue": just cancel the jump
            self.w.tree.setFocus()
            return True
        if isinstance(fw, self.TYPING):
            self.w.tree.setFocus()             # Esc in a field: leave the field and stop
        self.w.stop_all()
        return True

    def _hotkey(self, ev) -> bool:
        """A cue's own hotkey fires it (not while typing, in a dialog or a menu)."""
        if not self.w._hotkeys or ev.key() in RESERVED_KEYS:
            return False
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            return False
        if not self.w.keys_here():
            return False
        fw = QApplication.focusWidget()
        if isinstance(fw, self.TYPING) or isinstance(fw, QKeySequenceEdit) or \
                (fw is not None and isinstance(fw.parent(), QKeySequenceEdit)):
            return False
        cid = self.w._hotkeys.get(hotkey_text(ev.keyCombination()))
        cue = self.w.show_.find(cid) if cid else None
        if cue is None:
            return False
        if not ev.isAutoRepeat():
            self.w.trigger_cue(cue, f"Hotkey {cue.hotkey}")
        return True
