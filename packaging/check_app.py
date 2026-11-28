"""Run the built app's self-test (used by the GitHub build).

    python packaging/check_app.py [--video]

Starts the packaged program (not the source code) with --self-test, prints
its report and fails if something is missing.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    if sys.platform == "darwin":
        exe = ROOT / "dist" / "OpenCuePlayer.app" / "Contents" / "MacOS" / "OpenCuePlayer"
    elif sys.platform.startswith("win"):
        exe = ROOT / "dist" / "OpenCuePlayer" / "OpenCuePlayer.exe"
    else:
        exe = ROOT / "dist" / "OpenCuePlayer" / "OpenCuePlayer"
    report = ROOT / "build" / ("selftest-video.txt" if "--video" in sys.argv else "selftest.txt")
    report.parent.mkdir(parents=True, exist_ok=True)
    report.unlink(missing_ok=True)
    cmd = [str(exe), f"--self-test={report}"] + (["--video"] if "--video" in sys.argv else [])
    print(" ".join(cmd), flush=True)
    try:
        code = subprocess.run(cmd, timeout=240).returncode
    except subprocess.TimeoutExpired:
        print("the app did not finish its self-test within 4 minutes")
        return 1
    if report.exists():
        print(report.read_text(encoding="utf-8"))
    else:
        print(f"no report written (exit code {code})")
        return 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())
