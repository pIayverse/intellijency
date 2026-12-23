"""Self-check: the NZXT Kraken's ring and radiator fans, driven directly. Fake USB, demo devices, offscreen.

    python tools/test_kraken.py
"""
import os, sys, tempfile, time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from ajazz_app import demo  # noqa: E402

demo.prepare(tempfile.mkdtemp(prefix="intellijency-kraken-"))
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)


class FakeHid:
    """Stands in for the hid module: one Kraken with a ring (0x1E) and a two-fan radiator (0x1B)."""

    def __init__(self):
        self.sent, self.plugged, self.broken = [], True, False

    def enumerate(self, vid, pid):
        return [{"path": b"kraken"}] if self.plugged and (vid, pid) == (0x1E71, 0x3012) else []

    def device(self):
        return self

    def open_path(self, path):
        self.replies = []

    def write(self, data):
        if self.broken:
            return -1
        assert len(data) == 64, len(data)
        if data[:2] == [0x20, 0x03]:
            reply = [0] * 64
            reply[:2], reply[14], reply[15], reply[21] = [0x21, 0x03], 2, 0x1E, 0x1B
            self.replies = [[0x75, 0x01] + [0] * 62, reply]  # cooling readings arrive in between
        else:
            self.sent.append(data)
        return 64

    def read(self, size, timeout):
        return self.replies.pop(0) if self.replies else []

    def close(self):
        pass

    def shown(self, channel):
        """The colours last sent to a channel, once applied."""
        mine = [p for p in self.sent if p[2] == channel]
        assert [p[1] for p in mine[-3:]] == [0x10, 0x11, 0xA0], [p[:3] for p in mine[-3:]]
        grb = mine[-3][4:64] + mine[-2][4:64]
        return [(grb[i + 1], grb[i], grb[i + 2]) for i in range(0, 72, 3)]


def main():
    app = QApplication([])
    from ajazz_app import general_rgb, gui, kraken, pc_rgb
    find = kraken.Kraken.find
    demo.install()
    kraken.Kraken.find = find  # demo mode never looks for a real one; here it finds the fake
    usb = kraken.hid = FakeHid()

    # OpenRGB lists the same cooler with no lights on the fans, and blanks them whenever it updates the ring
    demo.FakeClient()
    theirs = demo.FakeDevice(90, "NZXT Kraken 2024 ELITE Series RGB", "LEDSTRIP", ["Direct", "Static"])
    theirs.metadata = SimpleNamespace(location=r"HID: \\?\HID#VID_1E71&PID_3012&MI_01#a")
    touched = []
    theirs.set_mode = theirs.set_color = lambda *a, **k: touched.append(a)
    demo.FakeClient._devices.append(theirs)

    win = gui.AjazzWindow()
    gp, pc = win.general_page, win.pc_page
    gp._watch.stop()
    assert pc._connect()
    pc.settled = True
    parts = {d.name: d for d in pc.devices if d.name.startswith("Kraken")}
    assert list(parts) == ["Kraken ring", "Kraken radiator fans"] and theirs not in pc.devices
    ring, fans = parts.values()
    assert (len(ring.leds), len(fans.leds)) == (24, 24)
    print("found OK", flush=True)

    ring.set_color(pc_rgb.RGBColor(1, 2, 3))
    assert usb.shown(1) == [(1, 2, 3)] * 24
    colours = [pc_rgb.RGBColor(i, 100, 0) for i in range(24)]
    fans.set_colors(colours)
    assert usb.shown(2) == [(i, 100, 0) for i in range(24)]
    print("colours OK", flush=True)

    assert gp.apply_scene(next(s for s in general_rgb.SCENES if s["name"] == "Christmas"))
    assert set(usb.shown(1)) == set(usb.shown(2)) == {RED, GREEN}, "red and green, nothing else"
    assert usb.shown(2)[:8] == [RED] * 8 and usb.shown(2)[8:16] == [GREEN] * 8, "one fan red, the other green"
    ring.set_color(pc_rgb.RGBColor(234, 45, 0))  # another app paints it amber
    gp._watch_openrgb()
    assert set(usb.shown(1)) == {RED, GREEN}
    assert not touched, "OpenRGB was used for the cooler, which blanks its fans"
    print("scene OK", flush=True)

    gp.set_look("Synced Gradient", "#ff0000", "#00ff00", "Fast")
    assert gp.apply()
    usb.sent.clear()
    end = time.monotonic() + 1.5
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    frames = sum(p[:3] == [0x22, 0xA0, 1] for p in usb.sent)
    assert 1 <= frames <= 2, f"{frames} updates in 1.5 s; the cooler keeps up with one a second"
    print("moving effects OK", flush=True)

    pc.selected = fans.id
    pc.rescan()  # the page draws and lists them
    assert [d[3] for d in pc._devices()[0] if d[0] in (ring.id, fans.id)] == ["CPU cooler", "Radiator fans"]
    gp.leave(fans.id)
    pc_rgb.apply_and_remember(fans, "Static", QColor(*BLUE))
    assert set(usb.shown(2)) == {BLUE}
    gp.stop_sync()

    usb.broken = True  # unplugged or asleep: no crash, and it's found again later
    try:
        ring.set_color(pc_rgb.RGBColor(*RED))
        assert False, "a failure must be reported"
    except OSError:
        pass
    usb.plugged = False
    assert pc._connect() and not [d for d in pc.devices if d.name.startswith("Kraken ")]
    usb.broken, usb.plugged = False, True
    assert pc._connect() and len([d for d in pc.devices if d.name.startswith("Kraken ")]) == 2
    print("reconnect OK", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
