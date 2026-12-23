"""Monitor page: how hot and how busy the PC is, and which programs keep it busy."""
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QFont
from PySide6.QtWidgets import (QWidget, QFrame, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QTableWidget,
                               QTableWidgetItem, QHeaderView, QAbstractItemView)

GREEN, AMBER, RED = "#81c995", "#fdd663", "#f28b82"
ROWS = 8


def _level(value, warm, hot):
    return GREEN if value < warm else AMBER if value < hot else RED


def _speed(kb):
    return f"{kb / 1024:.1f} MB/s" if kb >= 1000 else f"{kb:.0f} KB/s"


def _size(mb):
    return f"{mb / 1024:.1f} GB" if mb >= 1000 else f"{mb:.0f} MB"


def _text(value, fmt):
    return "–" if value is None else fmt.format(value)


class Gauge(QWidget):
    """A percentage as a ring with the number in the middle."""

    def __init__(self):
        super().__init__()
        self.value = None
        self.setFixedSize(104, 104)

    def show_value(self, value):
        self.value = value
        self.setAccessibleName(_text(value, "{:.0f} percent"))
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        ring = QRectF(6, 6, 92, 92)
        p.setPen(QPen(QColor("#2a2c38"), 8, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(ring, 225 * 16, -270 * 16)
        if self.value:
            p.setPen(QPen(QColor("#7c5cff"), 8, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(ring, 225 * 16, round(-270 * 16 * self.value / 100))
        f = QFont(self.font())
        f.setPixelSize(24)
        f.setWeight(QFont.ExtraBold)
        p.setFont(f)
        p.setPen(QColor("#f4f5fb"))
        p.drawText(self.rect(), Qt.AlignCenter, _text(self.value, "{:.0f}%"))
        p.end()


class Card(QFrame):
    """Title and part name, an optional gauge, and lines of label + value."""

    def __init__(self, title, lines, gauge=True):
        super().__init__()
        self.setObjectName("mon_card")
        self.setStyleSheet("QFrame#mon_card { background: #15161c; border: 1px solid #2a2c38; border-radius: 14px; }"
                           "QLabel { background: transparent; }")
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 14, 18, 16)
        v.setSpacing(2)
        head = QLabel(title)
        head.setStyleSheet("color: #f4f5fb; font-size: 15px; font-weight: 800;")
        v.addWidget(head)
        self.name = QLabel(" ")
        self.name.setStyleSheet("color: #8a8d99; font-size: 12px;")
        self.name.setMinimumWidth(1)  # a long part name is cut off instead of widening the window
        v.addWidget(self.name)
        v.addSpacing(8)
        body = QHBoxLayout()
        body.setSpacing(18)
        self.gauge = Gauge() if gauge else None
        if gauge:
            body.addWidget(self.gauge)
        grid = QGridLayout()
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(0, 1)
        self.values = {}
        grid.setRowStretch(0, 1)  # keeps the lines together, level with the middle of the gauge
        grid.setRowStretch(len(lines) + 1, 1)
        for i, line in enumerate(lines, 1):
            label, value = QLabel(line), QLabel("–")
            label.setStyleSheet("color: #a9acb8; font-size: 13px;")
            grid.addWidget(label, i, 0)
            grid.addWidget(value, i, 1, Qt.AlignRight)
            self.values[line] = value
        body.addLayout(grid, 1)
        v.addLayout(body)
        v.addStretch()

    def show_part(self, name, load=None, **lines):
        """lines: label (underscores for spaces) = text, or (text, colour)."""
        self.name.setText(name or " ")
        self.name.setToolTip(name or "")
        if self.gauge:
            self.gauge.show_value(load)
        for key, text in lines.items():
            text, colour = text if isinstance(text, tuple) else (text, "#f4f5fb")
            label = self.values[key.replace("_", " ")]
            label.setText(text)
            label.setStyleSheet(f"color: {colour}; font-size: 13px; font-weight: 700;")


def _temp(value, warm, hot):
    return "–" if value is None else (f"{value:.0f}°C", _level(value, warm, hot))


class MonitorPage(QWidget):
    def __init__(self, temps):
        """temps: sensors.Temps, which reads faster and lists programs while this page is open."""
        super().__init__()
        self.temps = temps
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self.note = QLabel("To see these numbers, start LibreHardwareMonitor and turn on Options → Remote Web Server → Run.")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #fdd663; font-size: 13px; background: rgba(253,214,99,0.08); "
                                "border: 1px solid rgba(253,214,99,0.35); border-radius: 10px; padding: 10px 14px;")
        outer.addWidget(self.note)

        self.cpu = Card("CPU", ("Temperature", "Clock"))
        self.gpu = Card("Graphics card", ("Temperature", "Clock", "Fan", "Memory"))
        self.ram = Card("Memory", ("Used", "Free"))
        self.disk = Card("Storage", ("Free",))
        self.net = Card("Network", ("Download", "Upload"), gauge=False)
        self.cooler = Card("Liquid cooler", ("Liquid", "Pump", "Fans"), gauge=False)
        for cards in ((self.cpu, self.gpu), (self.ram, self.disk), (self.net, self.cooler)):
            row = QHBoxLayout()
            row.setSpacing(12)
            for card in cards:
                row.addWidget(card, 1)
            outer.addLayout(row)

        head = QLabel("Busiest programs")
        head.setStyleSheet("color: #f4f5fb; font-size: 15px; font-weight: 800;")
        outer.addWidget(head)
        self.table = QTableWidget(ROWS, 4)
        self.table.setHorizontalHeaderLabels(["Program", "CPU", "Graphics", "Memory"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setShowGrid(False)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setStyleSheet(
            "QTableWidget { background: #15161c; border: 1px solid #2a2c38; border-radius: 14px; color: #e2e2e9; font-size: 13px; }"
            "QTableWidget::item { padding: 0 14px; border-top: 1px solid #23252f; }"
            "QHeaderView { background: transparent; border: none; padding: 0; }"
            "QHeaderView::section { background: transparent; border: none; color: #a9acb8; font-size: 12px; "
            "font-weight: 700; padding: 0 17px; }")
        header = self.table.horizontalHeader()
        header.setFixedHeight(36)
        header.setSectionsClickable(False)
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for row in range(ROWS):
            for col in range(4):
                item = QTableWidgetItem()
                item.setTextAlignment(Qt.AlignVCenter | (Qt.AlignRight if col else Qt.AlignLeft))
                self.table.setItem(row, col, item)
        self.table.horizontalHeaderItem(0).setTextAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        for col in range(1, 4):
            self.table.setColumnWidth(col, 110)
            self.table.horizontalHeaderItem(col).setTextAlignment(Qt.AlignVCenter | Qt.AlignRight)
        self.table.setFixedHeight(36 + 32 * ROWS + 4)
        outer.addWidget(self.table)
        temps.details.connect(self.refresh)
        self.refresh()

    def showEvent(self, e):
        super().showEvent(e)
        self.temps.watch(self, True)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.temps.watch(self, False)

    def refresh(self):
        s = self.temps.stats
        cpu, gpu, ram, disk, net, cooler = (s[k] for k in ("cpu", "gpu", "ram", "disk", "net", "cooler"))
        self.note.setVisible(not cpu)
        self.cpu.show_part(cpu.get("name"), cpu.get("load"), Temperature=_temp(cpu.get("temp"), 70, 85),
                           Clock=_text(cpu.get("clock"), "{:.0f} MHz"))
        gpu_temp = gpu.get("temp") if gpu.get("temp") is not None else self.temps.gpu  # Windows knows this one too
        memory = "–" if gpu.get("used") is None else f"{gpu['used'] / 1024:.1f} of {gpu['total'] / 1024:.0f} GB"
        fan = gpu.get("fan")
        self.gpu.show_part(gpu.get("name"), gpu.get("load"), Temperature=_temp(gpu_temp, 75, 88),
                           Clock=_text(gpu.get("clock"), "{:.0f} MHz"), Fan="Off" if fan == 0 else _text(fan, "{:.0f} RPM"),
                           Memory=memory)
        installed = "" if None in (ram.get("used"), ram.get("free")) else f"{ram['used'] + ram['free']:.0f} GB installed"
        self.ram.show_part(installed, ram.get("load"), Used=_text(ram.get("used"), "{:.1f} GB"), Free=_text(ram.get("free"), "{:.1f} GB"))
        self.disk.show_part(disk.get("name"), disk.get("load"), Free=_text(disk.get("free"), "{:.0f} GB"))
        self.net.show_part(net.get("name"), Download=_speed(net["down"]) if net else "–", Upload=_speed(net["up"]) if net else "–")
        self.cooler.setVisible(bool(cooler))
        self.cooler.show_part(cooler.get("name"), Liquid=_temp(cooler.get("liquid"), 45, 55),
                              Pump=(_text(cooler.get("pump"), "{:.0f} RPM"), RED if cooler.get("pump") == 0 else "#f4f5fb"),
                              Fans=_text(cooler.get("fans"), "{:.0f} RPM"))
        programs = self.temps.programs[:ROWS]
        for row in range(ROWS):
            if row < len(programs):
                name, cpu_use, gpu_use, mb = programs[row]
                texts = name, f"{cpu_use:.0f}%", f"{gpu_use:.0f}%", _size(mb)
            else:
                texts = ("Reading…" if row == 0 else "", "", "", "")
            for col, text in enumerate(texts):
                self.table.item(row, col).setText(text)
