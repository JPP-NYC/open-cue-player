"""Web remote and stage display: the show on any phone, tablet or screen.

Off by default (File ▸ Settings ▸ Show control). When it's on, the app serves
two pages on the local network, with nothing to install on the other device:

    http://<this computer>:<port>/        the remote: GO, STOP, PAUSE, Fade & GO,
                                          standby up / down, what's playing
    http://<this computer>:<port>/stage   the stage display: big clock, what's
                                          playing and its time left, what's next
                                          and its notes, the countdown

A PIN can be set: then every page and command needs it (the remote asks for it
once; the stage display takes it in the address: /stage?pin=1234). PIN_TRIES
different wrong PINs from one address make it wait PIN_WAIT seconds, so a PIN
can't be found by trying them all. The "Accept control from" list in Settings
applies here too.

Commands only come from the remote page: they must carry the CMD_HEADER header.
A web page from any other site, open on this computer or on a phone on the same
network, can't send it (the browser would have to ask this server first, and it
never says yes), so it can't fire cues behind the operator's back.

The server runs in a background thread. It never touches the window: commands
go through `on_command(name)` (the window hands it a Qt signal, so they run on
the main thread) and the pages read a snapshot of the state that the window
puts in `self.state` every few ticks.
"""

from __future__ import annotations

import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

COMMANDS = ("go", "fadego", "stop", "panic", "pause", "next", "prev", "devamp")
CMD_HEADER = "X-Open-Cue-Remote"   # every command must carry it, set to "1"
PIN_TRIES = 5                      # different wrong PINs from one address ...
PIN_WAIT = 30.0                    # ... before it has to wait this many seconds


class RemoteServer:
    def __init__(self, port: int, on_command, pin: str = "", allowed=lambda ip: True,
                 host: str = "0.0.0.0"):
        self.port = int(port)
        self.on_command = on_command
        self.pin = str(pin or "").strip()
        self.allowed = allowed
        self.state: dict = {}
        self.pin_wait = PIN_WAIT
        self._fails: dict[str, tuple[int, str, float]] = {}   # ip -> (wrong PINs, last, wait until)
        self._fails_lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "OpenCuePlayer"

            def log_message(self, *_a):          # no console spam
                pass

            def _ok_client(self, query) -> bool:
                ip = self.client_address[0]
                if not owner.allowed(ip):
                    self._send(403, "text/plain", b"Not allowed from this address "
                                                  b"(File > Settings > Show control).")
                    return False
                if owner.pin:
                    if owner._waiting(ip):
                        self._send(429, "application/json", b'{"error": "wait"}')
                        return False
                    given = (self.headers.get("X-Pin") or (query.get("pin") or [""])[0]).strip()
                    if not hmac.compare_digest(given.encode(), owner.pin.encode()):
                        owner._wrong_pin(ip, given)
                        self._send(401, "application/json", b'{"error": "pin"}')
                        return False
                    owner._right_pin(ip)
                return True

            def _send(self, code: int, ctype: str, body: bytes):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                url = urlparse(self.path)
                query = parse_qs(url.query)
                if url.path in ("/", "/remote", "/stage"):
                    if not owner.allowed(self.client_address[0]):
                        self._ok_client(query)
                        return
                    page = STAGE_PAGE if url.path == "/stage" else REMOTE_PAGE
                    self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
                elif url.path == "/state":
                    if self._ok_client(query):
                        self._send(200, "application/json",
                                   json.dumps(owner.state).encode("utf-8"))
                else:
                    self._send(404, "text/plain", b"Not found")

            def do_POST(self):
                url = urlparse(self.path)
                query = parse_qs(url.query)
                parts = [p for p in url.path.split("/") if p]
                if len(parts) != 2 or parts[0] != "cmd" or parts[1] not in COMMANDS:
                    self._send(404, "text/plain", b"Not found")
                    return
                if self.headers.get(CMD_HEADER) != "1":     # not from the remote page
                    self._send(403, "text/plain", b"Commands only come from the remote page.")
                    return
                if not self._ok_client(query):
                    return
                try:
                    owner.on_command(parts[1])
                except Exception:                 # a bad command never kills the server
                    pass
                self._send(200, "application/json", b'{"ok": true}')

        self.httpd = ThreadingHTTPServer((host, self.port), Handler)   # OSError if taken
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="web-remote",
                                       daemon=True)
        self.thread.start()

    def _waiting(self, ip: str) -> bool:
        with self._fails_lock:
            return time.monotonic() < self._fails.get(ip, (0, "", 0.0))[2]

    def _wrong_pin(self, ip: str, given: str) -> None:
        """No PIN, or the same wrong PIN again (a page still polling with an old
        one), doesn't count; PIN_TRIES different ones make the address wait."""
        with self._fails_lock:
            n, last, until = self._fails.get(ip, (0, "", 0.0))
            if not given or given == last:
                return
            n += 1
            if n >= PIN_TRIES:
                self._fails[ip] = (0, "", time.monotonic() + self.pin_wait)
            else:
                self._fails[ip] = (n, given, until)

    def _right_pin(self, ip: str) -> None:
        with self._fails_lock:
            self._fails.pop(ip, None)

    def close(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except OSError:
            pass
        self.thread.join(timeout=1.0)


_STYLE = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin: 0; background: #0d0f13; color: #e8ebf1;
       font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
.cap { font-size: .8em; letter-spacing: .08em; text-transform: uppercase; color: #9aa3b2; }
.box { border-radius: 10px; padding: 10px 14px; margin: 8px; }
.now { background: #132a45; border: 2px solid #4c8fd6; }
.sb { background: #2e2a14; border: 2px solid #f5c542; }
.big { font-size: 1.6em; font-weight: 700; }
.dim { color: #9aa3b2; }
.err { color: #ff8a80; }
#notes { white-space: pre-wrap; }
"""

REMOTE_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<title>Open Cue Player remote</title>
<style>""" + _STYLE + """
.row { display: flex; gap: 8px; margin: 8px; }
button { flex: 1; font-size: 1.3em; font-weight: 700; padding: 18px 6px; border-radius: 10px;
         border: 2px solid #2e333d; background: #262a33; color: #e8ebf1; touch-action: manipulation; }
#go { background: #1f7a3e; font-size: 2.4em; padding: 34px 6px; }
#stop { background: #b3261e; }
#pause.on { background: #f0a04b; color: #1a1206; }
#pinbox { display: none; margin: 8px; }
#pinbox input { font-size: 1.4em; width: 8em; }
</style></head><body>
<div id="pinbox" class="box sb">PIN: <input id="pin" inputmode="numeric" autocomplete="off">
 <button id="pinok" style="flex:none">OK</button></div>
<div class="box now"><div class="cap">Now playing</div>
 <div id="now" class="big">—</div><div id="others" class="dim"></div></div>
<div class="box sb"><div class="cap">Standby</div><div id="sb" class="big">—</div>
 <div id="notes" class="dim"></div></div>
<div class="row"><button id="go">GO</button></div>
<div class="row"><button id="prev">▲ Up</button><button id="next">▼ Down</button>
 <button id="fadego">Fade &amp; GO</button></div>
<div class="row"><button id="pause">PAUSE</button><button id="stop">STOP</button></div>
<div id="msg" class="box dim"></div>
<script>
"use strict";
const $ = (id) => document.getElementById(id);
const WAIT = "Too many wrong PINs: wait 30 seconds, then try again.";
let pin = localStorage.getItem("ocp-pin") || "";
function q() { return pin ? "?pin=" + encodeURIComponent(pin) : ""; }
function needPin() { $("pinbox").style.display = "block"; }
$("pinok").addEventListener("click", () => {
  pin = $("pin").value.trim(); localStorage.setItem("ocp-pin", pin);
  $("pinbox").style.display = "none"; poll();
});
function cmd(name) {
  if (navigator.vibrate) navigator.vibrate(30);
  fetch("/cmd/" + name + q(), {method: "POST", headers: {"X-Open-Cue-Remote": "1"}}).then((r) => {
    if (r.status === 401) needPin();
    else if (r.status === 429) $("msg").textContent = WAIT;
    else if (r.status === 403) $("msg").textContent = "This device isn't allowed to control the show.";
  }).catch(() => { $("msg").textContent = "Can't reach the show computer."; });
}
for (const id of ["go", "fadego", "stop", "pause", "next", "prev"]) {
  $(id).addEventListener("click", () => cmd(id));
}
function line(c) { return (c.number ? c.number + "  " : "") + c.name; }
function show(s) {
  const now = s.playing || [];
  $("now").textContent = now.length ? line(now[0]) + "   " + now[0].time : "—";
  $("others").textContent = now.slice(1, 4).map((c) => line(c) + "  " + c.time).join("\\n");
  $("sb").textContent = s.standby ? line(s.standby) : "End of the list";
  $("notes").textContent = s.standby ? s.standby.notes : "";
  $("pause").textContent = s.paused ? "RESUME" : "PAUSE";
  $("pause").classList.toggle("on", !!s.paused);
  $("msg").textContent = s.show ? s.show + (s.show_mode ? "  ·  Show Mode" : "") : "";
}
function poll() {
  fetch("/state" + q()).then((r) => {
    if (r.status === 401) { needPin(); return null; }
    if (r.status === 429) { $("msg").textContent = WAIT; return null; }
    if (r.status === 403) { $("msg").textContent = "This device isn't allowed (Settings on the show computer)."; return null; }
    return r.json();
  }).then((s) => { if (s) show(s); }).catch(() => { $("msg").textContent = "Can't reach the show computer."; });
}
setInterval(poll, 400); poll();
</script></body></html>
"""

STAGE_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Stage display</title>
<style>""" + _STYLE + """
body { height: 100vh; display: flex; flex-direction: column; font-size: 2.6vh; }
#top { display: flex; justify-content: space-between; align-items: baseline; margin: 8px 14px; }
#clock { font-size: 7vh; font-weight: 700; font-variant-numeric: tabular-nums; }
#cd { font-size: 7vh; font-weight: 700; color: #f5c542; font-variant-numeric: tabular-nums; }
#cdl { color: #f5c542; }
.now { flex: 1.2; } .sb { flex: 1; }
#nowname { font-size: 5vh; font-weight: 700; }
#left { font-size: 11vh; font-weight: 800; font-variant-numeric: tabular-nums; }
#sbname { font-size: 4.5vh; font-weight: 700; }
#notes { font-size: 3.4vh; white-space: pre-wrap; color: #fff6d6; }
#pause { color: #f0a04b; font-weight: 800; }
</style></head><body>
<div id="top"><div><span id="clock">--:--</span> <span id="pause"></span></div>
 <div style="text-align:right"><div id="cdl" class="cap"></div><div id="cd"></div></div></div>
<div class="box now"><div class="cap">Now playing</div><div id="nowname">—</div>
 <div id="left"></div><div id="others" class="dim"></div></div>
<div class="box sb"><div class="cap">Next</div><div id="sbname">—</div><div id="notes"></div></div>
<div id="msg" class="dim" style="margin:0 14px 8px"></div>
<script>
"use strict";
const $ = (id) => document.getElementById(id);
const pin = new URLSearchParams(location.search).get("pin") || "";
const q = pin ? "?pin=" + encodeURIComponent(pin) : "";
function line(c) { return (c.number ? c.number + "  " : "") + c.name; }
function mmss(t) { t = Math.max(0, Math.round(t)); const m = Math.floor(t / 60), s = t % 60;
  return m + ":" + String(s).padStart(2, "0"); }
function tick() { const d = new Date();
  $("clock").textContent = d.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}); }
function show(s) {
  const now = s.playing || [];
  $("nowname").textContent = now.length ? line(now[0]) : "—";
  $("left").textContent = now.length ? now[0].time : "";
  $("others").textContent = now.slice(1, 4).map((c) => line(c) + "  " + c.time).join("   ·   ");
  $("sbname").textContent = s.standby ? line(s.standby) : "End of the list";
  $("notes").textContent = s.standby ? s.standby.notes : "";
  $("pause").textContent = s.paused ? "PAUSED" : "";
  $("cdl").textContent = s.countdown ? s.countdown.label : "";
  $("cd").textContent = s.countdown ? mmss(s.countdown.left) : "";
  $("msg").textContent = "";
}
function poll() {
  fetch("/state" + q).then((r) => {
    if (r.status === 401) { $("msg").textContent = "Add ?pin=… to the address (the PIN set on the show computer)."; return null; }
    if (r.status === 429) { $("msg").textContent = "Too many wrong PINs: wait 30 seconds."; return null; }
    if (r.status === 403) { $("msg").textContent = "This screen isn't allowed (Settings on the show computer)."; return null; }
    return r.json();
  }).then((s) => { if (s) show(s); }).catch(() => { $("msg").textContent = "Can't reach the show computer."; });
}
setInterval(poll, 400); setInterval(tick, 1000); poll(); tick();
</script></body></html>
"""
