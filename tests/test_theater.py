"""The theater tools of 0.17: Memo / Wait / Start / Devamp cues, arm and disarm,
vamp, fade shapes, load to time, the Cart, the web remote and stage display, the
OSC allowlist, the cue sheet, and auditions that never send to the desk.

Runs under xvfb-run:
    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_theater
"""

import json
import os
import shutil
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-theater-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                             # noqa: E402
import soundfile as sf                                         # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox        # noqa: E402

from opencue import cuesheet, showcontrol                      # noqa: E402
from opencue.app import dark_palette                           # noqa: E402
from opencue.checks import check_show                          # noqa: E402
from opencue.engine import Voice, shaped                       # noqa: E402
from opencue.model import Cue, Show, parse_time                # noqa: E402
from opencue.remote import CMD_HEADER, RemoteServer            # noqa: E402
from opencue.ui import C_STATUS, KeyFilter, MainWindow, Settings  # noqa: E402

CMD = {CMD_HEADER: "1"}         # what the remote page sends with every command


def dc(path, seconds, amp=0.5, rate=48000):
    sf.write(path, (amp * np.ones(int(seconds * rate))).astype(np.float32), rate, subtype="FLOAT")
    return str(path)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pure_tests():
    assert parse_time("83") == 83 and parse_time("1:23.5") == 83.5
    assert parse_time("1:02:03") == 3723 and parse_time("x") is None and parse_time("") is None
    assert showcontrol.ip_allowed("10.9.9.9", "")
    assert showcontrol.ip_allowed("192.168.1.40", "192.168.1.0/24, 10.0.0.5")
    assert showcontrol.ip_allowed("10.0.0.5", "192.168.1.0/24, 10.0.0.5")
    assert not showcontrol.ip_allowed("10.0.0.6", "192.168.1.0/24 10.0.0.5")
    assert showcontrol.ip_allowed("127.0.0.1", "10.0.0.5")       # this computer, always
    from opencue.remote import qr_matrix, remote_url
    assert remote_url("192.168.1.50", 8088) == "http://192.168.1.50:8088/"
    assert remote_url("10.0.0.2", 8088, "12 3/&") == "http://10.0.0.2:8088/?pin=12%203%2F%26"
    m = qr_matrix(remote_url("192.168.1.50", 8088, "4321"))
    assert m is not None, "segno isn't installed (pip install -r requirements.txt)"
    assert len(m) >= 21 and all(len(r) == len(m) for r in m)
    assert m[0][:7] == [True] * 7 and m[6][:7] == [True] * 7      # a finder pattern's edge
    assert not showcontrol.ip_allowed("10.0.0.5", "nonsense")    # a bad list lets no one in
    x = np.linspace(0, 1, 5)
    for shape in ("smooth", "linear", "scurve", "equal"):
        y = shaped(x, shape)
        assert abs(y[0]) < 1e-9 and abs(y[-1] - 1) < 1e-9 and np.all(np.diff(y) >= 0), shape
    assert abs(shaped(np.array([0.5]), "equal")[0] - 0.7071) < 1e-3

    class A:
        rate, frames = 1000, 1000
        data = np.stack([np.arange(1000, dtype=np.float32)] * 2, 1)
    v = Voice("x", A, 0, None, 0, 0, 0, vamp=(0.2, 0.3))
    out = np.zeros((256, 2), np.float32)
    for _ in range(4):
        out[:] = 0
        v.render(out, 256)
    assert v.vamping and 200 <= v.pos < 300, v.pos
    v.devamp()
    for _ in range(4):
        v.render(out, 256)
    assert v.done
    print("ok  times, the allowlist, fade shapes, the engine's vamp loop and devamp")

    show = Show(cues=[Cue(kind="audio", path="/x/a.wav", number="1", fade_shape="equal",
                          vamp_from=1.0, vamp_to=2.0, armed=False, cart=True),
                      Cue(kind="memo", number="2", notes="Act 2"),
                      Cue(kind="start", number="3", stop_target="9"),
                      Cue(kind="devamp", number="4", stop_target="1"),
                      Cue(kind="wait", number="5", fade_out=0.0)])
    back = Show.from_snapshot(show.snapshot(), None)
    a = back.cues[0]
    assert (a.fade_shape, a.vamp_from, a.vamp_to, a.armed, a.cart) == ("equal", 1.0, 2.0, False, True)
    assert [c.kind for c in back.cues] == ["audio", "memo", "start", "devamp", "wait"]
    texts = [p.text for p in check_show(back, lambda c: 4.0)]
    assert any("Starts cue 9, but there is no cue 9" in t for t in texts), texts
    assert any("Disarmed" in t for t in texts) and any("no wait time" in t for t in texts), texts
    rows = cuesheet.rows(back, lambda c: 4.0)
    assert rows[0]["type"] == "Audio (disarmed)" and "vamps" in rows[0]["what"], rows[0]
    assert rows[1]["notes"] == "Act 2" and rows[2]["what"] == "starts 9"
    html = cuesheet.to_html(rows, "My <Show>")
    assert "My &lt;Show&gt;" in html and "<Show>" not in html
    assert cuesheet.to_csv(rows).splitlines()[0].startswith("#,Name,Type")
    print("ok  new cue fields save and load; Check Show and the cue sheet know them")


def main():
    pure_tests()
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)
    s = Settings()
    s.edit_go_stays = False      # these tests check GO moving the marker on
    s.advance_on_end = True
    s.video_windowed = True
    s.channels = 4
    s.audition = "outs:3+4"
    port = free_port()
    s.remote_on, s.remote_port, s.remote_pin = True, port, "4321"
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.show()

    def wait(sec, until=None):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.01)
        return until is None

    def voice(cid):
        return next((v for v in list(w.engine._voices)          # (not one kept for UNDO)
                     if v.cue_id == cid and v.parked is None), None)

    def quiet():
        w.panic()
        return wait(3, lambda: not w._statuses())

    def go():
        w.last_go = 0.0
        w.go()

    assert wait(10, lambda: w.engine.started)
    src = TMP / "src"
    src.mkdir()
    files = [dc(src / "Song.wav", 4.0), dc(src / "Bell.wav", 0.6), dc(src / "Door.wav", 2.0)]
    w.add_files(files, None, 0)
    song, bell, door = w.show_.cues
    assert wait(20, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    insp = w.inspector
    w.activateWindow()
    wait(1, lambda: w.isActiveWindow())

    # ------------------------------------------------------------ memo / wait / start
    w.tree.setCurrentItem(w.items[song.id])
    w.add_control_cue("memo")
    memo = w._selected()
    assert memo.kind == "memo" and w.show_.cues.index(memo) == 1
    assert not insp.stop_row.isVisible() and not insp.fade_out.isVisible()
    w.tree.setCurrentItem(w.items[memo.id])
    go()                                     # GO on a memo: nothing plays, GO moves on
    wait(0.2)
    assert voice(song.id) is None and w._standby() is bell
    w.add_control_cue("wait")                # after Bell: Wait 5 s with ↓
    wt = w._selected()
    assert wt.kind == "wait" and wt.then == "follow" and wt.name == "Wait 5 s"
    insp.fade_out.setValue(0.4)
    wait(0.05)
    assert wt.fade_out == 0.4 and wt.name == "Wait 0.4 s", (wt.fade_out, wt.name)
    w.tree.setCurrentItem(w.items[wt.id])
    t0 = time.monotonic()
    go()                                     # Wait 0.4 s, then ↓ starts Door
    assert wait(2, lambda: voice(door.id) is not None and voice(door.id).wait <= 0)
    assert 0.3 < time.monotonic() - t0 < 1.0, time.monotonic() - t0
    assert quiet()
    print("ok  Memo plays nothing; Wait takes its time, then ↓ starts the next cue")

    w.tree.setCurrentItem(w.items[song.id])
    w.add_control_cue("start")
    st = w._selected()
    insp.stop_target.setText(door.number)
    insp.stop_target.editingFinished.emit()
    assert st.stop_target == door.number and st.name == f"Start cue {door.number}"
    w.tree.setCurrentItem(w.items[st.id])
    go()
    assert wait(2, lambda: voice(door.id) is not None)
    assert w._standby() is memo, w._standby()     # the marker moved on from the Start cue
    assert quiet()
    print("ok  a Start cue starts another cue without moving the GO marker there")

    # ------------------------------------------------------------ arm / disarm
    wait(0.2)
    w.set_armed([door], False)
    assert w.items[door.id].text(C_STATUS).startswith("⊘"), w.items[door.id].text(C_STATUS)
    w.tree.setCurrentItem(w.items[door.id])
    go()
    wait(0.3)
    assert voice(door.id) is None
    w.trigger_cue(door)
    wait(0.2)
    assert voice(door.id) is None
    w.fire(door, audition=True)              # ▶ Play still auditions it
    assert wait(1, lambda: voice(door.id) is not None)
    assert quiet()
    wait(0.2)
    w.set_armed([door], True)
    assert not w.items[door.id].text(C_STATUS).startswith("⊘")
    print("ok  a disarmed cue: GO and triggers pass over it, ▶ Play still auditions it")

    # ------------------------------------------------------------ fade shape and vamp
    w.tree.setCurrentItem(w.items[song.id])
    wait(0.1)
    assert insp.shape.isVisible() and insp.vamp_box.isVisible()
    insp.shape.setCurrentIndex(insp.shape.findData("equal"))
    insp.shape.activated.emit(insp.shape.currentIndex())
    assert song.fade_shape == "equal"
    insp.set_vamp(1.0, 1.5)
    assert song.has_vamp and insp.vamp_box.isChecked() and insp.wave.vamp == (1.0, 1.5)
    song.then = "follow"                     # ↓ waits for the devamp
    w._refresh_row(song)
    go()
    assert wait(2, lambda: voice(song.id) is not None)
    assert voice(song.id).shape == "equal"
    wait(2.5)                                # past the loop many times: still going round
    v = voice(song.id)
    assert v is not None and v.vamping and 48000 <= v.pos <= 72000, v and v.pos
    wait(0.1)
    assert "Vamping" in w.items[song.id].text(C_STATUS), w.items[song.id].text(C_STATUS)
    assert [c.kind for c in w.show_.cues[:3]] == ["audio", "start", "memo"]
    assert w._standby() is st and voice(door.id) is None     # ↓ waits for the end
    w.devamp(song)
    assert wait(4, lambda: voice(song.id) is None)
    assert wait(1, lambda: voice(door.id) is not None)       # ↓ ran the Start cue: Door
    assert quiet()
    song.then = "none"
    print("ok  vamp: the cue loops its section until a Devamp, then plays on and ends")

    w.tree.setCurrentItem(w.items[song.id])
    w.add_control_cue("devamp")
    dv = w._selected()
    assert dv.stop_target == song.number, dv.stop_target
    w.tree.setCurrentItem(w.items[song.id])
    go()                                     # song (vamps), then the Devamp cue
    assert wait(2, lambda: voice(song.id) is not None)
    wait(1.5)
    assert voice(song.id).vamping and w._standby() is dv, w._standby()
    go()
    assert wait(0.5, lambda: not voice(song.id).vamping)
    assert quiet()
    w.tree.setCurrentItem(w.items[song.id])
    insp.set_vamp(None, None)
    assert not song.has_vamp and insp.wave.vamp is None
    print("ok  a Devamp cue ends the vamp")

    # ------------------------------------------------------------ load to time
    wait(0.2)
    assert w.set_load_time(song, 2.5)
    assert "loaded at" in w.items[song.id].text(C_STATUS)
    w.tree.setCurrentItem(w.items[song.id])
    go()
    assert wait(2, lambda: voice(song.id) is not None)
    assert voice(song.id).pos >= int(2.5 * 48000) - 1, voice(song.id).pos
    assert song.id not in w._load_at
    assert quiet()
    assert not w.set_load_time(song, 9.0)    # past the end: refused
    print("ok  load to time: the next GO starts the cue that far in, once")

    # ------------------------------------------------------------ audition never sends
    w.show_.network = [{"name": "Desk", "type": "osc", "host": "127.0.0.1", "port": free_port()}]
    g = w.group_selected()
    net = Cue(kind="network", number="80", params={"device": "Desk", "command": "custom",
                                                    "text": "/go"})
    g.children.append(net)
    w._populate(select_id=g.id)
    w.fire(g, audition=True)
    wait(0.3)
    assert w._sent.get(net.id, (0, True, ""))[1] is False
    assert "audition" in w._sent[net.id][2], w._sent[net.id]
    assert quiet()
    w.undo()
    wait(0.2)
    song, bell, door = (w.show_.find_number(c.number) for c in (song, bell, door))
    assert song.kind == bell.kind == door.kind == "audio"
    print("ok  ▶ Play on a group never sends its Network / MIDI cues")

    # ------------------------------------------------------------ OSC allowlist
    w.settings.osc_allow = "10.0.0.5"
    first = w.show_.cues[0]
    w.tree.setCurrentItem(w.items[first.id])
    w._on_osc("/go", [], "10.9.9.9")
    wait(0.2)
    assert not w._statuses() and w._standby() is first
    w._on_osc(f"/cue/{bell.number}/start", [], "10.0.0.5")
    assert wait(1, lambda: voice(bell.id) is not None)
    assert quiet()
    w.settings.osc_allow = ""
    print("ok  OSC from an address that isn't on the list is ignored")

    # ------------------------------------------------------------ cart
    door.cart = bell.cart = True
    w.open_cart()
    cart = w.cart_win
    wait(0.3)
    assert set(cart.buttons) == {bell.id, door.id}, cart.buttons
    w.tree.setCurrentItem(w.items[first.id])
    cart.buttons[door.id].click()
    assert wait(1, lambda: voice(door.id) is not None)
    assert w._standby() is first                     # the GO marker stays put
    wait(0.2)
    assert "left" in cart.buttons[door.id].text(), cart.buttons[door.id].text()
    cart.buttons[door.id].click()                    # click again: stops
    assert wait(1.5, lambda: voice(door.id) is None)
    door.cart = False
    wait(0.2)
    assert set(cart.buttons) == {bell.id}
    cart.close()
    print("ok  the Cart: a button plays its cue (GO marker stays), a second click stops it")

    # ------------------------------------------------------------ web remote
    assert w.remote is not None
    base = f"http://127.0.0.1:{port}"
    page = urllib.request.urlopen(base + "/").read().decode()
    assert "<button id=\"go\">GO</button>" in page
    assert "Stage display" in urllib.request.urlopen(base + "/stage").read().decode()
    try:
        urllib.request.urlopen(base + "/state")
        raise AssertionError("no PIN: must be refused")
    except urllib.error.HTTPError as e:
        assert e.code == 401
    w._countdown = (time.monotonic() + 90, "Intermission")
    wait(0.4)
    state = json.loads(urllib.request.urlopen(base + "/state?pin=4321").read())
    assert state["standby"]["number"] == first.number, state
    assert state["countdown"]["label"] == "Intermission" and 80 < state["countdown"]["left"] <= 90
    req = urllib.request.Request(base + "/cmd/go?pin=4321", method="POST", headers=CMD)
    assert json.loads(urllib.request.urlopen(req).read())["ok"]
    assert wait(2, lambda: first.id in w._statuses())
    wait(0.4)
    state = json.loads(urllib.request.urlopen(base + "/state?pin=4321").read())
    assert state["playing"] and state["playing"][0]["number"] == first.number, state
    req = urllib.request.Request(base + "/cmd/stop?pin=4321", method="POST", headers=CMD)
    urllib.request.urlopen(req)
    assert wait(3, lambda: not w._statuses())
    w._countdown = None
    print("ok  web remote: PIN, state for the stage display, GO and STOP from a phone")

    def state_now():
        wait(0.4)
        return json.loads(urllib.request.urlopen(base + "/state?pin=4321").read())

    def send(path):
        req = urllib.request.Request(base + path + "?pin=4321", method="POST", headers=CMD)
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            return e.code

    # ------------------------------------------------------------ the Cart on the phone
    door, bell = w.show_.find(door.id), w.show_.find(bell.id)
    door.cart, door.color = True, "red"
    w.tree.setCurrentItem(w.items[first.id])
    cart = state_now()["cart"]
    assert [c["id"] for c in cart] == [c.id for c in w.show_.cues if c.cart], cart
    pad = {c["id"]: c for c in cart}
    assert set(pad) == {bell.id, door.id}, pad
    assert pad[door.id]["color"] == "#c62828" and pad[bell.id]["color"] is None
    assert pad[door.id]["line"] == "tap to play" and pad[door.id]["state"] == "", pad[door.id]
    assert send(f"/cmd/cart/{door.id}") == 200
    assert wait(1, lambda: voice(door.id) is not None)
    assert w._standby() is first                     # the GO marker stays put
    pad = {c["id"]: c for c in state_now()["cart"]}
    assert pad[door.id]["state"] == "play" and "tap to stop" in pad[door.id]["line"], pad[door.id]
    assert send(f"/cmd/cart/{door.id}") == 200       # tap again: stops
    assert wait(1.5, lambda: voice(door.id) is None)
    door.cart = False                                # not in the Cart: the phone can't play it
    assert send(f"/cmd/cart/{door.id}") == 200
    wait(0.4)
    assert voice(door.id) is None
    assert [c["id"] for c in state_now()["cart"]] == [bell.id]
    assert send("/cmd/cart/a%20b") == 404 and send("/cmd/cart") == 404
    assert send(f"/cmd/cart/{bell.id}/x") == 404
    door.color = ""
    assert quiet()
    print("ok  web remote: the Cart's buttons on the phone; only cues in the Cart play")

    # ------------------------------------------------------------ home screen and QR code
    page = urllib.request.urlopen(base + "/").read().decode()
    assert '<link rel="manifest" href="/manifest.webmanifest">' in page
    assert '<link rel="apple-touch-icon" href="/apple-touch-icon.png">' in page
    assert '"apple-mobile-web-app-capable" content="yes"' in page
    man = json.loads(urllib.request.urlopen(base + "/manifest.webmanifest").read())
    assert man["display"] == "standalone"
    assert "start_url" not in man          # the icon opens the address it was added from, PIN and all
    for icon in man["icons"]:
        data = urllib.request.urlopen(base + icon["src"]).read()
        assert data[:8] == b"\x89PNG\r\n\x1a\n", icon
        side = int.from_bytes(data[16:20], "big")
        assert icon["sizes"] == f"{side}x{side}", (icon, side)

    import opencue.ui as ui_mod
    from opencue.remote import qr_matrix, remote_url
    real_ip = ui_mod.local_ip
    try:
        ui_mod.local_ip = lambda: "192.168.1.50"
        box = w.remote_info_box()
        assert "Add to Home Screen" in box.text() and "PIN in it" in box.text(), box.text()
        assert "who has the PIN" in box.text() and "Set a PIN" not in box.text(), box.text()
        img = box.iconPixmap().toImage()
        assert not img.isNull()
        m = qr_matrix(remote_url("192.168.1.50", port, "4321"))
        cell = img.width() / (len(m) + 8)                # 4 light modules on each side
        assert img.width() == img.height() and cell >= 4, (img.width(), cell)
        for y, row in enumerate(m):                      # the picture is that code
            for x, dark in enumerate(row):
                px = img.pixelColor(int((x + 4.5) * cell), int((y + 4.5) * cell)).lightness()
                assert (px < 128) == dark, (x, y, px)
        assert img.pixelColor(1, 1).lightness() > 200    # quiet zone
        box.deleteLater()
        ui_mod.local_ip = lambda: "127.0.0.1"            # no network: no code to scan
        box = w.remote_info_box()
        assert box.iconPixmap().isNull() and "isn't on a network" in box.text()
        box.deleteLater()
    finally:
        ui_mod.local_ip = real_ip
    print("ok  web remote: home-screen icon and manifest; Show ▸ Web Remote shows its QR code")

    got = []
    rs = RemoteServer(free_port(), got.append, pin="2468", host="127.0.0.1")
    rs.pin_wait = 0.5

    def post(cmd, pin, headers=CMD):
        req = urllib.request.Request(f"http://127.0.0.1:{rs.port}/cmd/{cmd}?pin={pin}",
                                     method="POST", headers=headers)
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            return e.code

    assert post("go", "2468", headers={}) == 403 and got == []   # a page from another site
    assert post("go", "2468") == 200 and got == ["go"]
    assert post("go", "1111") == 401
    assert post("go", "1111") == 401      # the same wrong PIN again (a page still polling)
    for p in ("1112", "1113", "1114", "1115"):    # 5 different wrong PINs ...
        assert post("go", p) == 401
    assert post("go", "2468") == 429 and got == ["go"]           # ... and it has to wait
    time.sleep(0.6)
    assert post("go", "2468") == 200 and got == ["go", "go"]
    rs.close()
    print("ok  web remote: no commands from other sites, and wrong PINs make a device wait")

    # ------------------------------------------------------------ load a group to a time
    w.tree.setCurrentItem(w.items[song.id])
    g = w.group_selected()
    assert g is not None and g.children == [song]
    assert w.set_load_time(g, 1.0)
    w.tree.setCurrentItem(w.items[g.id])
    go()
    assert wait(2, lambda: voice(song.id) is not None)
    assert voice(song.id).pos >= 48000 - 1, voice(song.id).pos
    assert quiet()
    print("ok  load to time on a group: its cues start where they'd be at that time")

    # ------------------------------------------------------------ cue sheet
    out = TMP / "sheet.html"
    assert w.export_cue_sheet(str(out))
    text = out.read_text()
    assert bell.name in text and "<table>" in text
    assert w.export_cue_sheet(str(TMP / "sheet.csv"))
    assert (TMP / "sheet.csv").read_text(encoding="utf-8-sig").startswith("#,Name")
    print("ok  cue sheet export: printable page and CSV")

    # ------------------------------------------------------------ Start cues in a circle
    st = w.show_.find(st.id)                 # the show's own copy (editing made new ones)
    w.tree.setCurrentItem(w.items[st.id])
    w.add_control_cue("start")
    st2 = w._selected()
    assert st2.kind == "start" and st.number and st2.number, (st.number, st2.number)
    st2.stop_target, st.stop_target = st.number, st2.number      # each starts the other
    said = []
    flash = w.flash
    w.flash = lambda msg, error=False, ms=6000: (said.append(msg), flash(msg, error, ms))
    w.trigger_cue(st)                        # must not go round forever
    assert any("circle" in m for m in said), said
    del w.flash
    assert quiet()
    print("ok  Start cues that start each other stop after one round")

    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Discard)
    w.close()
    shutil.rmtree(TMP, ignore_errors=True)
    print("all theater tests passed")


if __name__ == "__main__":
    main()
