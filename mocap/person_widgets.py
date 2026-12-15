"""Original-coordinate person picking without UI-thread model inference."""
import math

from PySide6.QtCore import QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QToolButton, QWidget

from . import theme


class PersonCanvas(QWidget):
    """Click a box (or press its number) to pick a person. Read-only canvases dim the frame."""
    selected = Signal(int)

    def __init__(self, parent=None, *, interactive=True):
        super().__init__(parent)
        self.setMinimumSize(440, 260)
        self.image = QImage()
        self.candidates = []
        self.current = -1
        self.hover = -1
        self.interactive = interactive
        self.tag_font = QFont()
        self.tag_font.setPixelSize(12)
        self.tag_font.setWeight(QFont.Weight.DemiBold)
        if interactive:
            self.setMouseTracking(True)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.setAccessibleName('Choose the person to analyze. Number keys work too.')
        self.glow = 255
        if not interactive:
            # The progress page shows the chosen person; a slow pulse says the analysis is running.
            self.phase = 0.
            self._chosen_rect = QRectF()
            self.pulse = QTimer(self)
            self.pulse.setInterval(60)
            self.pulse.timeout.connect(self._breathe)

    def showEvent(self, event):
        if not self.interactive:
            self.pulse.start()

    def hideEvent(self, event):
        if not self.interactive:
            self.pulse.stop()

    def _breathe(self):
        if self.current < 0:
            return
        self.phase += .27  # one cycle ≈ 1.4 s at 60 ms
        self.glow = int(150 + 105 * math.cos(self.phase))
        self.update(self._chosen_rect.toAlignedRect().adjusted(-6, -6, 6, 6))

    def load(self, path, candidates=()):
        self.image = QImage(str(path))
        self.candidates = list(candidates)
        self.current = self.hover = -1
        if self.image.isNull():
            raise ValueError("Couldn't read the person selection frame.")
        self.update()

    def clear(self):
        self.image = QImage()
        self.candidates = []
        self.current = self.hover = -1
        self.update()

    def set_image(self, image):
        """A plain frame with no people to pick."""
        self.clear()
        self.image = image

    def area(self):
        if self.image.isNull():
            return QRectF()
        return theme.fit(self.rect(), self.image.width(), self.image.height())

    def choose(self, index):
        self.current = index
        self.update()

    def _hit(self, point):
        area = self.area()
        if area.isEmpty() or not area.contains(point):
            return -1
        x = (point.x() - area.left()) / area.width() * self.image.width()
        y = (point.y() - area.top()) / area.height() * self.image.height()
        hits = [(i, c) for i, c in enumerate(self.candidates)
                if c['bbox'][0] <= x <= c['bbox'][2] and c['bbox'][1] <= y <= c['bbox'][3]]
        if not hits:
            return -1
        # Overlapping boxes: the smaller one is the one the user aimed at.
        return min(hits, key=lambda pair: (pair[1]['bbox'][2] - pair[1]['bbox'][0]) * (pair[1]['bbox'][3] - pair[1]['bbox'][1]))[0]

    def _pick(self, index):
        if self.interactive and 0 <= index < len(self.candidates):
            self.choose(index)
            self.selected.emit(index)

    def mousePressEvent(self, event):
        self._pick(self._hit(event.position()))

    def mouseMoveEvent(self, event):
        hover = self._hit(event.position()) if self.interactive else -1
        if hover != self.hover:
            self.hover = hover
            self.setCursor(Qt.CursorShape.PointingHandCursor if hover >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, event):
        self.hover = -1
        self.update()

    def keyPressEvent(self, event):
        if event.text().isdigit() and event.text() != '0':
            self._pick(int(event.text()) - 1)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.image.isNull():
            return
        area = self.area()
        theme.card(painter, area)
        painter.drawImage(area, self.image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        sx, sy = area.width() / self.image.width(), area.height() / self.image.height()
        boxes = [QRectF(area.left() + c['bbox'][0] * sx, area.top() + c['bbox'][1] * sy,
                        (c['bbox'][2] - c['bbox'][0]) * sx, (c['bbox'][3] - c['bbox'][1]) * sy) for c in self.candidates]
        chosen = self.current if 0 <= self.current < len(boxes) else -1
        if chosen >= 0 or not self.interactive:
            # Shade everything except the chosen person, so the pick reads at a glance.
            shade = QPainterPath()
            shade.addRect(area)
            if chosen >= 0:
                hole = QPainterPath()
                hole.addRoundedRect(boxes[chosen], 8, 8)
                shade = shade.subtracted(hole)
            painter.fillPath(shade, theme.color('#000000', 150))
        painter.setFont(self.tag_font)
        for i, box in enumerate(boxes):
            on, hover = i == chosen, i == self.hover
            if not self.interactive and not on:
                continue
            colour = QColor(theme.ACCENT if on else '#ffffff')
            if not on:
                colour.setAlpha(255 if hover else 140)
            elif not self.interactive:
                colour.setAlpha(self.glow)
                self._chosen_rect = box
            width = 2.5 if on else 2 if hover else 1.5
            painter.setBrush(Qt.BrushStyle.NoBrush)
            # A dark halo keeps the box visible on bright and dark footage alike.
            painter.setPen(QPen(QColor(0, 0, 0, 120), width + 2))
            painter.drawRoundedRect(box, 8, 8)
            painter.setPen(QPen(colour, width))
            painter.drawRoundedRect(box, 8, 8)
            badge = QRectF(box.left() + 5, box.top() + 5, 20, 20)
            painter.setPen(Qt.PenStyle.NoPen if on else QPen(QColor(255, 255, 255, 140), 1))
            painter.setBrush(QColor(theme.ACCENT) if on else QColor(20, 20, 22, 215))
            painter.drawEllipse(badge)
            painter.setPen(QColor(theme.ON_ACCENT if on else theme.TEXT))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(i + 1))


class PersonChips(QWidget):
    """Round crops of each candidate under the frame; clicking one picks that person."""
    selected = Signal(int)
    SIZE = 44

    def __init__(self, parent=None):
        super().__init__(parent)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(14)
        self.buttons = []

    def load(self, image, candidates):
        for button in self.buttons:
            self.row.removeWidget(button)
            button.deleteLater()
        self.buttons = []
        for i, candidate in enumerate(candidates):
            face = QIcon(self._face(image, candidate['bbox'], i + 1, False))
            face.addPixmap(self._face(image, candidate['bbox'], i + 1, True), QIcon.Mode.Normal, QIcon.State.On)
            button = QToolButton()
            button.setObjectName('chip')
            button.setCheckable(True)
            button.setIcon(face)
            button.setIconSize(QSize(self.SIZE + 8, self.SIZE + 8))
            button.setToolTip(f'Person {i + 1} ({i + 1})')
            button.setAccessibleName(f'Person {i + 1}')
            button.clicked.connect(lambda _=False, index=i: self.selected.emit(index))
            self.row.addWidget(button)
            self.buttons.append(button)

    def choose(self, index):
        for i, button in enumerate(self.buttons):
            button.setChecked(i == index)

    def _face(self, image, bbox, number, on):
        """Head-and-shoulders circle from the top square of the box, with its number badge."""
        size = self.SIZE + 8
        pixmap = QPixmap(size * 2, size * 2)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        x0, y0, x1, y1 = bbox
        side = min(x1 - x0, y1 - y0)
        circle = QRectF(4, 4, self.SIZE, self.SIZE)
        path = QPainterPath()
        path.addEllipse(circle)
        painter.save()
        painter.setClipPath(path)
        painter.drawImage(circle, image, QRectF(x0 + (x1 - x0 - side) / 2, y0, side, side))
        painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(theme.ACCENT), 2.5) if on else QPen(QColor(255, 255, 255, 40), 1))
        painter.drawEllipse(circle.adjusted(-2, -2, 2, 2) if on else circle)
        badge = QRectF(size - 20, size - 20, 18, 18)
        painter.setPen(QPen(QColor(theme.STAGE), 2))
        painter.setBrush(QColor(theme.ACCENT if on else '#2c2c2e'))
        painter.drawEllipse(badge)
        font = QFont()
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(theme.ON_ACCENT if on else theme.TEXT))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(number))
        painter.end()
        return pixmap
