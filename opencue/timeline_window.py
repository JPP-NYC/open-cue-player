"""The Timeline window: a group's cues laid out left to right, big.

The same timeline as in the cue panel, in its own resizable window (it can go
on a second screen), with taller lanes that show each cue's waveform, its
markers, and its fade in / hold / fade out. Zoom in to line things up; dragged
cues snap to the other cues' starts, ends and markers.

How a group plays, said once and plainly: GO starts the group, and every cue in
it starts at its own time after GO, the left edge of its bar. The order of the
rows changes nothing. (A playlist is the exception: its cues play one after
another, top to bottom.)

The window follows the cue list: select a group, or a cue inside one, and it
shows that group. Select a cue outside any group and it keeps the last group,
so it stays useful while GO moves down the list during a show.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolButton,
                               QVBoxLayout, QWidget)

from opencue import theme
from opencue.timeline import GroupTimeline

ZOOMS = (1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0, 12.0, 16.0, 24.0, 32.0)


class TimelineWindow(QWidget):
    def __init__(self, main):
        super().__init__(main, Qt.WindowType.Window)
        self.main = main
        self.group_id: str | None = None
        self.zoom = 1.0
        self.setWindowTitle("Timeline")
        self.resize(1100, 460)

        self.title = QLabel("")
        self.title.setFont(theme.font(3, bold=True))
        self.info = QLabel("")
        self.info.setProperty("role", "dim")
        self.info.setWordWrap(True)

        def tool(text, tip, slot):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(slot)
            return b
        self.zoom_out = tool("−", "Zoom out (Ctrl+wheel). Shift+wheel slides left or right.",
                             lambda: self.step_zoom(-1))
        self.zoom_in = tool("+", "Zoom in (Ctrl+wheel). Shift+wheel slides left or right.",
                            lambda: self.step_zoom(1))
        self.zoom_fit = tool("Fit", "Show the whole group", lambda: self.set_zoom(1.0))
        self.zoom_label = QLabel("100 %")
        self.zoom_label.setProperty("role", "dim")
        self.zoom_label.setMinimumWidth(48)
        self.play_btn = QPushButton("▶  Play")
        self.play_btn.setToolTip("Play the group from the green point (click the timeline to set it),\n"
                                 "without moving the GO marker")
        self.stop_btn = QPushButton("■  Stop")
        for b in (self.play_btn, self.stop_btn):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.play_btn.clicked.connect(self._play)
        self.stop_btn.clicked.connect(self._stop)

        top = QHBoxLayout()
        head = QVBoxLayout()
        head.addWidget(self.title)
        head.addWidget(self.info)
        top.addLayout(head, 1)
        for w in (self.zoom_out, self.zoom_label, self.zoom_in, self.zoom_fit):
            top.addWidget(w)
        top.addSpacing(12)
        top.addWidget(self.play_btn)
        top.addWidget(self.stop_btn)

        self.timeline = GroupTimeline(lane_h=50)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.timeline)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.hint = QLabel("Drag a cue to move it in time: it snaps to the other cues' starts and ends, "
                           "to their markers (pink) and to the green point. Shift = fine steps, no snapping. "
                           "Drag it past GO to cut its start and line it up; drag its left or right edge "
                           "to trim it. Drag it up or down onto another row to put it there, "
                           "or below the last row for a row of its own. The white squares at the top "
                           "of a cue set its fades; Ctrl+drag slides the sound inside it; right-click "
                           "for its level and fade shape. ← / → nudge the selected cue "
                           "by 10 ms (Shift: 1 ms). Ctrl+wheel zooms, Shift+wheel slides left or right. "
                           "Click a cue to edit it in the main window. "
                           "Markers are added in the cue's waveform (M).")
        self.hint.setWordWrap(True)
        self.hint.setProperty("role", "faint")

        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        v.addLayout(top)
        v.addWidget(self.scroll, 1)
        v.addWidget(self.hint)

        tl = self.timeline
        tl.delayChanged.connect(self._delay_changed)
        tl.slid.connect(self._slid)
        tl.endTrimmed.connect(lambda cid, end: self.group() is not None and self.main.set_lane_end(cid, end))
        tl.cueClicked.connect(lambda cid: self.main.select_cue(cid))
        tl.lanePicked.connect(lambda cid: self.main.lane_picked(cid))
        tl.laneMenu.connect(lambda cid, where: self.main.lane_menu(cid, where))
        tl.rowChanged.connect(lambda cid, other: self.group() is not None
                              and self.main.move_lane_to_row(cid, other))
        tl.notice.connect(lambda msg: self.main.flash(msg))
        tl.fadesChanged.connect(lambda cid, fi, fo: self.group() is not None
                                and self.main.set_lane_fades(cid, fi, fo))
        tl.slipped.connect(lambda cid, start, end: self.group() is not None
                           and self.main.set_lane_slip(cid, start, end))
        tl.seekRequested.connect(lambda t: (g := self.group()) and self.main.play_group_from(g, t))
        tl.playFrom.connect(lambda t: (g := self.group()) and self.main.play_group_from(g, t))
        tl.zoomRequested.connect(lambda d, x: self.step_zoom(d, x))
        # the main window's shortcuts that make sense here too (GO and Esc come by the key filter)
        self.addActions([main.a_undo, main.a_redo, main.a_save, main.a_lock])

        geom = main.settings.q.value("ui/timeline_geometry")
        if isinstance(geom, QByteArray) and not geom.isEmpty():
            self.restoreGeometry(geom)
        self.refresh()

    # ------------------------------------------------------------ what it shows

    def restyle(self) -> None:
        """A new look or text size."""
        self.title.setFont(theme.font(3, bold=True))
        self.timeline.update()

    def group(self):
        g = self.main.show_.find(self.group_id) if self.group_id else None
        return g if g is not None and g.is_group else None

    def show_group(self, g) -> None:
        if g is None or not g.is_group:
            return
        if g.id != self.group_id:
            self.group_id = g.id
            self.timeline.set_cursor(None)
            self.set_zoom(1.0)
        self.refresh()

    def refresh(self) -> None:
        g = self.group()
        tl = self.timeline
        tl.locked = self.main.show_mode
        if g is None:
            self.title.setText("Timeline")
            self.info.setText("Select a group (or a cue in a group) in the cue list.")
            tl.empty_text = "No group to show: select a group, or a cue inside one, in the cue list."
            tl.set_lanes([])
            self.setWindowTitle("Timeline")
            for b in (self.play_btn, self.stop_btn):
                b.setEnabled(False)
            return
        for b in (self.play_btn, self.stop_btn):
            b.setEnabled(True)
        kind = "Playlist" if g.is_playlist else "Group"
        name = f"{g.number}  {g.name}".strip()
        self.title.setText(f"{kind} {name}")
        self.setWindowTitle(f"Timeline: {kind.lower()} {name}")
        if g.is_playlist:
            self.info.setText("One after another: each cue starts when the one above it ends. "
                              "Drag a cue right for a gap before it.")
            tl.empty_text = "This playlist is empty."
        else:
            self.info.setText("GO starts the group. Every cue starts at its own time after GO, "
                              "at the left edge of its bar; the order of the rows changes nothing.")
            tl.empty_text = "This group is empty: drag cues onto it in the cue list."
        sel = self.main._selected()
        if sel is not None and sel.id != g.id:
            tl.selected = sel.id                         # a cue of the group picked in the list
        elif tl.selected not in {c.id for c in g.children}:
            tl.selected = None                           # (a lane dragged here stays highlighted)
        tl.set_lanes(self.main.group_lanes(g, waves=True))
        tl.update()

    def set_play_pos(self, t) -> None:
        self.timeline.set_play_pos(t)

    # ------------------------------------------------------------ edits and playing

    def _delay_changed(self, cue_id: str, value: float):
        g = self.group()
        if g is None:
            return
        self.main.set_lane_delay(cue_id, value, self.timeline.lanes)

    def _slid(self, cue_id: str, value: float, start: float):
        if self.group() is not None:
            self.main.set_lane_slide(cue_id, value, start, self.timeline.lanes)

    def _play(self):
        g = self.group()
        if g is not None:
            self.main.play_group_from(g, self.timeline.cursor or 0.0, audition=True)

    def _stop(self):
        g = self.group()
        if g is not None:
            self.main.stop_cue(g)

    # ------------------------------------------------------------ zoom

    def step_zoom(self, direction: int, at_x: float | None = None):
        k = min(range(len(ZOOMS)), key=lambda i: abs(ZOOMS[i] - self.zoom))
        k = max(0, min(len(ZOOMS) - 1, k + direction))
        self.set_zoom(ZOOMS[k], at_x)

    def set_zoom(self, zoom: float, at_x: float | None = None):
        """Make the timeline `zoom` times as wide as the window, keeping the moment
        under the mouse (or in the middle) where it is."""
        bar = self.scroll.horizontalScrollBar()
        vw = max(1, self.scroll.viewport().width())
        anchor_px = (at_x - bar.value()) if at_x is not None else vw / 2
        t = self.timeline._t(bar.value() + anchor_px)
        self.zoom = zoom
        self.zoom_label.setText(f"{int(round(zoom * 100))} %")
        self.zoom_out.setEnabled(zoom > ZOOMS[0])
        self.zoom_in.setEnabled(zoom < ZOOMS[-1])
        self._apply_width()

        def keep():
            bar.setValue(int(self.timeline._x(t) - anchor_px))
        QTimer.singleShot(0, keep)

    def _apply_width(self):
        vw = max(1, self.scroll.viewport().width())
        self.timeline.setMinimumWidth(int(vw * self.zoom) if self.zoom > 1.0 else 0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_width()

    def closeEvent(self, e):
        self.main.settings.q.setValue("ui/timeline_geometry", self.saveGeometry())
        super().closeEvent(e)
