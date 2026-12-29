"""The audio engine: mixes every playing cue into the outputs of the sound card.

The mixing happens in the sound card's callback, block by block, so fades
are sample-accurate (no zipper noise) and starting a cue only means adding a
"voice" to the list.  The user interface never touches the audio directly:
it sends small commands through a queue that the callback picks up at the
start of the next block (about 10 ms at the default settings).

If no sound card can be opened, the engine keeps running on a silent clock
so the rest of the app still works, and `engine.error` explains why.
"""

from __future__ import annotations

import itertools
import queue
import threading
import time
from dataclasses import dataclass

import numpy as np

from opencue.media import AudioAsset

_SD = None
SD_ERROR = None


def get_sd():
    """The sounddevice module, loaded on first use.

    Loading it starts PortAudio, which asks every audio device on the system
    for its capabilities. On some Linux setups that takes a few seconds, so
    the app does it after its window is already on screen."""
    global _SD, SD_ERROR
    if _SD is None and SD_ERROR is None:
        try:
            import sounddevice
            _SD = sounddevice
        except Exception as exc:          # PortAudio missing, etc.
            SD_ERROR = str(exc)
    return _SD


def rescan_devices() -> bool:
    """Ask PortAudio for the device list again.

    PortAudio reads the list once, when it starts, so an interface plugged in
    later (or AirPods that connect) is not offered and a saved one that was
    off at start-up is not found. Restarting PortAudio is only allowed with
    every stream closed: stop the engines first. Returns False if it failed."""
    sd = get_sd()
    if sd is None:
        return False
    try:
        sd._terminate()
        sd._initialize()
        return True
    except Exception:
        return False


def db_to_gain(db: float) -> float:
    if db <= -60.0:
        return 0.0
    return float(10.0 ** (db / 20.0))


def gain_to_db(g: float) -> float:
    return -60.0 if g <= 0.001 else max(-60.0, 20.0 * float(np.log10(g)))


def fade_curve(x: np.ndarray) -> np.ndarray:
    """Shape of every fade, 0..1 in -> 0..1 out.

    A squared curve sounds smooth and natural to the ear: fade-ins don't
    jump in loud, fade-outs don't hang on and then drop off at the end.
    """
    return x * x


def envelope(volume, rate: int):
    """A volume line [(seconds in the file, gain)] as numpy arrays for np.interp:
    (frames, gains), or (None, None) when it changes nothing (no points, or all at
    full level). np.interp holds the first and last gains beyond the ends."""
    if not volume:
        return None, None
    pts = sorted((float(t), max(0.0, min(1.0, float(g)))) for t, g in volume)
    if all(g >= 1.0 for _t, g in pts):
        return None, None
    return (np.array([t * rate for t, _g in pts], dtype=np.float64),
            np.array([g for _t, g in pts], dtype=np.float64))


def shaped(x: np.ndarray, shape: str) -> np.ndarray:
    """A cue's own fade in / out shape (Cue.fade_shape), 0..1 in -> 0..1 out."""
    if shape == "linear":
        return x
    if shape == "scurve":
        return x * x * (3.0 - 2.0 * x)
    if shape == "equal":
        return np.sin(x * (np.pi / 2.0))
    return x * x


_serial = itertools.count(1)


def _close_stream(stream) -> None:
    """Stop and close a PortAudio stream. Each step on its own: when the
    device is gone (macOS raises on stop), close must still run, or the
    stream and its device stay open until the app quits."""
    if stream is None:
        return
    try:
        if not stream.stopped:
            stream.abort()       # stop() waits for the buffers to play: it can hang on a lost device
    except Exception:
        pass
    try:
        stream.close()
    except Exception:
        pass


@dataclass
class VoiceStatus:
    cue_id: str
    elapsed: float       # seconds since the trimmed start
    length: float        # trimmed length in seconds
    stopping: bool
    paused: bool = False  # held by Pause (or fading out into the pause)
    vamping: bool = False  # looping its vamp until a Devamp


class Voice:
    __slots__ = ("serial", "cue_id", "asset", "start", "end", "pos",
                 "level", "target", "fade_in", "fade_out", "outs",
                 "declick_left", "declick_total", "wait",
                 "ramp_from", "ramp_to", "ramp_left", "ramp_total",
                 "stop_left", "stop_total", "done",
                 "pause_x", "pause_step", "held", "shape", "loop_a", "loop_b",
                 "parked", "park_was_paused", "env_f", "env_g")

    def __init__(self, cue_id, asset: AudioAsset, start_s, end_s,
                 level_db, fade_in_s, fade_out_s, outs=(0, 1), from_s=None,
                 delay_s=0.0, shape="smooth", vamp=None, volume=None):
        r = asset.rate
        self.serial = next(_serial)
        self.cue_id = cue_id
        self.wait = int(max(0.0, delay_s) * r)     # silent frames before it starts
        self.asset = asset
        self.outs = tuple(outs)
        self.start = int(max(0.0, start_s) * r)
        end = asset.frames if end_s is None else int(end_s * r)
        self.end = max(self.start, min(end, asset.frames))
        self.pos = self.start
        self.declick_left = self.declick_total = 0
        if from_s is not None and from_s * r > self.start:
            # Listening from the middle: start there, with a 5 ms ramp so it doesn't click.
            self.pos = min(int(from_s * r), max(self.start, self.end - 1))
            self.declick_left = self.declick_total = int(0.005 * r)
        self.level = db_to_gain(level_db)
        self.target = self.level
        self.ramp_from = self.ramp_to = 0.0       # Fade cue: level ramp in dB
        self.ramp_left = self.ramp_total = 0
        length = self.end - self.start
        fi = int(max(0.0, fade_in_s) * r)
        fo = int(max(0.0, fade_out_s) * r)
        if fi + fo > length and fi + fo > 0:      # fades longer than the cue
            scale = length / (fi + fo)
            fi, fo = int(fi * scale), int(fo * scale)
        self.fade_in = fi
        self.fade_out = fo
        self.stop_left = -1          # -1 = not stopping
        self.stop_total = 0
        self.done = False
        self.pause_x = 1.0           # Pause: 1 = full level, 0 = silent (shaped by fade_curve)
        self.pause_step = 0.0        # per frame: < 0 fading into the pause, > 0 coming back
        self.held = False            # paused: the position (and any delay) stands still
        self.shape = shape           # fade in / out shape (see shaped())
        self.parked = None           # UNDO: stopped, but kept (silent, in place) for this token
        self.park_was_paused = False
        self.loop_a = self.loop_b = -1   # vamp: from loop_b back to loop_a, until devamp()
        self.env_f = self.env_g = None   # volume line: point frames and gains (see envelope())
        self.set_volume(volume)
        if vamp is not None:
            a = max(self.start, int(vamp[0] * r))
            b = min(self.end - 1, int(vamp[1] * r))
            if b - a >= int(0.05 * r):
                self.loop_a, self.loop_b = a, b
                if self.pos >= b:          # started past the loop: it doesn't vamp
                    self.loop_a = self.loop_b = -1

    @property
    def vamping(self) -> bool:
        return self.loop_b > 0

    def set_volume(self, volume) -> None:
        """The cue's volume line (Cue.volume_points): [(seconds in the file, gain)]."""
        self.env_f, self.env_g = envelope(volume, self.asset.rate)

    def devamp(self) -> None:
        """Stop looping: at the end of this pass it plays on to its end."""
        self.loop_a = self.loop_b = -1

    def pause(self, frames: int) -> None:
        """Fade out over `frames`, then hold the position until resume()."""
        if self.done or self.held:
            return
        if self.wait > 0 or frames <= 0:      # not started yet (silent), or no fade
            self.held = True
            self.pause_step = 0.0
            if self.wait <= 0:
                self.pause_x = 0.0
            return
        self.pause_step = -1.0 / frames

    def resume(self, frames: int) -> None:
        """Carry on from where it was held, fading back in over `frames`."""
        if self.done or not (self.held or self.pause_step < 0):
            return
        self.held = False
        if self.pause_x < 1.0:
            self.pause_step = 1.0 / max(1, frames) if frames > 0 else 0.0
            if frames <= 0:
                self.pause_x = 1.0
        else:
            self.pause_step = 0.0

    @property
    def paused(self) -> bool:
        return self.held or self.pause_step < 0

    def park(self, frames: int, token) -> None:
        """Stop it the UNDO way: fade out over `frames` like a stop, then hold its
        place (silent) instead of ending, so UNDO can bring it back from there."""
        if self.done:
            return
        if self.parked is None:
            self.park_was_paused = self.paused
        self.parked = token
        if self.held:
            return
        if self.wait > 0 or frames <= 0:      # not started yet, or no fade: silent now
            self.held = True
            self.pause_step = 0.0
            if self.wait <= 0:
                self.pause_x = 0.0
            return
        step = -1.0 / frames
        self.pause_step = min(self.pause_step, step) if self.pause_step < 0 else step

    def unpark(self, frames: int) -> None:
        """UNDO: carry on from where it was stopped, fading back in (a cue that was
        paused before stays paused)."""
        if self.parked is None:
            return
        self.parked = None
        if not self.park_was_paused:
            self.resume(frames)

    def begin_stop(self, frames: int) -> None:
        if frames <= 0 or self.wait > 0 or self.held:   # not started yet, or paused (silent)
            self.done = True
            return
        if self.stop_left >= 0:
            if self.stop_left <= frames:
                return                   # already stopping faster
            # Speed up the fade already in progress without a jump in level.
            f = self.stop_left / self.stop_total
            self.stop_left = frames
            self.stop_total = max(1, int(frames / max(f, 1e-6)))
            return
        self.stop_left = frames
        self.stop_total = frames

    def render(self, out: np.ndarray, n: int) -> None:
        if self.done or self.held:
            return
        if self.wait > 0:                     # still in its delay: start partway into the block
            skip = min(n, self.wait)
            self.wait -= skip
            if skip >= n:
                return
            out = out[skip:]
            n -= skip
        if self.loop_b <= 0:
            self._render(out, n)
            return
        while n > 0 and not (self.done or self.held):   # vamp: wrap at the loop's end
            m = n if self.loop_b <= 0 or self.pos >= self.loop_b else min(n, self.loop_b - self.pos)
            self._render(out, m)
            out, n = out[m:], n - m
            if self.loop_b > 0 and self.pos >= self.loop_b and not self.done:
                self.pos = self.loop_a

    def _render(self, out: np.ndarray, n: int) -> None:
        p0 = self.pos
        m = min(n, self.end - p0)
        if self.stop_left >= 0:
            m = min(m, self.stop_left)
        if self.pause_step < 0:               # fading into the pause: stop where it reaches 0
            m = min(m, max(1, int(np.ceil(self.pause_x / -self.pause_step))))
        if m <= 0:
            self.done = True
            return

        chunk = self.asset.data[p0:p0 + m]

        # Level: a Fade cue's ramp (smooth, in dB), or a change smoothed across the block.
        if self.ramp_left > 0:
            done0 = self.ramp_total - self.ramp_left
            x = np.clip((done0 + 1 + np.arange(m, dtype=np.float64)) / self.ramp_total, 0.0, 1.0)
            x = x * x * (3.0 - 2.0 * x)
            db = self.ramp_from + (self.ramp_to - self.ramp_from) * x
            g = np.power(10.0, db / 20.0)
            if self.ramp_to <= -60.0:
                g[db <= -59.99] = 0.0
            self.ramp_left = max(0, self.ramp_left - m)
            self.level = self.target = (db_to_gain(self.ramp_to) if self.ramp_left == 0
                                        else float(g[-1]))
        elif self.target != self.level:
            g = np.linspace(self.level, self.target, m, dtype=np.float64)
            self.level = self.target
        else:
            g = None

        idx = None
        env_f, env_g = self.env_f, self.env_g     # (read once: set_volume may swap them)
        if env_f is not None:                     # the volume line, by place in the file
            idx = np.arange(p0, p0 + m, dtype=np.float64)
            g = np.interp(idx, env_f, env_g) * (self.level if g is None else g)
        if self.fade_in and p0 < self.start + self.fade_in:
            idx = np.arange(p0, p0 + m, dtype=np.float64)
            ramp = shaped(np.clip((idx - self.start) / self.fade_in, 0.0, 1.0), self.shape)
            g = ramp * (self.level if g is None else g)
        if self.fade_out and p0 + m > self.end - self.fade_out:
            if idx is None:
                idx = np.arange(p0, p0 + m, dtype=np.float64)
            ramp = shaped(np.clip((self.end - idx) / self.fade_out, 0.0, 1.0), self.shape)
            g = ramp * (self.level if g is None else g)
        if self.stop_left >= 0:
            left = self.stop_left - np.arange(m, dtype=np.float64)
            ramp = fade_curve(np.clip(left / self.stop_total, 0.0, 1.0))
            g = ramp * (self.level if g is None else g)
            self.stop_left -= m
            if self.stop_left <= 0:
                self.done = True
        if self.declick_left > 0:
            done_so_far = self.declick_total - self.declick_left
            ramp = np.clip((done_so_far + np.arange(m, dtype=np.float64)) / self.declick_total, 0.0, 1.0)
            g = ramp * (self.level if g is None else g)
            self.declick_left = max(0, self.declick_left - m)
        if self.pause_step != 0.0:            # Pause / resume fade
            xs = np.clip(self.pause_x + self.pause_step * (1 + np.arange(m, dtype=np.float64)),
                         0.0, 1.0)
            g = fade_curve(xs) * (self.level if g is None else g)
            self.pause_x = float(xs[-1])
            if self.pause_step < 0 and self.pause_x <= 0.0:
                self.pause_step = 0.0
                self.held = True
                if self.stop_left >= 0:       # was fading out anyway: it ends here
                    self.done = True
            elif self.pause_step > 0 and self.pause_x >= 1.0:
                self.pause_step = 0.0
        elif self.pause_x < 1.0:              # (resumed with no fade time)
            g = fade_curve(np.full(m, self.pause_x)) * (self.level if g is None else g)

        # Route: a stereo pair gets left/right, a single output gets the mono sum.
        if len(self.outs) == 2:
            src = chunk
        else:
            src = (chunk[:, 0] + chunk[:, 1])[:, None] * np.float32(0.5)
        if g is None:
            gain = np.float32(self.level)
            for k, ch in enumerate(self.outs):
                out[:m, ch] += src[:, k] * gain
        else:
            g32 = g.astype(np.float32)
            for k, ch in enumerate(self.outs):
                out[:m, ch] += src[:, k] * g32

        self.pos = p0 + m
        if self.pos >= self.end:
            self.done = True

    def status(self) -> VoiceStatus:
        r = self.asset.rate
        # elapsed is negative while the cue is still waiting out its delay
        parked = self.parked is not None      # fading out for a stop that UNDO could take back
        return VoiceStatus(self.cue_id, (self.pos - self.start - self.wait) / r,
                           (self.end - self.start) / r, self.stop_left >= 0 or parked,
                           self.paused and not parked, self.loop_b > 0)


class AudioEngine:
    def __init__(self, rate: int = 48000, blocksize: int = 512,
                 device=None, channels: int = 2):
        self.rate = rate
        self.blocksize = blocksize
        self.device = device
        self.channels = channels
        self.started = False
        self.last_serial = 0          # serial of the newest voice (Stop cues use it as a marker)
        self.error: str | None = None
        self.warning: str | None = None
        self.device_name = ""
        self.peak = np.zeros(channels, dtype=np.float32)   # for the meter
        self.underruns = 0
        self.last_callback = time.monotonic()    # the sound card asked for audio (stall check)
        self._cmds: queue.SimpleQueue = queue.SimpleQueue()
        self._voices: list[Voice] = []
        self._status: dict[str, VoiceStatus] = {}
        self._stream = None
        self._clock: threading.Thread | None = None
        self._clock_run = False
        # UNDO (audio thread only): while a GO or STOP is captured, stops park their
        # voices instead of ending them, and what the action changed is noted here
        self._cap = None                          # token of the action being captured
        self._caps: dict = {}                     # token -> {"added", "levels", "loops"}

    # ----------------------------------------------------------- lifecycle

    def start(self) -> None:
        self.stop()
        self.started = True
        self.error = self.warning = None
        sd = get_sd()
        if sd is None:
            self.error = f"Audio library not available ({SD_ERROR})"
            self._start_clock()
            return
        wanted = self.channels
        for channels in ([wanted, 2] if wanted > 2 else [wanted]):
            stream = None
            try:
                stream = sd.OutputStream(
                    samplerate=self.rate, blocksize=self.blocksize,
                    device=self.device, channels=channels, dtype="float32",
                    # big buffers ask the driver for its "safe" latency too
                    latency="low" if self.blocksize <= 512 else "high",
                    callback=self._callback)
                self.last_callback = time.monotonic()
                stream.start()
                self._stream = stream
                try:
                    self.device_name = sd.query_devices(stream.device)["name"]
                except Exception:
                    self.device_name = "the audio output"
                self.channels = channels
                self.peak = np.zeros(channels, dtype=np.float32)
                self.error = None          # the wider attempt failed, this one works
                if channels != wanted:
                    self.warning = (f"This output can't open {wanted} channels, "
                                    f"so only outputs 1+2 are in use.")
                return
            except Exception as exc:
                # Close what was opened: a stream left behind keeps the
                # device (and on macOS its CoreAudio I/O thread) busy.
                self._stream = None
                _close_stream(stream)
                self.error = f"Could not open the audio output: {exc}"
        self._start_clock()

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        _close_stream(stream)
        self._clock_run = False
        if self._clock is not None:
            self._clock.join(timeout=1.0)
            self._clock = None
        self._voices.clear()
        self._status = {}
        self._cap = None
        self._caps = {}
        while True:              # commands nobody will run: they hold voices (and files)
            try:
                self._cmds.get_nowait()
            except queue.Empty:
                break

    @property
    def silent(self) -> bool:
        return self._stream is None

    @property
    def stalled(self) -> bool:
        """The sound card stopped asking for audio (unplugged, switched off,
        or taken by another app). Cues then look like they play but nothing
        is heard, so the window says so."""
        if self._stream is None:
            return False
        try:
            if not self._stream.active:
                return True
        except Exception:
            return True
        period = self.blocksize / self.rate
        return time.monotonic() - self.last_callback > max(1.5, 20 * period)

    def _start_clock(self) -> None:
        """No sound card: keep time so cues still 'play' (silently)."""
        self.device_name = "none (silent)"
        self._clock_run = True

        def run():
            buf = np.zeros((self.blocksize, self.channels), dtype=np.float32)
            period = self.blocksize / self.rate
            nxt = time.perf_counter()
            while self._clock_run:
                self._callback(buf, self.blocksize, None, None)
                nxt += period
                delay = nxt - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                else:
                    nxt = time.perf_counter()

        self._clock = threading.Thread(target=run, name="silent-clock", daemon=True)
        self._clock.start()

    # ------------------------------------------------------------ commands

    def play(self, cue_id: str, asset: AudioAsset, start: float, end: float | None,
             level_db: float, fade_in: float, fade_out: float,
             outs=(0, 1), from_pos: float | None = None, delay: float = 0.0,
             restart: bool = True, shape: str = "smooth", vamp=None, volume=None) -> bool:
        """Start a cue (after `delay` seconds, timed to the sample).
        Returns False if its outputs don't exist on this device (it then
        plays on outputs 1+2 instead). `volume`: the cue's volume line,
        [(seconds in the file, gain)] (see envelope())."""
        if asset.rate != self.rate:
            raise ValueError("asset decoded at a different sample rate")
        ok = all(o < self.channels for o in outs)
        if not ok:
            outs = (0, 1)
        first = from_pos if from_pos is not None and from_pos > start else start
        asset.pretouch(int(first * asset.rate))
        voice = Voice(cue_id, asset, start, end, level_db, fade_in, fade_out,
                      outs=outs, from_s=from_pos, delay_s=delay, shape=shape, vamp=vamp,
                      volume=volume)
        self.last_serial = voice.serial
        if restart:   # GO on a playing cue: quick fade of the old one
            self._cmds.put(("stop", cue_id, int(0.03 * self.rate)))
        # (restart=False: the old one plays to its end, e.g. a cue that loops onto itself)
        self._cmds.put(("add", voice))
        return ok

    def stop_cue(self, cue_id: str, fade: float = 0.0) -> None:
        self._cmds.put(("stop", cue_id, int(max(fade, 0.005) * self.rate)))

    def stop_all(self, fade: float = 0.0) -> None:
        self._cmds.put(("stop_all", int(max(fade, 0.005) * self.rate)))

    def stop_older(self, serial_limit: int, fade: float = 0.0) -> None:
        """Stop every voice started before `serial_limit` (a Stop cue stops what was
        already playing at its GO, not cues that start after it)."""
        self._cmds.put(("stop_older", serial_limit, int(max(fade, 0.005) * self.rate)))

    def set_level(self, cue_id: str, level_db: float) -> None:
        self._cmds.put(("level", cue_id, db_to_gain(level_db)))

    def set_volume(self, cue_id: str, volume) -> None:
        """A playing cue's volume line was edited: it follows the new one at once."""
        self._cmds.put(("volume", cue_id, envelope(volume, self.rate)))

    def pause_all(self, fade: float = 0.0) -> None:
        """Pause: everything playing (or waiting out a delay) fades out and holds
        its place.  Cues started after this keep playing."""
        self._cmds.put(("pause", int(max(0.0, fade) * self.rate), None))

    def resume_all(self, fade: float = 0.0, keep=()) -> None:
        """Carry on with every paused cue, fading back in; cues in `keep` (paused
        one by one) stay paused."""
        self._cmds.put(("resume", int(max(0.0, fade) * self.rate), None, frozenset(keep)))

    def pause_cue(self, cue_id: str, fade: float = 0.0) -> None:
        """Pause one cue: it fades out and holds its place; the rest play on."""
        self._cmds.put(("pause", int(max(0.0, fade) * self.rate), cue_id))

    def resume_cue(self, cue_id: str, fade: float = 0.0) -> None:
        """Carry on with one paused cue, fading back in."""
        self._cmds.put(("resume", int(max(0.0, fade) * self.rate), cue_id, frozenset()))

    def devamp(self, cue_id: str | None = None) -> None:
        """A Devamp cue: the cue (None = every cue) stops looping its vamp and
        plays on to its end."""
        self._cmds.put(("devamp", cue_id))

    # UNDO: the window wraps a GO, Fade & GO or STOP in capture_start / capture_end.
    # Stops in between park their voices (silent, in place) instead of ending them;
    # undo() brings those back and stops what the action started; forget() lets the
    # parked voices go for good (the UNDO time is over, or another GO came).

    def capture_start(self, token) -> None:
        self._cmds.put(("cap", token))

    def capture_end(self) -> None:
        self._cmds.put(("cap", None))

    def undo(self, token, fade_in: float = 0.3, fade_out: float = 0.15) -> None:
        self._cmds.put(("undo", token, int(max(0.0, fade_in) * self.rate),
                        int(max(0.005, fade_out) * self.rate)))

    def forget(self, token=None) -> None:
        """Parked voices of this token (None = all) end now."""
        self._cmds.put(("forget", token))

    def is_vamping(self, cue_id: str) -> bool:
        st = self._status.get(cue_id)
        return bool(st and st.vamping)

    def is_paused(self, cue_id: str) -> bool:
        st = self._status.get(cue_id)
        return bool(st and st.paused)

    def fade_to(self, cue_id: str, level_db: float, seconds: float) -> None:
        """Fade a playing cue to a new level (a Fade cue)."""
        frames = int(max(0.0, seconds) * self.rate)
        if frames <= 0:
            self.set_level(cue_id, level_db)
        else:
            self._cmds.put(("ramp", cue_id, float(level_db), frames))

    def status(self) -> dict[str, VoiceStatus]:
        return self._status

    def is_playing(self, cue_id: str) -> bool:
        return cue_id in self._status

    # ------------------------------------------------------------ callback

    def _callback(self, outdata, frames, time_info, status) -> None:
        self.last_callback = time.monotonic()
        if status and getattr(status, "output_underflow", False):
            self.underruns += 1
        voices = self._voices
        cap = self._caps.get(self._cap) if self._cap is not None else None

        def stop(v, frames):
            # captured (UNDO can take it back): park it, unless the same GO started it
            if cap is not None and v.stop_left < 0 and v.serial not in cap["added"]:
                v.park(frames, self._cap)
            else:
                v.begin_stop(frames)

        def note_level(v):
            if cap is not None and v.serial not in cap["levels"]:
                cap["levels"][v.serial] = (v, v.target)

        while True:
            try:
                cmd = self._cmds.get_nowait()
            except queue.Empty:
                break
            op = cmd[0]
            if op == "add":
                voices.append(cmd[1])
                if cap is not None:
                    cap["added"].add(cmd[1].serial)
            elif op == "stop":
                for v in voices:
                    if v.cue_id == cmd[1]:
                        stop(v, cmd[2])
            elif op == "stop_all":
                for v in voices:
                    stop(v, cmd[1])
            elif op == "stop_older":
                for v in voices:
                    if v.serial < cmd[1]:
                        stop(v, cmd[2])
            elif op == "volume":
                for v in voices:
                    if v.cue_id == cmd[1]:
                        v.env_f, v.env_g = cmd[2]
            elif op == "level":
                for v in voices:
                    if v.cue_id == cmd[1]:
                        note_level(v)
                        v.target = cmd[2]
                        v.ramp_left = 0
            elif op == "pause":
                for v in voices:
                    if (cmd[2] is None or v.cue_id == cmd[2]) and v.parked is None:
                        v.pause(cmd[1])
            elif op == "resume":
                for v in voices:
                    if (cmd[2] is None or v.cue_id == cmd[2]) and v.cue_id not in cmd[3] \
                            and v.parked is None:        # a stopped cue stays stopped
                        v.resume(cmd[1])
            elif op == "devamp":
                for v in voices:
                    if cmd[1] is None or v.cue_id == cmd[1]:
                        if cap is not None and v.loop_b > 0:
                            cap["loops"].append((v, v.loop_a, v.loop_b))
                        v.devamp()
            elif op == "ramp":
                for v in voices:
                    if v.cue_id == cmd[1]:
                        note_level(v)
                        v.ramp_from = gain_to_db(v.level)
                        v.ramp_to = max(-60.0, cmd[2])
                        v.ramp_left = v.ramp_total = cmd[3]
            elif op == "cap":
                self._cap = cmd[1]
                if cmd[1] is not None:
                    self._caps.setdefault(cmd[1], {"added": set(), "levels": {}, "loops": []})
                cap = self._caps.get(self._cap) if self._cap is not None else None
            elif op == "undo":
                self._undo(voices, cmd[1], cmd[2], cmd[3])
            elif op == "forget":
                for v in voices:
                    if v.parked is not None and (cmd[1] is None or v.parked == cmd[1]):
                        v.done = True
                if cmd[1] is None:
                    self._caps.clear()
                else:
                    self._caps.pop(cmd[1], None)

        outdata.fill(0.0)
        for v in voices:
            v.render(outdata, frames)
        if any(v.done for v in voices):
            voices[:] = [v for v in voices if not v.done]
        np.clip(outdata, -1.0, 1.0, out=outdata)
        self.peak = np.abs(outdata).max(axis=0) if frames else self.peak
        status = {}
        for v in voices:      # a playing voice wins over a later one still waiting to start
            if v.parked is not None and v.held:
                continue      # stopped (only UNDO could bring it back)
            if v.cue_id not in status or v.wait <= 0:
                status[v.cue_id] = v.status()
        self._status = status

    def _undo(self, voices, token, in_frames: int, out_frames: int) -> None:
        """(audio thread) UNDO: voices the action stopped carry on from where they
        were stopped, voices it started stop, levels and vamps it changed come back."""
        cap = self._caps.pop(token, None)
        if self._cap == token:
            self._cap = None
        for v in voices:
            if v.parked == token:
                v.unpark(in_frames)
            elif cap is not None and v.serial in cap["added"]:
                v.begin_stop(out_frames)
        if cap is None:
            return
        for v, target in cap["levels"].values():
            if not v.done and v.parked is None:   # a Fade cue the GO ran: back to the old level
                v.ramp_from = gain_to_db(v.level)
                v.ramp_to = max(-60.0, gain_to_db(target))
                v.ramp_left = v.ramp_total = max(1, in_frames)
        for v, a, b in cap["loops"]:              # a Devamp the GO ran: it vamps again
            if not v.done and v.pos < b:
                v.loop_a, v.loop_b = a, b
