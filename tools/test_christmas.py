"""Self-check: the Christmas scene. Demo mode (simulated devices), offscreen.

    python tools/test_christmas.py
"""
import os, sys, tempfile, time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from ajazz_app import demo  # noqa: E402

demo.prepare(tempfile.mkdtemp(prefix="intellijency-christmas-"))
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def main():
    app = QApplication([])
    from ajazz_app import general_rgb, gui
    red, green = QColor("#ff1a1a"), QColor("#00d84a")
    white = general_rgb.WARM_WHITE
    at = lambda secs, i, band=1: general_rgb.christmas_colour(red, green, secs, 8.0, i, band)  # noqa: E731
    assert [at(0, i) for i in range(4)] == [red, green, white, red], "red, green and white in turn"
    assert at(8.0 / 3, 0) == green, "the colours move along one place per third of a cycle"
    assert at(0, 0, 4) == at(0, 3, 4) == red and at(0, 4, 4) == green, "per light: bands of 4"
    mid = at(8.0 / 3 * 0.9, 0)
    assert mid not in (red, green), "colours fade into the next instead of jumping"

    scene = next(s for s in general_rgb.SCENES if s["name"] == "Christmas")
    assert scene["effect"] in general_rgb.EFFECTS and scene["effect"] in general_rgb.TWO_COLOURS

    demo.install()
    win = gui.AjazzWindow()
    gp = win.general_page
    assert win.pc_page._connect()
    devs = win.pc_page.client.devices
    for m in devs[0].modes:  # this one takes a colour per light; the others only one colour each
        m.color_mode = SimpleNamespace(name="PER_LED")
    devs[0].leds, devs[0].colors = [0] * 12, devs[0].colors[:1] * 12
    sent = []
    devs[0].set_colors = lambda colors, fast=False: sent.append([(c.red, c.green, c.blue) for c in colors])
    assert gp.apply_scene(scene)
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    gp.stop_sync()
    assert sent and len(sent[-1]) == 12, "per-light device didn't get a colour for each light"
    rgb = lambda c: (c.red(), c.green(), c.blue())  # noqa: E731
    assert {rgb(red), rgb(green), rgb(white)} <= set(sent[0]), sent[0]
    one = (devs[1].colors[0].red, devs[1].colors[0].green, devs[1].colors[0].blue)
    assert one in {rgb(red), rgb(green), rgb(white)}, one
    print("christmas OK", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
