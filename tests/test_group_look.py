"""How a group looks in the cue list: its rows are shaded, its cues indented, and a
bracket beside them ends at a line under the last one, whatever the rows are doing.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_group_look
"""

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-grouplook-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                             # noqa: E402
import soundfile as sf                                         # noqa: E402
from PySide6.QtGui import QColor                               # noqa: E402
from PySide6.QtWidgets import QApplication                     # noqa: E402

from opencue import theme                                      # noqa: E402
from opencue.app import dark_palette                           # noqa: E402
from opencue.model import Cue, Show                            # noqa: E402
from opencue.ui import (C_LEVEL, C_NAME, C_NUM, C_PLAYHEAD, CUE_COLORS, CueRowDelegate,  # noqa: E402
                        MainWindow, Settings)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    dark_palette(app)
    s = Settings()
    s.fade_others_new = False
    w = MainWindow(s)
    w.resize(1200, 1100)
    w.show()
    tree = w.tree

    def wait(seconds, until=None):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.01)
        return until is None

    wav = str(TMP / "tone.wav")
    sf.write(wav, (0.2 * np.sin(np.arange(48000 * 20) / 20)).astype(np.float32), 48000)

    def audio(number, name):
        return Cue(kind="audio", path=wav, number=number, name=name, fade_others=False)

    a, b = audio("32.1", "Same name"), audio("32.2", "Same name")
    g = Cue(kind="group", number="0.5", name="Preshow", children=[a, b])
    after, last = audio("1", "Same name"), audio("2", "Same name")
    empty = Cue(kind="group", number="9", name="Empty")
    w.show_ = Show(cues=[g, after, last, empty])
    w._populate(select_id=last.id)
    for c in (a, b, after, last):
        w.media.request(c)
    assert wait(15, lambda: all(w.media.state(c) == "ready" for c in (a, b, after, last)))
    wait(0.3)

    def shot():
        wait(0.1)
        return tree.viewport().grab().toImage()

    def pixel(im, cue, x, dy):
        """The color at `x` in a cue's row; `dy` from its top (negative: from its bottom)."""
        r = tree.visualItemRect(w.items[cue.id])
        return QColor(im.pixel(x, r.top() + dy if dy >= 0 else r.bottom() + 1 + dy))

    def near(got, want):
        """Within a step or two (the bracket lies on whole pixels, so no blending)."""
        return all(abs(p - q) <= 2 for p, q in zip(got.getRgb()[:3], QColor(want).getRgb()[:3]))

    def cell(col):
        """A spot in a column with no words in it: its right edge."""
        return tree.columnViewportPosition(col) + tree.columnWidth(col) - 2

    def words_at(im, cue):
        """Where the name starts: the first column whose color isn't the row's own."""
        x0 = tree.columnViewportPosition(C_NAME)
        r = tree.visualItemRect(w.items[cue.id])
        ground = im.pixel(x0 + 1, r.top() + 3)
        for x in range(x0 + 1, x0 + 120):
            if any(im.pixel(x, y) != ground for y in range(r.top() + 4, r.bottom() - 5)):
                return x - x0
        raise AssertionError("no words in the row")

    def bracket_ok(im, line):
        for c in (a, b):
            assert near(pixel(im, c, 7, 5), line), (c.number, pixel(im, c, 7, 5).name())
        assert near(pixel(im, b, 12, -6), line)                 # its foot, on the last cue only
        assert not near(pixel(im, a, 12, -6), line)
        assert near(pixel(im, b, cell(C_LEVEL), -1), line)       # the line where the group ends
        for c in (after, last):
            assert not near(pixel(im, c, 7, 5), line), c.number

    # ------------------------------------------------------------ at rest, in every look
    for look in theme.LOOKS:
        w.set_look(look)
        wait(0.2)
        im = shot()
        for c in (g, a, b):
            assert near(pixel(im, c, cell(C_NAME), 3), theme.col("group_bg")), (look, c.number)
        for c in (after, empty):
            assert not near(pixel(im, c, cell(C_NAME), 3), theme.col("group_bg")), (look, c.number)
        bracket_ok(im, theme.col("group_line"))
        assert words_at(im, a) - words_at(im, after) == CueRowDelegate.INDENT, look
    w.set_look("dark")
    print("ok  shaded rows, indented names, a bracket and an end line in every look")

    # ------------------------------------------------------------ playing, fading, next up
    w.select_cue(g.id)
    w.last_go = 0.0
    w.go()
    assert wait(3, lambda: a.id in w._running and b.id in w._running)
    w.engine.stop_cue(b.id, 5.0)
    w.select_cue(after.id)
    wait(0.4)
    im = shot()
    assert near(pixel(im, a, cell(C_NAME), 3), theme.col("play_bg"))
    assert near(pixel(im, a, tree.columnViewportPosition(C_NAME) + 2, 3), theme.col("play_bg"))
    assert near(pixel(im, b, cell(C_NAME), 3), theme.col("fade_bg"))
    assert near(pixel(im, after, cell(C_NAME), 3), theme.col("sb_bg"))
    bracket_ok(im, theme.col("group_line"))
    w.select_cue(a.id)                                          # a cue in the group is selected
    im = shot()
    assert near(pixel(im, a, tree.columnViewportPosition(C_NAME) + 2, 3), theme.col("sb_bg"))
    bracket_ok(im, theme.col("group_line"))
    print("ok  playing, fading and selected rows keep their colors, with the bracket beside them")

    w.panic()
    assert wait(5, lambda: not w._running)
    for col in (C_NUM, C_NAME):
        assert w.items[g.id].font(col).bold()
    print("ok  a group's name is still bold after it played")

    # ------------------------------------------------------------ its color, closing, regrouping
    w.select_cue(last.id)
    g.color = "green"
    w._refresh_row(g)
    bracket_ok(shot(), CUE_COLORS["green"][1])
    g.color = ""
    w._refresh_row(g)
    bracket_ok(shot(), theme.col("group_line"))

    w.items[g.id].setExpanded(False)
    im = shot()
    assert not near(pixel(im, g, 7, -3), theme.col("group_line"))    # closed: no bracket
    assert near(pixel(im, g, cell(C_NAME), 3), theme.col("group_bg"))
    w.items[g.id].setExpanded(True)
    w.take_out_of_group(b)                                      # 32.1 is the group's last cue now
    im = shot()
    assert near(pixel(im, a, 12, -6), theme.col("group_line"))
    assert not near(pixel(im, b, 7, 5), theme.col("group_line"))
    assert words_at(im, b) == words_at(im, after)
    assert tree.columnWidth(C_PLAYHEAD) > 18                    # room for the bracket's foot
    print("ok  the bracket has the group's color, goes when it's closed, follows its last cue")
    print("all group look tests passed")
    os._exit(0)                       # no "save changes?" question at the end


if __name__ == "__main__":
    main()
