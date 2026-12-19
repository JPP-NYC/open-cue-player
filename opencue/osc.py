"""OSC (Open Sound Control) over UDP: just enough to talk to lighting desks,
mixers and remote apps. No extra library needed.

    encode("/eos/cue/1/12/fire")             -> bytes ready to send
    encode("/-action/goscene", [5])          -> int argument
    send("10.101.100.101", 8000, [("/eos/key/go_0", [])])
    decode(data)                              -> [(address, [args...]), ...]
"""

from __future__ import annotations

import shlex
import socket
import struct
import threading


def _pad(b: bytes) -> bytes:
    return b + b"\0" * (4 - len(b) % 4)          # OSC strings: NUL-terminated, 4-byte aligned


def encode(address: str, args=()) -> bytes:
    """One OSC message. Args: int -> i, float -> f, str -> s, bool -> T/F."""
    tags, data = ",", b""
    for a in args:
        if isinstance(a, bool):
            tags += "T" if a else "F"
        elif isinstance(a, int):
            tags += "i"
            data += struct.pack(">i", a)
        elif isinstance(a, float):
            tags += "f"
            data += struct.pack(">f", a)
        else:
            tags += "s"
            data += _pad(str(a).encode("utf-8"))
    return _pad(address.encode("utf-8")) + _pad(tags.encode()) + data


def _read_str(data: bytes, i: int) -> tuple[str, int]:
    end = data.index(b"\0", i)
    s = data[i:end].decode("utf-8", "replace")
    return s, (end + 4) & ~3


MAX_BUNDLE_DEPTH = 8                              # real senders nest one or two deep


def decode(data: bytes, _depth: int = 0) -> list:
    """A packet -> list of (address, args). Bundles are unpacked; junk gives []."""
    try:
        if data.startswith(b"#bundle\0"):
            if _depth >= MAX_BUNDLE_DEPTH:
                return []
            out, i = [], 16                       # "#bundle", then an 8-byte time tag
            while i + 4 <= len(data):
                (size,) = struct.unpack(">i", data[i:i + 4])
                if size <= 0 or i + 4 + size > len(data):
                    break                         # a bad size: never loop or read past the end
                out += decode(data[i + 4:i + 4 + size], _depth + 1)
                i += 4 + size
            return out
        address, i = _read_str(data, 0)
        if not address.startswith("/"):
            return []
        if i >= len(data):
            return [(address, [])]                # no type tags at all (very old senders)
        tags, i = _read_str(data, i)
        args = []
        for t in tags.lstrip(","):
            if t == "i":
                args.append(struct.unpack(">i", data[i:i + 4])[0])
                i += 4
            elif t == "f":
                args.append(round(struct.unpack(">f", data[i:i + 4])[0], 6))
                i += 4
            elif t == "d":
                args.append(struct.unpack(">d", data[i:i + 8])[0])
                i += 8
            elif t == "h":
                args.append(struct.unpack(">q", data[i:i + 8])[0])
                i += 8
            elif t in "sS":
                s, i = _read_str(data, i)
                args.append(s)
            elif t == "T":
                args.append(True)
            elif t == "F":
                args.append(False)
            elif t in "NI":
                args.append(None)
            elif t == "b":
                (size,) = struct.unpack(">i", data[i:i + 4])
                if size < 0 or i + 4 + size > len(data):
                    break
                args.append(data[i + 4:i + 4 + size])
                i += 4 + size + (-size % 4)
            else:
                break                             # a type we don't know: stop here
        return [(address, args)]
    except (ValueError, struct.error, IndexError):
        return []


def parse_text(text: str) -> tuple[str, list]:
    """'/eos/chan/1 at 50' or '/ch/01/mix/fader 0.75' -> (address, args).
    Numbers become int or float; quote text with spaces: '/x "two words"'."""
    parts = shlex.split(text.strip())
    if not parts:
        raise ValueError("empty OSC message")
    address, args = parts[0], []
    if not address.startswith("/"):
        raise ValueError("an OSC address starts with /")
    for p in parts[1:]:
        try:
            args.append(int(p))
        except ValueError:
            try:
                args.append(float(p))
            except ValueError:
                args.append(p)
    return address, args


def to_text(address: str, args=()) -> str:
    """How a message reads on screen: /-action/goscene 5"""
    shown = []
    for a in args:
        if isinstance(a, str) and (" " in a or not a):
            shown.append(f'"{a}"')
        else:
            shown.append(str(a))
    return " ".join([address] + shown)


def send(host: str, port: int, messages, wait_reply: float = 0.0):
    """Send messages (list of (address, args)) over UDP, in order.
    With wait_reply, wait that long for any answer and return it (decoded),
    else return []. Raises OSError when the address can't be used."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for address, args in messages:
            s.sendto(encode(address, args), (host, int(port)))
        if wait_reply <= 0:
            return []
        s.settimeout(wait_reply)
        try:
            data, _ = s.recvfrom(65536)
        except (socket.timeout, OSError):
            return []
        return decode(data)


class Server:
    """Listens for OSC on a UDP port, in a background thread.
    on_message(address, args, sender_ip) is called from that thread."""

    def __init__(self, port: int, on_message, host: str = "0.0.0.0"):
        self.port = int(port)
        self.on_message = on_message
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, self.port))        # raises OSError if the port is taken
        self.sock.settimeout(0.3)
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="osc-in", daemon=True)
        self.thread.start()

    def _run(self):
        while not self._stop.is_set():
            try:
                data, addr = self.sock.recvfrom(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                messages = decode(data)
            except Exception:                     # a bad packet never kills the listener
                continue
            for address, args in messages:
                try:
                    self.on_message(address, args, addr[0])
                except Exception:                 # a bad handler never kills the listener
                    pass

    def close(self):
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(timeout=1.0)
