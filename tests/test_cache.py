"""The decoded-audio cache: its size, the size limit (least recently used go
first, the open show's files never), Clear, and the Settings rows.

    QT_QPA_PLATFORM=offscreen python -m tests.test_cache
"""

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-cache-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())

import numpy as np                                    # noqa: E402
import soundfile as sf                                # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from opencue import media                             # noqa: E402
from opencue.app import dark_palette                  # noqa: E402
from opencue.ui import MainWindow, Settings, SettingsDialog, human_bytes  # noqa: E402

RATE = 48000


def tone(name, seconds=1.0):
    t = np.arange(int(seconds * RATE)) / RATE
    x = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    p = TMP / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(p, np.stack([x, x], axis=1), RATE)
    return str(p)


def age(path, rate, seconds_ago):
    """Make a decoded file look last used that long ago."""
    key = media._key(path, rate)
    t = time.time() - seconds_ago
    for f in media.cache_dir().glob(key + ".*"):
        os.utime(f, (t, t))


def wait(app, seconds, until):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.01)
    return False


def test_media():
    a, b, c = tone("a.wav"), tone("b.wav"), tone("c.wav")
    for p in (a, b, c):
        media.load_audio(p, RATE)
    entries = media.cache_entries()
    assert len(entries) == 3, entries
    one = entries[0].size
    assert one > RATE * 8, one                   # the raw float32 stereo copy is in the group
    size, n = media.cache_size()
    assert n == 3 and size >= 3 * one, (size, n)
    assert {e.source for e in entries} == {os.path.abspath(p) for p in (a, b, c)}
    print("ok  cache size and entries (one per decoded file)")

    # a reuse counts as a use: a is the oldest until it is loaded again
    age(a, RATE, 3000)
    age(b, RATE, 2000)
    age(c, RATE, 1000)
    assert [e.source for e in media.cache_entries()][0] == os.path.abspath(a)
    media.load_audio(a, RATE)
    assert [e.source for e in media.cache_entries()][0] == os.path.abspath(b)
    print("ok  loading from the cache marks it used")

    # limit for two files: b (least recently used) goes
    age(a, RATE, 3000)
    freed = media.trim_cache(2 * one + one // 2)
    left = {e.source for e in media.cache_entries()}
    assert left == {os.path.abspath(b), os.path.abspath(c)}, left
    assert freed >= one
    print("ok  over the limit: the least recently used file is removed")

    # the open show's files stay even when the cache stays over the limit
    keep = media.keys_in_use([b, c], RATE)
    assert media.trim_cache(1, keep) == 0
    assert len(media.cache_entries()) == 2
    assert media.trim_cache(0) == 0               # no limit: nothing goes
    print("ok  files in use are never trimmed")

    # a .part left by a crash is cleaned up, a fresh one (a decode running) is not
    old = media.cache_dir() / ("f" * 40 + ".part")
    new = media.cache_dir() / ("e" * 40 + ".part")
    old.write_bytes(b"x" * 100)
    new.write_bytes(b"x" * 100)
    t = time.time() - media.PART_MAX_AGE - 10
    os.utime(old, (t, t))
    assert len(media.cache_entries()) == 2         # parts aren't decoded files
    media.trim_cache(10 ** 12)
    assert not old.exists() and new.exists()
    new.unlink()
    print("ok  leftovers from a crashed decode are removed")

    # Clear keeps what's asked to be kept
    media.clear_cache(media.keys_in_use([c], RATE))
    assert [e.source for e in media.cache_entries()] == [os.path.abspath(c)]
    media.clear_cache()
    assert media.cache_entries() == []
    print("ok  Clear (keeping the open show's files)")

    assert human_bytes(512) == "512 bytes" and human_bytes(1500) == "1.5 KB"
    assert human_bytes(3_400_000_000) == "3.4 GB"


def test_ui():
    app = QApplication.instance()
    settings = Settings()
    assert settings.cache_limit_gb == 0
    w = MainWindow(settings)
    w.show()
    a, b = tone("ui-a.wav"), tone("ui-b.wav")
    w.add_files([a], None, 0)
    assert wait(app, 30, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    media.load_audio(b, RATE)                      # decoded by an earlier show
    age(b, RATE, 5000)

    dlg = SettingsDialog(settings, w)
    text = dlg.cache_info.text()
    assert "2 decoded files" in text and "opencue" in text, text
    assert dlg.cache_limit.currentData() == 0
    print("ok  Settings shows the cache size and folder:", text.replace("\n", " · "))

    # Clear keeps the open show's file
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    QMessageBox.information = staticmethod(lambda *a, **k: None)
    dlg._clear_cache()
    assert [e.source for e in media.cache_entries()] == [os.path.abspath(a)]
    assert "1 decoded file\n" in dlg.cache_info.text(), dlg.cache_info.text()
    print("ok  Clear cache… keeps the open show's file")

    # a limit, saved; the main window trims in the background, keeping the show's file
    media.load_audio(b, RATE)
    age(b, RATE, 5000)
    dlg.cache_limit.setCurrentIndex(dlg.cache_limit.findData(2))
    dlg.apply()
    assert settings.cache_limit_gb == 2 and Settings().cache_limit_gb == 2
    w.media.cache_limit = 1                        # as if the cache were over 2 GB
    w.media.trim_cache()
    assert wait(app, 10, lambda: len(media.cache_entries()) == 1)
    assert media.cache_entries()[0].source == os.path.abspath(a)
    print("ok  size limit saved; trimming removes old files, never the open show's")
    w.media.cache_limit = 0
    w.close()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    dark_palette(app)
    test_media()
    test_ui()
    print("all cache tests passed")


if __name__ == "__main__":
    main()
