"""Looks (Dark, Booth, High contrast, color themes), text size, and the NOW PLAYING / STANDBY boxes.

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
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtGui import QAction, QPalette           # noqa: E402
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
    s.edit_go_stays = False      # these tests check GO moving the marker on
    s.fade_others_new = False      # cues here play over each other (tests/test_fade_others.py)
    assert s.look == "dark" and s.text_scale == 100
    w = MainWindow(s)
    # Settings stays in File on a Mac too (Qt would move it to the app menu),
    # so "File ▸ Settings" in messages and the README is right everywhere.
    assert w.a_settings.menuRole() == QAction.MenuRole.NoRole
    if sys.platform == "darwin":        # Settings and Quit: also in the application menu
        assert w.a_app_settings.menuRole() == QAction.MenuRole.PreferencesRole
        assert w.a_app_settings.shortcut().isEmpty()    # (two Cmd+, would clash)
        assert w.a_quit.menuRole() == QAction.MenuRole.NoRole
        assert w.a_app_quit.menuRole() == QAction.MenuRole.QuitRole
        assert w.a_app_quit.shortcut().isEmpty()        # (two Cmd+Q would clash)
    app.installEventFilter(KeyFilter(w))
    # it opens wide enough for its top row (GO … UNDO, NOW PLAYING, STANDBY, the meter),
    # or as wide as the screen: the meter used to be drawn over the STANDBY box (0.18.7)
    screen_w = app.primaryScreen().availableGeometry().width()
    assert w.width() >= min(w.minimumSizeHint().width(), screen_w), (w.width(), w.minimumSizeHint().width())
    w.meter.set_channels(8)                      # a sound card with more outputs: a wider meter
    w._fit_width()
    assert w.width() >= min(w.minimumSizeHint().width(), screen_w)
    w.meter.set_channels(2)
    print("ok  the window opens wide enough for its top row, and widens for a bigger meter")
    w.resize(1300, 900)
    w.show()
    w.activateWindow()
    wait(1.5, lambda: w.isActiveWindow())

    files = [make_wav(n, d, f) for n, d, f in (("Walk-in.wav", 8.0, 220), ("Phones.wav", 6.0, 330),
                                               ("Overture.wav", 9.0, 262))]
    t = np.arange(int(20 * 44100)) / 44100
    left = (0.6 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    stereo = str(TMP / "src" / "Left only.wav")
    sf.write(stereo, np.stack([left, np.zeros_like(left)], axis=1), 44100)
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
    assert c2.id in w.now_lanes.visible_rows()                      # the second one: its row
    assert c2.name in w.now_lanes.visible_rows()[c2.id].name._full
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

    # ------------------------------------------------------------ color themes and their window
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    w.themes_btn.click()
    wait(0.5, lambda: app.activeWindow() is w.theme_win)
    pick = w.theme_win
    assert pick.isVisible() and set(pick.cards) == set(theme.LOOKS)
    assert pick.cards["contrast"].isChecked() and not w.themes_btn.isChecked()
    for look in theme.PALETTES:
        pick.cards[look].click()                             # shown on the main window at once
        wait(0.05)
        assert theme.current() == look and s.look == look and w.look_acts[look].isChecked()
        assert pick.cards[look].isChecked() and w.themes_btn.isChecked()
        assert row.background(C_NAME).color() == theme.col("play_bg"), look
        assert w.engine.is_playing(c1.id)
        w.grab().save(str(SHOTS / f"looks-theme-{look}.png"))
    assert "High contrast" in pick.back.text()
    pick.grab().save(str(SHOTS / "looks-themes-window.png"))
    fired, w.go = [], lambda: fired.append(1)                # Space is still GO in this window
    QTest.keyClick(pick, Qt.Key.Key_Space)
    del w.go
    assert fired == [1]
    pick.back.click()
    assert theme.current() == "contrast" and s.look == "contrast" and not pick.back.isEnabled()
    pick.done.click()
    assert not pick.isVisible()
    print("ok  color themes: a picture of each, a click shows it at once, Back undoes it")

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
    assert all(dlg.look.findData(k) >= 0 for k in theme.LOOKS)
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

    # ------------------------------------------------------------ video in a window: automatic
    auto = len(QApplication.screens()) < 2
    s.q.remove("video/windowed_chosen")
    s.q.setValue("video/windowed", not auto)            # saved by an older version's OK
    assert s.video_windowed == auto                     # ignored: automatic by screen count
    dlg = SettingsDialog(s, w)
    dlg.apply()                                         # OK without touching the box
    assert not s.q.value("video/windowed_chosen", False) and s.video_windowed == auto
    dlg.windowed.setChecked(not auto)
    dlg.apply()                                         # a real change is kept
    assert s.video_windowed == (not auto) and Settings().video_windowed == (not auto)
    s.video_windowed = auto
    dlg.deleteLater()
    print("ok  video in a window: automatic until changed in Settings")

    # ------------------------------------------------------------ stopped rows go back to normal
    w.panic()
    wait(0.4)
    assert not row.font(C_NAME).bold()
    assert row.background(C_NAME).style().name == "NoBrush"
    assert w.playing_strip.cue_id is None and not w.running_label.isVisible()
    assert not w.now_lanes.visible_rows()
    print("ok  stopped rows lose their colors")

    # ------------------------------------------------------------ the stereo waveform (0.15)
    insp, wave = w.inspector, w.inspector.wave
    w.select_cue(c1.id)
    wait(0.3)
    assert wave.wave is not None and wave.mono                 # same left and right: one lane
    w.add_files([stereo], None, 3)
    c4 = w.show_.cues[-1]
    assert wait(15, lambda: w.media.state(c4) == "ready")
    w.select_cue(c4.id)
    wait(0.3)
    assert wave.wave is not None and not wave.mono and wave._gutter() > 0
    from opencue.waveform import HANDLE_HALF                    # 0.15.1: the scale clears the handles
    a = wave._area()
    assert wave._scale_right() <= a.left() - HANDLE_HALF - 2
    assert wave._x(0.0) == a.left()                             # a cue starting at 0: handles at the edge
    assert a.left() - wave._gutter() + 12 < wave._scale_right() - 20   # still room for "−1.0"
    w_px = int(wave._area().width())
    cols = wave._columns(w_px)                                  # whole file: from the 10 ms slices
    assert abs(float(cols[0, 1].max()) - 0.6) < 0.01 and abs(float(cols[0, 0].min()) + 0.6) < 0.01
    assert abs(float(cols[0, 2].mean()) - 0.6 / np.sqrt(2)) < 0.02 and not cols[1].any()
    assert abs(wave._t(wave._x(7.5)) - 7.5) < 0.05
    assert insp.zoom_label.text() == "Whole file" and wave.zoom == 1.0
    wave.set_cursor(10.0)
    insp.zoom_in_btn.click()
    insp.zoom_in_btn.click()
    assert abs(wave.zoom - 1.6 ** 2) < 0.01, wave.zoom
    assert "×2.6" in insp.zoom_label.text(), insp.zoom_label.text()
    v0, v1 = wave._view()
    assert v0 < 10.0 < v1 and abs(wave._x(10.0) - wave._area().left() - wave._area().width() / 2) < 2
    assert abs(wave._t(wave._x(9.0)) - 9.0) < 0.02
    wave.zoom_by(200)                                          # all the way in: real samples
    v0, v1 = wave._view()
    assert abs((v1 - v0) - 0.2) < 1e-6
    cols = wave._columns(w_px)
    assert abs(float(cols[0, 1].max()) - 0.6) < 0.01
    w.grab().save(str(SHOTS / "looks-4-waveform-zoomed.png"))
    wave.set_play_pos(15.0)                                    # the playhead leaves the view…
    v0, v1 = wave._view()
    assert v0 <= 15.0 <= v1                                    # …the view goes with it
    wave.set_play_pos(None)
    insp.zoom_out_btn.click()
    assert wave.zoom < 200
    insp.zoom_fit_btn.click()
    assert wave.zoom == 1.0 and insp.zoom_label.text() == "Whole file"
    wave.zoom_by(4)
    w.select_cue(c1.id)                                        # another cue: the whole file again
    wait(0.2)
    assert wave.zoom == 1.0
    print("ok  stereo waveform: left / right with RMS, mono in one lane, zoom down to the samples")
    print("all look tests passed")
    os._exit(0)                       # no "save changes?" question at the end


if __name__ == "__main__":
    main()
