"""Full-screen video output, VLC-simple, built on libmpv.

Each screen gets its own player, so different video cues can play on
different screens at the same time (one video per screen).  The video window
opens when a cue starts and closes again when it stops or ends, unless
"keep a black screen up" is switched on (useful with a projector, so the
audience never sees the desktop).  Fades go to and from black by scaling the
picture, and the video's own sound fades along with it.

If libmpv isn't installed, `VideoOutput.available` is False and the app
keeps working for audio.

Two ways to put the picture on screen:

* native (Linux, Windows): mpv opens and closes its own window.
* embedded (macOS): libmpv can't open a window of its own there, so each
  screen gets a Qt OpenGL window and mpv draws into it through its render
  API.  OPENCUE_VIDEO=embedded (or native) picks one by hand, e.g. to test
  the Mac way on Linux.
"""

from __future__ import annotations

import math
import os
import struct
import sys
import time
import zlib

from PySide6.QtCore import QObject, Qt, QTimer, Signal

try:
    import mpv
    MPV_ERROR = None
except Exception as exc:          # libmpv missing
    mpv = None
    MPV_ERROR = str(exc).split(".")[0]

STILL_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff"}
PREVIEW_WIDTH = 480               # pixels: the copy for the VIDEO OUT box


def default_mode() -> str:
    mode = os.environ.get("OPENCUE_VIDEO", "").strip().lower()
    if mode in ("native", "embedded"):
        return mode
    return "embedded" if sys.platform == "darwin" else "native"


# ---------------------------------------------------------------- screen numbers
# The screen menu counts screens in Qt's order (primary first).  In native
# mode mpv picks its screen by number, and on Windows it counts monitors in
# Windows' own order (EnumDisplayMonitors), which can be different: with
# three monitors, "Screen 1" could open on a side monitor (issue #4).  So on
# Windows the menu's screen is matched to mpv's number by position.  Linux
# passes the number through unchanged, and macOS uses Qt's own windows.

def windows_monitors() -> list[tuple[int, int, int, int]]:
    """Monitor rectangles (left, top, right, bottom), in the order mpv
    numbers them on Windows."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                   ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, enum_proc, wintypes.LPARAM]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL
    rects: list[tuple[int, int, int, int]] = []

    def found(_mon, _dc, rect, _data):
        r = rect.contents
        rects.append((r.left, r.top, r.right, r.bottom))
        return True
    callback = enum_proc(found)
    if not user32.EnumDisplayMonitors(None, None, callback, 0):
        raise OSError("EnumDisplayMonitors failed")
    return rects


def match_monitor(geometry: tuple[int, int, int, int], scale: float,
                  monitors: list[tuple[int, int, int, int]]) -> int | None:
    """Which of `monitors` (left, top, right, bottom, in real pixels) is the
    Qt screen with this geometry (x, y, width, height)?

    Qt keeps a screen's top-left corner in real pixels and divides only its
    size by the display scaling, so the corner is matched first.  Failing
    that, the monitor that overlaps the screen most wins."""
    x, y, w, h = geometry
    for i, (left, top, _right, _bottom) in enumerate(monitors):
        if (left, top) == (x, y):
            return i
    w, h = round(w * scale), round(h * scale)
    best, best_area = None, 0
    for i, (left, top, right, bottom) in enumerate(monitors):
        ow = min(right, x + w) - max(left, x)
        oh = min(bottom, y + h) - max(top, y)
        if ow > 0 and oh > 0 and ow * oh > best_area:
            best, best_area = i, ow * oh
    return best


def mpv_screen(index: int) -> int:
    """mpv's number for the screen that the menu calls `index` (0 = Screen 1)."""
    if sys.platform != "win32" or index < 0:
        return index
    from PySide6.QtGui import QGuiApplication
    screens = QGuiApplication.screens()
    if index >= len(screens):
        return index
    try:
        monitors = windows_monitors()
    except Exception:
        return index
    sc = screens[index]
    g = sc.geometry()
    found = match_monitor((g.x(), g.y(), g.width(), g.height()), sc.devicePixelRatio(), monitors)
    return index if found is None else found


# Qt key -> mpv key name, for keys pressed while an embedded video window has focus
_MPV_KEY_NAMES = {
    Qt.Key.Key_Space: "SPACE", Qt.Key.Key_Return: "ENTER", Qt.Key.Key_Enter: "KP_ENTER",
    Qt.Key.Key_PageDown: "PGDWN", Qt.Key.Key_Escape: "ESC", Qt.Key.Key_P: "p",
}

_VIEW_CLASS = None


def _video_view(screen: "_Screen"):
    """A Qt OpenGL window that mpv draws into (embedded mode)."""
    global _VIEW_CLASS
    if _VIEW_CLASS is None:
        _VIEW_CLASS = _make_view_class()
    return _VIEW_CLASS(screen)


def _make_view_class():
    # imported here so the native mode (Linux, Windows) never loads OpenGL
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QGuiApplication, QImage, QOpenGLContext, QSurfaceFormat
    from PySide6.QtOpenGL import QOpenGLFramebufferObject
    from PySide6.QtOpenGLWidgets import QOpenGLWidget

    class VideoView(QOpenGLWidget):
        frameReady = Signal()

        def __init__(self, screen: "_Screen"):
            super().__init__(None)
            self.owner = screen
            self.ctx = None              # mpv render context, made once OpenGL is ready
            self.pending = None          # file to load once it is
            self.failed = False
            self._gpa = None
            self._small = None           # preview: the shrunk copy, on the graphics card
            self._reading = False
            self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
            self.setWindowTitle("Open Cue Player - Audition preview" if screen.index < 0
                                else f"Open Cue Player - Video (screen {screen.index + 1})")
            # mpv draws a black picture in a "compatibility" context (seen with
            # Mesa), and macOS only offers modern OpenGL as "core": ask for core.
            fmt = QSurfaceFormat()
            fmt.setVersion(3, 2)
            fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
            self.setFormat(fmt)
            if not screen.windowed:
                self.setCursor(Qt.CursorShape.BlankCursor)
            self.frameReady.connect(self.update, Qt.ConnectionType.QueuedConnection)

        # -------------------------------------------------- window

        def present(self) -> None:
            if self.isVisible():
                return
            s = self.owner
            screens = QGuiApplication.screens()
            if s.windowed or not 0 <= s.index < len(screens):
                self.resize(*((640, 360) if s.index < 0 else (960, 540)))
                self.show()
            else:
                target = screens[s.index]
                self.setScreen(target)
                self.setGeometry(target.geometry())
                self.showFullScreen()

        def conceal(self) -> None:
            self.pending = None
            self.hide()

        def release(self) -> None:
            """Free mpv's render context (before the player is destroyed), then go."""
            self.pending = None
            if self.ctx is not None:
                self.makeCurrent()
                try:
                    self.ctx.free()
                except Exception:
                    pass
                self.ctx = None
                self._small = None
                self.doneCurrent()
            self.hide()
            self.deleteLater()

        # -------------------------------------------------- OpenGL

        def initializeGL(self) -> None:
            p = self.owner.player
            if p is None or self.ctx is not None:
                return
            gl = QOpenGLContext.currentContext()

            def get_proc_address(_ctx, name):
                return gl.getProcAddress(name) or 0
            self._gpa = mpv.MpvGlGetProcAddressFn(get_proc_address)
            try:
                self.ctx = mpv.MpvRenderContext(
                    p, "opengl", opengl_init_params={"get_proc_address": self._gpa})
            except Exception as exc:
                self.failed = True
                self.owner.owner.error.emit(f"Could not open the video output: {exc}")
                return
            self.ctx.update_cb = self.frameReady.emit       # called from mpv's thread
            path, self.pending = self.pending, None
            if path is not None:
                self.owner.load_now(path)

        def paintGL(self) -> None:
            if self.ctx is None:
                return
            ratio = self.devicePixelRatioF()
            self.ctx.render(flip_y=True, opengl_fbo={
                "w": int(self.width() * ratio), "h": int(self.height() * ratio),
                "fbo": self.defaultFramebufferObject()})

        # -------------------------------------------------- preview

        def snapshot(self) -> None:
            """Copy the picture last drawn, for the VIDEO OUT box. Apart from
            the drawing itself: paintGL doesn't know about it. The graphics card
            shrinks the picture now, and it is read back a moment later, when
            that is done, so the app never waits for the card."""
            if self.ctx is None or self._reading or not self.isVisible():
                return
            t0 = time.perf_counter()
            ratio = self.devicePixelRatioF()
            w, h = int(self.width() * ratio), int(self.height() * ratio)
            if w < 1 or h < 1:
                return
            k = min(1.0, PREVIEW_WIDTH / w)
            size = QSize(max(1, round(w * k)), max(1, round(h * k)))
            self.makeCurrent()
            try:
                if self._small is None or self._small.size() != size:
                    self._small = QOpenGLFramebufferObject(size)
                # Outside paintGL, Qt's own blitFramebuffer(None) reads the
                # wrong picture (framebuffer 0), so ours is named here.
                gl = self.context().extraFunctions()
                gl.glBindFramebuffer(0x8CA8, self.defaultFramebufferObject())  # GL_READ_FRAMEBUFFER
                gl.glBindFramebuffer(0x8CA9, self._small.handle())             # GL_DRAW_FRAMEBUFFER
                gl.glBlitFramebuffer(0, 0, w, h, 0, 0, size.width(), size.height(),
                                     0x4000, 0x2601)      # GL_COLOR_BUFFER_BIT, GL_LINEAR
                gl.glBindFramebuffer(0x8D40, self.defaultFramebufferObject())  # GL_FRAMEBUFFER
                gl.glFlush()
            except Exception as exc:
                self.owner.owner.preview_error(str(exc))
                return
            finally:
                self.doneCurrent()
            self._reading = True
            self._blit_ms = (time.perf_counter() - t0) * 1000
            QTimer.singleShot(30, self._read_snapshot)

        def _read_snapshot(self) -> None:
            self._reading = False
            o = self.owner.owner
            if self.ctx is None or self._small is None or not self.isVisible() \
                    or o.preview_every <= 0:
                return
            t0 = time.perf_counter()
            self.makeCurrent()
            try:
                image = self._small.toImage().convertToFormat(QImage.Format.Format_RGB32)
            except Exception as exc:
                o.preview_error(str(exc))
                return
            finally:
                self.doneCurrent()
            ms = max(self._blit_ms, (time.perf_counter() - t0) * 1000)
            o.previewReady.emit(self.owner.index, image, ms)

        # -------------------------------------------------- keys and X

        def keyPressEvent(self, e) -> None:
            name = _MPV_KEY_NAMES.get(e.key())
            o = self.owner.owner
            if e.isAutoRepeat():
                return
            if name == "ESC":
                o.keyPressed.emit("stop")
            elif name == "p" and not (e.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):
                o.keyPressed.emit("pause")
            elif name in o.go_keys:
                shift = e.modifiers() & Qt.KeyboardModifier.ShiftModifier
                o.keyPressed.emit("fadego" if shift else "go")
            else:
                super().keyPressEvent(e)

        def closeEvent(self, e) -> None:        # the window's X (or Cmd+W)
            e.ignore()
            self.owner.owner._windowClosed.emit(self.owner.index)

    return VideoView


def match_audio_device(devices: list, name: str) -> str:
    """mpv's name for the sound device the audio settings call `name`
    (PortAudio's name), or "auto" (the system default).

    `devices` is mpv's audio-device-list: [{"name": "coreaudio/<uid>",
    "description": "MOTU M4"}, ...]. PortAudio and mpv describe a device
    the same way on macOS; Windows' MME cuts names at 31 characters, so a
    description that starts with the name counts too."""
    if not name:
        return "auto"
    want = name.strip().casefold()
    exact, prefix = None, None
    for d in devices or []:
        dev, desc = d.get("name", ""), (d.get("description") or "").strip().casefold()
        if not dev or dev == "auto" or not desc:
            continue
        if desc == want and exact is None:
            exact = dev
        elif prefix is None and desc.startswith(want):
            prefix = dev
    return exact or prefix or "auto"


def _curve(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x


def _black_png() -> str:
    """A small black image, shown to hold a black screen between cues."""
    # In the app's own cache folder, not the shared temp folder, where another
    # user of the computer could put a picture of their own under this name.
    from opencue.media import cache_dir
    path = str(cache_dir() / "opencue-black.png")
    if not os.path.exists(path):
        w = h = 16

        def chunk(tag, data):
            c = struct.pack(">I", len(data)) + tag + data
            return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
        with open(path, "wb") as f:
            f.write(png)
    return path


class _Screen:
    """One mpv player showing video on one screen."""

    def __init__(self, owner: "VideoOutput", index: int):
        self.owner = owner
        self.index = index
        self.player = None
        self.view = None              # embedded mode: the Qt window mpv draws into
        self.windowed = False
        self.cue: dict | None = None
        self.black = False            # showing the black hold image
        self.last_g = None
        self.dead = False

    # ------------------------------------------------------------ player

    def open(self) -> bool:
        if self.player is not None and not self.dead:
            return True
        self.close()
        o = self.owner
        # screen -1 is the audition preview: always a small window
        self.windowed = o.windowed or self.index < 0 or self.index >= o.screen_count
        opts = dict(
            input_default_bindings=False, input_vo_keyboard=True,
            osc=False, osd_level=0, load_scripts=False, ytdl=False,
            idle="yes", force_window="no", keep_open="no",
            image_display_duration="inf", cursor_autohide="always",
            hwdec="auto-safe",
            title=("Open Cue Player - Audition preview" if self.index < 0
                   else f"Open Cue Player - Video (screen {self.index + 1})"),
            keepaspect=True, volume_max=100,
        )
        if o.mode == "embedded":
            opts.update(vo="libmpv")          # we draw it in our own window
            # Through the render API, mpv keeps redrawing a cached copy of a
            # still image and misses our brightness changes, so a still with a
            # fade-in stayed black. Blending subtitles makes it redraw a still
            # from scratch each time (it does nothing else without subtitles).
            opts.update(blend_subtitles="yes")
        elif self.windowed:
            opts.update(fs=False, geometry="640x360" if self.index < 0 else "960x540")
        else:
            n = mpv_screen(self.index)        # Windows may number its monitors differently
            opts.update(fs=True, fs_screen=n, screen=n)
        # Advanced: extra mpv options, e.g. OPENCUE_MPV_OPTS="hwdec=no,vo=x11"
        for item in os.environ.get("OPENCUE_MPV_OPTS", "").split(","):
            if "=" in item:
                k, v = item.split("=", 1)
                opts[k.strip().replace("-", "_")] = v.strip()
        try:
            p = mpv.MPV(**opts)
        except Exception as exc:
            o.error.emit(f"Could not open the video output: {exc}")
            return False

        def key(name):
            def handler(state, *_):
                if state and state[0] in "dp":      # key down / press
                    o.keyPressed.emit(name)
            return handler
        index = self.index

        def closed(state, *_):                      # the window's X (or Alt+F4)
            if state and state[0] in "dp":
                o._windowClosed.emit(index)
        try:
            for k in o.go_keys:
                p.register_key_binding(k, key("go"))
                p.register_key_binding(f"Shift+{k}", key("fadego"))
            p.register_key_binding("ESC", key("stop"))
            p.register_key_binding("p", key("pause"))
            # Without this, mpv quits on X but keeps a frozen window up until
            # the player is destroyed.
            p.register_key_binding("CLOSE_WIN", closed)
        except Exception:
            pass

        @p.event_callback("shutdown")
        def _on_shutdown(_event):                   # player quit anyway: clean up from the main thread
            self.dead = True
            o._playerDied.emit(index)

        self.dead = False
        self.player = p
        self.last_g = None
        self.apply_audio_device()
        if o.mode == "embedded":
            try:
                self.view = _video_view(self)
            except Exception as exc:
                self.close()
                o.error.emit(f"Could not open the video output: {exc}")
                return False
        return True

    def apply_audio_device(self) -> None:
        """Send the video's sound where the audio settings say (the show output,
        or the audition device for the ▶ Play preview), not to the system default."""
        p = self.player
        if p is None:
            return
        o = self.owner
        name = o.audition_device if self.index < 0 else o.show_device
        try:
            dev = match_audio_device(p.audio_device_list, name) if name else "auto"
            if p.audio_device != dev:
                p.audio_device = dev
        except Exception:
            pass                         # an old libmpv: the system default it is

    def close(self) -> None:
        self.cue = None
        self.black = False
        view, self.view = self.view, None
        if view is not None:
            view.release()            # the render context must go before the player
        p, self.player = self.player, None
        if p is not None:
            try:
                p.terminate()
            except Exception:
                pass

    def load_now(self, path: str) -> None:
        try:
            self.player.loadfile(path, "replace")
        except Exception as exc:
            self.owner.error.emit(f"Video error: {exc}")

    def _load(self, path: str) -> None:
        """Start a file; in embedded mode, show our window first."""
        v = self.view
        if v is None:
            self.player.loadfile(path, "replace")
            return
        if v.failed:
            raise RuntimeError("the video window could not start OpenGL")
        v.present()
        if v.ctx is None:
            v.pending = path              # loaded as soon as OpenGL is ready
        else:
            self.player.loadfile(path, "replace")

    def go_idle(self) -> None:
        """Stop the player; its window closes (native) or we hide ours (embedded)."""
        if self.view is not None:
            self.view.conceal()
        self.player.command("stop")

    # ---------------------------------------------------------- playback

    def play(self, cue_id, path, start, end, level_db, fade_in, fade_out, from_pos=None) -> bool:
        if not self.open():
            return False
        p = self.player
        gain = 0.0 if level_db <= -60 else 10 ** (level_db / 20)
        is_still = path.lower().endswith(tuple(STILL_EXTS))
        first = from_pos if (from_pos is not None and from_pos > start and not is_still) else start
        if end is not None and first >= end - 0.05:
            first = start
        g0 = _curve((first - start) / fade_in) if fade_in > 0 else 1.0
        try:
            p["start"] = f"{first:.3f}" if first > 0 and not is_still else "none"
            p["end"] = f"{end:.3f}" if end is not None and not is_still else "none"
            p.pause = False
            self.last_g = None
            self.apply(g0, gain)
            self._load(path)
        except Exception as exc:
            self.owner.error.emit(f"Video error: {exc}")
            return False
        self.black = False
        self.cue = dict(id=cue_id, start=start, end=end, fade_in=fade_in,
                        fade_out=fade_out if not is_still else 0.0, gain=gain,
                        still=is_still, t0=None, stop=None, loaded=False,
                        t_go=time.monotonic())
        return True

    def stop(self, fade: float) -> None:
        if self.cue is None:
            return
        if fade <= 0.02:
            self.finish()
        elif self.cue["stop"] is None:
            self.cue["stop"] = (time.monotonic(), fade)

    def finish(self) -> None:
        """Cue is over: hold black, or close the window."""
        self.cue = None
        p = self.player
        if p is None:
            return
        try:
            p.pause = False
            self.apply(0.0, 0.0)
            if self.index >= 0 and (self.owner.keep_black or self.owner.manual_black):
                self.show_black()
            else:
                self.go_idle()          # the video window closes
                self.black = False
        except Exception:
            pass

    # ------------------------------------------------------------ pause

    def _pause_x(self, now: float) -> float:
        """Where the pause fade is: 1 = full sound, 0 = silent (held)."""
        c = self.cue
        if c.get("held"):
            return 0.0
        pz = c.get("pause")
        if not pz:
            return 1.0
        t0, length, x0, d = pz
        return min(1.0, max(0.0, x0 + d * (now - t0) / length))

    def _hold(self, now: float) -> None:
        c = self.cue
        c["held"] = True
        c["held_at"] = now
        c.pop("pause", None)
        try:
            self.player.pause = True          # the picture stays on this frame
        except Exception:
            pass

    def pause(self, fade: float) -> bool:
        """Fade the sound out, then freeze the picture. False if nothing to pause."""
        c = self.cue
        if c is None or self.player is None or c.get("held") or \
                (c.get("pause") and c["pause"][3] < 0):
            return False
        now = time.monotonic()
        if fade <= 0.02 or not c["loaded"]:
            self._hold(now)
        else:
            c["pause"] = (now, fade, self._pause_x(now), -1)
        self.last_g = None
        return True

    def resume(self, fade: float) -> None:
        c = self.cue
        if c is None or self.player is None:
            return
        now = time.monotonic()
        x = self._pause_x(now)
        if c.get("held"):
            c["held"] = False
            if c["t0"] is not None:           # stills count their time from t0
                c["t0"] += now - c.get("held_at", now)
            try:
                self.player.pause = False
            except Exception:
                pass
        elif not (c.get("pause") and c["pause"][3] < 0):
            return
        if fade <= 0.02 or x >= 1.0:
            c.pop("pause", None)
        else:
            c["pause"] = (now, fade, x, +1)
        self.last_g = None

    def is_paused(self) -> bool:
        c = self.cue
        return bool(c and (c.get("held") or (c.get("pause") and c["pause"][3] < 0)))

    def show_black(self) -> bool:
        if not self.open():
            return False
        p = self.player
        try:
            p["start"] = "none"
            p["end"] = "none"
            self.last_g = None
            self.apply(1.0, 0.0)
            self._load(_black_png())
            self.black = True
        except Exception:
            return False
        return True

    def hide_black(self) -> None:
        if self.black and self.cue is None and self.player is not None:
            try:
                self.go_idle()
            except Exception:
                pass
        self.black = False

    def status(self):
        c = self.cue
        if c is None or c["t0"] is None:
            return None
        elapsed = (c["held_at"] if c.get("held") else time.monotonic()) - c["t0"]
        length = None
        if not c["still"]:
            try:
                tp = self.player.time_pos
                dur = self.player.duration
            except Exception:
                tp = dur = None
            if tp is not None:
                elapsed = max(0.0, tp - c["start"])
            end = c["end"] if c["end"] is not None else dur
            if end is not None:
                length = max(0.0, end - c["start"])
        return (elapsed, length, c["stop"] is not None)

    def tick(self, now: float) -> None:
        c = self.cue
        p = self.player
        if c is None or p is None:
            return
        if self.dead:
            self.owner._on_player_died(self.index)
            return
        try:
            idle = p.idle_active
            tp = p.time_pos
        except Exception:
            return
        if not c["loaded"]:
            if tp is not None or (c["still"] and not idle and now - c["t_go"] > 0.15):
                c["loaded"] = True
                c["t0"] = now
            elif now - c["t_go"] > 10 and not c.get("held"):
                self.owner.error.emit("The video file could not be played.")
                self.finish()
                return
            else:
                return
        elif idle:                        # reached the end (or failed)
            self.finish()
            return

        if "ramp" in c:                       # Fade cue on this video's sound (in dB)
            t0, length, g_from, g_to = c["ramp"]
            x = min(1.0, (now - t0) / length)
            x = x * x * (3 - 2 * x)
            d0 = -60.0 if g_from <= 0.001 else 20 * math.log10(g_from)
            d1 = -60.0 if g_to <= 0.001 else 20 * math.log10(g_to)
            d = d0 + (d1 - d0) * x
            c["gain"] = 0.0 if d <= -59.99 else 10 ** (d / 20)
            if x >= 1.0:
                c["gain"] = g_to
                del c["ramp"]
        g = 1.0
        if c["fade_in"] > 0:
            # by position in the file, so playing from the middle skips the fade-in
            pos = (tp - c["start"]) if (tp is not None and not c["still"]) else (now - c["t0"])
            g *= _curve(pos / c["fade_in"])
        if c["fade_out"] > 0 and tp is not None:
            end = c["end"]
            if end is None:
                try:
                    end = p.duration
                except Exception:
                    end = None
            if end is not None:
                g *= _curve((end - tp) / c["fade_out"])
                if c["end"] is not None and tp >= end - 0.03:
                    self.finish()         # end trim reached: don't wait for mpv
                    return
        if c["stop"] is not None:
            t_s, length = c["stop"]
            frac = 1.0 - (now - t_s) / length
            if frac <= 0:
                self.finish()
                return
            g *= _curve(frac)
        pm = 1.0                              # Pause: the sound fades, the picture stays
        if c.get("held"):
            pm = 0.0
        elif c.get("pause"):
            x = self._pause_x(now)
            pm = _curve(x)
            if c["pause"][3] < 0 and x <= 0.0:
                self._hold(now)
                pm = 0.0
            elif c["pause"][3] > 0 and x >= 1.0:
                del c["pause"]
        self.apply(g, c["gain"] * pm)

    def apply(self, g: float, gain: float) -> None:
        """Picture brightness and sound level, g = 0 (black/silent) .. 1."""
        key = (round(g, 4), round(gain, 4))
        if key == self.last_g or self.player is None:
            return
        self.last_g = key
        p = self.player
        amount = int(round(-100 * (1.0 - g)))
        try:
            # contrast + saturation scale the whole picture toward black;
            # brightness -100 at the end guarantees true black.
            p.contrast = amount
            p.saturation = amount
            p.brightness = -100 if g <= 0.002 else 0
            # mpv's volume control is cubic: 100 * gain^(1/3)
            p.volume = 100.0 * max(0.0, min(1.0, gain * g)) ** (1.0 / 3.0)
        except Exception:
            pass


class VideoOutput(QObject):
    keyPressed = Signal(str)     # "go" / "fadego" / "stop" pressed while a video window has focus
    wantFocus = Signal()         # ask the main window to take keyboard focus back
    error = Signal(str)
    cueEnded = Signal(str)       # a video cue was closed from its window
    blackChanged = Signal(bool)  # the black screen was taken down from its window
    previewReady = Signal(int, object, float)  # screen, QImage, how long the copy held us up (ms)
    previewFailed = Signal(str)  # copying didn't work: it is switched off
    _windowClosed = Signal(int)  # (from mpv's thread) X clicked on screen N's window
    _playerDied = Signal(int)    # (from mpv's thread) screen N's player shut down

    def __init__(self, parent=None):
        super().__init__(parent)
        self.windowed = False        # testing on one monitor: video in a window
        self.keep_black = False      # hold black between cues instead of closing
        self.manual_black = False    # "Show black screen" from the menu
        self.screen_count = 1
        self.go_keys = ("SPACE",)
        self.show_device = ""        # sound device names (PortAudio's): "" = system default
        self.audition_device = ""
        self.mode = default_mode()   # "native" or "embedded" (see the top of this file)
        self.screens: dict[int, _Screen] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(15)
        self._timer.timeout.connect(self._tick)
        self.preview_every = 0.0     # seconds between copies for the VIDEO OUT box; 0 = none
        self.preview_pick: int | None = None     # which screen, when several show video
        self._preview_timer = QTimer(self)
        self._preview_timer.timeout.connect(self._preview_tick)
        self._windowClosed.connect(self._on_window_closed)
        self._playerDied.connect(self._on_player_died)

    # ------------------------------------------------------------ settings

    @property
    def available(self) -> bool:
        return mpv is not None

    @property
    def unavailable_reason(self) -> str:
        return MPV_ERROR or ""

    @property
    def black_up(self) -> bool:
        return any(s.black for s in self.screens.values())

    def configure(self, windowed: bool, keep_black: bool, screen_count: int,
                  go_keys=("SPACE",)) -> None:
        go_keys = tuple(go_keys)
        changed = (windowed != self.windowed or screen_count != self.screen_count
                   or go_keys != self.go_keys)
        self.windowed, self.keep_black, self.screen_count = windowed, keep_black, screen_count
        self.go_keys = go_keys
        for s in self.screens.values():
            if s.cue is None:
                if changed:
                    s.close()             # reopens with the new placement next time
                elif not keep_black and not self.manual_black:
                    s.hide_black()

    def set_audio_devices(self, show: str, audition: str) -> None:
        """Where video soundtracks play: `show` for the screens, `audition`
        for the ▶ Play preview window. Takes effect at once."""
        if (show, audition) == (self.show_device, self.audition_device):
            return
        self.show_device, self.audition_device = show, audition
        for s in self.screens.values():
            if not s.dead:
                s.apply_audio_device()

    # ------------------------------------------------------------- preview

    @property
    def can_preview(self) -> bool:
        """The output can be copied only where we draw it ourselves."""
        return mpv is not None and self.mode == "embedded"

    def set_preview(self, every: float) -> None:
        """Copy the output every so many seconds (previewReady); 0 stops it."""
        self.preview_every = every if self.can_preview else 0.0
        if self.preview_every > 0:
            self._preview_timer.start(int(self.preview_every * 1000))
        else:
            self._preview_timer.stop()

    def preview_screens(self) -> list[int]:
        """The screens with a video window up (not the audition window)."""
        return sorted(i for i, s in self.screens.items()
                      if i >= 0 and s.view is not None and s.view.isVisible())

    def preview_screen(self) -> int | None:
        """The screen to copy: the picked one, else where a video started last."""
        on = self.preview_screens()
        if self.preview_pick in on:
            return self.preview_pick
        return max(on, key=lambda i: (self.screens[i].cue or {}).get("t_go", 0.0), default=None)

    def cue_on(self, index: int) -> str | None:
        s = self.screens.get(index)
        return s.cue["id"] if s is not None and s.cue else None

    def preview_soon(self) -> None:
        """Something new is on: don't wait for the next still."""
        if self.preview_every > 0.5:
            QTimer.singleShot(400, self._preview_tick)

    def _preview_tick(self) -> None:
        index = self.preview_screen() if self.preview_every > 0 else None
        if index is not None:
            self.screens[index].view.snapshot()

    def preview_error(self, message: str) -> None:
        self.set_preview(0.0)
        self.previewFailed.emit(message)

    def _screen(self, index: int) -> _Screen:
        if index not in self.screens:
            self.screens[index] = _Screen(self, index)
        return self.screens[index]

    def is_windowed(self, index: int) -> bool:
        return self.windowed or index < 0 or index >= self.screen_count

    # ------------------------------------------------------------ playback

    def play(self, cue_id: str, path: str, screen: int, start: float, end: float | None,
             level_db: float, fade_in: float, fade_out: float, from_pos: float | None = None) -> bool:
        if mpv is None:
            self.error.emit("Video is not available: libmpv is not installed.")
            return False
        for s in self.screens.values():          # same cue elsewhere: stop it there
            if s.index != screen and s.cue and s.cue["id"] == cue_id:
                s.finish()
        ok = self._screen(screen).play(cue_id, path, start, end, level_db, fade_in, fade_out, from_pos)
        if ok:
            self._timer.start()
            QTimer.singleShot(300, self.wantFocus.emit)
            QTimer.singleShot(900, self.wantFocus.emit)
        return ok

    def stop(self, fade: float = 0.0, cue_id: str | None = None) -> None:
        for s in list(self.screens.values()):
            if s.dead:
                self._on_player_died(s.index)
            elif s.cue is not None and (cue_id is None or s.cue["id"] == cue_id):
                s.stop(fade)
            elif cue_id is None and s.cue is None and s.player is not None \
                    and (s.index < 0 or not (self.keep_black or self.manual_black)):
                try:                              # stray window with nothing playing: close it
                    s.go_idle()
                except Exception:
                    s.close()
                s.black = False

    def fade_to(self, cue_id: str, level_db: float, seconds: float) -> None:
        """Fade a playing video's sound to a new level (a Fade cue)."""
        target = 0.0 if level_db <= -60 else 10 ** (level_db / 20)
        for s in self.screens.values():
            if s.cue and s.cue["id"] == cue_id:
                if seconds <= 0:
                    s.cue["gain"] = target
                    s.cue.pop("ramp", None)
                else:
                    s.cue["ramp"] = (time.monotonic(), seconds, s.cue["gain"], target)
                s.last_g = None

    def seek(self, cue_id: str, t: float) -> None:
        """Jump a playing video to time t (seconds in the file)."""
        for s in self.screens.values():
            if s.cue and s.cue["id"] == cue_id and s.player is not None and not s.dead:
                try:
                    s.player.command("seek", f"{t:.3f}", "absolute+exact")
                except Exception:
                    pass

    def stop_older(self, t_mark: float, fade: float = 0.0) -> None:
        """Stop videos that were started before t_mark (time.monotonic)."""
        for s in self.screens.values():
            if s.cue is not None and s.cue["t_go"] < t_mark:
                s.stop(fade)

    def set_level(self, cue_id: str, level_db: float) -> None:
        for s in self.screens.values():
            if s.cue and s.cue["id"] == cue_id:
                s.cue["gain"] = 0.0 if level_db <= -60 else 10 ** (level_db / 20)
                s.last_g = None

    def is_playing(self, cue_id: str) -> bool:
        return any(s.cue and s.cue["id"] == cue_id for s in self.screens.values())

    def pause_all(self, fade: float = 0.0) -> list[str]:
        """Pause every video playing: its sound fades out, then the picture freezes.
        Returns the cue ids paused."""
        ids = [s.cue["id"] for s in self.screens.values() if s.cue is not None and s.pause(fade)]
        if ids:
            self._timer.start()
        return ids

    def resume_all(self, fade: float = 0.0, keep=()) -> None:
        """Carry on with every paused video, except cues in `keep` (paused one by one)."""
        for s in self.screens.values():
            if s.cue is not None and s.cue["id"] not in keep:
                s.resume(fade)
        self._timer.start()

    def pause_cue(self, cue_id: str, fade: float = 0.0) -> bool:
        """Pause one video: its sound fades out, then the picture freezes."""
        ok = any([s.pause(fade) for s in self.screens.values()
                  if s.cue is not None and s.cue["id"] == cue_id])
        if ok:
            self._timer.start()
        return ok

    def resume_cue(self, cue_id: str, fade: float = 0.0) -> None:
        for s in self.screens.values():
            if s.cue is not None and s.cue["id"] == cue_id:
                s.resume(fade)
        self._timer.start()

    def is_paused(self, cue_id: str) -> bool:
        return any(s.cue and s.cue["id"] == cue_id and s.is_paused() for s in self.screens.values())

    def status(self) -> dict:
        """cue_id -> (elapsed, length or None, stopping)"""
        out = {}
        for s in self.screens.values():
            st = s.status()
            if st is not None:
                out[s.cue["id"]] = st
        return out

    def set_black(self, on: bool, screens: list[int]) -> None:
        """Menu command: put a black screen up (or take it down)."""
        if mpv is None:
            self.error.emit("Video is not available: libmpv is not installed.")
            return
        self.manual_black = on
        for i in screens:
            s = self._screen(i)
            if s.cue is None:
                if on:
                    s.show_black()
                elif not self.keep_black:
                    s.hide_black()
        if on:
            QTimer.singleShot(400, self.wantFocus.emit)

    def close(self) -> None:
        self._timer.stop()
        self.set_preview(0.0)
        for s in self.screens.values():
            s.close()
        self.screens.clear()

    def _on_window_closed(self, index: int) -> None:
        """X on a video window: stop what plays there and close the window."""
        s = self.screens.get(index)
        if s is None:
            return
        cue_id = s.cue["id"] if s.cue else None
        s.cue = None
        s.black = False
        if s.player is not None and not s.dead:
            try:
                s.apply(0.0, 0.0)
                s.go_idle()                       # idle: the window closes
            except Exception:
                s.close()
        if self.manual_black:
            self.manual_black = False
            self.blackChanged.emit(False)
        if cue_id:
            self.cueEnded.emit(cue_id)

    def _on_player_died(self, index: int) -> None:
        """A player shut down by itself: destroy it properly so its window goes away."""
        s = self.screens.get(index)
        if s is None or not s.dead:
            return
        cue_id = s.cue["id"] if s.cue else None
        s.close()                                 # terminate() destroys the window
        s.dead = False
        if cue_id:
            self.cueEnded.emit(cue_id)

    def _tick(self) -> None:
        now = time.monotonic()
        busy = False
        for s in self.screens.values():
            if s.cue is not None:
                s.tick(now)
                busy = busy or s.cue is not None
        if not busy:
            self._timer.stop()

    # kept for tests and debugging
    @property
    def _last_g(self):
        for s in self.screens.values():
            if s.last_g is not None:
                return s.last_g
        return None
