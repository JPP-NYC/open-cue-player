"""Color themes: eleven colors each. Everything else the app paints is worked out from them.

`Palette` is one theme; `roles()` turns it into the full list of colors that
theme.py's looks have. To add a theme, add one `Palette` to PALETTES: tests/test_core.py
then checks that its text can be read and its cue states can be told apart.

What a color means never changes with the theme: GO is the theme's green, STOP its red,
a playing cue its blue, a fading one its orange, the cue on standby its yellow.

The colors come from ccthemes (https://github.com/livlign/ccthemes) and its sister project
PoshPalette (https://github.com/livlign/posh-palette), both under the MIT License:

    Copyright (c) ccthemes contributors
    Copyright (c) PoshPalette contributors

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
"""

from __future__ import annotations

import colorsys
from dataclasses import dataclass

BLACK, WHITE = "#000000", "#ffffff"


@dataclass(frozen=True)
class Palette:
    label: str
    bg: str
    text: str
    dim: str
    red: str
    orange: str
    yellow: str
    green: str
    blue: str
    purple: str
    pink: str
    accent: str          # selected things, ticked boxes, links

    @property
    def light(self) -> bool:
        return luminance(self.bg) > 0.4


#                label               bg         text       dim        red        orange     yellow
#                                    green      blue       purple     pink       accent
PALETTES = {
    "dracula": Palette("Dracula", "#282a36", "#f8f8f2", "#6272a4", "#ff5555", "#ffb86c", "#f1fa8c",
                       "#50fa7b", "#6272a4", "#bd93f9", "#ff79c6", "#bd93f9"),
    "nord": Palette("Nord", "#2e3440", "#d8dee9", "#4c566a", "#bf616a", "#d18a74", "#ebcb8b",
                    "#a3be8c", "#81a1c1", "#b48ead", "#b48ead", "#88c0d0"),
    "gruvbox": Palette("Gruvbox Dark", "#282828", "#ebdbb2", "#928374", "#cc241d", "#fe8019", "#d79921",
                       "#98971a", "#458588", "#b16286", "#d3869b", "#d79921"),
    "tokyo-night": Palette("Tokyo Night", "#1a1b26", "#c0caf5", "#414868", "#f7768e", "#ff9e64", "#e0af68",
                           "#9ece6a", "#7aa2f7", "#bb9af7", "#bb9af7", "#7aa2f7"),
    "catppuccin-mocha": Palette("Catppuccin Mocha", "#1e1e2e", "#cdd6f4", "#585b70", "#f38ba8", "#fab387",
                                "#f9e2af", "#a6e3a1", "#89b4fa", "#cba6f7", "#f5c2e7", "#cba6f7"),
    "solarized-dark": Palette("Solarized Dark", "#002b36", "#839496", "#586e75", "#dc322f", "#e96630",
                              "#b58900", "#859900", "#268bd2", "#6c71c4", "#d33682", "#2aa198"),
    "catppuccin-latte": Palette("Catppuccin Latte", "#eff1f5", "#4c4f69", "#6c6f85", "#d20f39", "#fe640b",
                                "#df8e1d", "#40a02b", "#1e66f5", "#8839ef", "#ea76cb", "#8839ef"),
    "github-light": Palette("GitHub Light", "#ffffff", "#24292f", "#959da5", "#d73a49", "#e36209",
                            "#dbab09", "#28a745", "#0366d6", "#5a32a3", "#ea4aaa", "#0366d6"),
    "solarized-light": Palette("Solarized Light", "#fdf6e3", "#657b83", "#586e75", "#dc322f", "#c24815",
                               "#b58900", "#859900", "#268bd2", "#6c71c4", "#d33682", "#2aa198"),
    "rose-pine-dawn": Palette("Rosé Pine Dawn", "#faf4ed", "#575279", "#9893a5", "#b4637a", "#d7827e",
                              "#ea9d34", "#286983", "#56949f", "#907aa9", "#d7827e", "#907aa9"),
    "matcha-zen": Palette("Matcha Zen", "#f5f7ea", "#354029", "#97a887", "#c2452a", "#ac581d", "#927000",
                          "#4e8c2e", "#2e7c78", "#7e5ba6", "#7e5ba6", "#4e8c2e"),
    "frostbyte": Palette("Frostbyte", "#eef5fc", "#283645", "#93a4b6", "#c2384f", "#9a5220", "#876010",
                         "#2e7a56", "#1a66be", "#5552cc", "#5552cc", "#1a7e9e"),
}


# ------------------------------------------------------------------ color arithmetic

def _rgb(c: str) -> tuple[float, ...]:
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def mix(a: str, b: str, t: float) -> str:
    """`a` with `t` (0-1) of `b` in it."""
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(_rgb(a), _rgb(b)))


def luminance(c: str) -> float:
    lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (x / 255 for x in _rgb(c))]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    """WCAG contrast, 1 (the same) to 21 (black on white). Text wants 4.5, big shapes 3."""
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def readable(c: str, on: list[str], need: float) -> str:
    """`c`, moved toward white or black only as far as it takes to show on every color of `on`."""
    towards = max((WHITE, BLACK), key=lambda end: min(contrast(end, b) for b in on))
    for step in range(0, 51):
        out = mix(c, towards, step / 50)
        if min(contrast(out, b) for b in on) >= need:
            return out
    return towards


def family(c: str, lo: float, hi: float, full: tuple = (0.5, 0.72), light: float | None = None) -> str:
    """`c` as the fill of a cue state: its hue kept between `lo` and `hi` degrees and its
    saturation in `full`, so it can be named at a glance and doesn't glare. A theme's "green" can be olive or nearly blue,
    and its pastels turn to grey when darkened; GO still has to be green."""
    h, li, s = colorsys.rgb_to_hls(*(v / 255 for v in _rgb(c)))
    deg = (h * 360 + 180) % 360 - 180                      # -180..180: reds sit around 0
    if deg < min(lo, 0) - 60:                              # purples, seen from blue
        deg += 360
    deg = min(hi, max(lo, deg))
    rgb = colorsys.hls_to_rgb((deg % 360) / 360, li if light is None else light, min(full[1], max(full[0], s)))
    return "#%02x%02x%02x" % tuple(round(v * 255) for v in rgb)


def fill(c: str, need: float = 5.0) -> str:
    """`c`, darkened (not greyed) until white words show on it."""
    h, li, s = colorsys.rgb_to_hls(*(v / 255 for v in _rgb(c)))
    while True:
        out = "#%02x%02x%02x" % tuple(round(v * 255) for v in colorsys.hls_to_rgb(h, li, s))
        if contrast(out, WHITE) >= need or li <= 0:
            return out
        li -= 0.01


def ink(p: Palette, on: str) -> str:
    """Words on a filled `on`: black or white, with a little of the theme's own dark or light."""
    ends = sorted((p.bg, p.text), key=luminance)
    best = max((mix(BLACK, ends[0], 0.3), mix(WHITE, ends[1], 0.3)), key=lambda c: contrast(c, on))
    return readable(best, [on], 4.5)


# ------------------------------------------------------------------ a theme's full list

def roles(p: Palette) -> dict[str, str]:
    """Every color of theme.py's looks, for this theme."""
    light = p.light

    def shade(t: float) -> str:                   # the background, a step toward the text
        return mix(p.bg, p.text, t)

    window, panel = (shade(0.07), shade(0.035)) if light else (p.bg, shade(0.04))
    base, alt = (p.bg, shade(0.025)) if light else (mix(p.bg, BLACK, 0.12), mix(p.bg, BLACK, 0.02))
    field = mix(p.bg, WHITE, 0.6) if light else shade(0.08)
    button, hover = shade(0.10), shade(0.17)
    film = shade(0.12) if light else mix(p.bg, BLACK, 0.6)
    grounds = [window, panel, base, alt, field, film]

    def words(c: str, need: float = 4.5, *more: str) -> str:
        return readable(c, grounds + list(more), need)

    text = words(p.text, 7.0, button, hover)
    red, orange, yellow, green, blue, purple = (
        words(c) for c in (p.red, p.orange, p.yellow, p.green, p.blue, p.purple))
    amber = words(p.yellow, 3.0)                  # lines and handles
    blue_line = words(p.blue, 3.0)

    # the rows and boxes of a cue's states
    play = fill(family(p.blue, 185, 235))
    fade = readable(family(p.orange, 18, 34, (0.8, 1.0), 0.6 if light else None), [BLACK], 8.0)
    gold = family(p.yellow, 42, 54, (0.7, 1.0), 0.5)
    standby = mix(base, gold, 0.40 if light else 0.30)
    # GO is a little darker than STOP: they stay apart for eyes that mix up red and green
    go, stop = fill(family(p.green, 90, 160), 6.5), fill(family(p.red, -20, 8))
    aud = mix(base, p.purple, 0.32)
    wait = shade(0.14)
    now_bg = mix(window, p.blue, 0.16 if light else 0.20)
    now_track = mix(now_bg, p.text if light else BLACK, 0.12 if light else 0.35)
    on_now = [now_bg, now_track]
    sbx_bg = mix(window, gold, 0.25) if light else mix(window, p.yellow, 0.12)
    sbx_text = readable(p.text, [sbx_bg], 7.0)
    bar_a, bar_v = fill(p.blue), fill(p.purple)
    event = words(p.orange, 3.0)
    marker = words(p.pink, 3.0)

    return dict(
        window=window, panel=panel, base=base, alt=alt, field=field, film_bg=film,
        button=button, button_hover=hover, border=shade(0.28 if light else 0.18), grid=shade(0.12),
        scroll=shade(0.32), text=text, dim=words(mix(p.text, p.dim, 0.5), 4.5, button),
        faint=words(p.dim), disabled=readable(p.dim, [panel, button], 2.4),
        group_bg=mix(base, p.blue, 0.13), group_line=words(mix(p.blue, p.dim, 0.5), 3.0),
        accent=p.accent, accent_text=ink(p, p.accent),
        error=red, warn=orange, ok=green, error_cell_bg="", error_cell_fg="",
        play_bg=play, play_fg=WHITE, fade_bg=fade, fade_fg=ink(p, fade),
        sb_bg=standby, sb_fg=readable(p.text, [standby], 7.0), wait_bg=wait,
        wait_fg=readable(p.text, [wait], 5.0), aud_bg=aud, aud_fg=readable(p.text, [aud], 5.0),
        go_bg=go, go_fg=WHITE, go_line="", stop_bg=stop, stop_fg=WHITE, stop_line="",
        pause_bg=shade(0.14), pause_fg=text, pause_line=shade(0.32),
        resume_bg=fade, resume_fg=ink(p, fade),
        undo_bg=shade(0.05), undo_fg=readable(p.dim, [shade(0.05)], 2.4), undo_line=shade(0.18),
        undo_on_bg=fill(p.purple), undo_on_fg=WHITE,
        banner_bg=mix(stop, BLACK, 0.2), banner_fg=WHITE, chip_bg=fill(p.orange), chip_fg=WHITE,
        badge_err=stop, badge_warn=fill(p.yellow), badge_fg=WHITE,
        now_bg=now_bg, now_line=blue_line, now_text=readable(p.text, on_now, 7.0),
        now_cap=readable(p.blue, on_now, 4.5), now_num=readable(mix(p.text, p.blue, 0.35), on_now, 4.5),
        now_track=now_track, now_fading=readable(p.orange, on_now, 4.5),
        now_play=readable(p.red, on_now, 3.0), now_video=readable(p.purple, on_now, 4.5),
        sbx_bg=sbx_bg, sbx_text=sbx_text, sbx_cap=readable(p.yellow, [sbx_bg], 4.5),
        sbx_hint=readable(mix(p.text, p.dim, 0.3), [sbx_bg], 4.5),
        wave=blue_line, wave_off=shade(0.25), wave_peak=mix(blue_line, base, 0.35), wave_core=blue,
        trim=amber, fade_line=text, playhead=words(p.red, 3.0),
        marker=marker, marker_text=ink(p, marker),
        tl_lane=panel, tl_line=WHITE, tl_audio=bar_a, tl_video=bar_v, tl_event=event, tl_sel=amber,
        tl_bar_text=WHITE, tl_wave=WHITE + "/130", tl_marker_text=readable(p.pink, [bar_a, bar_v], 4.0),
        m_track=shade(0.12), m_ok=words(p.green, 3.0), m_hot=amber, m_clip=words(p.red, 3.0),
        icon=text, icon_stop=red, then_none=words(p.green, 3.0), then_cont=blue_line,
        flag_on=readable(p.orange, [standby, button], 4.5), flag_bg=standby,
    )
