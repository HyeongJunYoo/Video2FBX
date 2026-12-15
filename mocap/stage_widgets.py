"""Stage chrome: the frame-coloured backdrop, pills floating over the video, the bottom deck."""
from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QAbstractButton, QFrame, QGridLayout, QHBoxLayout, QWidget

from . import theme


class Stage(QWidget):
    """Paints the current frame, shrunk to 24×14 and stretched back, behind every page.

    ponytail: a bilinear upscale stands in for a blur; shrink in two passes if it looks blocky.
    """
    SIZE = (24, 14)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.small = QImage()
        self.opacity = .6
        self._pending = (QImage(), .6)
        self._cache = QPixmap()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._apply)

    def set_frame(self, image, *, dim=False):
        """Queue a backdrop; while video plays it is rebuilt at most four times a second."""
        self._pending = (QImage() if image is None else image, .3 if dim else .6)
        if not self._timer.isActive():
            self._timer.start()

    def _apply(self):
        image, self.opacity = self._pending
        self.small = QImage() if image.isNull() else image.scaled(
            *self.SIZE, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self._cache = QPixmap()
        self.update()

    def resizeEvent(self, event):
        self._cache = QPixmap()
        super().resizeEvent(event)

    def _build(self):
        w, h = max(1, self.width()), max(1, self.height())
        pixmap = QPixmap(w, h)
        pixmap.fill(QColor(theme.STAGE))
        if self.small.isNull():
            return pixmap
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(self.opacity)
        painter.drawImage(QRectF(-w * .15, -h * .15, w * 1.3, h * 1.3), self.small)
        painter.setOpacity(1)
        vignette = QRadialGradient(QPointF(w / 2, h * .38), max(w, h) * .75)
        vignette.setColorAt(.25, QColor(14, 14, 16, 0))
        vignette.setColorAt(1, QColor(14, 14, 16, 190))
        painter.fillRect(pixmap.rect(), QBrush(vignette))
        fade = QLinearGradient(0, h * .55, 0, h)
        fade.setColorAt(0, QColor(14, 14, 16, 0))
        fade.setColorAt(1, QColor(14, 14, 16, 215))
        painter.fillRect(pixmap.rect(), QBrush(fade))
        painter.end()
        return pixmap

    def paintEvent(self, event):
        if self._cache.isNull() or self._cache.size() != self.size():
            self._cache = self._build()
        QPainter(self).drawPixmap(0, 0, self._cache)


class Floating(QObject):
    """Keeps `widget` centred `top` px below the top of `host`, over whatever the host paints.

    Clicks pass through to the video underneath. The owner decides when the widget is visible.
    """
    def __init__(self, host, widget, top=14):
        super().__init__(host)
        self.host, self.widget, self.top = host, widget, top
        widget.setParent(host)
        widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        widget.hide()  # empty until the owner has something to say
        host.installEventFilter(self)
        widget.installEventFilter(self)
        self._place()

    def _place(self):
        self.widget.adjustSize()
        self.widget.move(max(0, (self.host.width() - self.widget.width()) // 2), self.top)
        self.widget.raise_()

    def eventFilter(self, watched, event):
        # A child label's new text arrives as a LayoutRequest on its parent (the host).
        # Text set while hidden posts no LayoutRequest, so also re-place when the widget itself shows.
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest, QEvent.Type.Show):
            if watched is self.host or event.type() == QEvent.Type.Show:
                self._place()
        return False


def deck(left=(), center=(), right=()):
    """Bottom controls: tools on the left, transport in the middle, actions on the right.

    `bar.zones` holds the three rows so owners can add widgets later.
    """
    bar = QFrame()
    bar.setObjectName('deck')
    bar.setFixedHeight(84)
    grid = QGridLayout(bar)
    grid.setContentsMargins(28, 0, 28, 0)
    grid.setColumnStretch(0, 1)
    grid.setColumnStretch(2, 1)
    bar.zones = []
    sides = (Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignHCenter, Qt.AlignmentFlag.AlignRight)
    for column, (widgets, side) in enumerate(zip((left, center, right), sides)):
        row = QHBoxLayout()
        row.setSpacing(10 if column == 2 else 4)
        for widget in widgets:
            row.addWidget(widget)
        grid.addLayout(row, 0, column, side | Qt.AlignmentFlag.AlignVCenter)
        bar.zones.append(row)
    return bar


class ProgressRing(QAbstractButton):
    """The whole job as one ring; the square in the middle cancels.

    Answers the QProgressBar calls the window already makes (setRange/setValue).
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(44, 44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAccessibleName('Cancel')
        self.minimum = self.maximum = self.value = 0
        self.stage, self.count, self.angle = 0, 1, 0
        self.spinner = QTimer(self)
        self.spinner.setInterval(30)
        self.spinner.timeout.connect(self._spin)

    def busy(self):
        return self.maximum <= self.minimum

    def setRange(self, minimum, maximum):
        self.minimum, self.maximum = minimum, maximum
        if not self.busy():
            self.spinner.stop()
        elif self.isVisible():
            self.spinner.start()
        self.update()

    def setValue(self, value):
        self.value = value
        self.update()

    def set_stage(self, index, count):
        self.stage, self.count = index, max(1, count)
        self.update()

    def fraction(self):
        """Finished stages plus the running stage's share, 0..1."""
        part = 0. if self.busy() else (self.value - self.minimum) / (self.maximum - self.minimum)
        return min(1., (self.stage + part) / self.count)

    def showEvent(self, event):
        if self.busy():
            self.spinner.start()

    def hideEvent(self, event):
        self.spinner.stop()

    def _spin(self):
        self.angle = (self.angle + 8) % 360
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ring = QRectF(3.5, 3.5, 37, 37)
        painter.setPen(QPen(QColor(255, 255, 255, 36), 3))
        painter.drawEllipse(ring)
        pen = QPen(QColor(theme.ACCENT), 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        span = int(self.fraction() * 360 * 16)
        if span:
            painter.drawArc(ring, 90 * 16, -span)
        if self.busy():
            pen.setColor(theme.color(theme.ACCENT, 140))
            painter.setPen(pen)
            painter.drawArc(ring, int((90 - self.angle) * 16), -50 * 16)
        painter.setPen(Qt.PenStyle.NoPen)
        tint = theme.ACCENT if self.isEnabled() else theme.TEXT_3
        painter.setBrush(theme.color(tint, 255 if self.underMouse() or not self.isEnabled() else 215))
        painter.drawRoundedRect(QRectF(16, 16, 12, 12), 2.5, 2.5)
