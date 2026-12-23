"""NZXT Kraken Elite (2024): the pump ring and the radiator fans, driven directly over USB.

OpenRGB lists the ring only, thinks there are no lights on the fans and blanks them every time it updates the ring. Each
part here has the same methods as an OpenRGB device, so the rest of the app treats it like one.
Protocol: documented by the OpenKraken project (MIT, David Boulay).
"""
import time
from types import SimpleNamespace

import hid

VID, PID = 0x1E71, 0x3012
LEDS = 24  # what each channel takes; a radiator with two fans has 16 lights and ignores the rest
FRAME_S = 1.0  # measured: one update a second for each part all arrive, at two a second a third is lost


def is_kraken(dev) -> bool:
    """Whether an OpenRGB device is the cooler this module drives."""
    location = str(getattr(getattr(dev, "metadata", None), "location", "")).upper()
    return f"VID_{VID:04X}&PID_{PID:04X}" in location


class Part:
    def __init__(self, kraken, channel, name, kind, band):
        self._kraken, self._channel = kraken, channel
        self.id, self.name, self.type = f"kraken-{channel}", name, SimpleNamespace(name=kind)
        self.band = band  # lights per colour in looks with two colours: a quarter of the ring, or one whole fan
        per_led = SimpleNamespace(name="PER_LED")
        self.modes = [SimpleNamespace(name=n, color_mode=per_led, colors=None) for n in ("Direct", "Static")]
        self.active_mode = 0
        self.leds, self.zones = [0] * LEDS, []
        self.colors = [SimpleNamespace(red=0, green=0, blue=0)] * LEDS
        self._sent = 0.0

    def set_mode(self, name):
        self.active_mode = [m.name.lower() for m in self.modes].index(name.lower())

    def set_color(self, colour, fast=False):
        self.set_colors([colour] * LEDS, fast)

    def set_colors(self, colours, fast=False):
        """fast: one frame of a moving effect, skipped if the last one was too recent."""
        if fast and time.monotonic() - self._sent < FRAME_S:
            return
        self._sent = time.monotonic()
        colours = list(colours)
        self._kraken.show(self._channel, colours)
        self.colors = colours


class Kraken:
    def __init__(self):
        self._dev, self._parts = None, []

    def find(self) -> list:
        """The parts that are plugged in; empty without a Kraken."""
        if self._dev is None:
            try:
                self._open()
            except (OSError, ValueError):
                self._close()
        return self._parts if self._dev is not None else []

    def _open(self):
        paths = [d["path"] for d in hid.enumerate(VID, PID)]
        if not paths:
            raise OSError("no Kraken")
        self._dev = hid.device()
        self._dev.open_path(paths[0])
        self._write([0x20, 0x03])  # which lights are plugged in?
        for _ in range(20):
            r = self._dev.read(64, 50)
            if r and list(r[:2]) == [0x21, 0x03]:
                break  # anything else is a cooling reading
        else:
            raise OSError("the Kraken didn't answer")
        if not self._parts:  # after a reconnect the same objects go on, with what was set on them
            self._parts = [part for part, plugged in (
                (Part(self, 1, "Kraken ring", "AIO_RING", 6), any(r[15:21])),
                (Part(self, 2, "Kraken radiator fans", "AIO_FANS", 8), any(r[21:27]))) if plugged]

    def _close(self):
        dev, self._dev = self._dev, None
        if dev is not None:
            dev.close()

    def _write(self, data):
        if self._dev.write(data + [0] * (64 - len(data))) < 0:
            raise OSError("the Kraken didn't respond")

    def show(self, channel, colours):
        grb = [v for c in colours for v in (c.green, c.red, c.blue)]
        packets = ([0x22, 0x10, channel, 0] + grb[:60], [0x22, 0x11, channel, 0] + grb[60:],
                   [0x22, 0xA0, channel, 0, 1, 0, 0, 0x28, 0, 0, 0x80, 0, 0x32, 0, 0, 1])
        for last_try in (False, True):  # the connection goes stale when the PC sleeps
            try:
                if self._dev is None:
                    self._open()
                for p in packets:
                    self._write(p)
                return
            except (OSError, ValueError):
                self._close()
                if last_try:
                    raise
