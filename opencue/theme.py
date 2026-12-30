"""Looks: every color the app uses, for each built-in look, in one place.

Three looks with every color picked by hand (File ▸ Settings, or View ▸ Look):
  Dark            today's look, tidied: playing is blue, fading orange, standby amber
  Booth           nothing bright, so the operator's eyes stay used to the dark
  High contrast   black and white, thick borders, Atkinson Hyperlegible

and the color themes (Dracula, Nord, GitHub Light…), which are eleven colors each:
palettes.py works out the rest.

Widgets ask for a color by its role (`col("dim")`, `hx("error")`) when they
paint, so switching looks only needs a repaint. Text size scales the whole app.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette

from opencue.palettes import PALETTES, roles

BUILT_IN = {"dark": "Dark", "booth": "Booth", "contrast": "High contrast"}
LOOKS = {**BUILT_IN, **{key: p.label for key, p in PALETTES.items()}}
TEXT_SIZES = (100, 125, 150, 175, 200)
FONT_DIR = Path(__file__).resolve().parent / "fonts"

# role -> color.  "#rrggbb", or "#rrggbb/alpha" (alpha 0-255) for see-through paint.
_DARK = dict(
    window="#15171c", panel="#1c1f26", base="#181a20", alt="#1b1e25", field="#252932",
    button="#262a33", button_hover="#2e333d", border="#2e333d", grid="#23272f",
    scroll="#3a4250", text="#e8ebf1", dim="#9aa3b2", faint="#8a93a3", disabled="#5d6472",
    group_bg="#232a36", group_line="#8fa3bf",
    accent="#3a74bd", accent_text="#ffffff",
    error="#ff8a80", warn="#ffb74d", ok="#7ee08a", error_cell_bg="", error_cell_fg="",
    play_bg="#1b4f86", play_fg="#ffffff", fade_bg="#f0a04b", fade_fg="#1a1206",
    sb_bg="#3a3416", sb_fg="#fff3c4", wait_bg="#2a3240", wait_fg="#e8ebf1",
    aud_bg="#3b2a55", aud_fg="#f0e6ff",
    go_bg="#1f7a3e", go_fg="#ffffff", go_line="", stop_bg="#b3261e", stop_fg="#ffffff", stop_line="",
    pause_bg="#2f3540", pause_fg="#ffffff", pause_line="#4a5262", resume_bg="#f0a04b", resume_fg="#1a1206",
    undo_bg="#1f232b", undo_fg="#5d6472", undo_line="#2e333d", undo_on_bg="#6d4fc2", undo_on_fg="#ffffff",
    banner_bg="#7f1d1d", banner_fg="#ffffff", chip_bg="#c2410c", chip_fg="#ffffff",
    badge_err="#b71c1c", badge_warn="#8a6d00", badge_fg="#ffffff",
    now_bg="#132a45", now_line="#4c8fd6", now_text="#ffffff", now_cap="#8cc8ff", now_num="#b9d3ee",
    now_track="#0c1b2c", now_fading="#f0a04b", now_play="#ff6b6b", now_video="#c3a8ff",
    sbx_bg="#2e2a14", sbx_text="#fff6d6", sbx_cap="#f5c542", sbx_hint="#d8cfa8",
    wave="#5aa9e6", wave_off="#3a4250", wave_peak="#3d78b8", wave_core="#8cc8ff",
    trim="#f5c542", fade_line="#ffffff",
    playhead="#ff4d4d", marker="#f07ad8", marker_text="#1a0f18",
    film_bg="#0b0c0f",
    tl_lane="#1c1f26", tl_line="#ffffff", tl_audio="#2f6fb3", tl_video="#7b5fb3",
    tl_event="#e0a33a", tl_sel="#f5c542", tl_bar_text="#ffffff", tl_wave="#d6eaff/150", tl_marker_text="#ffc2ef",
    m_track="#262a33", m_ok="#3fb067", m_hot="#f5c542", m_clip="#e53935",
    icon="#d7dce4", icon_stop="#ef5350", then_none="#43a047",
    then_cont="#5aa9e6", flag_on="#ffb74d", flag_bg="#4a3a1a",
)

_BOOTH = dict(
    window="#0a0806", panel="#110d0a", base="#0d0a08", alt="#0f0c09", field="#1a1410",
    button="#1a1410", button_hover="#2a2018", border="#2a2018", grid="#1a1410",
    scroll="#3a2a1a", text="#d9a066", dim="#a07a52", faint="#9c774f", disabled="#6e5232",
    group_bg="#1b130c", group_line="#8a6038",
    accent="#a07a52", accent_text="#0a0806",
    error="#ff8a70", warn="#e8964f", ok="#8fd69c", error_cell_bg="", error_cell_fg="",
    play_bg="#3d2a12", play_fg="#ffc37a", fade_bg="#1a0f07", fade_fg="#e8964f",
    sb_bg="#2a2016", sb_fg="#ffe0b8", wait_bg="#1a1410", wait_fg="#c49a6c",
    aud_bg="#2a1418", aud_fg="#e8a0a0",
    go_bg="#14291a", go_fg="#8fd69c", go_line="#3f8a4f", stop_bg="#2e1010", stop_fg="#ff9a8a",
    stop_line="#a3352b",
    pause_bg="#1a1410", pause_fg="#d9a066", pause_line="#6b4a26", resume_bg="#3d2a12", resume_fg="#ffc37a",
    undo_bg="#120e0b", undo_fg="#4a3a2a", undo_line="#3a2a1a", undo_on_bg="#2e1f40", undo_on_fg="#cdb0f2",
    banner_bg="#2e1010", banner_fg="#ff9a8a", chip_bg="#3d2a12", chip_fg="#ffc37a",
    badge_err="#5a1a14", badge_warn="#3d2a12", badge_fg="#ffc37a",
    now_bg="#17110b", now_line="#6b4a26", now_text="#ffc37a", now_cap="#ffc37a", now_num="#a07a52",
    now_track="#0d0a08", now_fading="#e8964f", now_play="#ff8a70", now_video="#d98ab8",
    sbx_bg="#2a1f10", sbx_text="#ffe0b8", sbx_cap="#ffe0b8", sbx_hint="#c49a6c",
    wave="#a8743c", wave_off="#2a2018", wave_peak="#6b4a26", wave_core="#a8743c",
    trim="#d9a066", fade_line="#d9a066",
    playhead="#ff8a70", marker="#d98ab8", marker_text="#0a0806",
    film_bg="#060504",
    tl_lane="#110d0a", tl_line="#d9a066", tl_audio="#4a3418", tl_video="#3a2430",
    tl_event="#a8743c", tl_sel="#ffc37a", tl_bar_text="#ffc37a", tl_wave="#ffc37a/90", tl_marker_text="#e8a8d0",
    m_track="#1a1410", m_ok="#7a5a2e", m_hot="#c49a6c", m_clip="#c0503a",
    icon="#d9a066", icon_stop="#ff8a70", then_none="#6f9a6f",
    then_cont="#8fa3b8", flag_on="#ffc37a", flag_bg="#3d2a12",
)

_CONTRAST = dict(
    window="#000000", panel="#000000", base="#000000", alt="#121212", field="#000000",
    button="#000000", button_hover="#333333", border="#ffffff", grid="#5c5c5c",
    scroll="#cfcfcf", text="#ffffff", dim="#cfcfcf", faint="#a6a6a6", disabled="#8f8f8f",
    group_bg="#262626", group_line="#ffffff",
    accent="#ffd400", accent_text="#000000",
    error="#ff7070", warn="#ffb000", ok="#3ddc84", error_cell_bg="#b00020", error_cell_fg="#ffffff",
    play_bg="#00e5ff", play_fg="#000000", fade_bg="#ff9e1b", fade_fg="#000000",
    sb_bg="#ffd400", sb_fg="#000000", wait_bg="#333333", wait_fg="#ffffff",
    aud_bg="#c58aff", aud_fg="#000000",
    go_bg="#3ddc84", go_fg="#000000", go_line="", stop_bg="#ff5c5c", stop_fg="#000000", stop_line="",
    pause_bg="#000000", pause_fg="#ffffff", pause_line="#ffffff", resume_bg="#ff9e1b", resume_fg="#000000",
    undo_bg="#000000", undo_fg="#7a7a7a", undo_line="#7a7a7a", undo_on_bg="#b388ff", undo_on_fg="#000000",
    banner_bg="#b00020", banner_fg="#ffffff", chip_bg="#ff9e1b", chip_fg="#000000",
    badge_err="#ff5c5c", badge_warn="#ffd400", badge_fg="#000000",
    now_bg="#00e5ff", now_line="#00e5ff", now_text="#000000", now_cap="#000000", now_num="#000000",
    now_track="#00a6b8", now_fading="#000000", now_play="#ffffff", now_video="#000000",
    sbx_bg="#ffd400", sbx_text="#000000", sbx_cap="#000000", sbx_hint="#000000",
    wave="#ffffff", wave_off="#5c5c5c", wave_peak="#8f8f8f", wave_core="#ffffff",
    trim="#ffd400", fade_line="#ffd400",
    playhead="#ff5c5c", marker="#ff7ad9", marker_text="#000000",
    film_bg="#000000",
    tl_lane="#141414", tl_line="#ffd400", tl_audio="#00e5ff", tl_video="#c58aff",
    tl_event="#ffd400", tl_sel="#ffffff", tl_bar_text="#000000", tl_wave="#000000/150", tl_marker_text="#000000",
    m_track="#333333", m_ok="#3ddc84", m_hot="#ffd400", m_clip="#ff5c5c",
    icon="#ffffff", icon_stop="#ff5c5c", then_none="#3ddc84",
    then_cont="#00e5ff", flag_on="#000000", flag_bg="#ffd400",
)

THEMES = {"dark": _DARK, "booth": _BOOTH, "contrast": _CONTRAST,
          **{key: roles(p) for key, p in PALETTES.items()}}
# line widths (px): ordinary borders, the NOW PLAYING / STANDBY boxes
_LINES = {"contrast": (2, 3)}
_LINE = (1, 2)

_state = {"name": "dark", "scale": 100, "version": 0, "base_pt": None, "base_family": None,
          "fonts": None, "mono": None}
_qcolors: dict[str, QColor] = {}


def current() -> str:
    return _state["name"]


def scale() -> int:
    return _state["scale"]


def version() -> int:
    """Changes every time the look or the text size changes (for picture caches)."""
    return _state["version"]


def name_of(look: str) -> str:
    return LOOKS.get(look, look)


def groups() -> list[tuple[str, list[str]]]:
    """Every look, as the menus list them: (heading, looks)."""
    return [("Looks", list(BUILT_IN)),
            ("Dark themes", [k for k, p in PALETTES.items() if not p.light]),
            ("Light themes", [k for k, p in PALETTES.items() if p.light])]


def valid(look: str) -> str:
    return look if look in THEMES else "dark"


def valid_scale(pct) -> int:
    try:
        pct = int(pct)
    except (TypeError, ValueError):
        return 100
    return min(TEXT_SIZES, key=lambda s: abs(s - pct))


def _raw(role: str, look: str | None = None) -> str:
    return THEMES[look or _state["name"]][role]


def _qcolor(v: str) -> QColor:
    if not v:
        return QColor(0, 0, 0, 0)
    h, _, a = v.partition("/")
    c = QColor(h)
    if a:
        c.setAlpha(int(a))
    return c


def col(role: str, look: str | None = None) -> QColor:
    """The current look's color for `role`, as a QColor (see-through where the look says).
    `look`: another look's color instead (for its picture in the theme picker)."""
    if look is not None:
        return _qcolor(_raw(role, look))
    c = _qcolors.get(role)
    if c is None:
        c = _qcolors[role] = _qcolor(_raw(role))
    return QColor(c)


def veil(alpha: int) -> QColor:
    """A see-through shadow over what's trimmed off or faded out: lighter on a light theme,
    where black would turn a waveform into a dark block."""
    p = PALETTES.get(_state["name"])
    return QColor(0, 0, 0, alpha // 3 if p is not None and p.light else alpha)


def hx(role: str) -> str:
    """The color as "#rrggbb", for style sheets and rich text."""
    return _raw(role).split("/")[0]


def line() -> int:
    return _LINES.get(_state["name"], _LINE)[0]


def box_line() -> int:
    return _LINES.get(_state["name"], _LINE)[1]


def px(n: float) -> int:
    """A size in pixels, grown with the text size."""
    return int(round(n * _state["scale"] / 100))


# ------------------------------------------------------------------ fonts

def _load_fonts() -> dict:
    if _state["fonts"] is None:
        fams = {}
        for f in sorted(FONT_DIR.glob("*.ttf")):
            fid = QFontDatabase.addApplicationFont(str(f))
            if fid >= 0:
                for fam in QFontDatabase.applicationFontFamilies(fid):
                    fams[fam] = True
        _state["fonts"] = fams
    return _state["fonts"]


def ui_family() -> str | None:
    """None = the system's own font."""
    if _state["name"] == "contrast" and "Atkinson Hyperlegible" in _load_fonts():
        return "Atkinson Hyperlegible"
    return _state["base_family"]


def mono_family() -> str:
    if _state["name"] == "contrast" and "Atkinson Hyperlegible Mono" in _load_fonts():
        return "Atkinson Hyperlegible Mono"
    return system_mono()


def system_mono() -> str:
    """The system's own fixed-width font (Menlo on a Mac, DejaVu Sans Mono on most
    Linux). A made-up name like "monospace" makes Qt on macOS look up every font
    alias on first use, which is slow and prints a warning."""
    if _state.get("mono") is None:
        _state["mono"] = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()
    return _state["mono"]


def mono_named(family: str) -> str:
    """`family` if it is installed, otherwise the system's fixed-width font.
    (Checks the family list, so a missing name never triggers Qt's alias lookup.)"""
    return family if family in QFontDatabase.families() else system_mono()


def font(delta: float = 0.0, bold: bool = False, mono: bool = False, size: float | None = None) -> QFont:
    """The app's font at this text size. `delta`: points more (or less) than the
    normal text, at 100 %; `size`: an exact size at 100 %. Both grow with the text size."""
    base = _state["base_pt"] or 10.0
    pt = (size if size is not None else base + delta) * _state["scale"] / 100
    if mono:
        f = QFont(mono_family())
        f.setStyleHint(QFont.StyleHint.Monospace)
    else:
        fam = ui_family()
        f = QFont(fam) if fam else QFont()
    f.setPointSizeF(max(6.0, pt))
    if bold:
        f.setBold(True)
    return f


# ------------------------------------------------------------------ the whole app

def palette() -> QPalette:
    p = QPalette()
    R, G = QPalette.ColorRole, QPalette.ColorGroup
    c = col
    for role, name in ((R.Window, "window"), (R.WindowText, "text"), (R.Base, "base"),
                       (R.AlternateBase, "alt"), (R.ToolTipBase, "panel"), (R.ToolTipText, "text"),
                       (R.Text, "text"), (R.Button, "button"), (R.ButtonText, "text"),
                       (R.Highlight, "accent"), (R.HighlightedText, "accent_text"),
                       (R.PlaceholderText, "faint"), (R.BrightText, "text"), (R.Link, "accent"),
                       (R.Light, "border"), (R.Midlight, "border"), (R.Mid, "grid"),
                       (R.Dark, "window"), (R.Shadow, "window")):
        p.setColor(role, c(name))
    for role in (R.Text, R.ButtonText, R.WindowText):
        p.setColor(G.Disabled, role, c("disabled"))
    return p


def _images() -> dict:
    """The tick of a ticked check box and the spin box arrows, in the look's colors
    (style sheets take pictures from files)."""
    from PySide6.QtCore import QPointF, QStandardPaths, Qt
    from PySide6.QtGui import QPainter, QPen, QPixmap, QPolygonF
    d = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation) or ".")
    d = d / "look"
    d.mkdir(parents=True, exist_ok=True)
    out = {}
    shapes = {
        "tick": ("accent_text", 32, 32, [(7, 17), (13, 23), (25, 9)], False),
        "up": ("text", 20, 12, [(2, 10), (10, 2), (18, 10)], True),
        "down": ("text", 20, 12, [(2, 2), (10, 10), (18, 2)], True),
        "up-off": ("disabled", 20, 12, [(2, 10), (10, 2), (18, 10)], True),
        "down-off": ("disabled", 20, 12, [(2, 2), (10, 10), (18, 2)], True),
    }
    for name, (role, w, h, pts, filled) in shapes.items():
        path = d / f"{name}-{_state['name']}.png"
        pm = QPixmap(w, h)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        poly = QPolygonF([QPointF(x, y) for x, y in pts])
        if filled:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col(role))
            p.drawPolygon(poly)
        else:
            p.setPen(QPen(col(role), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(poly)
        p.end()
        pm.save(str(path), "PNG")
        out[name] = path.as_posix()
    return out


def stylesheet() -> str:
    h = {k: hx(k) for k in THEMES[_state["name"]] if THEMES[_state["name"]][k]}
    bw, bb = line(), box_line()
    ind = px(15)
    go_line = f"{bw}px solid {h['go_line']}" if "go_line" in h else "0"
    stop_line = f"{bw}px solid {h['stop_line']}" if "stop_line" in h else "0"
    go_down = col("go_bg").darker(135).name()
    stop_down = col("stop_bg").darker(135).name()
    pause_line = f"{bw}px solid {h['pause_line']}" if "pause_line" in h else "0"
    pause_down = col("pause_bg").darker(135).name()
    resume_down = col("resume_bg").darker(135).name()
    undo_line = f"{bw}px solid {h['undo_line']}"
    undo_down = col("undo_on_bg").darker(135).name()
    img = _images()
    tick = img["tick"]
    sw = px(16)
    return f"""
QToolTip {{ color:{h['text']}; background:{h['panel']}; border:{bw}px solid {h['border']}; padding:4px; }}
QMenuBar {{ background:{h['panel']}; border-bottom:{bw}px solid {h['border']}; }}
QMenuBar::item {{ padding:4px 9px; background:transparent; color:{h['text']}; }}
QMenuBar::item:selected {{ background:{h['button_hover']}; }}
QMenu {{ background:{h['panel']}; color:{h['text']}; border:{bw}px solid {h['border']}; }}
QMenu::item {{ padding:4px 22px 4px 22px; }}
QMenu::item:selected {{ background:{h['accent']}; color:{h['accent_text']}; }}
QMenu::item:disabled {{ color:{h['disabled']}; }}
QMenu::separator {{ height:1px; background:{h['grid']}; margin:4px 8px; }}
QStatusBar {{ background:{h['panel']}; color:{h['dim']}; border-top:{bw}px solid {h['border']}; }}
QStatusBar[error="true"] {{ color:{h['error']}; }}
QHeaderView::section {{ background:{h['panel']}; color:{h['dim']}; border:0;
    border-bottom:{bw}px solid {h['border']}; padding:4px 6px; font-weight:bold; }}
QTreeView, QTableView {{ background:{h['base']}; alternate-background-color:{h['alt']};
    border:{bw}px solid {h['border']}; border-radius:6px; }}
QTreeView::item {{ padding:2px 0; }}
QTreeView::item:selected, QTableView::item:selected {{ background:{h['sb_bg']}; color:{h['sb_fg']}; }}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background:{h['field']}; color:{h['text']}; border:{bw}px solid {h['border']}; border-radius:4px;
    padding:2px 4px; selection-background-color:{h['accent']}; selection-color:{h['accent_text']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus {{ border-color:{h['accent']}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    color:{h['disabled']}; border-color:{h['grid']}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin:border; subcontrol-position:top right;
    width:{sw}px; border-left:1px solid {h['grid']}; border-top-right-radius:4px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin:border; subcontrol-position:bottom right;
    width:{sw}px; border-left:1px solid {h['grid']}; border-bottom-right-radius:4px; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::down-button:hover {{ background:{h['button_hover']}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image:url("{img['up']}"); width:{px(9)}px; height:{px(5)}px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image:url("{img['down']}"); width:{px(9)}px; height:{px(5)}px; }}
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled {{ image:url("{img['up-off']}"); }}
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {{ image:url("{img['down-off']}"); }}
QComboBox QAbstractItemView {{ background:{h['panel']}; color:{h['text']}; border:{bw}px solid {h['border']};
    selection-background-color:{h['accent']}; selection-color:{h['accent_text']}; }}
QPushButton {{ background:{h['button']}; color:{h['text']}; border:{bw}px solid {h['border']};
    border-radius:4px; padding:3px 10px; }}
QPushButton:hover {{ background:{h['button_hover']}; }}
QPushButton:pressed, QPushButton:checked {{ background:{h['border']}; }}
QPushButton:disabled {{ color:{h['disabled']}; border-color:{h['grid']}; }}
QToolButton {{ color:{h['text']}; border:{bw}px solid transparent; border-radius:5px; padding:1px 3px; }}
QToolButton:hover {{ background:{h['button_hover']}; border-color:{h['border']}; }}
QToolButton:checked {{ background:{h['button_hover']}; border-color:{h['accent']}; }}
QToolButton:disabled {{ color:{h['disabled']}; }}
QToolButton[tool="true"] {{ border-color:{h['border']}; }}
QToolButton[tool="true"]:checked {{ background:{h['accent']}; border-color:{h['accent']}; }}
QCheckBox {{ color:{h['text']}; spacing:6px; }}
QCheckBox:disabled {{ color:{h['disabled']}; }}
QCheckBox::indicator {{ width:{ind}px; height:{ind}px; border:{bw}px solid {h['dim']};
    border-radius:3px; background:{h['field']}; }}
QCheckBox::indicator:checked {{ background:{h['accent']}; border-color:{h['accent']}; image:url("{tick}"); }}
QCheckBox::indicator:disabled {{ border-color:{h['grid']}; }}
QSlider::groove:horizontal {{ height:6px; background:{h['field']}; border:1px solid {h['border']};
    border-radius:3px; }}
QSlider::sub-page:horizontal {{ background:{h['accent']}; border-radius:3px; }}
QSlider::handle:horizontal {{ background:{h['text']}; width:{px(14)}px; margin:-5px 0;
    border-radius:{px(7)}px; border:1px solid {h['window']}; }}
QScrollBar:vertical {{ background:{h['base']}; width:12px; margin:0; }}
QScrollBar:horizontal {{ background:{h['base']}; height:12px; margin:0; }}
QScrollBar::handle:vertical {{ background:{h['scroll']}; min-height:24px; border-radius:4px; margin:2px; }}
QScrollBar::handle:horizontal {{ background:{h['scroll']}; min-width:24px; border-radius:4px; margin:2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:none; }}
QSplitter::handle {{ background:{h['window']}; }}
QLabel[role="dim"] {{ color:{h['dim']}; }}
QLabel[role="faint"] {{ color:{h['faint']}; }}
QLabel[role="error"] {{ color:{h['error']}; }}
QLabel[role="warn"] {{ color:{h['warn']}; }}
QLabel[role="ok"] {{ color:{h['ok']}; }}
QLabel#banner {{ background:{h['banner_bg']}; color:{h['banner_fg']}; padding:6px; border-radius:4px; }}
QLabel#modeChip {{ background:{h['chip_bg']}; color:{h['chip_fg']}; font-weight:bold;
    padding:2px 8px; border-radius:4px; }}
#modeToggle QPushButton {{ background:{h['field']}; color:{h['dim']}; border:{bw}px solid {h['border']};
    padding:2px 10px; font-weight:bold; }}
#modeToggle QPushButton[seg="left"] {{ border-top-left-radius:4px; border-bottom-left-radius:4px; border-right:0; }}
#modeToggle QPushButton[seg="right"] {{ border-top-right-radius:4px; border-bottom-right-radius:4px; }}
#modeToggle QPushButton:hover {{ color:{h['text']}; }}
#modeToggle QPushButton[seg="left"]:checked {{ background:{h['accent']}; color:{h['accent_text']};
    border-color:{h['accent']}; }}
#modeToggle QPushButton[seg="right"]:checked {{ background:{h['chip_bg']}; color:{h['chip_fg']};
    border-color:{h['chip_bg']}; }}
QPushButton#problemBadge {{ color:{h['badge_fg']}; font-weight:bold; border-radius:4px; padding:2px 8px;
    border:0; background:{h['badge_warn']}; }}
QPushButton#problemBadge[sev="error"] {{ background:{h['badge_err']}; }}
QToolButton#flagBtn:checked {{ color:{h['flag_on']}; background:{h['flag_bg']}; }}
QLabel#preview {{ background:{h['film_bg']}; color:{h['dim']}; border-radius:3px; }}
QPushButton#goBtn, QPushButton#fadeGoBtn {{ background:{h['go_bg']}; border:{go_line}; border-radius:8px; padding:0; }}
QPushButton#goBtn:hover, QPushButton#fadeGoBtn:hover {{ background:{h['go_bg']}; }}
QPushButton#goBtn:pressed, QPushButton#fadeGoBtn:pressed {{ background:{go_down}; }}
QPushButton#goBtn QLabel, QPushButton#fadeGoBtn QLabel {{ color:{h['go_fg']}; background:transparent; }}
QPushButton#stopBtn {{ background:{h['stop_bg']}; border:{stop_line}; border-radius:8px; padding:0; }}
QPushButton#stopBtn:hover {{ background:{h['stop_bg']}; }}
QPushButton#stopBtn:pressed {{ background:{stop_down}; }}
QPushButton#stopBtn QLabel {{ color:{h['stop_fg']}; background:transparent; }}
QPushButton#pauseBtn {{ background:{h['pause_bg']}; border:{pause_line}; border-radius:8px; padding:0; }}
QPushButton#pauseBtn:hover {{ background:{h['pause_bg']}; }}
QPushButton#pauseBtn:pressed {{ background:{pause_down}; }}
QPushButton#pauseBtn QLabel {{ color:{h['pause_fg']}; background:transparent; }}
QPushButton#pauseBtn[paused="true"] {{ background:{h['resume_bg']}; }}
QPushButton#pauseBtn[paused="true"]:pressed {{ background:{resume_down}; }}
QPushButton#pauseBtn[paused="true"] QLabel {{ color:{h['resume_fg']}; }}
QPushButton#undoBtn {{ background:{h['undo_bg']}; border:{undo_line}; border-radius:8px; padding:0; }}
QPushButton#undoBtn QLabel {{ color:{h['undo_fg']}; background:transparent; }}
QPushButton#undoBtn[live="true"] {{ background:{h['undo_on_bg']}; border-color:{h['undo_on_bg']}; }}
QPushButton#undoBtn[live="true"]:hover {{ background:{h['undo_on_bg']}; }}
QPushButton#undoBtn[live="true"]:pressed {{ background:{undo_down}; }}
QPushButton#undoBtn[live="true"] QLabel {{ color:{h['undo_on_fg']}; }}
QFrame#nowBox {{ background:{h['now_bg']}; border:{bb}px solid {h['now_line']}; border-radius:8px; }}
QFrame#nowBox QLabel {{ color:{h['now_text']}; background:transparent; }}
QFrame#nowBox QLabel#nowCap {{ color:{h['now_cap']}; }}
QFrame#videoOutBox {{ background:{h['panel']}; border:{bb}px solid {h['tl_video']}; border-radius:8px; }}
QFrame#videoOutBox QToolButton {{ border-color:{h['border']}; padding:1px 16px 1px 6px; }}
QFrame#sbBox {{ background:{h['sbx_bg']}; border:{bb}px solid {h['trim']}; border-radius:8px; }}
QFrame#sbBox QLabel {{ color:{h['sbx_text']}; background:transparent; }}
QFrame#sbBox QLabel#sbCap {{ color:{h['sbx_cap']}; }}
QFrame#sbBox QLabel#sbHint, QFrame#sbBox QLabel#sbDetails {{ color:{h['sbx_hint']}; }}
QFrame#sbBox QLabel[role="dim"] {{ color:{h['sbx_hint']}; }}
QFrame#nowBox QLabel[role="dim"] {{ color:{h['now_num']}; }}
QFrame#nowBox QLabel#laneVideo {{ color:{h['now_video']}; }}
QFrame#nowBox QLabel#laneAudio {{ color:{h['now_cap']}; }}
QFrame#nowBox QWidget#laneHead {{ border-bottom:1px solid {h['now_line']}; }}
QFrame#nowBox QLabel#laneWhere {{ color:{h['tl_bar_text']}; background:{h['tl_video']};
    border-radius:3px; padding:0px 4px; }}
QFrame#nowBox QLabel#laneWord {{ color:{h['now_fading']}; }}
QFrame#nowBox QLabel#laneWord[state="paused"] {{ color:{h['now_num']}; }}
QFrame#nowBox QToolButton#laneBtn {{ color:{h['text']}; background:{h['button']};
    border:1px solid {h['border']}; border-radius:4px; padding:0px 5px; }}
QFrame#nowBox QToolButton#laneBtn:hover {{ background:{h['button_hover']}; }}
QFrame#nowBox QToolButton#laneBtn:disabled {{ color:{h['disabled']}; }}
QFrame#nowBox QToolButton#laneBtn[role="stop"] {{ color:{h['icon_stop']}; }}
"""


def apply(app, look: str = "dark", pct: int = 100) -> None:
    """Switch the whole app to `look` at `pct` % text size."""
    if _state["base_pt"] is None:                     # the system's own font, before any change
        f = app.font()
        _state["base_pt"] = f.pointSizeF() if f.pointSizeF() > 0 else 10.0
        _state["base_family"] = f.family()
    _state["name"], _state["scale"] = valid(look), valid_scale(pct)
    _state["version"] += 1
    _qcolors.clear()
    _load_fonts()
    app.setPalette(palette())
    app.setFont(font())
    app.setStyleSheet(stylesheet())
