"""CPU and GPU temperatures for Home and the tray, and everything the Monitor page shows.

GPU: straight from Windows (the same numbers Task Manager shows), no admin rights needed.
CPU: a Ryzen/Intel CPU temperature can only be read with a driver that has admin rights, so it comes from
LibreHardwareMonitor's local web server (Options > Remote Web Server) whenever that program is running.
The Monitor page's other readings come from there too, except the program list, which Windows gives without admin.
"""
import ctypes
import json
import os
import struct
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
    details = Signal()  # new `stats` / `programs`; sent from the reader thread, so connect it to QObject methods only

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cpu = self.gpu = None
        self.stats, self.programs = pick_stats({}), []
        self.watching = False  # the Monitor page is open: list programs too
        self._programs = Programs()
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

    def watch(self, who, on: bool):
        self.watching = on
        self._cpu_next = 0.0  # just opened: look for LibreHardwareMonitor right away
        self.fast(who, on)

    def refresh(self):
        from . import demo
        if demo.ENABLED:
            self.cpu, self.gpu = 54.0, 47.0
            self.stats, self.programs = demo.STATS, demo.PROGRAMS
            self.details.emit()
        else:
            self.gpu = gpu_temp()
            sensors_due = time.monotonic() >= self._cpu_next
            if not self._cpu_busy and (sensors_due or self.watching):  # off the UI thread
                self._cpu_busy = True
                threading.Thread(target=self._read, args=(sensors_due,), daemon=True).start()
        self.updated.emit()

    def _read(self, sensors_due):
        try:
            if sensors_due:
                tree = read_lhm()
                self.cpu, self.stats = pick_cpu_temp(tree), pick_stats(tree)
                self._cpu_next = time.monotonic() + (0 if tree else 30)  # not running: check again in 30 s
            if self.watching:
                self.programs = self._programs.read()
        finally:
            self._cpu_busy = False
        self.details.emit()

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


def read_lhm() -> dict:
    """LibreHardwareMonitor's sensor tree, or {} when it isn't running with its web server on."""
    try:
        with urllib.request.urlopen(LHM_URL, timeout=0.3) as r:
            return json.load(r)
    except Exception:
        return {}


_KB = {"B/s": 1 / 1024, "KB/s": 1, "MB/s": 1024, "GB/s": 1024 ** 2}


def _number(text):
    """'3595,0 MHz' -> 3595.0; speeds come back in KB/s, percentages within 0-100 (drivers glitch); else None."""
    try:
        value, unit = text.split()
        value = float(value.replace(",", "."))
    except (AttributeError, ValueError):
        return None
    return min(100.0, max(0.0, value)) if unit == "%" else value * _KB.get(unit, 1)


def _parts(node):
    """(name, id, {(type, text): number}) for each piece of hardware in LibreHardwareMonitor's tree."""
    def sensors(n):
        if n.get("SensorId"):
            yield (n.get("Type"), str(n.get("Text"))), _number(n.get("Value"))
        for child in n.get("Children", []):
            yield from sensors(child)

    if node.get("HardwareId"):
        yield node.get("Text"), node["HardwareId"], {k: v for k, v in sensors(node) if v is not None}
    for child in node.get("Children", []):
        yield from _parts(child)


def pick_stats(tree) -> dict:
    """What the Monitor page shows, from LibreHardwareMonitor's tree. A part it doesn't list is {}, a missing reading None."""
    out = {k: {} for k in ("cpu", "gpu", "ram", "disk", "net", "cooler")}
    for name, hw_id, s in _parts(tree):
        get = lambda kind, text: s.get((kind, text))  # noqa: E731
        first = lambda kind, word: next((v for (k, t), v in s.items() if k == kind and word in t.lower()), None)  # noqa: E731
        if hw_id.startswith(("/amdcpu/", "/intelcpu/")):
            cores = [v for (k, t), v in s.items() if k == "Clock" and "core" in t.lower() and "ffective" not in t]
            clock = get("Clock", "Cores (Average)") or (sum(cores) / len(cores) if cores else None)
            out["cpu"] = {"name": name, "load": get("Load", "CPU Total"), "temp": pick_cpu_temp(tree), "clock": clock}
        elif hw_id.startswith("/gpu"):
            total = get("SmallData", "GPU Memory Total") or 0
            if total >= out["gpu"].get("total", 0):  # built-in graphics have the least memory of their own
                out["gpu"] = {"name": name, "load": get("Load", "GPU Core"), "temp": get("Temperature", "GPU Core"),
                              "clock": get("Clock", "GPU Core"), "fan": first("Fan", ""),
                              "used": get("SmallData", "GPU Memory Used"), "total": total}
        elif hw_id == "/ram":
            out["ram"] = {"load": get("Load", "Memory"), "used": get("Data", "Memory Used"), "free": get("Data", "Memory Available")}
        elif hw_id.startswith("/nic/"):
            net = {"name": name, "up": get("Throughput", "Upload Speed") or 0, "down": get("Throughput", "Download Speed") or 0}
            if not out["net"] or net["up"] + net["down"] > out["net"]["up"] + out["net"]["down"]:
                out["net"] = net
        elif get("Load", "Used Space") is not None:
            # shortcut: shows only the fullest drive, list them all when someone needs it
            if get("Load", "Used Space") >= out["disk"].get("load", 0):
                out["disk"] = {"name": name, "load": get("Load", "Used Space"), "free": get("Data", "Free Space")}
        elif first("Temperature", "liquid") is not None:
            out["cooler"] = {"name": name, "liquid": first("Temperature", "liquid"), "pump": first("Fan", "pump"),
                             "fans": first("Fan", "fan")}
    return out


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


# ---------- Windows: running programs ----------
class Programs:
    """CPU, graphics card and memory use per program, copies of one program added up. No admin rights needed."""

    def __init__(self):
        self._before, self._at, self._gpu = {}, 0.0, None

    def read(self) -> list:
        """[(name, CPU %, GPU %, memory in MB)], busiest first. Use is measured since the last read, so the first one
        returns []."""
        if sys.platform != "win32":
            return []
        now, procs = time.monotonic(), _processes()
        if self._gpu is None:
            self._gpu = _GpuUse()
        gpu = self._gpu.read()
        ticks = (now - self._at) * 1e7 * (os.cpu_count() or 1)  # Windows counts CPU time in 100 ns steps
        before, first = self._before, not self._before
        self._before, self._at = {pid: (name, used) for pid, (name, used, _) in procs.items()}, now
        if first:
            return []
        rows = {}
        for pid, (name, used, memory) in procs.items():
            old_name, old_used = before.get(pid, (name, 0))
            spent = used - old_used if old_name == name and pid in before else 0  # new, or a reused process id
            row = rows.setdefault(name, [0.0, 0.0, 0.0])
            row[0] += max(0, spent) / ticks * 100
            row[1] += gpu.get(pid, 0.0)
            row[2] += memory / 1024 ** 2
        return sorted(((n, min(c, 100.0), min(g, 100.0), m) for n, (c, g, m) in rows.items()), key=lambda r: (-r[1], -r[3]))


def _processes() -> dict:
    """{process id: (name, CPU time used, private memory in bytes)} from one NtQuerySystemInformation call."""
    query = ctypes.WinDLL("ntdll").NtQuerySystemInformation
    size = ctypes.c_ulong(1 << 20)
    while True:
        buf = ctypes.create_string_buffer(size.value)
        status = query(5, buf, size.value, ctypes.byref(size)) & 0xFFFFFFFF  # 5: SystemProcessInformation
        if status != 0xC0000004:  # STATUS_INFO_LENGTH_MISMATCH: `size` now says how much it needs
            break
        size.value += 1 << 16  # programs may start in between
    if status:
        return {}
    base, at, out = ctypes.addressof(buf), 0, {}
    while True:  # SYSTEM_PROCESS_INFORMATION, 64-bit layout
        following, _, memory = struct.unpack_from("<IIq", buf, at)
        user, kernel, length, name_at = struct.unpack_from("<qqH6xQ", buf, at + 40)
        pid, = struct.unpack_from("<Q", buf, at + 80)
        if pid:  # 0 is the time the CPU sat idle
            name = buf[name_at - base:name_at - base + length].decode("utf-16-le", "replace") if name_at else "System"
            out[pid] = (name[:-4] if name.lower().endswith(".exe") else name, user + kernel, memory)
        if not following:
            return out
        at += following


class _GpuUse:
    """Graphics card use per process id, from the counters Task Manager uses."""

    class _Item(ctypes.Structure):
        _fields_ = [("name", ctypes.c_wchar_p), ("status", ctypes.c_ulong), ("value", ctypes.c_double)]

    def __init__(self):
        self._pdh, self._query, self._counter = ctypes.WinDLL("pdh"), ctypes.c_void_p(), ctypes.c_void_p()
        self._pdh.PdhOpenQueryW(None, None, ctypes.byref(self._query))
        self._pdh.PdhAddEnglishCounterW(self._query, r"\GPU Engine(*)\Utilization Percentage", None, ctypes.byref(self._counter))

    def read(self) -> dict:
        self._pdh.PdhCollectQueryData(self._query)
        size, count = ctypes.c_ulong(0), ctypes.c_ulong(0)
        args = self._counter, 0x200, ctypes.byref(size), ctypes.byref(count)  # 0x200: as a double
        self._pdh.PdhGetFormattedCounterArrayW(*args, None)
        if not size.value:
            return {}  # first read, or no such counter on this PC
        buf = ctypes.create_string_buffer(size.value)
        if self._pdh.PdhGetFormattedCounterArrayW(*args, buf):
            return {}
        engines = {}
        for item in (self._Item * count.value).from_buffer(buf):  # name: pid_1234_luid_..._engtype_3D
            pid, engine = int(item.name.split("_")[1]), item.name.rsplit("_", 1)[-1]
            engines[pid, engine] = engines.get((pid, engine), 0.0) + (item.value if item.status in (0, 1) else 0.0)
        out = {}
        for (pid, _), use in engines.items():  # like Task Manager: a program's busiest engine
            out[pid] = max(out.get(pid, 0.0), use)
        return out
