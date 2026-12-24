"""Screen page: what the round screen of the NZXT Kraken shows."""
import json, os, time

from PySide6.QtCore import Qt, QBuffer, QByteArray, QIODevice, QRectF, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QImageReader, QMovie, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox, QSlider, QFileDialog

from .cooling import CARD, SLIDER, _label
from .lcd import SIZE, Gif, Liquid, Look, Picture, ReadLook
from .pc_rgb import _swatch

SETTINGS_PATH = os.path.expanduser("~/.config/ajazz_studio/screen.json")
MEDIA_PATH = os.path.expanduser("~/.config/ajazz_studio/screen_picture")  # a copy, so the original can be moved
LEAVE, PICTURE, CLOCK = "Leave as is", "Picture or GIF", "Clock"
READINGS = ("Liquid temperature", "CPU temperature", "Graphics card temperature", "CPU and graphics card",
            "Liquid, CPU and graphics card", CLOCK)
NOTES = {"busy": "NZXT CAM (or another app) is using the screen. Close it from its icon next to the clock, and your "
                 "choice appears by itself.",
         "error": "The cooler's screen didn't respond. Trying again…",
         "working": "Sending the GIF to the cooler. A long one can take up to a minute."}


# ---------- drawing ----------
def _font(px, weight=QFont.ExtraBold):
    f = QFont("Segoe UI")
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


def _text(p, y, h, text, px, colour="#ffffff", x=0, w=SIZE):
    p.setFont(_font(px))
    p.setPen(QColor(colour))
    p.drawText(QRectF(x, y, w, h), Qt.AlignCenter, text)


def _arc(p, value, accent, start, span, margin=30, width=30):
    """A gauge from 0 to 100 along the edge; start and span in degrees, clockwise from the top."""
    box = QRectF(margin, margin, SIZE - 2 * margin, SIZE - 2 * margin)
    for part, colour in ((1, QColor("#23252f")), (min(max(value or 0, 0), 100) / 100, accent)):
        if part:
            p.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(box, round((90 - start) * 16), round(-span * part * 16))


def _degrees(value):
    return "–" if value is None else f"{value:.0f}°"


def draw(look, values, accent) -> QImage:
    """values: (liquid, cpu, gpu) in °C, or None where unknown; for the clock (time, date)."""
    im = QImage(SIZE, SIZE, QImage.Format_RGB32)
    im.fill(Qt.black)
    p = QPainter(im)
    p.setRenderHint(QPainter.Antialiasing)
    if look == CLOCK:
        _text(p, 190, 200, values[0], 190)
        _text(p, 390, 60, values[1], 40, accent.name())
    elif look == "CPU and graphics card":
        _, cpu, gpu = values
        _arc(p, cpu, accent, 200, 140)
        _arc(p, gpu, accent, 160, -140)
        for x, value, name in ((70, cpu, "CPU"), (330, gpu, "GPU")):
            _text(p, 220, 150, _degrees(value), 120, x=x, w=240)
            _text(p, 370, 50, name, 38, "#a9acb8", x=x, w=240)
        p.setPen(QPen(QColor("#2a2c38"), 4))
        p.drawLine(320, 220, 320, 420)
    elif look == "Liquid, CPU and graphics card":
        liquid, cpu, gpu = values
        _arc(p, liquid, accent, 225, 270)
        _text(p, 130, 50, "LIQUID", 34, "#a9acb8")
        _text(p, 175, 170, _degrees(liquid), 160)
        for x, value, name in ((120, cpu, "CPU"), (330, gpu, "GPU")):
            _text(p, 375, 80, _degrees(value), 70, x=x, w=190)
            _text(p, 450, 40, name, 30, "#a9acb8", x=x, w=190)
    else:
        i = READINGS.index(look)
        _arc(p, values[i], accent, 225, 270)
        _text(p, 180, 230, _degrees(values[i]), 220)
        _text(p, 410, 60, ("LIQUID", "CPU", "GPU")[i], 46, "#a9acb8")
    p.end()
    return im


def fill(im: QImage) -> QImage:
    """The middle of the picture, filling the screen, on black where it's see-through."""
    im = im.scaled(SIZE, SIZE, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    out = QImage(SIZE, SIZE, QImage.Format_RGB32)
    out.fill(Qt.black)
    p = QPainter(out)
    p.drawImage((SIZE - im.width()) // 2, (SIZE - im.height()) // 2, im)
    p.end()
    return out


def turned(im: QImage, turn) -> QImage:
    return im.transformed(QTransform().rotate(90 * turn)) if turn else im


def to_picture(im: QImage) -> Picture:
    im = im.convertToFormat(QImage.Format_RGBX8888)  # kept while its memory is read
    data = bytearray(im.constBits())
    data[3::4] = bytes(SIZE * SIZE)
    return Picture(bytes(data))


class Preview(QWidget):
    """What the screen shows, round like the real one."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(236, 236)
        self.image, self.turn = None, 0

    def show_image(self, image, turn):
        self.image, self.turn = image, turn
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(6, 6, -6, -6)
        clip = QPainterPath()
        clip.addEllipse(r)
        p.fillPath(clip, QColor("#08090c"))
        if self.image is not None:
            p.save()
            p.setClipPath(clip)
            p.translate(r.center())
            p.rotate(90 * self.turn)
            p.drawImage(QRectF(-r.width() / 2, -r.height() / 2, r.width(), r.height()), self.image)
            p.restore()
        p.setPen(QPen(QColor("#3a3d49"), 6))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(r)
        p.end()


class ScreenPage(QWidget):
    def __init__(self, lcd, temps, pick_colour):
        super().__init__()
        self.lcd, self.temps, self._pick = lcd, temps, pick_colour
        self.liquid = lambda: temps.stats["cooler"].get("liquid")  # the main window asks the cooler itself
        self.turn, self.accent = 0, QColor("#7c5cff")
        self._sent = None  # what the screen shows, so the same numbers aren't sent again
        self._dim = None  # brightness chosen here; None: never, so it's left as it is
        self._movie = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #fdd663; font-size: 13px; background: rgba(253,214,99,0.08); "
                                "border: 1px solid rgba(253,214,99,0.35); border-radius: 10px; padding: 10px 14px;")
        self.note.hide()
        outer.addWidget(self.note)

        card = QFrame()
        card.setObjectName("screen_card")
        card.setStyleSheet("QFrame#screen_card { %s }" % CARD)
        h = QHBoxLayout(card)
        h.setContentsMargins(24, 22, 24, 22)
        h.setSpacing(32)
        self.preview = Preview()
        h.addWidget(self.preview, 0, Qt.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(8)
        v.addWidget(_label("Cooler screen", "color: #f4f5fb; font-size: 15px; font-weight: 800;"))
        v.addSpacing(4)
        v.addWidget(_label("Show", "color: #a9acb8; font-size: 13px;"))
        self.cb = QComboBox()
        self.cb.addItems((LEAVE, PICTURE, *READINGS))
        self.cb.setFixedWidth(300)
        self.cb.setAccessibleName("What the cooler's screen shows")
        v.addWidget(self.cb)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_file = QPushButton("Choose picture or GIF…")
        self.btn_file.clicked.connect(self._choose_file)
        row.addWidget(self.btn_file)
        self.btn_colour = QPushButton("Color")
        self.btn_colour.setIcon(_swatch(self.accent))
        self.btn_colour.clicked.connect(self._choose_colour)
        row.addWidget(self.btn_colour)
        self.btn_turn = QPushButton("Rotate")
        self.btn_turn.setToolTip("Turn what the screen shows by a quarter")
        self.btn_turn.clicked.connect(self.rotate)
        row.addWidget(self.btn_turn)
        row.addStretch(1)
        v.addLayout(row)
        self.error = _label("", "color: #f28b82; font-size: 13px;")
        self.error.hide()
        v.addWidget(self.error)
        v.addSpacing(8)
        self.lbl_brightness = _label("", "color: #a9acb8; font-size: 13px;")
        v.addWidget(self.lbl_brightness)
        self.brightness = QSlider(Qt.Horizontal)
        self.brightness.setRange(0, 100)
        self.brightness.setValue(100)
        self.brightness.setFixedWidth(300)
        self.brightness.setStyleSheet(SLIDER)
        self.brightness.setAccessibleName("Screen brightness in percent")
        v.addWidget(self.brightness)
        v.addSpacing(4)
        self.about = _label("", "color: #8a8d99; font-size: 12px;")
        self.about.setWordWrap(True)
        v.addWidget(self.about)
        v.addStretch(1)
        h.addLayout(v, 1)
        outer.addWidget(card)
        outer.addStretch(1)

        self._load()
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(300)
        self._later.timeout.connect(self.send)
        self.cb.currentTextChanged.connect(self._changed)
        self._dim_later = QTimer(self)  # while the slider moves, at most 10 times a second
        self._dim_later.setSingleShot(True)
        self._dim_later.setInterval(100)
        self._dim_later.timeout.connect(self._send_brightness)
        self.brightness.valueChanged.connect(self._brightness_changed)
        lcd.brightness.connect(self._found_brightness)
        lcd.status.connect(self._show_status)
        temps.updated.connect(self.tick)
        self._show_choice()

    # ---------- controls ----------
    def _changed(self):
        self._show_choice()
        self._later.start()

    def _show_choice(self):
        look = self.cb.currentText()
        self.btn_file.setVisible(look == PICTURE)
        self.btn_colour.setVisible(look in READINGS)
        self.btn_turn.setEnabled(look != LEAVE)
        self._show_brightness()
        self.about.setText("What the screen shows stays as it is. You can still change its brightness." if look == LEAVE else
                           "Stays on the cooler when Intellijency is closed, until the PC turns off. Then it's sent again at the next start."
                           if look == PICTURE else
                           "Updates while Intellijency runs, also from the tray. When you quit it, the cooler shows its own screen.")
        self._stop_movie()
        if look == PICTURE:
            self._preview_file()
        else:
            self.preview.show_image(self._draw() if look in READINGS else None, self.turn)

    def _show_brightness(self):
        self.lbl_brightness.setText(f"Brightness: {self.brightness.value()}%")

    def _brightness_changed(self, value):
        self._dim = value
        self._show_brightness()
        if not self._dim_later.isActive():
            self._dim_later.start()

    def _send_brightness(self):
        self._save()
        self.lcd.submit("brightness", Look(self._dim, None))

    def _found_brightness(self, value):
        if self._dim is None:
            self.brightness.blockSignals(True)
            self.brightness.setValue(value)
            self.brightness.blockSignals(False)
            self._show_brightness()

    def _choose_colour(self):
        c = self._pick(self.accent)
        if c is not None:
            self.accent = c
            self.btn_colour.setIcon(_swatch(c))
            self._changed()

    def rotate(self):
        self.turn = (self.turn + 1) % 4
        self._changed()

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Picture for the cooler's screen", os.path.expanduser("~/Pictures"),
                                              "Pictures and GIFs (*.gif *.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.use_file(path)

    def use_file(self, path):
        reader = QImageReader(path)
        reader.setDecideFormatFromContent(True)
        im = reader.read()
        self.error.setVisible(im.isNull())
        if im.isNull():
            self.error.setText("That file isn't a picture this app can read.")
            return
        try:
            with open(path, "rb") as f:
                data = f.read()
            os.makedirs(os.path.dirname(MEDIA_PATH), exist_ok=True)
            with open(MEDIA_PATH, "wb") as f:
                f.write(data)
        except OSError as e:
            self.error.setText(f"Couldn't use that file: {e.strerror}")
            self.error.show()
            return
        self.cb.setCurrentText(PICTURE)
        self._changed()

    def _stop_movie(self):
        if self._movie is not None:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None

    @staticmethod
    def _file():
        """(first image, whether it moves) of the chosen picture; (None, False) without one."""
        reader = QImageReader(MEDIA_PATH)
        reader.setDecideFormatFromContent(True)
        reader.setAutoTransform(True)
        moves = bytes(reader.format()) == b"gif" and reader.imageCount() > 1
        im = reader.read()
        return (None, False) if im.isNull() else (im, moves)

    def _preview_file(self):
        im, moves = self._file()
        self.preview.show_image(fill(im) if im is not None else None, self.turn)
        if moves:
            with open(MEDIA_PATH, "rb") as f:  # from memory: an open file couldn't be replaced
                self._bytes = QByteArray(f.read())
            self._movie = QMovie(self)
            buffer = QBuffer(self._bytes, self._movie)
            buffer.open(QIODevice.ReadOnly)
            self._movie.setDevice(buffer)
            self._movie.frameChanged.connect(self._next_frame)
            if self.isVisible():
                self._movie.start()

    def _next_frame(self):
        if self._movie is not None:
            self.preview.show_image(fill(self._movie.currentImage()), self.turn)

    def showEvent(self, e):
        super().showEvent(e)
        if self._dim is None:
            self.lcd.submit("read", ReadLook())
        if self._movie is not None:
            self._movie.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        if self._movie is not None:
            self._movie.stop()

    # ---------- the cooler ----------
    def _values(self):
        if self.cb.currentText() == CLOCK:
            return time.strftime("%H:%M"), time.strftime("%A").upper()
        return tuple(None if v is None else round(v) for v in (self.liquid(), self.temps.cpu, self.temps.gpu))

    def _draw(self):
        return draw(self.cb.currentText(), self._values(), self.accent)

    def _key(self):
        return self.cb.currentText(), self._values(), self.accent.name(), self.turn

    def tick(self):
        """New readings: send them if they changed. At the start: send whatever was chosen last time."""
        look = self.cb.currentText()
        if self._sent is None:
            self.send(save=False)
        elif look in READINGS and self._key() != self._sent:
            self._sent = self._key()
            im = self._draw()
            self.preview.show_image(im, self.turn)
            self.lcd.submit("show", to_picture(turned(im, self.turn)))

    def send(self, save=True):
        """The user chose something."""
        self._later.stop()
        if save:
            self._save()
        look = self.cb.currentText()
        self._sent = self._key()
        self.temps.fast(self, look in READINGS)
        if look == LEAVE:
            self.note.hide()
            self.lcd.release()
            if self._dim is not None:
                self.lcd.submit("brightness", Look(self._dim, None))
            return
        if look == PICTURE:
            im, moves = self._file()
            if im is None:
                return  # nothing chosen yet
            job = Gif(MEDIA_PATH, self.turn) if moves else to_picture(turned(fill(im), self.turn))
        else:
            job = to_picture(turned(self._draw(), self.turn))
        self.lcd.submit("look", Look(self._dim, self.turn))
        self.lcd.submit("show", job)

    def _show_status(self, state):
        self.note.setText(NOTES.get(state, ""))
        self.note.setVisible(state in NOTES and (state == "error" or self.cb.currentText() != LEAVE))

    def quit(self):
        if self.cb.currentText() in READINGS and self._sent is not None:
            self.lcd.submit("show", Liquid())
            self.lcd.wait(3)

    # ---------- settings ----------
    def _save(self):
        data = {"show": self.cb.currentText(), "brightness": self._dim, "turn": self.turn, "colour": self.accent.name()}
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
            colour = QColor(str(data.get("colour", "#7c5cff")))
            self.turn = int(data.get("turn", 0)) % 4
            if data.get("brightness") is not None:
                self.brightness.setValue(int(data["brightness"]))
                self._dim = self.brightness.value()
            self.accent = colour if colour.isValid() else self.accent
            self.btn_colour.setIcon(_swatch(self.accent))
            self.cb.setCurrentText(str(data.get("show")))  # an unknown one leaves the first
        except (OSError, ValueError, TypeError, AttributeError):
            pass
