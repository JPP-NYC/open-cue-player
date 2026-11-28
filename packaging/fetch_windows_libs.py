"""Download libmpv and ffmpeg for the Windows build (run on GitHub Actions).

    python packaging/fetch_windows_libs.py build/bin

Uses the GitHub command-line tool (gh) that GitHub's machines have.
  libmpv-2.dll        from shinchiro/mpv-winbuild-cmake (newest build)
  ffmpeg, ffprobe     from BtbN/FFmpeg-Builds (newest release, GPL, shared DLLs)
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def download(repo: str, pattern: str, tag: str | None, into: Path) -> Path:
    cmd = ["gh", "release", "view"] + ([tag] if tag else []) + ["-R", repo, "--json", "tagName,assets"]
    info = json.loads(subprocess.check_output(cmd))
    names = [a["name"] for a in info["assets"]]
    hits = sorted(n for n in names if re.fullmatch(pattern, n))
    if not hits:
        print("\n".join(names))
        raise SystemExit(f"no file matching {pattern} in {repo} {info['tagName']}")
    name = hits[-1]
    print(f"{repo} {info['tagName']}: {name}", flush=True)
    subprocess.run(["gh", "release", "download", info["tagName"], "-R", repo,
                    "-p", name, "-D", str(into), "--clobber"], check=True)
    return into / name


def main() -> int:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp())

    mpv7z = download("shinchiro/mpv-winbuild-cmake", r"mpv-dev-x86_64-\d{8}-git-[0-9a-f]+\.7z", None, tmp)
    subprocess.run(["7z", "e", str(mpv7z), "libmpv-2.dll", f"-o{out}", "-y"], check=True)

    ffzip = download("BtbN/FFmpeg-Builds",
                     r"ffmpeg-n\d+(\.\d+)*-latest-win64-gpl-shared-\d+(\.\d+)*\.zip", "latest", tmp)
    with zipfile.ZipFile(ffzip) as z:
        for m in z.namelist():
            parts = m.split("/")
            if len(parts) == 3 and parts[1] == "bin" and parts[2].lower().endswith((".exe", ".dll")) \
                    and parts[2].lower() != "ffplay.exe":
                with z.open(m) as src, open(out / parts[2], "wb") as dst:
                    shutil.copyfileobj(src, dst)

    files = sorted(p.name for p in out.iterdir())
    print("helpers:", ", ".join(files))
    for need in ("libmpv-2.dll", "ffmpeg.exe", "ffprobe.exe"):
        if need not in files:
            raise SystemExit(f"{need} is missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
