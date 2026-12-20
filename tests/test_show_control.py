"""Hotkeys, Network (OSC) cues, MIDI cues, MIDI / OSC triggers, in the window.

Fake devices stand in for the real ones: UDP listeners on this machine play
Eos, the X32 and the Wing; named pipes play a USB MIDI interface.

    OPENCUE_MPV_OPTS="gpu-sw=yes,ao=null" xvfb-run -a python -m tests.test_show_control
"""

import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="opencue-control-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[var] = str(TMP / var.lower())
os.environ["OPENCUE_SETTINGS"] = str(TMP / "settings.ini")   # never the real preferences

import numpy as np                                             # noqa: E402
import soundfile as sf                                         # noqa: E402
from PySide6.QtCore import Qt                                  # noqa: E402
from PySide6.QtGui import QKeySequence                         # noqa: E402
from PySide6.QtTest import QTest                               # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox        # noqa: E402

from opencue import midi, osc                                  # noqa: E402
from opencue.app import dark_palette                           # noqa: E402
from opencue.ui import C_STATUS, KeyFilter, MainWindow, NetworkDialog, Settings  # noqa: E402

SHOTS = Path(os.environ.get("OPENCUE_SHOTS", TMP))


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeDevice:
    """A UDP OSC device: records what it gets; answers like an X32 if asked."""

    def __init__(self, answer=False):
        self.port = free_port()
        self.got = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", self.port))
        self.sock.settimeout(0.2)
        self.answer = answer
        self.stop = False
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while not self.stop:
            try:
                data, addr = self.sock.recvfrom(65536)
            except socket.timeout:
                continue
            except OSError:
                return
            msgs = osc.decode(data)
            self.got += msgs
            if self.answer:
                self.sock.sendto(osc.encode("/info", ["V2.07", "osc-server", "X32", "4.06"]), addr)


def tone(path, seconds=3.0):
    sf.write(path, (0.3 * np.ones(int(seconds * 48000))).astype(np.float32), 48000, subtype="FLOAT")
    return str(path)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenCuePlayer")
    app.setOrganizationName("OpenCuePlayer")
    app.setStyle("Fusion")
    dark_palette(app)

    # a fake USB MIDI interface: one pipe the app reads, one it writes
    midi_in_path, midi_out_path = str(TMP / "midi-in"), str(TMP / "midi-out")
    os.mkfifo(midi_in_path)
    os.mkfifo(midi_out_path)
    out_reader = os.open(midi_out_path, os.O_RDONLY | os.O_NONBLOCK)
    osc_port = free_port()

    s = Settings()
    s.midi_in, s.midi_out = f"raw:{midi_in_path}", f"raw:{midi_out_path}"
    s.osc_in, s.osc_port = True, osc_port
    w = MainWindow(s)
    app.installEventFilter(KeyFilter(w))
    w.show()

    def wait(sec, until=None):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.005)
        return until is None

    def playing(cue):
        return cue.id in w._statuses()

    def quiet():
        w.panic()
        return wait(3, lambda: not w._statuses())

    assert wait(10, lambda: w.engine.started)
    assert wait(3, lambda: w.midi_in is not None and w.midi_out is not None and w.osc_server)
    in_writer = os.open(midi_in_path, os.O_WRONLY)

    def midi_send(*data):
        os.write(in_writer, bytes(data))

    def midi_read():
        try:
            return os.read(out_reader, 1024)
        except BlockingIOError:
            return b""

    src = TMP / "src"
    src.mkdir()
    w.add_files([tone(src / "One.wav"), tone(src / "Two.wav"), tone(src / "Three.wav")], None, 0)
    one, two, three = w.show_.cues
    assert wait(20, lambda: all(w.media.state(c) == "ready" for c in w.show_.cues))
    w.activateWindow()
    wait(1, lambda: w.isActiveWindow())
    insp = w.inspector

    # ---------------------------------------------- hotkeys
    w.tree.setCurrentItem(w.items[two.id])
    wait(0.1)
    insp.hotkey.setKeySequence(QKeySequence("F5"))
    insp.hotkey.editingFinished.emit()
    assert two.hotkey == "F5", two.hotkey
    w.tree.setCurrentItem(w.items[one.id])
    w.tree.setFocus()
    wait(0.1)
    QTest.keyClick(w.tree, Qt.Key.Key_F5)
    assert wait(1, lambda: playing(two)), "F5 should fire cue 2"
    assert w._standby() is one and not playing(one), "a hotkey never moves the GO marker"
    assert quiet()
    for bad in ("Space", "Ctrl+K", "Escape", "Down"):
        assert not w.set_hotkey(three, bad), bad
    assert not w.set_hotkey(three, "F5"), "F5 belongs to cue 2"
    assert w.set_hotkey(three, "Shift+A") and three.hotkey == "Shift+A"
    QTest.keyClick(w.tree, Qt.Key.Key_A, Qt.KeyboardModifier.ShiftModifier)
    assert wait(1, lambda: playing(three))
    assert quiet()
    insp.name.setFocus()                                      # typing a name: keys are text
    wait(0.1)
    QTest.keyClick(insp.name, Qt.Key.Key_F5)
    wait(0.3)
    assert not playing(two)
    w.tree.setFocus()
    print("ok  hotkeys: F5 fires its cue (GO marker stays), reserved / taken keys refused")

    # ---------------------------------------------- network cues
    eos, x32, wing = FakeDevice(), FakeDevice(answer=True), FakeDevice()
    w.show_.network = [{"name": "Eos", "type": "eos", "host": "127.0.0.1", "port": eos.port},
                       {"name": "X32", "type": "x32", "host": "127.0.0.1", "port": x32.port},
                       {"name": "Wing", "type": "wing", "host": "127.0.0.1", "port": wing.port}]
    w.tree.setCurrentItem(w.items[three.id])
    w.add_network_cue()
    n1 = w._selected()
    assert n1.kind == "network" and n1.params["device"] == "Eos" and n1.params["cmd"] == "fire"
    assert insp.send_row.isVisibleTo(insp) and insp.net_box.isVisibleTo(insp)
    insp.net_a.setText("12")
    insp.net_b.setText("1")
    insp.net_a.editingFinished.emit()
    insp.net_b.editingFinished.emit()
    assert n1.params["cue"] == "12" and n1.params["list"] == "1" and n1.name == "Eos: fire cue 1/12"
    assert "/eos/cue/1/12/fire" in insp.send_info.text()
    insp.send_btn.click()                                     # ▶ Send now
    assert wait(1, lambda: eos.got), "Eos got nothing"
    assert eos.got[-1] == ("/eos/cue/1/12/fire", []), eos.got
    assert "Sent" in w.items[n1.id].text(C_STATUS)
    # an X32 scene, then a Wing show item, by changing the device in the panel
    w.add_network_cue()
    n2 = w._selected()
    insp.net_dev.setCurrentIndex(insp.net_dev.findData("X32"))
    insp.net_dev.activated.emit(insp.net_dev.currentIndex())
    assert n2.params["device"] == "X32" and insp.net_cmd.currentData() == "scene"
    insp.net_a.setText("7")
    insp.net_a.editingFinished.emit()
    w.add_network_cue()
    n3 = w._selected()
    insp.net_dev.setCurrentIndex(insp.net_dev.findData("Wing"))
    insp.net_dev.activated.emit(insp.net_dev.currentIndex())
    insp.net_a.setText("3")
    insp.net_a.editingFinished.emit()
    assert n3.name == "Wing: show item 3", n3.name
    # GO through them: ⇊ on the X32 cue sends the Wing cue at the same time
    n2.then = "continue"
    w.tree.setCurrentItem(w.items[n2.id])
    w.last_go = 0
    w.go()
    assert wait(1, lambda: x32.got and len(wing.got) >= 2)
    assert x32.got[-1] == ("/-action/goscene", [7]), x32.got
    assert wing.got[-2:] == [("/$ctl/lib/$actionidx", [3]), ("/$ctl/lib/$action", ["GO"])], wing.got
    # a Network cue inside a group goes with the group's GO
    eos.got.clear()
    w.show_.cues.remove(n1)
    grp = w.show_.cues[0]
    w.show_.cues[0] = type(grp)(kind="group", number="20", name="Song + lights",
                                children=[one, n1])
    one.delay, n1.delay = 0.0, 0.3
    w._populate(select_id=grp.id)
    grp = w.show_.cues[0]
    w.tree.setCurrentItem(w.items[grp.id])
    w.last_go = 0
    t0 = time.monotonic()
    w.go()
    assert wait(1, lambda: eos.got), "the group's Network cue didn't send"
    assert time.monotonic() - t0 >= 0.28 and playing(one)
    assert quiet()
    print("ok  Network cues: Eos fire cue 1/12, X32 scene 7, Wing item 3, ⇊ together, in a group")

    # devices dialog: type changes the port, test gets the X32's answer, renames follow
    dlg = NetworkDialog(w.show_.network, w)
    kind = dlg.table.cellWidget(0, 1)
    dlg.table.item(0, 3).setText("8000")
    kind.setCurrentIndex(kind.findData("x32"))
    assert dlg.table.item(0, 3).text() == "10023"
    kind.setCurrentIndex(kind.findData("eos"))
    dlg.table.item(0, 3).setText(str(eos.port))
    dlg.table.setCurrentCell(1, 0)
    dlg._test()
    assert "answered" in dlg.result.text(), dlg.result.text()
    dlg.table.item(0, 0).setText("Lights")
    assert dlg.renamed() == {"Eos": "Lights"}
    dlg.deleteLater()
    print("ok  Network Devices: default ports, Send test hears the X32, renames are tracked")

    # ---------------------------------------------- MIDI cues
    w.tree.setCurrentItem(w.items[three.id])
    w.add_midi_cue()
    m1 = w._selected()
    assert m1.kind == "midi" and insp.midi_box.isVisibleTo(insp)
    insp.midi_num.setValue(5)
    midi_read()
    insp.send_btn.click()
    assert wait(1, lambda: (got := midi_read()) and got == bytes([0xC0, 5]) or False), \
        "program change 5 on channel 1 = C0 05"
    insp.midi_msg.setCurrentIndex(insp.midi_msg.findData("msc_go"))
    insp.midi_msg.activated.emit(insp.midi_msg.currentIndex())
    insp.midi_dev.setValue(1)
    insp.midi_cue.setText("12")
    insp.midi_list.setText("1")
    insp.midi_cue.editingFinished.emit()
    insp.midi_list.editingFinished.emit()
    assert m1.name == "MSC GO cue 1/12 (device 1)", m1.name
    w.fire(m1)
    data = b""
    end = time.monotonic() + 1
    while time.monotonic() < end and not data.endswith(b"\xF7"):
        app.processEvents()
        data += midi_read()
    assert data == midi.msc(1, "go", "12", "1"), midi.to_hex(data)
    print("ok  MIDI cues: program change C0 05, MSC GO cue 1/12 to device 1")

    # ---------------------------------------------- MIDI in: learn, GO, MSC follow
    w.tree.setCurrentItem(w.items[two.id])
    wait(0.1)
    insp.learn_btn.click()
    midi_send(0x90, 60, 100)                                  # learn: note C4
    assert wait(1, lambda: two.midi_trigger == "note:1:60"), two.midi_trigger
    assert not playing(two), "learning doesn't fire anything"
    w.tree.setCurrentItem(w.items[three.id])                  # (cue One is in a group now)
    wait(0.1)
    midi_send(0x90, 60, 100)
    assert wait(1, lambda: playing(two)), "note C4 should fire cue 2"
    assert w._standby() is three
    assert quiet()
    s.midi_go = "cc:1:20"
    w.tree.setCurrentItem(w.items[three.id])
    w.last_go = 0
    midi_send(0xB0, 20, 127)                                  # a pedal on CC 20 = GO
    assert wait(1, lambda: playing(three)), "CC 20 should be GO"
    assert quiet()
    s.msc_follow, s.msc_device = True, 1
    midi_send(*midi.msc(1, "go", three.number, "1"))
    assert wait(1, lambda: playing(three)), "MSC GO 3 from the desk should fire cue 3"
    assert quiet()
    midi_send(*midi.msc(5, "go", three.number))               # another device ID: ignored
    wait(0.3)
    assert not playing(three)
    print("ok  MIDI in: Learn a note for a cue, a CC pedal as GO, follow the desk's MSC GO")

    # ---------------------------------------------- OSC in (QLab-style) and follow Eos
    def osc_in(address, *args):
        osc.send("127.0.0.1", osc_port, [(address, list(args))])

    osc_in(f"/cue/{two.number}/start")
    assert wait(1, lambda: playing(two)), "/cue/N/start"
    osc_in(f"/cue/{two.number}/stop")
    assert wait(2, lambda: not playing(two)), "/cue/N/stop"
    osc_in(f"/playhead/{three.number}")
    assert wait(1, lambda: w._standby() is three)
    w.last_go = 0
    osc_in("/go")
    assert wait(1, lambda: playing(three))
    osc_in("/stop")
    assert wait(3, lambda: not w._statuses())
    s.follow_eos = True
    osc_in(f"/eos/out/event/cue/1/{one.number}/fire")
    assert wait(1, lambda: playing(one)), "following Eos cue numbers"
    assert quiet()
    print("ok  OSC in: /cue/N/start, /cue/N/stop, /playhead/N, /go, /stop, follow Eos cues")

    # ---------------------------------------------- Show Mode: triggers still work
    w.set_show_mode(True)
    assert not insp.hotkey.isEnabled() and not w.a_netcue.isEnabled()
    QTest.keyClick(w.tree, Qt.Key.Key_F5)
    assert wait(1, lambda: playing(two))
    assert quiet()
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    w.set_show_mode(False)
    print("ok  Show Mode: hotkeys still fire, the new cue buttons are locked")

    # ---------------------------------------------- Check Show and a picture
    w.show_.network[0]["host"] = ""
    w._run_checks()
    assert any("no IP address" in p.text for p in w.problems), [p.text for p in w.problems]
    w.show_.network[0]["host"] = "127.0.0.1"
    w.tree.setCurrentItem(w.items[n2.id])
    wait(0.3)
    if SHOTS:
        w.grab().save(str(SHOTS / "network_cue.png"))
    w.tree.setCurrentItem(w.items[m1.id])
    wait(0.3)
    if SHOTS:
        w.grab().save(str(SHOTS / "midi_cue.png"))

    show_file = TMP / "Shows" / "Ctl" / "Ctl.ocshow"
    w.show_.write(str(show_file))
    from opencue.model import Show
    back = Show.read(str(show_file))
    assert len(back.network) == 3 and any(c.hotkey == "F5" for c in back.all_cues())
    print("ok  saved with its devices, hotkeys and MIDI triggers")

    for d in (eos, x32, wing):
        d.stop = True
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Discard)
    w.close()
    os.close(in_writer)
    os.close(out_reader)
    shutil.rmtree(TMP, ignore_errors=True)
    print("all show control tests passed")


if __name__ == "__main__":
    main()
