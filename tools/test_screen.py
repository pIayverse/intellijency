"""Self-check: the round screen of the NZXT Kraken. Fake USB that refuses what the real one refuses, demo devices, offscreen.

    python tools/test_screen.py
"""
import io, json, os, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")  # or nothing it draws has text
from ajazz_app import demo  # noqa: E402

HOME = tempfile.mkdtemp(prefix="intellijency-screen-")
demo.prepare(HOME)
from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

FRAME = 640 * 640 * 4
START = bytes.fromhex("12fa01e8abcdef9876543210")


class FakeScreen:
    """The cooler's side: 16 memory slots, one of them on screen. Stands in for hid, hid.device and the USB pipe."""

    def __init__(self):
        self.slots, self.shown, self.look = {3: (0, 9000, b"CAM's picture")}, 3, (100, 0)
        self.replies, self.into, self.incoming = [], None, b""
        self.busy = self.plugged_out = False
        self.liquids, self.uploads, self.opened = 0, 0, 0

    # hid
    def enumerate(self, vid, pid):
        return [] if self.plugged_out else [{"path": b"kraken"}]

    def device(self):
        return self

    def open_path(self, path):
        self.replies = []

    def close(self):
        pass

    def read(self, size, timeout):
        return self.replies.pop(0) if self.replies else []

    def _reply(self, data, ok):
        self.replies.append([0x75, 0x01] + [0] * 62)  # a cooling reading in between
        r = [data[0] + 1, data[1]] + [0] * 62
        r[14] = 1 if ok else 9
        self.replies.append(r)

    def write(self, data):
        if self.plugged_out:
            return -1
        assert len(data) == 64
        a, b, c, d = data[:4]
        if (a, b) == (0x30, 0x02):
            self.look = data[3], data[7]
        elif (a, b) == (0x30, 0x01):
            r = [0x31, 0x01] + [0] * 62
            r[0x18], r[0x1A] = self.look
            self.replies.append(r)
        elif (a, b) == (0x32, 0x02):  # empty a slot; not the one on screen
            ok = c != self.shown
            if ok:
                self.slots.pop(c, None)
            self._reply(data, ok)
        elif (a, b) == (0x32, 0x01):
            start, size = data[4] | data[5] << 8, data[6] | data[7] << 8
            free = all(start + size <= s or s + n <= start for s, n, _ in self.slots.values())
            ok = c not in self.slots and free and start + size <= 24320 and d == c + 1
            if ok:
                self.slots[c] = start, size, b""
            self._reply(data, ok)
        elif (a, b) == (0x36, 0x01):
            assert c in self.slots
            self.into, self.incoming = c, b""
            self._reply(data, True)
        elif (a, b) == (0x36, 0x02):
            start, size, _ = self.slots[self.into]
            assert len(self.incoming) <= size * 1024 and self.incoming[:12] == START
            assert int.from_bytes(self.incoming[16:20], "little") == len(self.incoming) - 20
            self.slots[self.into] = start, size, self.incoming[12:]
            self.uploads += 1
        elif (a, b) == (0x36, 0x03):
            self._reply(data, True)
        elif (a, b) == (0x38, 0x01):
            if c == 2:
                self.shown, self.liquids = None, self.liquids + 1
            else:
                self.shown = d
            self._reply(data, True)
        else:
            raise AssertionError(data[:4])
        return 64

    # the USB pipe for pictures
    def pipe(self):
        if self.busy:
            raise PermissionError("in use")
        self.opened += 1
        return self

    def send(self, data):
        self.incoming += data

    def picture(self):
        """What's on screen: (kind, bytes). kind 1: GIF, 2: picture."""
        assert self.shown in self.slots, f"nothing on screen: {self.shown}"
        data = self.slots[self.shown][2]
        return data[0], data[8:]


def main():
    app = QApplication([])
    from ajazz_app import gui, lcd, screen, sensors
    real_submit = lcd.Lcd.submit
    demo.install()
    lcd.Lcd.submit = real_submit
    cooler = lcd.hid = FakeScreen()
    lcd.open_pipe = cooler.pipe
    lcd.GIF_SETTLE = (0.01, 0.01)
    lcd.RETRY_S = 0.05

    dev = lcd.Lcd()
    pixel = lambda x, y: tuple(cooler.picture()[1][(y * 640 + x) * 4:][:4])  # noqa: E731

    def wait(until, seconds=10):
        end = time.monotonic() + seconds
        while not until():
            app.processEvents()
            assert time.monotonic() < end, "timed out"
            time.sleep(0.005)

    # pictures, one after another: never touching the one on screen, never blank in between
    for n in range(20):
        dev.submit("show", lcd.Picture(bytes([n, 2, 3, 0]) * (640 * 640)))
        dev.wait()
        assert cooler.picture() == (2, bytes([n, 2, 3, 0]) * (640 * 640)), n
    assert cooler.liquids == 1 and cooler.opened == 1, "only cleared once, at the start"
    dev.submit("look", lcd.Look(70, 1))
    dev.wait()
    assert cooler.look == (70, 1)
    print("pictures OK", flush=True)

    frames = [Image.effect_noise((300, 200), 90).convert("RGB") for _ in range(4)]
    gif = os.path.join(HOME, "a.gif")
    frames[0].save(gif, save_all=True, append_images=frames[1:], duration=[50, 60, 70, 80], loop=0)
    dev.submit("show", lcd.Gif(gif, 0))
    dev.wait()
    kind, data = cooler.picture()
    out = Image.open(io.BytesIO(data))
    assert kind == 1 and out.size == (640, 640) and out.n_frames == 4 and out.info["loop"] == 0
    assert [out.seek(i) or out.info["duration"] for i in range(4)] == [50, 60, 70, 80]
    limit, lcd.MEMORY = lcd.MEMORY, len(data) // 1024 - 100  # too big for the screen: fewer frames, same length
    small = Image.open(io.BytesIO(lcd.Gif(gif, 0).encode()))
    assert small.n_frames == 2 and [small.seek(i) or small.info["duration"] for i in range(2)] == [110, 150]
    lcd.MEMORY = limit
    dev.submit("show", lcd.Picture(bytes([9, 9, 9, 0]) * (640 * 640)))
    dev.wait()
    assert cooler.picture()[0] == 2, "back from a GIF to a picture"
    print("GIFs OK", flush=True)

    seen = []
    dev.status.connect(seen.append)
    dev.release()  # the next one connects again
    cooler.busy = True
    dev.submit("show", lcd.Picture(bytes([1, 1, 1, 0]) * (640 * 640)))
    wait(lambda: "busy" in seen)
    cooler.busy = False  # NZXT CAM closed
    wait(lambda: seen[-1] == "ok")
    assert cooler.picture()[1][:4] == bytes([1, 1, 1, 0])
    cooler.plugged_out = True
    dev.submit("show", lcd.Picture(bytes([2, 1, 1, 0]) * (640 * 640)))
    wait(lambda: "error" in seen)
    cooler.plugged_out = False
    wait(lambda: seen[-1] == "ok")
    assert cooler.picture()[1][:4] == bytes([2, 1, 1, 0])
    dev.release()
    cooler.busy = True
    dev.submit("show", lcd.Picture(bytes([3, 1, 1, 0]) * (640 * 640)))
    wait(lambda: seen[-1] == "busy")
    dev.submit("brightness", lcd.Look(20, None))
    wait(lambda: cooler.look == (20, 1))  # works while NZXT CAM has the screen, and doesn't turn it
    n = cooler.uploads
    dev.release()  # "Leave as is" chosen while waiting for NZXT CAM
    cooler.busy = False
    time.sleep(0.3)
    dev.wait()
    assert cooler.uploads == n, "what was still waiting is forgotten"
    print("NZXT CAM and reconnect OK", flush=True)

    # brightness by itself, with "Leave as is"
    temps = sensors.Temps()
    alone = screen.ScreenPage(dev, temps, lambda c: c)
    cooler.look = 40, 2  # set by another program
    alone.show()
    wait(lambda: alone.brightness.value() == 40)
    assert alone.cb.currentText() == screen.LEAVE and alone.brightness.isEnabled()
    alone.tick()
    dev.wait()
    assert cooler.look == (40, 2) and not os.path.exists(screen.SETTINGS_PATH), "only shown, not changed"
    n, cleared = cooler.uploads, cooler.liquids
    alone.brightness.setValue(0)
    wait(lambda: cooler.look == (0, 2))
    assert (cooler.uploads, cooler.liquids) == (n, cleared), "what it shows is left alone"
    alone.hide()
    cooler.look = 100, 2  # the PC was off
    alone = screen.ScreenPage(dev, temps, lambda c: c)
    assert alone.brightness.value() == 0
    alone.tick()
    wait(lambda: cooler.look == (0, 2))
    os.remove(screen.SETTINGS_PATH)
    print("brightness OK", flush=True)

    # the page
    win = gui.AjazzWindow()
    win.general_page._watch.stop()
    page = win.screen_page
    page.lcd = dev
    before = cooler.uploads
    page.tick()
    dev.wait()
    assert cooler.uploads == before, "nothing chosen yet: the screen is left alone"
    for look in screen.READINGS:
        page.cb.setCurrentText(look)
        page.send()
        dev.wait()
        shown = cooler.picture()[1]
        assert len(shown) == FRAME and shown[3::4] == bytes(640 * 640) and len(set(shown)) > 20, look
        n = cooler.uploads
        page.tick()
        dev.wait()
        assert cooler.uploads == n, "the same numbers aren't sent again"
    page.cb.setCurrentText("CPU temperature")
    page.send()
    assert cooler.look[0] == 0, "brightness was never touched on this page"
    page.temps.cpu = 91.0
    page.tick()
    dev.wait()
    assert cooler.uploads == n + 2
    print("temperatures OK", flush=True)

    picture = os.path.join(HOME, "half.png")  # left red, right blue, twice as wide as high: the middle is shown
    im = Image.new("RGB", (800, 400), (255, 0, 0))
    im.paste((0, 0, 255), (400, 0, 800, 400))
    im.save(picture)
    page.use_file(picture)
    page.send()
    dev.wait()
    assert pixel(20, 320) == (255, 0, 0, 0) and pixel(620, 320) == (0, 0, 255, 0) and page.cb.currentText() == screen.PICTURE
    page.rotate()
    page.send()
    dev.wait()
    assert pixel(320, 20) == (255, 0, 0, 0) and pixel(320, 620) == (0, 0, 255, 0), "turned a quarter clockwise"
    os.remove(picture)  # the app keeps its own copy
    page.brightness.setValue(35)
    page.send()
    dev.wait()
    assert cooler.look == (35, 1)
    page.use_file(gif)
    page.send()
    dev.wait()
    assert cooler.picture()[0] == 1
    n = cooler.uploads
    page.brightness.setValue(50)
    wait(lambda: cooler.look == (50, 1))
    dev.wait()
    assert cooler.uploads == n, "the GIF isn't sent again"
    page.brightness.setValue(35)
    wait(lambda: cooler.look == (35, 1))
    page.use_file(os.path.join(ROOT, "README.md"))
    assert page.cb.currentText() == screen.PICTURE and not page.error.isHidden(), "says it isn't a picture"
    print("own pictures OK", flush=True)

    saved = json.load(open(screen.SETTINGS_PATH, encoding="utf-8"))
    assert saved["show"] == screen.PICTURE and saved["brightness"] == 35 and saved["turn"] == 1
    dev.release()
    cooler.slots, cooler.shown = {}, None  # the PC was off
    again = screen.ScreenPage(dev, win.temps, lambda c: c)
    again.tick()
    dev.wait()
    assert cooler.picture()[0] == 1 and cooler.look == (35, 1)
    again.cb.setCurrentText("Clock")
    again.send()
    dev.wait()
    again.quit()
    assert cooler.shown is None, "a temperature or clock that stands still would be wrong: the cooler shows its own"
    open(screen.SETTINGS_PATH, "w").write('{"show": 5, "brightness": "x"}')
    damaged = screen.ScreenPage(dev, win.temps, lambda c: c)
    assert damaged.cb.currentText() == screen.LEAVE
    print("remember and quit OK", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
