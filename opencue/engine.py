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


class Voice:
    __slots__ = ("serial", "cue_id", "asset", "start", "end", "pos",
                 "level", "target", "fade_in", "fade_out", "outs",
                 "declick_left", "declick_total", "wait",
                 "ramp_from", "ramp_to", "ramp_left", "ramp_total",
                 "stop_left", "stop_total", "done")

    def __init__(self, cue_id, asset: AudioAsset, start_s, end_s,
                 level_db, fade_in_s, fade_out_s, outs=(0, 1), from_s=None,
                 delay_s=0.0):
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

    def begin_stop(self, frames: int) -> None:
        if frames <= 0 or self.wait > 0:      # not started yet: just cancel it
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
        if self.done:
            return
        if self.wait > 0:                     # still in its delay: start partway into the block
            skip = min(n, self.wait)
            self.wait -= skip
            if skip >= n:
                return
            out = out[skip:]
            n -= skip
        p0 = self.pos
        m = min(n, self.end - p0)
        if self.stop_left >= 0:
            m = min(m, self.stop_left)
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
        if self.fade_in and p0 < self.start + self.fade_in:
            idx = np.arange(p0, p0 + m, dtype=np.float64)
            ramp = fade_curve(np.clip((idx - self.start) / self.fade_in, 0.0, 1.0))
            g = ramp * (self.level if g is None else g)
        if self.fade_out and p0 + m > self.end - self.fade_out:
            if idx is None:
                idx = np.arange(p0, p0 + m, dtype=np.float64)
            ramp = fade_curve(np.clip((self.end - idx) / self.fade_out, 0.0, 1.0))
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
        return VoiceStatus(self.cue_id, (self.pos - self.start - self.wait) / r,
                           (self.end - self.start) / r, self.stop_left >= 0)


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
             restart: bool = True) -> bool:
        """Start a cue (after `delay` seconds, timed to the sample).
        Returns False if its outputs don't exist on this device (it then
        plays on outputs 1+2 instead)."""
        if asset.rate != self.rate:
            raise ValueError("asset decoded at a different sample rate")
        ok = all(o < self.channels for o in outs)
        if not ok:
            outs = (0, 1)
        first = from_pos if from_pos is not None and from_pos > start else start
        asset.pretouch(int(first * asset.rate))
        voice = Voice(cue_id, asset, start, end, level_db, fade_in, fade_out,
                      outs=outs, from_s=from_pos, delay_s=delay)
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
        while True:
            try:
                cmd = self._cmds.get_nowait()
            except queue.Empty:
                break
            op = cmd[0]
            if op == "add":
                voices.append(cmd[1])
            elif op == "stop":
                for v in voices:
                    if v.cue_id == cmd[1]:
                        v.begin_stop(cmd[2])
            elif op == "stop_all":
                for v in voices:
                    v.begin_stop(cmd[1])
            elif op == "stop_older":
                for v in voices:
                    if v.serial < cmd[1]:
                        v.begin_stop(cmd[2])
            elif op == "level":
                for v in voices:
                    if v.cue_id == cmd[1]:
                        v.target = cmd[2]
                        v.ramp_left = 0
            elif op == "ramp":
                for v in voices:
                    if v.cue_id == cmd[1]:
                        v.ramp_from = gain_to_db(v.level)
                        v.ramp_to = max(-60.0, cmd[2])
                        v.ramp_left = v.ramp_total = cmd[3]

        outdata.fill(0.0)
        for v in voices:
            v.render(outdata, frames)
        if any(v.done for v in voices):
            voices[:] = [v for v in voices if not v.done]
        np.clip(outdata, -1.0, 1.0, out=outdata)
        self.peak = np.abs(outdata).max(axis=0) if frames else self.peak
        status = {}
        for v in voices:      # a playing voice wins over a later one still waiting to start
            if v.cue_id not in status or v.wait <= 0:
                status[v.cue_id] = v.status()
        self._status = status
