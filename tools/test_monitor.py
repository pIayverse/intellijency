"""Self-check: the Monitor page's readings. Demo mode (simulated devices), offscreen.

    python tools/test_monitor.py
"""
import os, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from ajazz_app import demo  # noqa: E402

demo.prepare(tempfile.mkdtemp(prefix="intellijency-monitor-"))
from PySide6.QtWidgets import QApplication  # noqa: E402


def hw(name, hw_id, *sensors):
    """One part the way LibreHardwareMonitor lists it: sensors are (type, text, value, id suffix)."""
    return {"Text": name, "HardwareId": hw_id, "Children": [
        {"Text": t, "Type": kind, "Value": v, "SensorId": f"{hw_id}/{sid}", "Children": []} for kind, t, v, sid in sensors]}


def tree(*parts):
    return {"Text": "Sensor", "Children": [{"Text": "PC", "Children": list(parts)}]}


CPU = hw("AMD Ryzen 5 5600XT", "/amdcpu/0", ("Clock", "Bus Speed", "100,0 MHz", "clock/0"),
         ("Clock", "Cores (Average)", "3595,0 MHz", "clock/1"), ("Load", "CPU Total", "53,3 %", "load/0"),
         ("Temperature", "Core (Tctl/Tdie)", "32,3 °C", "temperature/2"))
IGPU = hw("Radeon Graphics", "/gpu-amd/1", ("Load", "GPU Core", "1,0 %", "load/0"),
          ("SmallData", "GPU Memory Total", "512,0 MB", "smalldata/2"))
GPU = hw("AMD Radeon RX 9060 XT", "/gpu-amd/0", ("Clock", "GPU Core", "1867,0 MHz", "clock/0"),
         ("Temperature", "GPU Core", "60,0 °C", "temperature/0"), ("Load", "GPU Core", "4092908,0 %", "load/0"),
         ("Fan", "GPU Fan", "0 RPM", "fan/0"), ("SmallData", "GPU Memory Used", "5042,0 MB", "smalldata/0"),
         ("SmallData", "GPU Memory Total", "8144,0 MB", "smalldata/2"))
VRAM = hw("Virtual Memory", "/vram", ("Load", "Memory", "87,3 %", "load/1"))
RAM = hw("Total Memory", "/ram", ("Load", "Memory", "92.4 %", "load/0"), ("Data", "Memory Used", "14.7 GB", "data/0"),
         ("Data", "Memory Available", "1.2 GB", "data/1"))
DISK = hw("KINGSTON", "/nvme/0", ("Load", "Used Space", "86,8 %", "load/30"), ("Data", "Free Space", "131,8 GB", "data/31"))
IDLE = hw("Wi-Fi", "/nic/a", ("Throughput", "Upload Speed", "0,0 KB/s", "throughput/7"),
          ("Throughput", "Download Speed", "0,0 KB/s", "throughput/8"))
NET = hw("Ethernet", "/nic/b", ("Throughput", "Upload Speed", "11,4 KB/s", "throughput/7"),
         ("Throughput", "Download Speed", "2,5 MB/s", "throughput/8"))
AIO = hw("NZXT Kraken Elite v2", "/usbhid/1E71/3012/X", ("Temperature", "Liquid", "26,6 °C", "temperature/0"),
         ("Fan", "Pump", "2902 RPM", "fan/0"), ("Fan", "Fans", "931 RPM", "fan/1"))


def main():
    from ajazz_app import sensors
    s = sensors.pick_stats(tree(CPU, IGPU, GPU, VRAM, RAM, DISK, IDLE, NET, AIO))
    assert s["cpu"] == {"name": "AMD Ryzen 5 5600XT", "load": 53.3, "temp": 32.3, "clock": 3595.0}, s["cpu"]
    assert s["gpu"]["name"] == "AMD Radeon RX 9060 XT", "the card with the most memory, not the built-in graphics"
    assert s["gpu"]["load"] == 100.0, "a glitched reading stays within 0-100"
    assert (s["gpu"]["temp"], s["gpu"]["clock"], s["gpu"]["fan"], s["gpu"]["used"]) == (60.0, 1867.0, 0.0, 5042.0)
    assert s["ram"] == {"load": 92.4, "used": 14.7, "free": 1.2}, "real memory, not virtual; dot decimals too"
    assert s["disk"] == {"name": "KINGSTON", "load": 86.8, "free": 131.8}
    assert s["net"] == {"name": "Ethernet", "up": 11.4, "down": 2560.0}, "busiest connection, in KB/s"
    assert s["cooler"] == {"name": "NZXT Kraken Elite v2", "liquid": 26.6, "pump": 2902.0, "fans": 931.0}
    empty = sensors.pick_stats({})
    assert set(empty) == {"cpu", "gpu", "ram", "disk", "net", "cooler"} and not any(empty.values()), empty
    print("readings OK", flush=True)

    if sys.platform == "win32":
        programs = sensors.Programs()
        programs.read()
        t0, used0 = time.monotonic(), time.process_time()
        end = time.monotonic() + 1.0
        while time.monotonic() < end:  # keep this program busy so it has to show up
            pass
        want = (time.process_time() - used0) / (time.monotonic() - t0) / os.cpu_count() * 100  # what Windows counted for us
        rows = {name: (cpu, gpu, mb) for name, cpu, gpu, mb in programs.read()}
        me = os.path.basename(getattr(sys, "_base_executable", sys.executable)).rsplit(".", 1)[0]
        assert me in rows, (me, list(rows)[:10])
        assert want > 0 and want * 0.8 < rows[me][0] <= 100 and rows[me][2] > 5, (rows[me], want)
        assert sum(r[0] for r in rows.values()) <= 101 and "Idle" not in rows
        print("programs OK", flush=True)

    app = QApplication([])
    from ajazz_app import gui
    demo.install()
    win = gui.AjazzWindow()
    page = win.monitor_page
    assert not win.temps.watching, "reads nothing extra until the page is open"
    win.show()
    win._switch_page(9)
    app.processEvents()
    assert win.temps.watching and win.stack.currentWidget() is page
    win.temps.stats = sensors.pick_stats(tree(CPU))  # no cooler, no graphics readings
    win.temps.programs = [("Game", 7.0, 23.0, 426.0)]
    page.refresh()
    assert page.cooler.isHidden() and page.cpu.gauge.value == 53.3 and page.gpu.gauge.value is None
    assert page.table.item(0, 0).text() == "Game" and page.table.item(0, 2).text() == "23%"
    win._switch_page(8)
    app.processEvents()
    assert not win.temps.watching, "stops reading when you leave the page"
    print("monitor page OK", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
