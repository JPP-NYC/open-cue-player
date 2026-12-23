"""Help ▸ Check for Updates, against a small web server standing in for GitHub.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_updates
    python -m tests.test_updates --real       asks the real GitHub, and prints its answer
"""

import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-updates-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences
os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1"

from PySide6.QtCore import QCoreApplication, QTimer            # noqa: E402
from PySide6.QtGui import QAction                              # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox        # noqa: E402

from opencue import __version__                                # noqa: E402
from opencue.app import dark_palette                           # noqa: E402
from opencue.ui import MainWindow, Settings                    # noqa: E402
from opencue.updates import UpdateChecker, git_source, is_newer, parse_version  # noqa: E402

ANSWER = {"status": 200, "body": b""}


class FakeGitHub(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(ANSWER["status"])
        self.send_header("Content-Length", str(len(ANSWER["body"])))
        self.end_headers()
        self.wfile.write(ANSWER["body"])

    def log_message(self, *a):
        pass


def test_versions():
    assert parse_version("v0.18.1") == (0, 18, 1)
    assert parse_version("0.18.0") == parse_version("0.18") == (0, 18)
    assert parse_version("nightly") is None and parse_version(None) is None
    assert is_newer("0.18.10", "0.18.9") and is_newer("v0.19", "0.18.9")
    assert not is_newer("0.18.1", "0.18.1") and not is_newer("0.18", "0.18.1")


def test_git_source():
    root = TMP / "copy"
    root.mkdir()
    assert git_source(root) is None                 # a download
    (root / ".git").mkdir()
    config = root / ".git" / "config"
    for url, want in (("https://github.com/JPP-NYC/open-cue-player.git", "JPP-NYC/open-cue-player"),
                      ("git@github.com:someone/open-cue-player.git", "someone/open-cue-player"),
                      ("https://user:secret@github.com/someone/fork", "someone/fork"),
                      ("/a/folder", "")):
        config.write_text('[core]\n\tbare = false\n[remote "origin"]\n'
                          f'\tfetch = +refs/heads/*:refs/remotes/origin/*\n\turl = {url}\n'
                          '[remote "other"]\n\turl = https://github.com/not/this.git\n')
        assert git_source(root) == want, (url, git_source(root))


def ask_github() -> int:
    app = QCoreApplication(sys.argv)
    checker = UpdateChecker()
    checker.found.connect(lambda v: (print("newest release:", v), app.exit(0)))
    checker.failed.connect(lambda why: (print("no answer:", why), app.exit(1)))
    checker.check()
    return app.exec()


def main():
    if "--real" in sys.argv:
        return ask_github()
    test_versions()
    test_git_source()

    server = HTTPServer(("127.0.0.1", 0), FakeGitHub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/latest"

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    dark_palette(app)
    w = MainWindow(Settings())
    w.show()
    assert w.a_updates.menuRole() == QAction.MenuRole.ApplicationSpecificRole
    assert w.updates is None                        # nothing is asked until the user does

    end = time.monotonic() + 2                      # let the start-up messages pass
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)

    boxes = []

    def close_box():
        box = app.activeModalWidget()
        if isinstance(box, QMessageBox):
            boxes.append((box.text(), box.informativeText(), [b.text() for b in box.buttons()]))
            box.reject()
    closer = QTimer()
    closer.timeout.connect(close_box)
    closer.start(50)

    def check(status=200, body=b""):
        """Click the menu item; what the status line said, and the windows that opened."""
        ANSWER.update(status=status, body=body)
        boxes.clear()
        w.a_updates.trigger()
        assert "Checking" in w.statusBar().currentMessage()
        end = time.monotonic() + 10
        while w.updates._reply is not None:
            app.processEvents()
            assert time.monotonic() < end, "no answer"
            time.sleep(0.01)
        return w.statusBar().currentMessage(), list(boxes)

    def tag(name):
        return json.dumps({"tag_name": name}).encode()

    # the checker is made on the first click: make it here, so it asks the fake GitHub
    w.updates = UpdateChecker(w, url)
    w.updates.found.connect(w._update_answer)
    w.updates.failed.connect(w._update_failed)

    line, opened = check(body=tag("v99.1"))
    assert "99.1 is available" in line and len(opened) == 1, (line, opened)
    assert __version__ in opened[0][1] and any("Releases" in b for b in opened[0][2])

    line, opened = check(body=tag(f"v{__version__}"))
    assert "No newer" in line and len(opened) == 1 and len(opened[0][2]) == 1, (line, opened)

    # during a show: a line at the bottom, never a window that would take the GO key
    w.show_mode = True
    line, opened = check(body=tag("v99.1"))
    assert "99.1 is available" in line and not opened, (line, opened)
    w.show_mode = False
    boxes.clear()
    w.flash("")
    w._running.add("a cue")             # (straight to the answer: the window's timer
    w._update_answer("99.1")            # drops a cue that isn't really playing)
    w._running.clear()
    assert "99.1 is available" in w.statusBar().currentMessage() and not boxes, boxes

    for status, body, want in ((403, b"{}", "error 403"), (200, b"<html>", "no version"),
                               (200, b"[]", "no version"), (200, tag("nightly"), "no version")):
        line, opened = check(status, body)
        assert "Could not check" in line and want in line and not opened, (line, opened)

    server.shutdown()
    server.server_close()
    line, opened = check()
    assert "online" in line and not opened, (line, opened)

    # a second click while waiting doesn't ask twice
    assert w.updates.check() and not w.updates.check()

    w.close()
    print("test_updates: all OK")


if __name__ == "__main__":
    sys.exit(main())
