"""Looks (Dark, Booth, High contrast), text size, and the NOW PLAYING / STANDBY boxes.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_looks
"""

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-looks-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtGui import QPalette                    # noqa: E402
from PySide6.QtWidgets import QApplication            # noqa: E402

from opencue import theme                             # noqa: E402
from opencue.app import dark_palette                  # noqa: E402
from opencue.ui import (C_NAME, C_STATUS, TXT_ERROR, KeyFilter, MainWindow,  # noqa: E402
                        Settings, SettingsDialog)

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))


def make_wav(name, seconds, freq):
    t = np.arange(int(seconds * 44100)) / 44100
    x = (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    p = TMP / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(p, np.stack([x, x], axis=1), 44100)
    return str(p)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)

    def wait(seconds, until=None):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.01)
        return until is None

    # ------------------------------------------------------------ the looks themselves
    keys = set(theme.THEMES["dark"])
    for look, colors in theme.THEMES.items():
        assert set(colors) == keys, (look, keys ^ set(colors))
    assert theme.valid("purple") == "dark" and theme.valid_scale(137) == 125
    assert theme.valid_scale("x") == 100
    print("ok  every look has every color; unknown looks and sizes fall back")

    s = Settings()
    assert s.look == "dark" and s.text_scale == 100
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.resize(1300, 900)
    w.show()
    w.activateWindow()
    wait(1.5, lambda: w.isActiveWindow())

    files = [make_wav(n, d, f) for n, d, f in (("Walk-in.wav", 8.0, 220), ("Phones.wav", 6.0, 330),
                                               ("Overture.wav", 9.0, 262))]
    w.add_files(files, None, 0)
    assert wait(15, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    c1, c2, c3 = w.show_.cues
    c2.notes = "On the conductor's downbeat."
    w.select_cue(c1.id)
    wait(0.2)

    # ------------------------------------------------------------ words, not only colors
    assert w.items[c1.id].text(C_STATUS).startswith("→ Standby"), w.items[c1.id].text(C_STATUS)
    assert w.items[c2.id].text(C_STATUS).startswith("○ Ready")
    assert "STANDBY" in w.sb_caption.text() and c1.name in w.next_label.text()
    assert w.next_details.text().startswith("Audio"), w.next_details.text()
    assert "Space = GO" in w.next_caption.text() and w.go_btn.key.text() == "Space"
    w.go()
    wait(0.4)
    row = w.items[c1.id]
    assert row.text(C_STATUS).startswith("▶ Playing"), row.text(C_STATUS)
    assert row.background(C_NAME).color() == theme.col("play_bg")
    assert row.foreground(C_NAME).color() == theme.col("play_fg") and row.font(C_NAME).bold()
    assert w.items[c2.id].text(C_STATUS).startswith("→ Standby")       # the marker moved on
    assert w.items[c1.id].text(C_STATUS).startswith("▶")
    assert c2.name in w.next_label.text() and w.next_notes.isVisible()
    assert w.playing_strip.cue_id == c1.id
    w.go()
    wait(0.4)
    assert w.running_label.isVisible() and c2.name in w.running_label.text()   # the second one
    w.grab().save(str(SHOTS / "looks-1-dark.png"))
    print("ok  status words with icons; NOW PLAYING and STANDBY boxes; playing rows in the look's blue")

    # ------------------------------------------------------------ switch looks mid-show
    pt100 = w.tree.font().pointSizeF()
    for look in ("booth", "contrast"):
        w.set_look(look)
        wait(0.2)
        assert theme.current() == look and s.look == look
        assert app.palette().color(QPalette.ColorRole.Window) == theme.col("window")
        assert row.background(C_NAME).color() == theme.col("play_bg"), look
        assert w.look_btns[look].isChecked() and w.look_acts[look].isChecked()
        assert w.engine.is_playing(c1.id)                    # nothing stopped
        w.grab().save(str(SHOTS / f"looks-2-{look}.png"))
    assert "Atkinson Hyperlegible" in app.font().family()     # bundled, for High contrast
    w._set_status(w.items[c3.id], "⚠ test", TXT_ERROR)
    assert w.items[c3.id].background(C_STATUS).color() == theme.col("error_cell_bg")
    w._refresh_row(c3)
    print("ok  Booth and High contrast while cues play; errors on a red cell in High contrast")

    # ------------------------------------------------------------ text size
    w.set_look(pct=150)
    wait(0.2)
    assert theme.scale() == 150 and s.text_scale == 150 and w.size_acts[150].isChecked()
    assert w.tree.font().pointSizeF() > pt100 * 1.3, (w.tree.font().pointSizeF(), pt100)
    assert w.size_btn.text() == "150 %"
    w.step_text(1)
    assert theme.scale() == 175
    w.step_text(-1)
    assert theme.scale() == 150
    for _ in range(9):
        w.step_text(1)
    assert theme.scale() == theme.TEXT_SIZES[-1]
    w.set_look(pct=150)
    wait(0.2)
    w.grab().save(str(SHOTS / "looks-3-contrast-150.png"))
    again = Settings()
    assert again.look == "contrast" and again.text_scale == 150      # saved for next time
    print("ok  text size: View menu, Ctrl+= / Ctrl+-, saved")

    # ------------------------------------------------------------ Settings dialog
    dlg = SettingsDialog(s, w)
    assert dlg.look.currentData() == "contrast" and dlg.text_size.currentData() == 150
    dlg.look.setCurrentIndex(dlg.look.findData("dark"))
    dlg.text_size.setCurrentIndex(dlg.text_size.findData(100))
    dlg.apply()
    assert dlg.look_changed and s.look == "dark" and s.text_scale == 100
    w.set_look()
    wait(0.2)
    assert theme.current() == "dark" and theme.scale() == 100
    assert abs(w.tree.font().pointSizeF() - pt100) < 0.01
    dlg.deleteLater()
    print("ok  Settings ▸ Look and Text size")

    # ------------------------------------------------------------ stopped rows go back to normal
    w.panic()
    wait(0.4)
    assert not row.font(C_NAME).bold()
    assert row.background(C_NAME).style().name == "NoBrush"
    assert w.playing_strip.cue_id is None and not w.running_label.isVisible()
    print("ok  stopped rows lose their colors")
    print("all look tests passed")
    os._exit(0)                       # no "save changes?" question at the end


if __name__ == "__main__":
    main()
