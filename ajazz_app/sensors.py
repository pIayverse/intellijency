"""CPU and GPU temperatures for the Home page.

GPU: straight from Windows (the same numbers Task Manager shows), no admin rights needed.
CPU: a Ryzen/Intel CPU temperature can only be read with a driver that has admin rights, so it comes from
LibreHardwareMonitor's local web server (Options > Remote Web Server) whenever that program is running.
"""
import ctypes
import json
import sys
import threading
import time
import urllib.request

from PySide6.QtCore import QObject, QTimer, Signal

LHM_URL = "http://127.0.0.1:8085/data.json"
SLOW_MS, FAST_MS = 10_000, 2_000  # tray only / Home on screen


class Temps(QObject):
    """One shared reader for Home and the tray. `cpu` / `gpu` hold the latest °C (or None); `updated` fires after
    each reading. Reads every 10 s, or every 2 s while something on screen asks for it with fast(True)."""
    updated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cpu = self.gpu = None
        self._cpu_busy, self._cpu_next, self._fast = False, 0.0, set()
        self._timer = QTimer(self)
        self._timer.setInterval(SLOW_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        QTimer.singleShot(0, self.refresh)

    def fast(self, who, on: bool):
        (self._fast.add if on else self._fast.discard)(who)
        self._timer.setInterval(FAST_MS if self._fast else SLOW_MS)
        if on:
            self.refresh()

    def refresh(self):
        from . import demo
        if demo.ENABLED:
            self.cpu, self.gpu = 54.0, 47.0
        else:
            self.gpu = gpu_temp()
            now = time.monotonic()
            if not self._cpu_busy and now >= self._cpu_next:  # HTTP to LibreHardwareMonitor: off the UI thread
                self._cpu_busy = True
                threading.Thread(target=self._read_cpu, daemon=True).start()
        self.updated.emit()

    def _read_cpu(self):
        t = cpu_temp()
        self.cpu = t
        self._cpu_next = time.monotonic() + (0 if t is not None else 30)  # not running: check again in 30 s
        self._cpu_busy = False

    def summary(self) -> str:
        return f"CPU {_fmt(self.cpu)} · GPU {_fmt(self.gpu)}"


def _fmt(t):
    return "–" if t is None else f"{t:.0f}°C"
# best CPU reading first: AMD's control temperature, then Intel's package, then anything CPU-wide
CPU_PREFERENCE = ("core (tctl/tdie)", "core (tctl)", "tctl", "tdie", "cpu package", "package", "core average", "core max")


def gpu_temp():
    """Hottest GPU in °C, or None (no Windows support, or the driver doesn't report it)."""
    if sys.platform != "win32":
        return None
    try:
        return _d3dkmt_hottest()
    except Exception:
        return None


def cpu_temp():
    """CPU temperature in °C from LibreHardwareMonitor, or None when it isn't running with its web server on."""
    try:
        with urllib.request.urlopen(LHM_URL, timeout=0.3) as r:
            return pick_cpu_temp(json.load(r))
    except Exception:
        return None


def pick_cpu_temp(tree):
    """Find the CPU temperature in LibreHardwareMonitor's data.json tree."""
    found = []

    def walk(node, in_cpu):
        sensor_id = str(node.get("SensorId", ""))
        in_cpu = in_cpu or "cpu.png" in str(node.get("ImageURL", "")) or sensor_id.startswith(("/amdcpu/", "/intelcpu/"))
        value = str(node.get("Value", ""))
        if in_cpu and value.endswith("°C") and node.get("Type", "Temperature") == "Temperature":
            try:
                found.append((str(node.get("Text", "")).lower(), float(value.split()[0].replace(",", "."))))
            except ValueError:
                pass
        for child in node.get("Children", []):
            walk(child, in_cpu)

    walk(tree, False)
    for want in CPU_PREFERENCE:
        for name, value in found:
            if want in name and value > 0:
                return value
    return max((v for _, v in found), default=None) or None


# ---------- Windows: GPU temperature via D3DKMT (what Task Manager uses) ----------
if sys.platform == "win32":
    from ctypes import wintypes as wt

    class _LUID(ctypes.Structure):
        _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]

    class _ADAPTER_INFO(ctypes.Structure):
        _fields_ = [("hAdapter", wt.UINT), ("AdapterLuid", _LUID), ("NumOfSources", wt.ULONG),
                    ("bPrecisePresentRegionsPreferred", wt.BOOL)]

    class _ENUMADAPTERS2(ctypes.Structure):
        _fields_ = [("NumAdapters", wt.ULONG), ("pAdapters", ctypes.POINTER(_ADAPTER_INFO))]

    class _PERFDATA(ctypes.Structure):
        _fields_ = [("PhysicalAdapterIndex", wt.UINT), ("MemoryFrequency", ctypes.c_ulonglong),
                    ("MaxMemoryFrequency", ctypes.c_ulonglong), ("MaxMemoryFrequencyOC", ctypes.c_ulonglong),
                    ("MemoryBandwidth", ctypes.c_ulonglong), ("PCIEBandwidth", ctypes.c_ulonglong),
                    ("FanRPM", wt.ULONG), ("Power", wt.ULONG), ("Temperature", wt.ULONG), ("PowerStateOverride", ctypes.c_ubyte)]

    class _QUERYADAPTERINFO(ctypes.Structure):
        _fields_ = [("hAdapter", wt.UINT), ("Type", ctypes.c_int), ("pPrivateDriverData", ctypes.c_void_p),
                    ("PrivateDriverDataSize", wt.UINT)]

    class _CLOSEADAPTER(ctypes.Structure):
        _fields_ = [("hAdapter", wt.UINT)]

    _ADAPTERPERFDATA = 62  # KMTQAITYPE_ADAPTERPERFDATA; Temperature is in tenths of a degree


def _d3dkmt_hottest():
    gdi = ctypes.WinDLL("gdi32")
    e = _ENUMADAPTERS2()
    if gdi.D3DKMTEnumAdapters2(ctypes.byref(e)) != 0 or not e.NumAdapters:
        return None
    arr = (_ADAPTER_INFO * e.NumAdapters)()
    e.pAdapters = arr
    if gdi.D3DKMTEnumAdapters2(ctypes.byref(e)) != 0:
        return None
    hottest = None
    for a in arr[: e.NumAdapters]:
        pd = _PERFDATA()
        q = _QUERYADAPTERINFO(a.hAdapter, _ADAPTERPERFDATA, ctypes.cast(ctypes.byref(pd), ctypes.c_void_p), ctypes.sizeof(pd))
        if gdi.D3DKMTQueryAdapterInfo(ctypes.byref(q)) == 0 and 0 < pd.Temperature < 1500:
            t = pd.Temperature / 10
            hottest = t if hottest is None else max(hottest, t)
        gdi.D3DKMTCloseAdapter(ctypes.byref(_CLOSEADAPTER(a.hAdapter)))  # enumerating opens a handle per adapter
    return hottest
