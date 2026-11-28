"""MIDI in and out, kept simple.

On Linux, USB MIDI interfaces show up as raw ALSA devices (/dev/snd/midiC1D0),
which we read and write directly: no extra library to install. If the
python-rtmidi package happens to be installed, its ports are offered too
(that's also how Mac and Windows will get MIDI).

Messages are plain bytes. A *trigger* is a short text a cue or setting
listens for: "note:1:60" (note 60 on channel 1), "cc:1:20", "pc:10:5".
"""

from __future__ import annotations

import glob
import os
import re
import select
import threading
from pathlib import Path

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

MSC_COMMANDS = {"go": 0x01, "stop": 0x02, "resume": 0x03, "fire": 0x07}
MSC_LIGHTING = 0x01                              # command format "Lighting - General" (Eos)


# ------------------------------------------------------------------ building

def _clamp(v, lo, hi) -> int:
    return max(lo, min(hi, int(v)))


def note_on(ch: int, note: int, velocity: int = 127) -> bytes:
    return bytes([0x90 | (_clamp(ch, 1, 16) - 1), _clamp(note, 0, 127), _clamp(velocity, 0, 127)])


def note_off(ch: int, note: int) -> bytes:
    return bytes([0x80 | (_clamp(ch, 1, 16) - 1), _clamp(note, 0, 127), 0])


def control_change(ch: int, cc: int, value: int) -> bytes:
    return bytes([0xB0 | (_clamp(ch, 1, 16) - 1), _clamp(cc, 0, 127), _clamp(value, 0, 127)])


def program_change(ch: int, program: int) -> bytes:
    return bytes([0xC0 | (_clamp(ch, 1, 16) - 1), _clamp(program, 0, 127)])


def _msc_number(text: str) -> bytes:
    t = str(text).strip()
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)?", t):
        raise ValueError(f"not a cue number: {text!r}")
    return t.encode("ascii")


def msc(device_id: int, command: str = "go", cue: str = "", cue_list: str = "",
        fmt: int = MSC_LIGHTING) -> bytes:
    """MIDI Show Control: F0 7F <device> 02 <format> <command> [cue [00 list]] F7.
    Eos reads cue 12 in list 1 as ... 31 32 00 31 ..."""
    body = bytes([0xF0, 0x7F, _clamp(device_id, 0, 127), 0x02, fmt, MSC_COMMANDS[command]])
    cue, cue_list = str(cue).strip(), str(cue_list).strip()
    if cue:
        body += _msc_number(cue)
        if cue_list:
            body += b"\x00" + _msc_number(cue_list)
    elif cue_list:
        body += b"\x00" + _msc_number(cue_list)   # "next cue in this list"
    return body + b"\xF7"


def parse_hex(text: str) -> bytes:
    """'F0 7F 01 02 01 01 F7' (or 'f07f01...') -> bytes."""
    t = re.sub(r"[\s,]|0x", "", text.strip(), flags=re.I)
    if not t or len(t) % 2 or not re.fullmatch(r"[0-9a-fA-F]+", t):
        raise ValueError("write the bytes in hex, e.g. B0 14 7F")
    data = bytes.fromhex(t)
    if not data[0] & 0x80:
        raise ValueError("the first byte must be a status byte (80 to FF)")
    return data


def to_hex(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


# ------------------------------------------------------------------ reading

class Parser:
    """Turns a byte stream into whole messages (running status, SysEx, and
    real-time bytes like clock are handled; clock/active sensing are dropped)."""

    def __init__(self):
        self.status = 0
        self.buf = bytearray()
        self.sysex = None

    @staticmethod
    def _size(status: int) -> int:
        hi = status & 0xF0
        if hi in (0xC0, 0xD0):
            return 2
        if hi in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
            return 3
        return {0xF1: 2, 0xF2: 3, 0xF3: 2}.get(status, 1)

    def feed(self, data: bytes) -> list:
        out = []
        for b in data:
            if b >= 0xF8:                        # real-time: clock, start, stop, sensing
                continue
            if self.sysex is not None:
                if b == 0xF7:
                    self.sysex.append(b)
                    out.append(bytes(self.sysex))
                    self.sysex = None
                elif b & 0x80:
                    self.sysex = None            # broken SysEx: drop it, handle this byte
                else:
                    self.sysex.append(b)
                    continue
                if b == 0xF7:
                    continue
            if b == 0xF0:
                self.sysex = bytearray([b])
                continue
            if b & 0x80:
                self.status = b if b < 0xF0 else 0
                self.buf = bytearray([b])
                if self._size(b) == 1:
                    out.append(bytes(self.buf))
                    self.buf = bytearray()
                continue
            if not self.buf:
                if not self.status:
                    continue                     # data with no status: ignore
                self.buf = bytearray([self.status])   # running status
            self.buf.append(b)
            if len(self.buf) == self._size(self.buf[0]):
                out.append(bytes(self.buf))
                self.buf = bytearray()
        return out


def trigger_of(msg: bytes) -> str | None:
    """The trigger text an incoming message matches, or None (note-offs,
    zero-velocity notes and CC value 0 don't trigger anything)."""
    if not msg or msg[0] >= 0xF0:
        return None
    hi, ch = msg[0] & 0xF0, (msg[0] & 0x0F) + 1
    if hi == 0x90 and len(msg) == 3 and msg[2] > 0:
        return f"note:{ch}:{msg[1]}"
    if hi == 0xB0 and len(msg) == 3 and msg[2] > 0:
        return f"cc:{ch}:{msg[1]}"
    if hi == 0xC0 and len(msg) == 2:
        return f"pc:{ch}:{msg[1]}"
    return None


def describe_trigger(trigger: str) -> str:
    """'note:1:60' -> 'Note C4 (60), ch 1'"""
    try:
        kind, ch, num = trigger.split(":")
        n = int(num)
    except ValueError:
        return trigger or "none"
    if kind == "note":
        return f"Note {NOTE_NAMES[n % 12]}{n // 12 - 1} ({n}), ch {ch}"
    if kind == "cc":
        return f"Control {n}, ch {ch}"
    if kind == "pc":
        return f"Program {n}, ch {ch}"
    return trigger


def parse_msc(msg: bytes):
    """An MSC message -> (device_id, command name, cue, list), else None."""
    if len(msg) < 7 or msg[0] != 0xF0 or msg[1] != 0x7F or msg[3] != 0x02 or msg[-1] != 0xF7:
        return None
    names = {v: k for k, v in MSC_COMMANDS.items()}
    command = names.get(msg[5])
    if command is None:
        return None
    fields = msg[6:-1].split(b"\x00")
    cue = fields[0].decode("ascii", "replace") if fields and fields[0] else ""
    cue_list = fields[1].decode("ascii", "replace") if len(fields) > 1 else ""
    return msg[2], command, cue, cue_list


# ------------------------------------------------------------------ ports

def _rtmidi():
    try:
        import rtmidi                            # optional: pip install python-rtmidi
        return rtmidi
    except Exception:
        return None


def _alsa_names() -> dict:
    """card number -> friendly name, from /proc/asound/cards."""
    names = {}
    try:
        for line in Path("/proc/asound/cards").read_text().splitlines():
            m = re.match(r"\s*(\d+)\s+\[[^\]]*\]:\s*(.*?)\s+-\s+(.*)", line)
            if m:
                names[int(m.group(1))] = m.group(3).strip()
    except OSError:
        pass
    return names


def list_ports(output: bool = False) -> list:
    """[(port id, name), ...] for MIDI inputs (or outputs)."""
    ports = []
    names = _alsa_names()
    for dev in sorted(glob.glob("/dev/snd/midiC*D*")):
        m = re.search(r"midiC(\d+)D(\d+)$", dev)
        if not m:
            continue
        card, sub = int(m.group(1)), int(m.group(2))
        if os.access(dev, os.W_OK if output else os.R_OK):
            label = names.get(card, f"MIDI card {card}")
            ports.append((f"raw:{dev}", f"{label} (hw:{card},{sub})"))
    rt = _rtmidi()
    if rt is not None:
        try:
            m = rt.MidiOut() if output else rt.MidiIn()
            for i, name in enumerate(m.get_ports()):
                ports.append((f"rtmidi:{name}", name))
            m.delete()
        except Exception:
            pass
    return ports


class Input:
    """Reads a MIDI port in the background; on_message(bytes) is called from
    that thread for every whole message."""

    def __init__(self, port_id: str, on_message):
        self.port_id, self.on_message = port_id, on_message
        self.parser = Parser()
        self._stop = threading.Event()
        self.fd = None
        self.rt = None
        if port_id.startswith("raw:"):
            self.fd = os.open(port_id[4:], os.O_RDONLY | os.O_NONBLOCK)
            self.thread = threading.Thread(target=self._run, name="midi-in", daemon=True)
            self.thread.start()
        elif port_id.startswith("rtmidi:"):
            rt = _rtmidi()
            if rt is None:
                raise OSError("python-rtmidi isn't installed")
            self.rt = rt.MidiIn()
            name = port_id[7:]
            ports = self.rt.get_ports()
            if name not in ports:
                raise OSError(f"MIDI input not found: {name}")
            self.rt.ignore_types(sysex=False, timing=True, active_sense=True)
            self.rt.open_port(ports.index(name))
            self.rt.set_callback(lambda ev, _d=None: [self.on_message(m) for m in
                                                      self.parser.feed(bytes(ev[0]))])
        else:
            raise OSError(f"unknown MIDI port: {port_id}")

    def _run(self):
        while not self._stop.is_set():
            try:
                ready, _, _ = select.select([self.fd], [], [], 0.25)
            except (OSError, ValueError):
                break
            if not ready:
                continue
            try:
                data = os.read(self.fd, 256)
            except BlockingIOError:
                continue
            except OSError:
                break                            # the interface was unplugged
            if not data:
                self._stop.wait(0.05)            # (a FIFO with no writer, in tests)
                continue
            for msg in self.parser.feed(data):
                try:
                    self.on_message(msg)
                except Exception:
                    pass

    def close(self):
        self._stop.set()
        if self.fd is not None:
            self.thread.join(timeout=1.0)
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        if self.rt is not None:
            try:
                self.rt.close_port()
                self.rt.delete()
            except Exception:
                pass
            self.rt = None


class Output:
    """A MIDI output port. send(bytes) raises OSError if the port is gone."""

    def __init__(self, port_id: str):
        self.port_id = port_id
        self.fd = None
        self.rt = None
        if port_id.startswith("raw:"):
            self.fd = os.open(port_id[4:], os.O_WRONLY)
        elif port_id.startswith("rtmidi:"):
            rt = _rtmidi()
            if rt is None:
                raise OSError("python-rtmidi isn't installed")
            self.rt = rt.MidiOut()
            name = port_id[7:]
            ports = self.rt.get_ports()
            if name not in ports:
                raise OSError(f"MIDI output not found: {name}")
            self.rt.open_port(ports.index(name))
        else:
            raise OSError(f"unknown MIDI port: {port_id}")

    def send(self, data: bytes):
        if self.fd is not None:
            os.write(self.fd, data)
        elif self.rt is not None:
            self.rt.send_message(list(data))

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        if self.rt is not None:
            try:
                self.rt.close_port()
                self.rt.delete()
            except Exception:
                pass
            self.rt = None
