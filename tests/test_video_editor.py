"""Video editor in the cue panel: filmstrip, trims, fades, preview, play from a point, seek.

Needs ffmpeg and libmpv; runs under xvfb-run:
    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_video_editor
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-vedit-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

from PySide6.QtCore import QPoint, Qt                          # noqa: E402
from PySide6.QtTest import QTest                               # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox        # noqa: E402

from opencue.app import dark_palette                           # noqa: E402
from opencue.ui import KeyFilter, MainWindow, Settings         # noqa: E402

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def make_media():
    src = TMP / "src"
    src.mkdir()
    ff("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=12",
       "-f", "lavfi", "-i", "sine=f=330:d=12", "-shortest",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src / "Opening video.mp4"))
    ff("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=6",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src / "Silent clip.mp4"))
    ff("-f", "lavfi", "-i", "testsrc2=size=800x450:rate=1", "-frames:v", "1", str(src / "Title card.png"))
    return [str(src / "Opening video.mp4"), str(src / "Silent clip.mp4"), str(src / "Title card.png")]


def main():
    if not shutil.which("ffmpeg"):
        print("skip: ffmpeg not installed")
        return
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)
    s = Settings()
    s.video_windowed = True
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.show()

    def wait(sec, until=None):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.01)
        return until is None

    files = make_media()
    w.add_files(files, None, 0)
    video, silent, still = w.show_.cues
    assert wait(20, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    insp, wave = w.inspector, w.inspector.wave

    # filmstrip + soundtrack appear for the selected video
    w.tree.setCurrentItem(w.items[video.id])
    assert wait(30, lambda: video.path in w.media.visuals), w.media.visual_errors
    wait(0.2)
    assert wave.loaded and len(wave.thumbs) == 32 and wave.peaks is not None
    assert abs(wave.duration - 12.0) < 0.2 and insp.preview_box.isVisible()
    assert wait(5, lambda: insp.preview.pixmap() is not None and not insp.preview.pixmap().isNull())
    print("ok  video cue shows a filmstrip, its soundtrack and a preview picture")

    # trims and fades, like audio
    wave.trimsChanged.emit(2.0, 10.0, 1.5, 2.0)
    wait(0.1)
    assert (video.start, video.end, video.fade_in, video.fade_out) == (2.0, 10.0, 1.5, 2.0)
    assert abs(insp.start.value() - 2.0) < 1e-6 and abs(insp.end.value() - 10.0) < 1e-6
    assert w.items[video.id].text(6) == "0:08.0", w.items[video.id].text(6)     # Length column
    assert insp._preview_t == 2.0                                     # preview shows the new start
    print("ok  drag trims and fades on the filmstrip")

    # click the strip: green point + exact preview frame
    a = wave._area()
    x = int(a.left() + 6.0 / wave.duration * a.width())
    y = int(a.top() + 20)
    QTest.mouseClick(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y))
    assert wave.cursor is not None and abs(wave.cursor - 6.0) < 0.1, wave.cursor
    want = insp._preview_t
    got = []
    w.media.frameReady.connect(lambda p, t, d: got.append(t))
    assert wait(10, lambda: want in got), (want, got)
    w.grab().save(str(SHOTS / "11-video-editor.png"))
    print("ok  click the strip: green point and the exact frame in the preview")

    # ▶ Play starts at the green point; clicking while it plays jumps there
    insp.play_btn.click()
    assert wait(5, lambda: video.id in w.video.status())
    wait(0.5)
    el = w.video.status()[video.id][0]
    assert 3.5 < el < 5.5, el                       # 6 s in the file = 4 s after the start trim
    g = w.video.screens[0].last_g[0]
    assert g == 1.0, g                               # past the fade-in: full picture at once
    assert wave.play_pos is not None
    x = int(a.left() + 3.0 / wave.duration * a.width())
    QTest.mouseClick(wave, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y))
    wait(0.8)
    el = w.video.status()[video.id][0]
    assert 0.8 < el < 2.5, el                       # jumped back to ~3 s in the file
    w.panic()
    assert wait(3, lambda: not w.video.status())
    print("ok  play from the green point; click while playing jumps there")

    # GO plays from the start trim with the fade-in
    wave.set_cursor(None)
    w.tree.setCurrentItem(w.items[video.id])
    wait(0.4)
    w.go()
    assert wait(5, lambda: video.id in w.video.status())
    wait(0.3)
    g = w.video.screens[0].last_g[0]
    assert 0.0 <= g < 0.6, g                         # still fading in
    w.panic()
    assert wait(3, lambda: not w.video.status())
    print("ok  GO plays from the start trim, fading in")

    # a video without sound: frames only
    w.tree.setCurrentItem(w.items[silent.id])
    assert wait(30, lambda: silent.path in w.media.visuals)
    wait(0.2)
    assert wave.loaded and wave.thumbs and wave.peaks is None
    print("ok  silent video: filmstrip only")

    # a still image: picture in the preview, no trims
    w.tree.setCurrentItem(w.items[still.id])
    wait(0.2)
    assert not wave.loaded and not insp.start.isEnabled()
    assert insp.preview.pixmap() is not None and not insp.preview.pixmap().isNull()
    print("ok  still image: shown in the preview")

    # undo a video trim
    w.tree.setCurrentItem(w.items[video.id])
    w._commit_undo()
    wave.trimsChanged.emit(4.0, 10.0, 1.5, 2.0)
    w._commit_undo()
    w.undo()
    assert w.show_.find(video.id).start == 2.0
    print("ok  undo a video trim")

    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Discard)
    w.close()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all video editor tests passed")


if __name__ == "__main__":
    main()
