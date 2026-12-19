"""Build the Open Cue Player app icon set (GO ring, Multiprods gradient).

Needs rsvg-convert (sudo apt install librsvg2-bin). Run:  python3 build_icons.py
then copy the results where the app uses them:
  macos/OpenCuePlayer.icns, windows/OpenCuePlayer.ico  -> packaging/icons/
  png/open-cue-player-<16..512>.png, open-cue-player.svg -> opencue/icons/
  open-cue-player-macos.svg rendered at 512 px          -> opencue/icons/open-cue-player-macos-512.png

Outputs into ./out/open-cue-player-icons/:
  open-cue-player.svg            master, full tile (Linux scalable / general use)
  open-cue-player-macos.svg      master with macOS margins + shadow
  macos/OpenCuePlayer.icns       for the Mac app bundle
  windows/OpenCuePlayer.ico      for the Windows exe
  linux/hicolor/<N>x<N>/apps/open-cue-player.png + scalable svg
  linux/open-cue-player.desktop  launcher template
  png/open-cue-player-<N>.png    loose PNGs
"""
import os
import shutil
import struct
import subprocess

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out", "open-cue-player-icons")

DEFS = """
<linearGradient id="g" gradientUnits="userSpaceOnUse" x1="10" y1="62" x2="90" y2="38">
  <stop offset="0.1" stop-color="#4A9BFF"/><stop offset="0.5" stop-color="#A98BF5"/><stop offset="0.9" stop-color="#FF3B33"/>
</linearGradient>
<linearGradient id="t" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="100">
  <stop offset="0" stop-color="#2b2f38"/><stop offset="1" stop-color="#13151a"/>
</linearGradient>"""

# Design in a 100-unit box. "small" = heavier strokes for 16-32 px.
ART = {
    "large": """
  <rect width="100" height="100" rx="22" fill="url(#t)"/>
  <rect x="0.75" y="0.75" width="98.5" height="98.5" rx="21.25" fill="none" stroke="#fff" stroke-opacity="0.08" stroke-width="1.5"/>
  <circle cx="50" cy="50" r="33" fill="none" stroke="url(#g)" stroke-width="7"/>
  <path d="M44 37 L44 63 L66 50 Z" fill="url(#g)" stroke="url(#g)" stroke-width="5" stroke-linejoin="round"/>""",
    "small": """
  <rect width="100" height="100" rx="22" fill="url(#t)"/>
  <circle cx="50" cy="50" r="31" fill="none" stroke="url(#g)" stroke-width="10"/>
  <path d="M42 34 L42 66 L69 50 Z" fill="url(#g)" stroke="url(#g)" stroke-width="6" stroke-linejoin="round"/>""",
}


def svg_square(variant: str, margin: float) -> str:
    """Tile filling the canvas, with `margin` (fraction) on each side."""
    s = 1024 * (1 - 2 * margin) / 100
    off = 1024 * margin
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
<title>Open Cue Player</title>
<defs>{DEFS}</defs>
<g transform="translate({off:.2f} {off:.2f}) scale({s:.4f})">{ART[variant]}
</g>
</svg>
"""


def svg_macos(variant: str) -> str:
    """Apple's grid: 824 px tile centred on a 1024 canvas, soft drop shadow."""
    s = 824 / 100
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
<title>Open Cue Player</title>
<defs>{DEFS}
<filter id="sh" x="-20%" y="-20%" width="140%" height="140%">
  <feGaussianBlur in="SourceAlpha" stdDeviation="14"/>
  <feOffset dy="12" result="b"/>
  <feComponentTransfer><feFuncA type="linear" slope="0.35"/></feComponentTransfer>
  <feMerge><feMergeNode/><feMergeNode in="SourceGraphic"/></feMerge>
</filter>
</defs>
<g filter="url(#sh)"><g transform="translate(100 100) scale({s:.4f})">{ART[variant]}
</g></g>
</svg>
"""


def render(svg_text: str, size: int, path: str):
    tmp = path + ".svg"
    with open(tmp, "w") as f:
        f.write(svg_text)
    subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size), "-o", path, tmp], check=True)
    os.remove(tmp)


def png_bytes(svg_text: str, size: int, workdir: str) -> bytes:
    p = os.path.join(workdir, f"_{size}_{abs(hash(svg_text)) % 10**8}.png")
    render(svg_text, size, p)
    with open(p, "rb") as f:
        data = f.read()
    os.remove(p)
    return data


def pick(size: int) -> str:
    return "small" if size <= 32 else "large"


def build_ico(path: str, work: str):
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    images = []
    for n in sizes:
        margin = 0 if n <= 32 else 0.02
        images.append((n, png_bytes(svg_square(pick(n), margin), n, work)))
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, blobs = b"", b""
    for n, data in images:
        dim = 0 if n >= 256 else n
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        blobs += data
    with open(path, "wb") as f:
        f.write(header + entries + blobs)


def build_icns(path: str, work: str):
    # (type, pixel size, art variant chosen by the point size it represents)
    table = [
        (b"icp4", 16, "small"), (b"ic11", 32, "small"),
        (b"icp5", 32, "small"), (b"ic12", 64, "small"),
        (b"icp6", 64, "large"),
        (b"ic07", 128, "large"), (b"ic13", 256, "large"),
        (b"ic08", 256, "large"), (b"ic14", 512, "large"),
        (b"ic09", 512, "large"), (b"ic10", 1024, "large"),
    ]
    body = b""
    for ostype, px, variant in table:
        data = png_bytes(svg_macos(variant), px, work)
        body += ostype + struct.pack(">I", 8 + len(data)) + data
    with open(path, "wb") as f:
        f.write(b"icns" + struct.pack(">I", 8 + len(body)) + body)


DESKTOP = """[Desktop Entry]
Type=Application
Name=Open Cue Player
GenericName=Cue Player
Comment=Play sound and video cues for theater and live shows
Icon=open-cue-player
Exec=open-cue-player %f
Terminal=false
Categories=AudioVideo;Audio;Video;Player;
MimeType=application/x-opencue-show;
StartupWMClass=OpenCuePlayer
"""


def main():
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    work = os.path.join(OUT, "_work")
    for d in ("macos", "windows", "png", "linux/hicolor/scalable/apps", work):
        os.makedirs(os.path.join(OUT, d), exist_ok=True)

    with open(os.path.join(OUT, "open-cue-player.svg"), "w") as f:
        f.write(svg_square("large", 0.02))
    with open(os.path.join(OUT, "open-cue-player-macos.svg"), "w") as f:
        f.write(svg_macos("large"))
    shutil.copy(os.path.join(OUT, "open-cue-player.svg"),
                os.path.join(OUT, "linux/hicolor/scalable/apps/open-cue-player.svg"))

    for n in (16, 22, 24, 32, 48, 64, 128, 256, 512, 1024):
        margin = 0 if n <= 32 else 0.02
        svg = svg_square(pick(n), margin)
        render(svg, n, os.path.join(OUT, "png", f"open-cue-player-{n}.png"))
        if n <= 512:
            d = os.path.join(OUT, f"linux/hicolor/{n}x{n}/apps")
            os.makedirs(d, exist_ok=True)
            render(svg, n, os.path.join(d, "open-cue-player.png"))

    with open(os.path.join(OUT, "linux/open-cue-player.desktop"), "w") as f:
        f.write(DESKTOP)

    build_ico(os.path.join(OUT, "windows/OpenCuePlayer.ico"), work)
    build_icns(os.path.join(OUT, "macos/OpenCuePlayer.icns"), work)
    shutil.rmtree(work)
    print("done:", OUT)


if __name__ == "__main__":
    main()
