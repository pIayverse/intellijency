"""Self-check: changing one device leaves the effect running on all the others. Demo mode, offscreen.

    python tools/test_one_device.py
"""
import os, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from ajazz_app import demo  # noqa: E402

demo.prepare(tempfile.mkdtemp(prefix="intellijency-one-"))
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton  # noqa: E402


def main():
    app = QApplication([])
    from ajazz_app import gui, pc_rgb
    demo.install()
    win = gui.AjazzWindow()
    gp, pc = win.general_page, win.pc_page
    gp._watch.stop()
    pc.settled = True
    rgb = lambda d: (d.colors[0].red, d.colors[0].green, d.colors[0].blue)  # noqa: E731
    keyboard = lambda: win.ctrl.state["light"]  # noqa: E731

    def run(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    def play(effect):
        gp.set_look(effect, "#ff0000", "#00ff00", "Fast")
        assert gp.apply()

    def moving():
        seen = [set() for _ in pc.client.devices]
        for _ in range(8):  # all along: just before and after can be the same point of the cycle
            run(0.05)
            for colours, d in zip(seen, pc.client.devices):
                colours.add(rgb(d))
        return [len(colours) > 2 for colours in seen]

    def apply_on_devices_tab(key, colour):
        """Pick a device on the Devices tab, choose Static + colour, click Apply."""
        pc.selected = key
        pc.rescan()
        pc.dev_colours[key] = QColor(colour)
        panel = pc.detail_box.itemAt(0).widget()
        panel.findChild(QComboBox).setCurrentText("Static")
        next(b for b in panel.findChildren(QPushButton) if b.text() == "Apply").click()

    for effect in ("Synced Gradient", "Synced Rainbow"):
        play(effect)
        assert all(moving())
        apply_on_devices_tab("keyboard", "#0000ff")
        assert keyboard()["b"] == 255 and keyboard()["rainbow"] == 0
        assert all(moving()), f"changing the keyboard stopped {effect} on the PC's lights"
        assert not gp._realign.isActive(), "the keyboard would be put back to the rainbow within 10 minutes"
    print("keyboard on the Devices tab OK", flush=True)

    for page in range(6):  # Apply on each keyboard page
        play("Synced Rainbow")
        win._switch_page(page)
        win.btn_apply_all.click()
        assert all(moving()), f"Apply on keyboard page {page} stopped the PC's lights"
        assert gp._realign.isActive() == (page != 0), "only a new keyboard effect ends its rainbow"
    print("keyboard pages OK", flush=True)

    play("Synced Gradient")
    second = pc.client.devices[1]
    apply_on_devices_tab(second.id, "#0000ff")
    apply_on_devices_tab("keyboard", "#0000ff")
    assert moving() == [d is not second for d in pc.client.devices] and rgb(second) == (0, 0, 255)

    gp.stop_sync()  # restart: settings are read again and the effect resumes
    second.set_color(pc_rgb.RGBColor(1, 2, 3))
    gp.apart = set()
    gp.load_settings()
    gp.resume(attempts=3, seen=len(pc.client.devices))
    assert moving() == [d is not second for d in pc.client.devices], "the effect took back a device changed by itself"
    assert rgb(second) == (0, 0, 255) and keyboard()["b"] == 255, (rgb(second), keyboard())
    second.set_color(pc_rgb.RGBColor(1, 2, 3))  # another RGB app
    gp._watch_openrgb()
    assert rgb(second) == (0, 0, 255), "a device changed by itself isn't kept as set"

    play("Synced Gradient")  # Apply to Everything means everything again
    assert all(moving()) and keyboard()["r"] == 255 and not gp.apart
    print("one device by itself OK", flush=True)

    pc.cb_all.setCurrentText("Static")
    pc.all_colour = QColor("#0000ff")
    assert pc.apply_all() and not any(moving()) and not gp._timer.isActive()
    gp.resume(attempts=3, seen=len(pc.client.devices))
    assert not any(moving()) and all(rgb(d) == (0, 0, 255) for d in pc.client.devices), "All devices came undone at restart"
    print("all devices on the Devices tab OK", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
