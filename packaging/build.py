"""Build the Mac app or the Windows program with PyInstaller, then zip it.

    python packaging/build.py --binary PATH [--binary PATH ...]

Each --binary is a helper to put inside the app: libmpv, ffmpeg, ffprobe
(and on Windows the DLLs ffmpeg needs).  The GitHub build (see
.github/workflows/build.yml) gathers them first.  Result:

    dist/OpenCuePlayer-<version>-mac.zip       (OpenCuePlayer.app)
    dist/OpenCuePlayer-<version>-windows.zip   (OpenCuePlayer folder with OpenCuePlayer.exe)
"""

from __future__ import annotations

import argparse
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "packaging"
NAME = "OpenCuePlayer"
BUNDLE_ID = "org.opencueplayer.OpenCuePlayer"

WINDOWS_README = """Open Cue Player {version} for Windows
=====================================

1. Keep this whole folder together (OpenCuePlayer.exe needs the _internal folder).
   Put it anywhere, for example in Documents.
2. Double-click OpenCuePlayer.exe.
3. The first time, Windows may say "Windows protected your PC".
   Click "More info", then "Run anyway". The app isn't signed yet; that's all
   the warning means.

Problems? Run  OpenCuePlayer.exe --self-test=report.txt  in this folder and
send report.txt, together with %LOCALAPPDATA%\\OpenCuePlayer\\OpenCuePlayer.log.

https://github.com/JPP-NYC/open-cue-player
"""


def version() -> str:
    text = (ROOT / "opencue" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__ = "([^"]+)"', text).group(1)


def short(v: str) -> str:
    return v[:-2] if v.endswith(".0") and v.count(".") == 2 else v


def macos_minimum(app: Path) -> str:
    """Oldest macOS the app runs on: the macOS of the machine that built it.

    Homebrew builds its libraries for the macOS it runs on (macOS 15 on
    GitHub), and the GitHub check runs the finished app on that same macOS.
    PySide6's files carry a newer label but load fine there, so labels are
    only listed, for information.
    """
    import platform
    found: dict[tuple, list] = {}
    for f in app.rglob("*"):
        if f.is_file() and not f.is_symlink() and (f.suffix in (".dylib", ".so") or os.access(f, os.X_OK)):
            out = subprocess.run(["otool", "-l", str(f)], capture_output=True, text=True).stdout
            for m in re.finditer(r"minos (\d+)\.(\d+)", out):
                found.setdefault((int(m.group(1)), int(m.group(2))), []).append(f.name)
    for ver in sorted(found, reverse=True)[:3]:
        names = sorted(set(found[ver]))
        print(f"  labeled macOS {ver[0]}.{ver[1]}: {len(names)} file(s), e.g. {', '.join(names[:8])}")
    major = int(platform.mac_ver()[0].split(".")[0])
    return f"{major}.0"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--binary", action="append", default=[], help="helper file to bundle")
    args = ap.parse_args()

    ver = version()
    dist, work = ROOT / "dist", ROOT / "build" / "pyinstaller"
    shutil.rmtree(dist, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
           "--name", NAME, "--paths", str(ROOT),
           "--distpath", str(dist), "--workpath", str(work), "--specpath", str(work),
           "--collect-submodules", "opencue",
           "--add-data", f"{ROOT / 'LICENSE'}{os.pathsep}.",
           "--add-data", f"{ROOT / 'opencue' / 'fonts'}{os.pathsep}opencue/fonts",
           "--add-data", f"{ROOT / 'opencue' / 'icons'}{os.pathsep}opencue/icons",
           "--add-data", f"{HERE / 'THIRD-PARTY.txt'}{os.pathsep}."]
    # the app icon: Finder / Dock on the Mac, Explorer / taskbar on Windows
    icon = HERE / "icons" / ("OpenCuePlayer.icns" if sys.platform == "darwin" else "OpenCuePlayer.ico")
    if icon.is_file():
        cmd += ["--icon", str(icon)]
    import importlib.util
    if importlib.util.find_spec("segno"):           # the web remote's QR code
        cmd += ["--hidden-import", "segno"]
    else:
        print("note: segno isn't installed, so this build shows no QR code")
    if importlib.util.find_spec("rtmidi"):          # MIDI on Mac and Windows
        cmd += ["--hidden-import", "rtmidi"]
    else:
        print("note: python-rtmidi isn't installed, so this build has no MIDI")
    if sys.platform == "darwin":
        cmd += ["--osx-bundle-identifier", BUNDLE_ID]
    for b in args.binary:
        p = Path(b).resolve()            # the real file, not a symlink
        if not p.is_file():
            raise SystemExit(f"missing helper: {b}")
        cmd += ["--add-binary", f"{p}{os.pathsep}."]
    cmd.append(str(HERE / "launch.py"))
    print(" ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)

    if sys.platform == "darwin":
        app = dist / f"{NAME}.app"
        plist = app / "Contents" / "Info.plist"
        info = plistlib.loads(plist.read_bytes())
        info.update({
            "CFBundleName": "Open Cue Player",
            "CFBundleDisplayName": "Open Cue Player",
            "CFBundleShortVersionString": ver,
            "CFBundleVersion": ver,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": macos_minimum(app),
            "NSMicrophoneUsageDescription":
                "Open Cue Player only plays sound, but it lists your audio interfaces.",
            "NSLocalNetworkUsageDescription":
                "Show control: Open Cue Player sends and receives OSC messages "
                "to and from consoles on your network.",
        })
        plist.write_bytes(plistlib.dumps(info))
        print(f"needs macOS {info['LSMinimumSystemVersion']} or newer", flush=True)
        # editing Info.plist breaks the signature: sign again (ad hoc, no Apple ID)
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        out = dist / f"{NAME}-{short(ver)}-mac.zip"
        subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app), str(out)],
                       check=True)
    else:
        folder = dist / NAME
        system = "windows" if sys.platform.startswith("win") else "linux"
        if system == "windows":
            (folder / "Read me first.txt").write_text(WINDOWS_README.format(version=ver),
                                                      encoding="utf-8")
        base = dist / f"{NAME}-{short(ver)}-{system}"
        out = Path(shutil.make_archive(str(base), "zip", root_dir=dist, base_dir=NAME))
    size = out.stat().st_size / 1e6
    print(f"built {out.name} ({size:.0f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
