"""The round 640 x 640 screen of the NZXT Kraken Elite (2024): sends it pictures and GIFs.

Commands go over the same USB interface as the lights and speeds; the pictures go over a second one that only one
program can use at a time. Everything runs on one worker thread, as a GIF can take seconds.
Protocol: documented by the liquidctl and OpenKraken (MIT, David Boulay) projects.
"""
import ctypes, io, math, sys, threading, time, uuid
from collections import namedtuple

import hid
from PySide6.QtCore import QObject, Signal

from .kraken import PID, VID

SIZE = 640
MEMORY = 24320  # KiB in the cooler
HEADER = 20
UNITS = math.ceil((HEADER + SIZE * SIZE * 4) / 1024)  # KiB one picture takes
RING = 6  # pictures take turns in this many places, so the one on screen is never overwritten
RETRY_S = 10
GIF_SETTLE = (1.0, 1.5)  # the cooler ignores being told to show a GIF while it's still taking it in, without saying so
MAX_FRAMES = 300  # shortcut: longer GIFs lose frames evenly; stream them if anyone misses those


class Look(namedtuple("Look", "brightness turn")):
    """brightness in %, turn in quarter turns clockwise (pictures have to be sent already turned). None: as it is."""

    @property
    def shared(self):  # brightness alone also works while another program has the screen
        return self.turn is None

    def run(self, lcd):
        now = lcd.look() if None in self else self
        brightness, turn = (old if new is None else new for new, old in zip(self, now))
        lcd.write([0x30, 0x02, 0x01, brightness, 0, 0, 1, turn])


class ReadLook:
    """Ask for the brightness; the answer comes with Lcd.brightness."""
    shared = True

    def run(self, lcd):
        lcd.brightness.emit(lcd.look()[0])


class Liquid:
    """The cooler's own liquid temperature screen."""

    def run(self, lcd):
        lcd.clear()


class Picture(namedtuple("Picture", "data")):
    """data: red, green, blue, 0 for each pixel."""

    def run(self, lcd):
        if lcd.slot is None:
            lcd.clear()
            lcd.slot = 0
        else:
            for step in range(1, RING):
                slot = (lcd.slot + step) % RING
                if lcd.command(0x32, 0x02, slot):  # refused for the one on screen
                    break
            else:
                raise OSError("no free place for the picture")
            lcd.slot = slot
        lcd.upload(lcd.slot, lcd.slot * UNITS, 2, self.data)


class Gif:
    def __init__(self, path, turn):
        self.path, self.turn, self._data = path, turn, None

    def run(self, lcd):
        if self._data is None:
            try:
                self._data = self.encode()
            except Exception as e:
                raise ValueError(f"can't read this GIF: {e}")  # trying again won't help
        lcd.clear()
        lcd.upload(0, 0, 1, self._data)
        for pause in GIF_SETTLE:
            time.sleep(pause)
            lcd.command(0x38, 0x01, 0x04, 0)

    def encode(self) -> bytes:
        """The GIF at the screen's size, with fewer frames if it wouldn't fit in the cooler."""
        from PIL import Image, ImageOps
        frames, lengths = [], []
        with Image.open(self.path) as im:
            skip = math.ceil(getattr(im, "n_frames", 1) / MAX_FRAMES)
            for i in range(getattr(im, "n_frames", 1)):
                im.seek(i)
                length = im.info.get("duration", 0)
                length = length if length >= 20 else 100  # what browsers do with GIFs that ask for no pause
                if i % skip:
                    lengths[-1] += length
                    continue
                frame = Image.new("RGBA", im.size, (0, 0, 0, 255))
                frame.alpha_composite(im.convert("RGBA"))
                frame = ImageOps.fit(frame.convert("RGB"), (SIZE, SIZE)).rotate(-90 * self.turn)
                frames.append(frame.quantize(256))
                lengths.append(length)
        while True:
            out = io.BytesIO()
            frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=lengths, loop=0)
            if len(out.getvalue()) + HEADER <= MEMORY * 1024 or len(frames) == 1:
                return out.getvalue()
            frames = frames[::2]
            lengths = [sum(lengths[i:i + 2]) for i in range(0, len(lengths), 2)]


class Lcd(QObject):
    """submit() work and forget it: of each kind only the newest is done, and what fails is tried again."""
    status = Signal(str)  # "ok", "working", "busy" (another program has the screen) or "error"; sent from the worker
    brightness = Signal(int)  # the answer to ReadLook, also from the worker

    def __init__(self):
        super().__init__()
        self.slot = None  # where the picture on screen is; None: unknown, start over
        self._dev = self._pipe = None
        self._jobs, self._running, self._release, self._state = {}, False, False, None
        self._cond, self._thread = threading.Condition(), None

    def submit(self, kind, job):
        with self._cond:
            self._jobs[kind] = job
            self._cond.notify_all()
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()

    def wait(self, seconds=30):
        with self._cond:
            self._cond.wait_for(lambda: not self._jobs and not self._running, seconds)

    def release(self):
        """Let other programs use the screen until the next submit(), and forget what hasn't been done yet."""
        with self._cond:
            self._jobs, self._state = {}, None
            if not self._running:
                self._close()
            else:
                self._release = True

    # ---------- worker ----------
    def _work(self):
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._jobs)
                jobs, self._jobs, self._running = self._jobs, {}, True
            state = "ok"
            for kind, job in jobs.items():
                try:
                    if self._dev is None:
                        self._open()
                    if self._pipe is None and not getattr(job, "shared", False):
                        self._pipe = open_pipe()
                    if isinstance(job, Gif):
                        self._tell("working")
                    job.run(self)
                    continue
                except ValueError:
                    state = "error"
                    continue
                except PermissionError:
                    state = "busy"
                except Exception:
                    state = "error"
                self._close()
                with self._cond:
                    if not self._release:
                        self._jobs.setdefault(kind, job)
            self._tell(state)
            with self._cond:
                if self._release:
                    self._close()
                    self._release = False
                self._running = False
                self._cond.notify_all()
                if state != "ok" and self._jobs:
                    self._cond.wait(RETRY_S)

    def _tell(self, state):
        if state != self._state:
            self._state = state
            self.status.emit(state)

    def _open(self):
        paths = [d["path"] for d in hid.enumerate(VID, PID)]
        if not paths:
            raise OSError("no Kraken")
        self._dev = hid.device()
        self._dev.open_path(paths[0])

    def _close(self):
        for thing in (self._dev, self._pipe):
            if thing is not None:
                thing.close()
        self._dev = self._pipe = self.slot = None

    # ---------- for the jobs ----------
    def write(self, data):
        if self._dev.write(data + [0] * (64 - len(data))) < 0:
            raise OSError("the Kraken didn't respond")

    def command(self, *data) -> bool:
        """Whether the cooler accepted the command."""
        return self.ask(*data)[14] == 1

    def look(self):
        """(brightness, turn) as they are now."""
        r = self.ask(0x30, 0x01)
        return r[0x18], r[0x1A]

    def ask(self, *data):
        """Send a command and wait for its answer."""
        self.write(list(data))
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            r = self._dev.read(64, 100)
            if r and r[0] == data[0] + 1 and r[1] == data[1]:
                return r
        raise OSError("the Kraken didn't answer")

    def clear(self):
        """Show the cooler's own screen and empty its picture memory."""
        self.slot = None
        self.command(0x38, 0x01, 0x02, 0)
        for slot in range(16):
            self.command(0x32, 0x02, slot)

    def upload(self, slot, start, kind, data):
        size = math.ceil((HEADER + len(data)) / 1024)
        self.command(0x36, 0x03)
        if not self.command(0x32, 0x01, slot, slot + 1, *start.to_bytes(2, "little"), *size.to_bytes(2, "little"), 1):
            raise OSError("the cooler refused the picture")
        self.command(0x36, 0x01, slot)
        self._pipe.send(bytes.fromhex("12fa01e8abcdef9876543210") + bytes([kind, 0, 0, 0]) + len(data).to_bytes(4, "little"))
        for i in range(0, len(data), 1 << 21):
            self._pipe.send(data[i:i + (1 << 21)])
        self.write([0x36, 0x02])
        if not self.command(0x38, 0x01, 0x04, slot):
            raise OSError("the cooler didn't show the picture")


class _Pipe:
    """The USB interface for pictures, through the WinUSB driver Windows already uses for it."""
    GUID = uuid.UUID("30123011-7EE7-1125-0724-101503010819")

    def __init__(self):
        from ctypes import wintypes as w
        cfg, k32, usb = ctypes.WinDLL("cfgmgr32"), ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("winusb", use_last_error=True)
        guid, n = ctypes.create_string_buffer(self.GUID.bytes_le, 16), w.ULONG()
        cfg.CM_Get_Device_Interface_List_SizeW(ctypes.byref(n), guid, None, 0)
        paths = ctypes.create_unicode_buffer(max(n.value, 1))
        cfg.CM_Get_Device_Interface_ListW(guid, None, paths, n, 0)
        if not paths.value:
            raise OSError("no screen found")
        k32.CreateFileW.restype = w.HANDLE
        k32.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
        k32.CloseHandle.argtypes = [w.HANDLE]
        usb.WinUsb_Initialize.argtypes = [w.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
        usb.WinUsb_Free.argtypes = [ctypes.c_void_p]
        usb.WinUsb_SetPipePolicy.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, w.ULONG, w.ULONG, ctypes.c_void_p]
        usb.WinUsb_WritePipe.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_char_p, w.ULONG, ctypes.POINTER(w.ULONG), ctypes.c_void_p]
        self._k32, self._usb, self._ulong = k32, usb, w.ULONG
        # read + write, shared, existing, normal + overlapped (WinUSB needs it)
        self._file = k32.CreateFileW(paths.value, 0xC0000000, 3, None, 3, 0x40000080, None)
        if self._file in (None, w.HANDLE(-1).value):
            raise ctypes.WinError(ctypes.get_last_error())  # access denied becomes a PermissionError
        self._usb_handle = ctypes.c_void_p()
        if not usb.WinUsb_Initialize(self._file, ctypes.byref(self._usb_handle)):
            error = ctypes.WinError(ctypes.get_last_error())
            k32.CloseHandle(self._file)
            raise error
        timeout = w.ULONG(5000)  # ms; without it a stuck cooler would hang the worker
        usb.WinUsb_SetPipePolicy(self._usb_handle, 2, 3, 4, ctypes.byref(timeout))

    def send(self, data):
        done = self._ulong()
        if not self._usb.WinUsb_WritePipe(self._usb_handle, 2, data, len(data), ctypes.byref(done), None) or done.value != len(data):
            raise OSError(f"sending the picture failed ({ctypes.get_last_error()})")

    def close(self):
        self._usb.WinUsb_Free(self._usb_handle)
        self._k32.CloseHandle(self._file)


def open_pipe():
    if sys.platform != "win32":
        raise OSError("only on Windows")
    return _Pipe()
