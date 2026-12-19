"""Network cues and MIDI cues: what each preset sends.

A Network cue sends OSC to a device listed in the show (Show > Network Devices):
    ETC Eos         fire a cue, press GO, fire a macro          (UDP, port set in Eos)
    X32 / M32       recall a scene                              (UDP 10023)
    Wing            load an item of the open show (a scene)     (UDP 2223)
    any OSC device  a message you type

A MIDI cue sends a MIDI message to the MIDI output chosen in Settings:
program change, note, control change, or MSC GO / STOP / RESUME for a
lighting desk.
"""

from __future__ import annotations

from opencue import midi, osc

DEVICE_TYPES = {                                  # type -> (label, default port)
    "eos": ("ETC Eos family", 8000),
    "x32": ("Behringer X32 / Midas M32", 10023),
    "wing": ("Behringer Wing", 2223),
    "osc": ("Other OSC device", 53000),
}

# what a Network cue can do, per device type: command -> label
NET_COMMANDS = {
    "eos": {"fire": "Fire cue", "go": "Press GO", "macro": "Fire macro", "custom": "Custom OSC"},
    "x32": {"scene": "Recall scene", "custom": "Custom OSC"},
    "wing": {"item": "Load show item (scene)", "custom": "Custom OSC"},
    "osc": {"custom": "OSC message"},
}

MIDI_MESSAGES = {
    "pc": "Program change",
    "note": "Note on",
    "noteoff": "Note off",
    "cc": "Control change",
    "msc_go": "MSC GO (lighting desk)",
    "msc_stop": "MSC STOP",
    "msc_resume": "MSC RESUME",
    "hex": "Raw bytes (hex)",
}


def find_device(show, name: str) -> dict | None:
    for d in show.network:
        if d.get("name", "").strip().lower() == str(name).strip().lower():
            return d
    return None


def _number(text: str, what: str, lo: int | None = None, hi: int | None = None) -> int:
    try:
        n = int(str(text).strip())
    except ValueError:
        raise ValueError(f"type the {what} number") from None
    if (lo is not None and n < lo) or (hi is not None and n > hi):
        raise ValueError(f"the {what} number goes from {lo} to {hi}")
    return n


def _cue_number(text: str, what: str = "cue") -> str:
    t = str(text).strip()
    try:
        float(t)
    except ValueError:
        raise ValueError(f"type the {what} number") from None
    return t


def build_network(device: dict, params: dict) -> list:
    """-> [(address, args), ...] to send, or ValueError saying what's missing."""
    kind = device.get("type", "osc")
    cmd = params.get("cmd") or next(iter(NET_COMMANDS.get(kind, {"custom": ""})))
    if cmd == "custom" or kind == "osc":
        return [osc.parse_text(params.get("text", ""))]
    if kind == "eos":
        if cmd == "go":
            return [("/eos/key/go_0", [])]
        if cmd == "macro":
            return [(f"/eos/macro/{_number(params.get('num', ''), 'macro', 1)}/fire", [])]
        cue = _cue_number(params.get("cue", ""))
        lst = str(params.get("list", "")).strip()
        if lst:
            return [(f"/eos/cue/{_cue_number(lst, 'cue list')}/{cue}/fire", [])]
        return [(f"/eos/cue/{cue}/fire", [])]
    if kind == "x32":
        return [("/-action/goscene", [_number(params.get("num", ""), "scene", 0, 99)])]
    if kind == "wing":
        n = _number(params.get("num", ""), "show item", 0)
        return [("/$ctl/lib/$actionidx", [n]), ("/$ctl/lib/$action", ["GO"])]
    raise ValueError(f"unknown device type {kind!r}")


def describe_network(device: dict | None, params: dict) -> str:
    """A short name for the cue: 'Eos: fire cue 1/12'."""
    if device is None:
        return f"Network: no device {params.get('device', '')!r}".strip()
    name = device.get("name") or DEVICE_TYPES.get(device.get("type"), ("Device",))[0]
    kind = device.get("type", "osc")
    cmd = params.get("cmd", "")
    if kind == "eos" and cmd == "fire":
        lst = str(params.get("list", "")).strip()
        cue = str(params.get("cue", "")).strip() or "?"
        return f"{name}: fire cue {lst + '/' if lst else ''}{cue}"
    if kind == "eos" and cmd == "go":
        return f"{name}: GO"
    if kind == "eos" and cmd == "macro":
        return f"{name}: macro {params.get('num', '?')}"
    if kind == "x32" and cmd == "scene":
        return f"{name}: scene {params.get('num', '?')}"
    if kind == "wing" and cmd == "item":
        return f"{name}: show item {params.get('num', '?')}"
    return f"{name}: {params.get('text', '').strip() or 'OSC'}"


def test_message(device: dict) -> list:
    """A harmless message to check a device answers (X32 and Wing reply to it)."""
    return {"eos": [("/eos/ping", [])], "x32": [("/info", [])],
            "wing": [("/$ctl/OSC/ronly", [])]}.get(device.get("type"), [])


def build_midi(params: dict) -> list:
    """-> [bytes, ...] to send, or ValueError saying what's wrong."""
    m = params.get("msg", "pc")
    ch = _number(params.get("ch", 1), "channel", 1, 16)
    if m == "pc":
        return [midi.program_change(ch, _number(params.get("num", 0), "program", 0, 127))]
    if m == "note":
        return [midi.note_on(ch, _number(params.get("num", 60), "note", 0, 127),
                             _number(params.get("val", 127), "velocity", 0, 127))]
    if m == "noteoff":
        return [midi.note_off(ch, _number(params.get("num", 60), "note", 0, 127))]
    if m == "cc":
        return [midi.control_change(ch, _number(params.get("num", 0), "controller", 0, 127),
                                    _number(params.get("val", 127), "value", 0, 127))]
    if m.startswith("msc_"):
        dev = _number(params.get("dev", 1), "device ID", 0, 127)
        cue = str(params.get("cue", "")).strip()
        lst = str(params.get("list", "")).strip()
        if cue:
            _cue_number(cue)
        if lst:
            _cue_number(lst, "cue list")
        return [midi.msc(dev, m[4:], cue, lst)]
    if m == "hex":
        return [midi.parse_hex(params.get("hex", ""))]
    raise ValueError(f"unknown MIDI message {m!r}")


def describe_midi(params: dict) -> str:
    m = params.get("msg", "pc")
    ch = params.get("ch", 1)
    if m == "pc":
        return f"MIDI program {params.get('num', 0)}, ch {ch}"
    if m in ("note", "noteoff"):
        return f"MIDI note {'off ' if m == 'noteoff' else ''}{params.get('num', 60)}, ch {ch}"
    if m == "cc":
        return f"MIDI CC {params.get('num', 0)} = {params.get('val', 127)}, ch {ch}"
    if m.startswith("msc_"):
        cue = str(params.get("cue", "")).strip()
        lst = str(params.get("list", "")).strip()
        what = f" cue {lst + '/' if lst else ''}{cue}" if cue else (f" list {lst}" if lst else "")
        return f"MSC {m[4:].upper()}{what} (device {params.get('dev', 1)})"
    return f"MIDI {params.get('hex', '').strip() or 'bytes'}"


def parse_allow(text: str) -> tuple[list, list]:
    """'192.168.1.20, 10.0.0.0/24' -> (networks, bad entries). Commas, spaces or
    new lines between entries."""
    import ipaddress
    nets, bad = [], []
    for part in str(text or "").replace(",", " ").split():
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            bad.append(part)
    return nets, bad


def ip_allowed(ip: str, allow_text: str) -> bool:
    """May this address control the show (OSC in, web remote)? An empty list lets
    everyone in; this computer itself (127.0.0.1, ::1) is always allowed."""
    import ipaddress
    nets, bad = parse_allow(allow_text)
    if not nets and not bad:
        return True
    try:
        addr = ipaddress.ip_address(str(ip).split("%")[0])
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    if getattr(addr, "ipv4_mapped", None) is not None:
        addr = addr.ipv4_mapped
    return any(addr.version == n.version and addr in n for n in nets)
