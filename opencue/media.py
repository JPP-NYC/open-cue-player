"""Decoding audio files for the engine.

Every audio file is decoded once into a raw 32-bit float stereo file at the
engine's sample rate and kept in a cache folder.  The engine then reads it
through a memory map, so:

  * GO is instant (no decoding at show time),
  * memory use stays low even with long walk-in music,
  * files with different sample rates all play at the engine rate.

Decoding uses libsndfile (WAV, AIFF, FLAC, MP3, OGG, Opus).  Anything else
(M4A/AAC, WMA...) falls back to ffmpeg if it is installed.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CACHE_VERSION = 1
PEAK_BINS = 4000
CHUNK = 65536
WAVE_PER_SEC = 100           # the stereo waveform: min / max / RMS per channel every 10 ms
WAVE_MIN, WAVE_MAX = 2000, 200_000


class MediaError(Exception):
    pass


def cache_dir() -> Path:
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        d = base / "OpenCuePlayer" / "cache"
    elif sys.platform == "darwin":
        d = Path.home() / "Library" / "Caches" / "OpenCuePlayer"
    else:
        d = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "opencue"
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class AudioAsset:
    source: str
    rate: int
    frames: int
    data: np.ndarray        # memmap, shape (frames, 2), float32
    peaks: np.ndarray       # shape (PEAK_BINS,), 0..1, for the small waveforms
    wave: "np.ndarray | None" = None   # shape (bins, 2, 3): min, max, RMS per channel (cue panel)
    loudness: "float | None" = None    # integrated loudness, LUFS (None: silent or not measured)

    @property
    def peak(self) -> float:
        """The loudest sample, 0..1 (and above for files that clip)."""
        return float(self.peaks.max()) if len(self.peaks) else 0.0

    @property
    def duration(self) -> float:
        return self.frames / self.rate

    def pretouch(self, start_frame: int, seconds: float = 3.0) -> None:
        """Read the first seconds so the OS has them in RAM before GO."""
        n = int(seconds * self.rate)
        s = max(0, min(start_frame, self.frames))
        if self.frames:
            float(np.abs(self.data[s:s + n]).sum())


def _key(path: str, rate: int) -> str:
    # Name + size + modification time identify the file's contents, so a copy
    # made into a show's media folder (which keeps the time) reuses the cache.
    st = os.stat(path)
    raw = f"{os.path.basename(path)}|{st.st_size}|{st.st_mtime_ns}|{rate}|v{CACHE_VERSION}"
    return hashlib.sha1(raw.encode()).hexdigest()


def _to_stereo(block: np.ndarray) -> np.ndarray:
    if block.ndim == 1:
        block = block[:, None]
    if block.shape[1] == 1:
        return np.repeat(block, 2, axis=1)
    return np.ascontiguousarray(block[:, :2])


def _decode_soundfile(path: str, rate: int, out) -> int:
    import soundfile as sf
    import soxr

    frames = 0
    with sf.SoundFile(path) as f:
        src_rate = f.samplerate
        rs = soxr.ResampleStream(src_rate, rate, 2, dtype="float32",
                                 quality="HQ") if src_rate != rate else None
        while True:
            block = f.read(CHUNK, dtype="float32", always_2d=True)
            last = len(block) < CHUNK
            block = _to_stereo(block)
            if rs is not None:
                block = rs.resample_chunk(block, last=last)
            if len(block):
                out.write(np.ascontiguousarray(block, dtype=np.float32).tobytes())
                frames += len(block)
            if last:
                break
    return frames


def _decode_ffmpeg(path: str, rate: int, out) -> int:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise MediaError("This format needs ffmpeg, which is not installed.")
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-i", path, "-vn",
           "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "2", "-ar", str(rate), "-"]
    flags = 0x08000000 if sys.platform.startswith("win") else 0  # no console window
    # ffmpeg's messages go to a temporary file, not a pipe: a pipe nobody reads
    # while the sound is copied fills up and both programs wait for ever.
    with tempfile.TemporaryFile() as errf:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf,
                                stdin=subprocess.DEVNULL, creationflags=flags)
        nbytes = 0
        try:
            while True:
                buf = proc.stdout.read(CHUNK * 8)
                if not buf:
                    break
                out.write(buf)
                nbytes += len(buf)
            code = proc.wait()
        finally:
            if proc.poll() is None:          # stopped early (disk full...): don't leave it running
                proc.kill()
                proc.wait()
            proc.stdout.close()
        errf.seek(0)
        err = errf.read().decode(errors="replace").strip()
    if code != 0 or nbytes == 0:
        raise MediaError(f"ffmpeg could not decode the file. {err[:200]}")
    return nbytes // 8


def _compute_peaks(data: np.ndarray) -> np.ndarray:
    frames = len(data)
    peaks = np.zeros(PEAK_BINS, dtype=np.float32)
    if frames == 0:
        return peaks
    edges = np.linspace(0, frames, PEAK_BINS + 1).astype(np.int64)
    step = 256  # bins per pass, keeps memory small for long files
    for b0 in range(0, PEAK_BINS, step):
        b1 = min(PEAK_BINS, b0 + step)
        lo, hi = edges[b0], edges[b1]
        if hi <= lo:
            continue
        seg = np.abs(np.asarray(data[lo:hi])).max(axis=1)
        idx = edges[b0:b1] - lo
        idx = np.clip(idx, 0, len(seg) - 1)
        mx = np.maximum.reduceat(seg, idx)
        peaks[b0:b1] = mx[: b1 - b0]
    return peaks


def compute_wave(data: np.ndarray, rate: int) -> np.ndarray:
    """The detailed waveform: for each slice of about 10 ms and each channel
    (left, right), the lowest sample, the highest, and the RMS (the loudness
    you hear, drawn lighter inside). Shape (bins, 2, 3)."""
    frames = len(data)
    if frames == 0:
        return np.zeros((1, 2, 3), dtype=np.float32)
    bins = int(min(WAVE_MAX, max(WAVE_MIN, frames / max(1, rate) * WAVE_PER_SEC)))
    bins = max(1, min(bins, frames))                 # at least one sample per slice
    out = np.zeros((bins, 2, 3), dtype=np.float32)
    edges = np.linspace(0, frames, bins + 1).astype(np.int64)
    step = 512                                        # slices per pass: little memory
    for b0 in range(0, bins, step):
        b1 = min(bins, b0 + step)
        lo, hi = int(edges[b0]), int(edges[b1])
        seg = np.asarray(data[lo:hi], dtype=np.float32)
        if seg.ndim == 1:
            seg = seg[:, None]
        if seg.shape[1] == 1:
            seg = np.repeat(seg, 2, axis=1)
        seg = seg[:, :2]
        idx = edges[b0:b1] - lo
        out[b0:b1, :, 0] = np.minimum.reduceat(seg, idx, axis=0)
        out[b0:b1, :, 1] = np.maximum.reduceat(seg, idx, axis=0)
        sq = np.add.reduceat(seg.astype(np.float64) ** 2, idx, axis=0)
        count = np.diff(np.append(idx, len(seg)))[:, None]
        out[b0:b1, :, 2] = np.sqrt(sq / np.maximum(1, count))
    return out


# ------------------------------------------------------------------ loudness (Auto level)

AUTO_REFERENCE_LUFS = -18.0   # Auto level's "0 dB": a file this loud plays as recorded
AUTO_CEILING_DB = -1.0        # a boost never takes a file's peaks above this (no clipping)
AUTO_MAX_BOOST_DB = 12.0
AUTO_MAX_CUT_DB = -30.0
AUTO_TARGETS = (0.0, -3.0, -6.0, -9.0, -12.0)


def _biquad(b, a, n: int) -> np.ndarray:
    """Impulse response (n samples) of one biquad filter."""
    b0, b1, b2 = (x / a[0] for x in b)
    a1, a2 = a[1] / a[0], a[2] / a[0]
    x = np.zeros(n)
    x[0] = 1.0
    y = np.zeros(n)
    x1 = x2 = y1 = y2 = 0.0
    for i in range(n):
        xi = x[i]
        yi = b0 * xi + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        y[i] = yi
        x2, x1, y2, y1 = x1, xi, y1, yi
    return y


def k_weighting_ir(rate: int, n: int = 8192) -> np.ndarray:
    """The K-weighting filter of ITU-R BS.1770 (a +4 dB shelf above ~1.5 kHz,
    then a high-pass at 38 Hz), as an impulse response for FFT filtering."""
    import math
    # high shelf
    g, q, fc = 4.0, 1 / math.sqrt(2), 1500.0
    A = 10 ** (g / 40)
    w0 = 2 * math.pi * fc / rate
    al = math.sin(w0) / (2 * q)
    c = math.cos(w0)
    shelf_b = (A * ((A + 1) + (A - 1) * c + 2 * math.sqrt(A) * al),
               -2 * A * ((A - 1) + (A + 1) * c),
               A * ((A + 1) + (A - 1) * c - 2 * math.sqrt(A) * al))
    shelf_a = ((A + 1) - (A - 1) * c + 2 * math.sqrt(A) * al,
               2 * ((A - 1) - (A + 1) * c),
               (A + 1) - (A - 1) * c - 2 * math.sqrt(A) * al)
    # high pass
    q, fc = 0.5, 38.0
    w0 = 2 * math.pi * fc / rate
    al = math.sin(w0) / (2 * q)
    c = math.cos(w0)
    hp_b = ((1 + c) / 2, -(1 + c), (1 + c) / 2)
    hp_a = (1 + al, -2 * c, 1 - al)
    h1 = _biquad(shelf_b, shelf_a, n)
    h2 = _biquad(hp_b, hp_a, n)
    return np.convolve(h1, h2)[:n]


def measure_loudness(data: np.ndarray, rate: int) -> float | None:
    """Integrated loudness in LUFS (ITU-R BS.1770 / EBU R128, gated), or None
    for silence.  `data` is (frames, 2) float32, read in pieces (memmap-friendly)."""
    frames = len(data)
    seg = max(1, int(round(rate * 0.1)))          # 100 ms; blocks are 4 of them (400 ms)
    nseg = frames // seg
    if nseg < 4:
        return None
    ir = k_weighting_ir(rate)
    taps = len(ir)
    chunk = seg * 400                              # 40 s of audio per FFT pass
    nfft = 1
    while nfft < chunk + taps - 1:
        nfft *= 2
    H = np.fft.rfft(ir, nfft)
    energy = np.zeros(nseg)                        # mean square per 100 ms, L + R
    tail = np.zeros((taps - 1, 2))
    used = nseg * seg
    pos = 0
    while pos < used:
        n = min(chunk, used - pos)
        x = np.asarray(data[pos:pos + n], dtype=np.float64)
        y = np.fft.irfft(np.fft.rfft(x, nfft, axis=0) * H[:, None], nfft, axis=0)
        y[:taps - 1] += tail                       # overlap-add from the previous piece
        tail = y[n:n + taps - 1].copy()
        sq = (y[:n] ** 2).sum(axis=1)
        k0 = pos // seg
        energy[k0:k0 + n // seg] = sq[: (n // seg) * seg].reshape(-1, seg).mean(axis=1)
        pos += n
    blocks = (energy[:-3] + energy[1:-2] + energy[2:-1] + energy[3:]) / 4
    with np.errstate(divide="ignore"):
        loud = -0.691 + 10 * np.log10(blocks)
    keep = blocks[loud > -70.0]                    # absolute gate
    if not len(keep):
        return None
    rel = -0.691 + 10 * np.log10(keep.mean()) - 10.0
    with np.errstate(divide="ignore"):
        keep = keep[-0.691 + 10 * np.log10(keep) > rel]   # relative gate
    if not len(keep):
        return None
    return float(-0.691 + 10 * np.log10(keep.mean()))


def auto_gain(loudness: float | None, peak: float, target_db: float = 0.0) -> tuple[float, str]:
    """The gain (dB) Auto level gives a file, and what held a boost back:
    "" (nothing), "peaks" (it would clip) or "max" (AUTO_MAX_BOOST_DB).

    The file is brought to AUTO_REFERENCE_LUFS + target_db.  Turning a file down
    always works; a boost stops where the loudest sample would reach
    AUTO_CEILING_DB, so Auto level never makes a file clip."""
    import math
    if loudness is None:
        return 0.0, ""
    want = AUTO_REFERENCE_LUFS + float(target_db) - loudness
    if want <= 0:
        return max(want, AUTO_MAX_CUT_DB), ""
    room = max(0.0, AUTO_CEILING_DB - 20 * math.log10(peak)) if peak > 0 else math.inf
    g = min(want, room, AUTO_MAX_BOOST_DB)
    if g >= want - 0.05:
        return g, ""
    return g, "peaks" if room <= AUTO_MAX_BOOST_DB else "max"


def load_audio(path: str, rate: int) -> AudioAsset:
    """Decode (or reuse the cached decode of) an audio file."""
    if not os.path.isfile(path):
        raise MediaError("File not found.")
    cdir = cache_dir()
    key = _key(path, rate)
    raw = cdir / f"{key}.f32"
    meta = cdir / f"{key}.json"
    peaks_f = cdir / f"{key}.peaks.npy"

    if not (raw.exists() and meta.exists() and peaks_f.exists()):
        tmp = raw.with_suffix(".part")
        try:
            with open(tmp, "wb") as out:
                try:
                    frames = _decode_soundfile(path, rate, out)
                except MediaError:
                    raise
                except Exception:
                    out.seek(0)
                    out.truncate()
                    frames = _decode_ffmpeg(path, rate, out)
            if frames == 0:
                raise MediaError("The file contains no audio.")
            os.replace(tmp, raw)
        finally:
            if tmp.exists():
                tmp.unlink()
        data = np.memmap(raw, dtype=np.float32, mode="r", shape=(frames, 2))
        np.save(peaks_f, _compute_peaks(data))
        meta.write_text(json.dumps({"source": os.path.abspath(path),
                                    "frames": frames, "rate": rate}))

    else:
        _touch(meta)                             # last used: the cache size limit keeps it
    info = json.loads(meta.read_text())
    frames = int(info["frames"])
    data = np.memmap(raw, dtype=np.float32, mode="r", shape=(frames, 2))
    peaks = np.load(peaks_f)
    wave_f = cdir / f"{key}.wave.npy"            # added in 0.15: made from the cached decode
    wave = None
    try:
        if wave_f.exists():
            wave = np.load(wave_f)
        else:
            wave = compute_wave(data, rate)
            tmp = wave_f.with_name(wave_f.name + ".part.npy")
            np.save(tmp, wave)
            os.replace(tmp, wave_f)
    except Exception:
        wave = None                              # the simple waveform still works
    loud_f = cdir / f"{key}.loudness.json"       # added in 0.16 (Auto level)
    loudness = None
    try:
        if loud_f.exists():
            loudness = json.loads(loud_f.read_text())["lufs"]
        else:
            loudness = measure_loudness(data, rate)
            tmp = loud_f.with_name(loud_f.name + ".part")
            tmp.write_text(json.dumps({"lufs": loudness}))
            os.replace(tmp, loud_f)
    except Exception:
        loudness = None                          # Auto level leaves this file as it is
    return AudioAsset(source=os.path.abspath(path), rate=rate, frames=frames,
                      data=data, peaks=peaks, wave=wave, loudness=loudness)


def probe_duration(path: str) -> float | None:
    """Length of a video file in seconds, using ffprobe if available."""
    if not os.path.isfile(path):
        raise MediaError("File not found.")
    if Path(path).suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".bmp",
                                     ".tif", ".tiff"}:
        return None                          # stills have no length
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    flags = 0x08000000 if sys.platform.startswith("win") else 0
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=20, creationflags=flags)
        return float(out.stdout.strip())
    except (ValueError, subprocess.SubprocessError, OSError):
        return None


# ------------------------------------------------------------------ video visuals

THUMBS = 32           # frames taken across the whole video for the filmstrip
THUMB_HEIGHT = 90     # pixels
VIDEO_PEAK_RATE = 2000


@dataclass
class VideoVisual:
    """What the video editor draws: a strip of frames and the soundtrack's shape."""
    duration: float
    times: list           # seconds, one per thumbnail
    thumbs: list          # JPEG bytes, one per thumbnail
    peaks: "np.ndarray | None"   # soundtrack peaks (PEAK_BINS), None if no sound


def _run(cmd, timeout=60) -> bytes:
    flags = 0x08000000 if sys.platform.startswith("win") else 0
    out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         timeout=timeout, creationflags=flags)
    return out.stdout if out.returncode == 0 else b""


def frame_at(path: str, t: float, height: int = 240) -> bytes:
    """One frame of a video at time t, as JPEG bytes (empty if it can't be read)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return b""
    return _run([ffmpeg, "-v", "error", "-nostdin", "-ss", f"{max(0.0, t):.3f}", "-i", path,
                 "-frames:v", "1", "-vf", f"scale=-2:{height}", "-f", "image2pipe",
                 "-c:v", "mjpeg", "-q:v", "4", "-"], timeout=20)


def _video_peaks(path: str) -> "np.ndarray | None":
    ffmpeg = shutil.which("ffmpeg")
    raw = _run([ffmpeg, "-v", "error", "-nostdin", "-i", path, "-vn", "-ac", "1",
                "-ar", str(VIDEO_PEAK_RATE), "-f", "f32le", "-"], timeout=300) if ffmpeg else b""
    if len(raw) < 8:
        return None                       # no soundtrack
    data = np.frombuffer(raw[: len(raw) // 4 * 4], dtype=np.float32)[:, None]
    return _compute_peaks(data)


def video_visual(path: str) -> VideoVisual:
    """Thumbnails and soundtrack peaks for a video file (cached on disk)."""
    if not os.path.isfile(path):
        raise MediaError("File not found.")
    if not shutil.which("ffmpeg"):
        raise MediaError("Install ffmpeg to see the video's frames.")
    cdir = cache_dir()
    key = _key(path, 0)
    cached = cdir / f"{key}.video.npz"
    if cached.exists():
        try:
            z = np.load(cached)
            _touch(cached)
            blob, offs = z["blob"].tobytes(), z["offsets"]
            thumbs = [blob[offs[i]:offs[i + 1]] for i in range(len(offs) - 1)]
            peaks = z["peaks"] if z["has_peaks"] else None
            return VideoVisual(float(z["duration"]), [float(t) for t in z["times"]], thumbs, peaks)
        except Exception:
            pass
    dur = probe_duration(path)
    if not dur:
        raise MediaError("Couldn't read the video's length.")
    times = [(i + 0.5) * dur / THUMBS for i in range(THUMBS)]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(6, os.cpu_count() or 2)) as pool:
        thumbs = list(pool.map(lambda t: frame_at(path, t, THUMB_HEIGHT), times))
    if not any(thumbs):
        raise MediaError("Couldn't read frames from this video.")
    peaks = _video_peaks(path)
    offsets = np.cumsum([0] + [len(b) for b in thumbs])
    np.savez(cached, blob=np.frombuffer(b"".join(thumbs), dtype=np.uint8), offsets=offsets,
             times=np.array(times), duration=dur, has_peaks=peaks is not None,
             peaks=peaks if peaks is not None else np.zeros(1, dtype=np.float32))
    return VideoVisual(dur, times, thumbs, peaks)


# ------------------------------------------------------------------ the cache folder
#
# Every decoded file is a group of files that share one key: KEY.f32 (the audio),
# KEY.json, KEY.peaks.npy, KEY.wave.npy, KEY.loudness.json, or KEY.video.npz for a
# video's frames.  A group's newest modification time is when it was last used
# (load_audio and video_visual touch it on every reuse), so the cache can be kept
# under a size by removing the groups that haven't been used for the longest.

PART_MAX_AGE = 24 * 3600     # a ".part" left this long is from a crash, not a decode in progress


@dataclass
class CacheEntry:
    key: str
    size: int                # bytes, all the group's files
    last_used: float         # time.time() seconds
    source: str              # the file it was decoded from ("" if not known)
    files: list


def _touch(path: Path) -> None:
    try:
        os.utime(path)
    except OSError:
        pass


def _is_key(name: str) -> bool:
    k = name.split(".", 1)[0]
    return len(k) == 40 and all(ch in "0123456789abcdef" for ch in k)


def cache_entries() -> list[CacheEntry]:
    """What is in the cache, one entry per decoded file, least recently used first."""
    groups: dict[str, list] = {}
    for f in cache_dir().iterdir():
        if f.is_file() and _is_key(f.name) and ".part" not in f.name:
            groups.setdefault(f.name.split(".", 1)[0], []).append(f)
    out = []
    for key, files in groups.items():
        size, last = 0, 0.0
        live = []
        for f in files:
            try:
                st = f.stat()
            except OSError:
                continue
            size += st.st_size
            last = max(last, st.st_mtime)
            live.append(f)
        source = ""
        try:
            source = json.loads((cache_dir() / f"{key}.json").read_text()).get("source", "")
        except (OSError, ValueError, AttributeError):
            pass
        out.append(CacheEntry(key, size, last, source, live))
    out.sort(key=lambda e: e.last_used)
    return out


def cache_size() -> tuple[int, int]:
    """(bytes, decoded files) of everything in the cache folder."""
    total, keys = 0, set()
    for f in cache_dir().iterdir():
        try:
            if f.is_file():
                total += f.stat().st_size
                if _is_key(f.name) and ".part" not in f.name:
                    keys.add(f.name.split(".", 1)[0])
        except OSError:
            pass
    return total, len(keys)


def keys_in_use(paths, rate: int) -> set[str]:
    """The cache keys of these files: their audio at this rate, and their video frames."""
    keys = set()
    for p in paths:
        for r in (rate, 0):
            try:
                keys.add(_key(p, r))
            except OSError:
                pass             # missing file: it has nothing in the cache to keep
    return keys


def _remove(entry: CacheEntry) -> int:
    freed = 0
    for f in entry.files:
        try:
            size = f.stat().st_size
            f.unlink()
            freed += size
        except OSError:
            pass                 # in use (Windows keeps mapped files) or already gone
    return freed


def _remove_stale_parts() -> int:
    import time
    freed = 0
    now = time.time()
    for f in cache_dir().iterdir():
        if ".part" not in f.name:
            continue
        try:
            st = f.stat()
            if now - st.st_mtime > PART_MAX_AGE:
                f.unlink()
                freed += st.st_size
        except OSError:
            pass
    return freed


def trim_cache(limit: int, keep: "set[str] | None" = None) -> int:
    """Remove the least recently used decoded files until the cache is under
    `limit` bytes.  Keys in `keep` (the open show's files) are never removed, even if
    the cache stays over the limit.  Returns bytes freed."""
    freed = _remove_stale_parts()
    if limit <= 0:
        return freed
    keep = keep or set()
    entries = cache_entries()
    total = sum(e.size for e in entries)
    for e in entries:                      # oldest first
        if total <= limit:
            break
        if e.key in keep:
            continue
        got = _remove(e)
        total -= got
        freed += got
    return freed


def clear_cache(keep: "set[str] | None" = None) -> int:
    """Delete the decoded files, except the keys in `keep`. Returns bytes freed."""
    keep = keep or set()
    freed = _remove_stale_parts()
    for e in cache_entries():
        if e.key not in keep:
            freed += _remove(e)
    return freed
