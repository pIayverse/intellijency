"""Self-check: pump and fan speeds of the NZXT Kraken. Fake USB, demo devices, offscreen.

    python tools/test_cooling.py
"""
import json, os

from test_kraken import FakeHid, demo  # demo mode is prepared on import
from PySide6.QtWidgets import QApplication

PUMP, FAN = [0x72, 1, 1, 0], [0x72, 2, 1, 1]


class FakeCooler(FakeHid):
    """Also takes speeds and reports what it does, like the real one."""

    def __init__(self):
        super().__init__()
        self.speeds, self.liquid, self.queue = [], 27.4, []

    def open_path(self, path):
        super().open_path(path)
        self.queue = []

    def ack(self, *command):
        self.queue.append([0xFF, 0x01] + [0] * 12 + list(command) + [0] * 48)

    def write(self, data):
        if data[0] == 0x72 and not self.broken:
            self.speeds.append(data)
            self.ack(*data[:2])
            return 64
        if data[:2] == [0x74, 0x01] and not self.broken:
            r = [0] * 64
            r[:2], r[15], r[16] = [0x75, 0x01], int(self.liquid), round(self.liquid % 1 * 10)
            r[17], r[18], r[19] = 2841 & 255, 2841 >> 8, 100
            r[23], r[24], r[25] = 934 & 255, 934 >> 8, 40
            self.queue.append(r)
            return 64
        return super().write(data)

    def read(self, size, timeout):
        return super().read(size, timeout) or (self.queue.pop(0) if self.queue else [])

    def last(self, header):
        """The curve last sent: speed for each liquid temperature from 20 to 59 degrees."""
        duties = [p for p in self.speeds if p[:4] == header][-1][4:44]
        return dict(zip(range(20, 60), duties))


def main():
    app = QApplication([])
    from ajazz_app import cooling, gui, kraken
    real = {name: getattr(kraken.Kraken, name) for name in ("find", "poll", "set_speed")}
    demo.install()
    for name, method in real.items():
        setattr(kraken.Kraken, name, method)
    usb = kraken.hid = FakeCooler()

    for part, modes in cooling.CURVES.items():
        for mode, points in modes.items():
            curve = kraken.curve(points)
            assert len(curve) == 40 and curve == sorted(curve), (part, mode, "hotter must never be slower")
            assert curve[35:] == [100] * 5, (part, mode, "full speed from 55 degrees")
            assert min(curve) >= cooling.LOWEST[part]
    assert kraken.curve([(20, 30)])[:36] == [30] * 35 + [100], "a fixed speed too"
    print("curves OK", flush=True)

    win = gui.AjazzWindow()
    win.general_page._watch.stop()
    page = win.cooling_page
    page._timer.stop()
    page.tick()
    page.tick()  # the answer to the first question
    assert not usb.speeds, "nothing chosen yet: the cooler keeps its own speeds"
    pump, fan = page.rows["pump"], page.rows["fan"]
    assert "2841" in pump.lbl_rpm.text() and "934" in fan.lbl_rpm.text() and "27" in page.liquid.text()
    print("readings OK", flush=True)

    pump.cb.setCurrentText("Fixed")
    pump.slider.setValue(80)
    page.send()
    assert usb.last(PUMP)[20] == usb.last(PUMP)[54] == 80 and usb.last(PUMP)[55] == 100
    assert not [p for p in usb.speeds if p[1] == 2], "the fans weren't touched"
    fan.cb.setCurrentText("Silent")
    page.send()
    assert usb.last(FAN)[20] < usb.last(FAN)[45] < 100
    pump.slider.setValue(0)
    assert pump.slider.value() == cooling.LOWEST["pump"] > 0, "the pump never stops"
    pump.slider.setValue(80)
    page.send()
    print("speeds OK", flush=True)

    page.tick()
    usb.speeds.clear()
    page.tick()
    assert len(usb.speeds) == 2 and page.note.isHidden(), "sent again: the cooler forgets when the power goes"
    page.tick()
    usb.speeds.clear()
    usb.ack(0x72, 1), usb.ack(0x72, 2)  # NZXT CAM
    page.tick()
    assert not usb.speeds and not page.note.isHidden() and "CAM" in page.note.text()
    page.others_until = 0  # CAM closed
    page.tick()
    assert len(usb.speeds) == 2 and page.note.isHidden(), "back to the chosen speeds by itself"
    print("NZXT CAM OK", flush=True)

    saved = json.load(open(cooling.SETTINGS_PATH, encoding="utf-8"))
    assert saved == {"pump": {"mode": "Fixed", "duty": 80}, "fan": {"mode": "Silent", "duty": fan.slider.value()}}, saved
    again = cooling.CoolingPage(win.pc_page.kraken, win.temps)
    again._timer.stop()
    usb.speeds.clear()
    again.tick()
    assert usb.last(PUMP)[20] == 80 and again.rows["fan"].cb.currentText() == "Silent"
    fan.cb.setCurrentIndex(0)
    page.send()
    usb.speeds.clear()
    page.tick()
    assert [p[1] for p in usb.speeds] == [1], "left alone again"

    usb.broken = True
    usb.plugged = False
    page.tick()  # unplugged: no crash
    usb.broken, usb.plugged = False, True
    usb.speeds.clear()
    page.tick()
    assert usb.speeds
    open(cooling.SETTINGS_PATH, "w").write('{"pump": {"mode": "Fixed", "duty": "x"}, "fan": 3}')  # damaged file
    broken = cooling.CoolingPage(win.pc_page.kraken, win.temps)
    broken._timer.stop()
    usb.speeds.clear()
    broken.tick()
    assert not usb.speeds
    print("remember and reconnect OK", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
