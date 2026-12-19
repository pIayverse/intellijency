"""Self-check: PC parts get their colour back after a restart, also when OpenRGB misread one. Demo mode (simulated devices), offscreen.

    python tools/test_restore_looks.py
"""
import os, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from ajazz_app import demo  # noqa: E402

demo.prepare(tempfile.mkdtemp(prefix="intellijency-restore-"))
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def run(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)


def main():
    app = QApplication([])
    from ajazz_app import gui, pc_rgb
    demo.install()
    win = gui.AjazzWindow()
    gp = win.general_page
    gp.stop_sync()
    gp.cb.setCurrentText("Static")  # a still look: the case that used to be forgotten
    assert win.pc_page._connect()
    devs = win.pc_page.client.devices
    red, cyan = QColor("#ff0000"), QColor("#00d4ff")
    pc_rgb.apply_and_remember(devs[0], "Static", red)
    pc_rgb.apply_and_remember(devs[1], "Static", cyan)
    pc_rgb.apply_and_remember(devs[2], "Off", QColor(0, 0, 0))

    for d in devs:  # "restart": the hardware falls back to its own colour
        d.active_mode = 0
        d.set_color(pc_rgb.RGBColor(1, 2, 3))

    gp.resume(attempts=3)
    run(app, 7.0)  # resume waits one 5 s poll for the device list to settle

    rgb = lambda d: (d.colors[0].red, d.colors[0].green, d.colors[0].blue)  # noqa: E731
    assert rgb(devs[0]) == (255, 0, 0), rgb(devs[0])
    assert rgb(devs[1]) == (0, 212, 255), rgb(devs[1])
    d2 = devs[2]
    assert "off" in d2.modes[d2.active_mode].name.lower() or rgb(d2) == (0, 0, 0), "Off wasn't restored"
    assert rgb(devs[3]) == (1, 2, 3), "a device with no saved look must be left alone"
    print("restore after restart OK", flush=True)

    # OpenRGB crashes while the app runs, then comes back having forgotten every colour
    def down(*a, **k):
        raise ConnectionError("OpenRGB is down")
    real_init, real_update = demo.FakeClient.__init__, demo.FakeClient.update
    demo.FakeClient.__init__, demo.FakeClient.update = down, down
    gp._watch.setInterval(200)
    run(app, 1.0)
    assert not win.pc_page.settled, "the watchdog didn't notice OpenRGB going away"
    for d in devs:
        d.active_mode = 0
        d.set_color(pc_rgb.RGBColor(1, 2, 3))
    demo.FakeClient.__init__, demo.FakeClient.update = real_init, real_update
    run(app, 14.0)  # resume needs the device list unchanged across one 5 s poll
    assert rgb(devs[0]) == (255, 0, 0) and rgb(devs[1]) == (0, 212, 255), (rgb(devs[0]), rgb(devs[1]))
    print("restore after OpenRGB restart OK", flush=True)

    # OpenRGB comes up having misread a device (no name, no lights): detect again once, staying off OpenRGB meanwhile
    scans, name, leds = [], devs[1].name, devs[1].leds
    pc_rgb.QUIET_S = 2

    def misread():
        for d in devs:
            d.active_mode = 0
            d.set_color(pc_rgb.RGBColor(1, 2, 3))
        devs[1].name, devs[1].leds = "", []
        win.pc_page.settled = False

    def detect_again():
        scans.append(1)
        devs[1].name, devs[1].leds = name, leds

    pc_rgb.request_detection, pc_rgb.openrgb_restarts_itself = detect_again, lambda: False
    misread()
    run(app, 8.0)
    assert not scans, "detecting again can crash OpenRGB: never where Windows wouldn't restart it"
    assert rgb(devs[0]) == (255, 0, 0), "the other devices must still be restored"

    pc_rgb.openrgb_restarts_itself = lambda: True
    misread()
    for _ in range(100):
        run(app, 0.0 if scans else 0.1)
    assert scans, "the misread device wasn't noticed"
    assert not win.pc_page._connect(), "talking to OpenRGB while it detects crashes it"
    run(app, 14.0)
    assert len(scans) == 1 and rgb(devs[1]) == (0, 212, 255), (scans, rgb(devs[1]))

    misread()  # still misread: one try per start, then carry on with the rest
    run(app, 8.0)
    assert len(scans) == 1 and rgb(devs[0]) == (255, 0, 0), (scans, rgb(devs[0]))
    print("misread device OK", flush=True)

    # OpenRGB restarts and another part of the app reconnects before the watchdog looks: it must still be noticed
    devs[1].name, devs[1].leds = name, leds
    gp._watch.stop()
    assert win.pc_page.settled
    demo.FakeClient.__init__, demo.FakeClient.update = down, down
    assert not win.pc_page._connect()
    demo.FakeClient.__init__, demo.FakeClient.update = real_init, real_update
    assert win.pc_page._connect() and not win.pc_page.settled, "a quick reconnect hid the OpenRGB restart"
    win.pc_page.settled = True
    print("quick reconnect OK", flush=True)

    # another RGB app overwrites the colours: they come back on their own
    def overwrite():
        for d in devs:
            d.active_mode = 0
            d.set_color(pc_rgb.RGBColor(1, 2, 3))

    pc_rgb.apply_and_remember(devs[3], "Rainbow", red)
    overwrite()
    gp._watch.start()
    run(app, 1.0)
    assert rgb(devs[0]) == (255, 0, 0) and rgb(devs[1]) == (0, 212, 255), (rgb(devs[0]), rgb(devs[1]))
    assert devs[3].active_mode == 0, "re-sending a moving effect would restart its animation every time"

    gp.cb.setCurrentText("Breathing")  # a paused synced effect: the saved looks are older than what's showing
    overwrite()
    run(app, 1.0)
    assert rgb(devs[0]) == (1, 2, 3), "an older look came back over a paused effect"
    print("colours stay as set OK", flush=True)

    # a misread part can send bytes that aren't text (seen in its serial number): that must not hide every device
    import struct
    from openrgb import utils as orgb_utils
    junk = b"\xe2\x81\x80\xed\xae\xa1\xc7\x9a\x00"
    assert orgb_utils.parse_string(iter(struct.pack("<H", len(junk)) + junk)) is not None

    # failed connections are closed, or every retry leaves one open (20 after two hours)
    closed = []

    class Comms:
        def stop_connection(self):
            closed.append(1)

    def half_open(self, *a, **k):
        self.comms = Comms()
        raise ValueError("can't read the device list")

    gp._watch.stop()
    win.pc_page.client = None
    demo.FakeClient.__init__ = half_open
    assert not win.pc_page._connect() and closed == [1], closed
    demo.FakeClient.__init__ = real_init
    assert win.pc_page._connect()
    win.pc_page.client.disconnect = lambda: closed.append(2)
    demo.FakeClient.update = down
    assert not win.pc_page._connect() and closed == [1, 2], closed
    demo.FakeClient.update = real_update
    print("bad device data OK", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
