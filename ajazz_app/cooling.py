"""Cooling page: pump and fan speeds of the NZXT Kraken.

A speed follows the liquid temperature and runs in the cooler itself, so it goes on without this app. The cooler forgets
it when the power goes, so it's sent again regularly.
"""
import json, os, time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QSlider

from .device_art import device_picture
from .kraken import FULL_AT, curve
from .monitor import RED, _level

SETTINGS_PATH = os.path.expanduser("~/.config/ajazz_studio/cooling.json")
OPEN_MS, HIDDEN_MS = 2_000, 15_000
LEAVE = "Leave as is"
CURVES = {  # (liquid °C, speed %)
    "pump": {"Silent": [(20, 60), (35, 60), (45, 80), (55, 100)],
             "Balanced": [(20, 75), (32, 75), (42, 100)],
             "Performance": [(20, 100)]},
    "fan": {"Silent": [(20, 25), (30, 30), (40, 55), (50, 90), (55, 100)],
            "Balanced": [(20, 35), (30, 45), (40, 75), (48, 100)],
            "Performance": [(20, 55), (30, 70), (38, 100)]},
}
ABOUT = {LEAVE: "Intellijency doesn't change it", "Silent": "Quiet, faster only when the liquid gets warm",
         "Balanced": "A bit of both", "Performance": "Coolest, and louder", "Fixed": "Always the same speed"}
LOWEST = {"pump": 40, "fan": 20}  # %, so a slip of the slider can't stop the cooling
MODES = tuple(ABOUT)

CARD = "border: 1px solid #2a2c38; border-radius: 14px; background: #15161c;"
SLIDER = ("QSlider { background: transparent; min-height: 22px; }"
          "QSlider::groove:horizontal { height: 6px; border-radius: 3px; background: #2a2c38; }"
          "QSlider::sub-page:horizontal { height: 6px; border-radius: 3px; background: #7c5cff; }"
          "QSlider::handle:horizontal { width: 16px; height: 16px; margin: -5px 0; border-radius: 8px; background: #f4f5fb; }"
          "QSlider::handle:horizontal:focus { background: #b7a6ff; }")


def _label(text, style):
    label = QLabel(text)
    label.setStyleSheet(style + " border: none; background: transparent;")
    return label


class Row(QWidget):
    """The pump or the fans: what it does now, and how fast it should go."""
    changed = Signal()

    def __init__(self, part, title, picture):
        super().__init__()
        self.part = part
        h = QHBoxLayout(self)
        h.setContentsMargins(18, 14, 18, 14)
        h.setSpacing(16)
        pic = _label("", "")
        pic.setPixmap(device_picture(picture, QColor("#7c5cff"), 84, 52))
        h.addWidget(pic)
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addStretch(1)
        names.addWidget(_label(title, "color: #f4f5fb; font-size: 15px; font-weight: 800;"))
        self.lbl_rpm = _label("–", "color: #a9acb8; font-size: 13px;")
        names.addWidget(self.lbl_rpm)
        names.addStretch(1)
        h.addLayout(names)
        h.addStretch(1)
        right = QVBoxLayout()
        right.setSpacing(6)
        self.cb = QComboBox()
        self.cb.addItems(MODES)
        self.cb.setFixedWidth(260)
        self.cb.setAccessibleName(f"{title} speed")
        right.addWidget(self.cb)
        self.lbl_about = _label(ABOUT[LEAVE], "color: #8a8d99; font-size: 12px;")
        right.addWidget(self.lbl_about)
        self.fixed = QWidget()
        self.fixed.setFixedWidth(260)
        f = QHBoxLayout(self.fixed)
        f.setContentsMargins(0, 0, 0, 0)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setStyleSheet(SLIDER)
        self.slider.setRange(LOWEST[part], 100)
        self.slider.setAccessibleName(f"{title} speed in percent")
        f.addWidget(self.slider, 1)
        self.lbl_duty = _label("", "color: #f4f5fb; font-size: 13px; font-weight: 700;")
        self.lbl_duty.setFixedWidth(40)
        self.lbl_duty.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        f.addWidget(self.lbl_duty)
        right.addWidget(self.fixed)
        h.addLayout(right)
        self.slider.setValue(100 if part == "pump" else 50)
        self._show_choice()
        self.cb.currentTextChanged.connect(self._picked)
        self.slider.valueChanged.connect(self._picked)

    def _picked(self):
        self._show_choice()
        self.changed.emit()

    def _show_choice(self):
        mode = self.cb.currentText()
        self.fixed.setVisible(mode == "Fixed")
        self.lbl_about.setText(ABOUT[mode])
        self.lbl_duty.setText(f"{self.slider.value()}%")

    def curve(self):
        """What to send to the cooler; None to leave it alone."""
        mode = self.cb.currentText()
        if mode == LEAVE:
            return None
        return curve([(20, self.slider.value())] if mode == "Fixed" else CURVES[self.part][mode])

    def show_now(self, rpm, duty):
        self.lbl_rpm.setText("–" if rpm is None else f"{rpm:.0f} RPM · {duty}%")
        self.lbl_rpm.setStyleSheet(f"color: {RED if rpm == 0 and self.part == 'pump' else '#a9acb8'}; font-size: 13px; "
                                   "border: none; background: transparent;")


class CoolingPage(QWidget):
    available = Signal(bool)  # a cooler this page can control was found, or went away

    def __init__(self, kraken, temps):
        super().__init__()
        self.kraken, self.temps = kraken, temps
        self.others_until = 0.0  # another program sets speeds too, as last seen
        self._found = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self.note = QLabel("NZXT CAM (or another app) is setting these speeds too, so your choice waits until that app is "
                           "closed. Closing its window isn't enough: close it from its icon next to the clock.")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #fdd663; font-size: 13px; background: rgba(253,214,99,0.08); "
                                "border: 1px solid rgba(253,214,99,0.35); border-radius: 10px; padding: 10px 14px;")
        self.note.hide()
        outer.addWidget(self.note)

        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.liquid, self.cpu, self.gpu = (self._tile(tiles, t) for t in ("Liquid", "CPU", "Graphics card"))
        outer.addLayout(tiles)

        card = QFrame()
        card.setObjectName("cool_card")
        card.setStyleSheet("QFrame#cool_card { %s }" % CARD)
        v = QVBoxLayout(card)
        v.setContentsMargins(0, 4, 0, 4)
        v.setSpacing(0)
        self.rows = {"pump": Row("pump", "Pump", "AIO_RING"), "fan": Row("fan", "Radiator fans", "AIO_FANS")}
        for i, row in enumerate(self.rows.values()):
            if i:
                line = QFrame()
                line.setFixedHeight(1)
                line.setStyleSheet("background: #2a2c38; border: none;")
                v.addWidget(line)
            v.addWidget(row)
        outer.addWidget(card)
        about = _label("Speeds follow the liquid temperature and keep working when Intellijency is closed. "
                       f"From {FULL_AT}°C, everything goes to full speed, whatever you choose.", "color: #8a8d99; font-size: 12px;")
        about.setWordWrap(True)
        outer.addWidget(about)
        outer.addStretch(1)

        self._load()
        self._later = QTimer(self)  # while the slider moves: only send where it ends up
        self._later.setSingleShot(True)
        self._later.setInterval(300)
        self._later.timeout.connect(self.send)
        for row in self.rows.values():
            row.changed.connect(self._later.start)
        temps.updated.connect(self._show_temps)
        self._show_temps()
        self._timer = QTimer(self)
        self._timer.setInterval(HIDDEN_MS)
        self._timer.timeout.connect(self.tick)
        self._timer.start()
        QTimer.singleShot(0, self.tick)

    def _tile(self, row, title):
        box = QFrame()
        box.setObjectName("cool_tile")
        box.setStyleSheet("QFrame#cool_tile { %s }" % CARD)
        v = QVBoxLayout(box)
        v.setContentsMargins(18, 12, 18, 14)
        v.setSpacing(2)
        v.addWidget(_label(title, "color: #a9acb8; font-size: 13px; font-weight: 700;"))
        value = QLabel("–")
        v.addWidget(value)
        row.addWidget(box, 1)
        return value

    @staticmethod
    def _show_temp(label, value, warm, hot):
        label.setText("–" if value is None else f"{value:.0f}°C")
        colour = "#f4f5fb" if value is None else _level(value, warm, hot)
        label.setStyleSheet(f"color: {colour}; font-size: 30px; font-weight: 800; border: none; background: transparent;")

    def _show_temps(self):
        self._show_temp(self.cpu, self.temps.cpu, 70, 85)
        self._show_temp(self.gpu, self.temps.gpu, 75, 88)

    def showEvent(self, e):
        super().showEvent(e)
        self.temps.fast(self, True)
        self._timer.start(OPEN_MS)
        self.tick()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.temps.fast(self, False)
        self._timer.start(HIDDEN_MS)

    # ---------- the cooler ----------
    def tick(self):
        now, others = self.kraken.poll()
        if others:
            self.others_until = time.monotonic() + 5
        found = now is not None or bool(self.kraken.find())
        if found != self._found:
            self._found = found
            self.available.emit(found)
        if now or not found:
            now = now or {}
            self._show_temp(self.liquid, now.get("liquid"), 45, FULL_AT)
            for part, row in self.rows.items():
                row.show_now(now.get(part), now.get(f"{part}_duty"))
        self._send_all()

    def send(self):
        """The user chose something."""
        self._later.stop()
        self._save()
        self._send_all()

    def _send_all(self):
        curves = {part: row.curve() for part, row in self.rows.items() if row.curve()}
        others = time.monotonic() < self.others_until
        self.note.setVisible(bool(curves) and others)
        if others or not self._found:
            return
        for part, duties in curves.items():
            try:
                self.kraken.set_speed(part, duties)
            except (OSError, ValueError):
                return  # unplugged or asleep: tried again at the next tick

    # ---------- settings ----------
    def _save(self):
        data = {part: {"mode": row.cb.currentText(), "duty": row.slider.value()} for part, row in self.rows.items()}
        try:
            os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError:
            pass  # it still works until the next start

    def _load(self):
        try:
            with open(SETTINGS_PATH, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        for part, row in self.rows.items():
            saved = data.get(part) if isinstance(data, dict) else None
            if isinstance(saved, dict) and saved.get("mode") in MODES and isinstance(saved.get("duty"), int):
                row.slider.setValue(saved["duty"])
                row.cb.setCurrentText(saved["mode"])
