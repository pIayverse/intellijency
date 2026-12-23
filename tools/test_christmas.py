"""Self-check: the Christmas scene is steady red and green. Demo mode (simulated devices), offscreen.

    python tools/test_christmas.py
"""
import os, sys, tempfile, time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from ajazz_app import demo  # noqa: E402

demo.prepare(tempfile.mkdtemp(prefix="intellijency-christmas-"))
from PySide6.QtWidgets import QApplication  # noqa: E402

RED, GREEN = (255, 0, 0), (0, 255, 0)


def main():
    app = QApplication([])
    from ajazz_app import general_rgb, gui, pc_rgb
    demo.install()
    win = gui.AjazzWindow()
    gp, pc = win.general_page, win.pc_page
    gp._watch.stop()
    assert pc._connect()
    pc.settled = True
    devs = pc.client.devices
    sent = {}
    for dev, lights in ((devs[0], 12), (devs[1], 4)):  # these take a colour per light; the others only one colour each
        for m in dev.modes:
            m.color_mode = SimpleNamespace(name="PER_LED")
        dev.leds, dev.colors = [0] * lights, dev.colors[:1] * lights
        dev.set_colors = lambda cs, fast=False, i=dev.id: sent.setdefault(i, []).append([(c.red, c.green, c.blue) for c in cs])

    assert gp.apply_scene(next(s for s in general_rgb.SCENES if s["name"] == "Christmas"))
    assert sent[devs[0].id] == [[RED] * 4 + [GREEN] * 4 + [RED] * 4], sent
    assert sent[devs[1].id] == [[RED, GREEN, RED, GREEN]], "few lights: one each"
    assert (devs[2].colors[0].red, devs[2].colors[0].green, devs[2].colors[0].blue) == RED
    light = win.ctrl.state["light"]
    assert (light["r"], light["g"], light["b"], light["rainbow"]) == (255, 0, 0, 0), "the keyboard shows red"

    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    assert not gp._timer.isActive() and len(sent[devs[0].id]) == 1, "it must stay still"
    win.home_page.refresh()
    assert next(t for t in win.home_page.tiles if t.scene["name"] == "Christmas").active

    devs[2].set_color(pc_rgb.RGBColor(1, 2, 3))  # another RGB app
    gp._watch_openrgb()
    assert devs[2].colors[0].red == 255 and len(sent[devs[0].id]) == 2, "kept as set"
    print("christmas OK", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
