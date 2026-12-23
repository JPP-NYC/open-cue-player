"""Help ▸ Check for Updates: is there a newer release than the one running?

Only asks when the user does. The answer arrives through Qt's event loop, so nothing
waits for the network, and Qt uses the system's own certificates (the packaged Mac
and Windows apps have none of their own for Python).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

REPO = "JPP-NYC/open-cue-player"            # where versions are tagged and released
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
TIMEOUT_MS = 10_000


def parse_version(text) -> tuple[int, ...] | None:
    """'v0.18.1' -> (0, 18, 1). Zeros at the end don't count: 0.18.0 is 0.18."""
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", str(text).strip())
    if m is None:
        return None
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(latest: str, running: str) -> bool:
    a, b = parse_version(latest), parse_version(running)
    return a is not None and b is not None and a > b


def git_source(root: Path) -> str | None:
    """The GitHub "owner/name" this copy was cloned from; "" if it is a git copy from
    somewhere else, None if it isn't a git copy (a download)."""
    if not (root / ".git").exists():
        return None
    try:
        config = (root / ".git" / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:                         # (a git worktree: .git is a file)
        return ""
    m = re.search(r'^\[remote "origin"\][^\[]*?^\s*url\s*=\s*\S*github\.com[:/]([\w.-]+/[\w.-]+)',
                  config, re.MULTILINE)
    return m.group(1).removesuffix(".git") if m else ""


def how_to_update() -> str:
    """What to do about a newer version, for the way this copy was installed."""
    source = None if getattr(sys, "frozen", False) else git_source(Path(__file__).resolve().parents[1])
    if source is None:
        return "Download it from the Releases page, and replace this copy with it."
    if source.lower() == REPO.lower():
        return "This copy came from git: run “git pull” in its folder, then start it again."
    where = source or "another git repository"
    return (f"This copy came from {where}, not straight from {REPO}. Once the new version "
            f"has been merged there, run “git pull” in its folder and start it again.")


class UpdateChecker(QObject):
    found = Signal(str)                     # the newest released version, like "0.18.3"
    failed = Signal(str)                    # why it couldn't be found out

    def __init__(self, parent=None, url: str = LATEST_URL):
        super().__init__(parent)
        self.url = url
        self._net = QNetworkAccessManager(self)
        self._reply: QNetworkReply | None = None

    def check(self) -> bool:
        """Start asking. False if an earlier check is still waiting for its answer."""
        if self._reply is not None:
            return False
        req = QNetworkRequest(QUrl(self.url))
        req.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, "OpenCuePlayer")
        req.setRawHeader(b"Accept", b"application/vnd.github+json")
        req.setTransferTimeout(TIMEOUT_MS)
        self._reply = self._net.get(req)
        self._reply.finished.connect(self._finished)
        return True

    def _finished(self):
        reply, self._reply = self._reply, None
        reply.deleteLater()
        if reply.error() != QNetworkReply.NetworkError.NoError:
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            self.failed.emit(f"GitHub answered with error {status}." if status else
                             "Could not reach GitHub. Is this computer online?")
            return
        try:
            tag = json.loads(bytes(reply.readAll()))["tag_name"]
        except (ValueError, KeyError, TypeError):
            tag = ""
        if parse_version(tag) is None:
            self.failed.emit("GitHub's answer had no version number in it.")
        else:
            self.found.emit(tag.strip().removeprefix("v"))
