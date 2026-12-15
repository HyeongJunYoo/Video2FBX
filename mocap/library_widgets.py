"""Thumbnail generation and compact library rows; no inference is run here."""
from datetime import datetime
import math
from pathlib import Path
import threading

import av
import numpy as np
from PySide6.QtCore import QRectF, QSize, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from . import theme
from .history import KIND_LABELS, GEM_BACKEND, analysis_backend, effective_state, source_problem, state_label


class ThumbnailLoader(QThread):
    available = Signal(str, QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.condition = threading.Condition()
        self.pending = {}
        self.attempted = set()
        self.stopping = False

    def request(self, record):
        if not record.get('source') or source_problem(record):
            return
        try:
            stat = Path(record['source']).stat()
        except OSError:
            return
        key = (record['job'], record['source'], stat.st_size, stat.st_mtime_ns)
        with self.condition:
            if key not in self.attempted:
                self.attempted.add(key)
                self.pending[key] = record.copy()
                self.condition.notify()

    def stop(self):
        with self.condition:
            self.stopping = True
            self.pending.clear()
            self.condition.notify()
        self.wait()

    def run(self):
        while True:
            with self.condition:
                while not self.pending and not self.stopping:
                    self.condition.wait()
                if self.stopping:
                    return
                key = next(iter(self.pending))
                record = self.pending.pop(key)
            path = Path(record['job']) / 'thumbnail.jpg'
            image = QImage(str(path)) if path.is_file() else QImage()
            try:
                if image.isNull():
                    with av.open(record['source']) as container:
                        frame = next(container.decode(video=0))
                        scale = min(1, 320 / max(frame.width, frame.height))
                        rgb = np.ascontiguousarray(frame.reformat(width=max(1, round(frame.width * scale)),
                            height=max(1, round(frame.height * scale)), format='rgb24').to_ndarray())
                        image = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format.Format_RGB888).copy()
                    # Do not cache an image if the source was changed while decoding it.
                    if source_problem(record):
                        continue
                    temporary = path.with_suffix('.partial.jpg')
                    if image.save(str(temporary), 'JPEG', 85):
                        temporary.replace(path)
                if not self.stopping:
                    self.available.emit(record['job'], image)
            except (OSError, ValueError, StopIteration, av.FFmpegError):
                continue


class ElidedLabel(QLabel):
    """Single-line title that ends with an ellipsis instead of wrapping."""
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)


# Finished rows stay quiet; only states that need attention get a line.
TONES = {'failed': 'bad', 'needs_review': 'warn', 'missing': 'warn', 'changed': 'warn'}


STATUS_DOT = ('awaiting_range', 'awaiting_person', 'needs_review')
BUSY = ('downloading', 'analyzing', 'exporting')


class Equalizer(QWidget):
    """Three bouncing bars, Apple Music's now-playing mark; here: this job is running."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(14, 12)
        self.setAccessibleName('Running')
        self.phase = 0.
        self.timer = QTimer(self)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self._tick)

    def showEvent(self, event):
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()

    def _tick(self):
        self.phase += .35
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.ACCENT))
        for i in range(3):
            height = 3 + 9 * (.5 + .5 * math.sin(self.phase + i * 1.9))
            painter.drawRoundedRect(QRectF(i * 5.5, 12 - height, 3, height), 1, 1)


def status_mark(state):
    """Right-hand mark: nothing when done, a dot when it waits on you, bars while it runs."""
    if state in BUSY:
        return Equalizer()
    if state in STATUS_DOT:
        mark = QLabel()
        mark.setObjectName('dot')
        mark.setFixedSize(8, 8)
        return mark
    icon = {'failed': ('alert', theme.BAD), 'missing': ('unlink', theme.TEXT_3), 'changed': ('unlink', theme.TEXT_3)}.get(state)
    if icon is None:
        return None
    mark = QLabel()
    mark.setPixmap(theme.icon(*icon).pixmap(16, 16))
    return mark


class LibraryRow(QWidget):
    deleteRequested = Signal()

    def __init__(self, record, active_job=None):
        super().__init__()
        state = effective_state(record, active_job)
        self.dim = state in ('missing', 'changed')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(11)
        self.thumb = QLabel()
        self.thumb.setObjectName('thumb')
        self.thumb.setFixedSize(64, 36)
        layout.addWidget(self.thumb)
        details = QVBoxLayout()
        details.setSpacing(1)
        title = ElidedLabel(record['title'])
        title.setMinimumWidth(1)
        details.addWidget(title)
        created = datetime.fromtimestamp(record['created_at']).strftime('%m.%d %H:%M')
        self.meta = ElidedLabel(created if record['kind'] == 'file' else f"{KIND_LABELS[record['kind']]} · {created}")
        self.meta.setObjectName('meta')
        self.meta.setMinimumWidth(1)
        details.addWidget(self.meta)
        layout.addLayout(details, 1)
        self.status = status_mark(state)
        if self.status is not None:
            layout.addWidget(self.status, 0, Qt.AlignmentFlag.AlignCenter)
        # Shown on hover in place of the status mark; right-click and Delete still work.
        self.delete_button = QToolButton()
        self.delete_button.setObjectName('icon')
        self.delete_button.setIcon(theme.icon('trash'))
        self.delete_button.setIconSize(QSize(16, 16))
        self.delete_button.setToolTip('Delete record (Delete)')
        self.delete_button.setAccessibleName('Delete record')
        self.delete_button.clicked.connect(self.deleteRequested)
        self.delete_button.hide()
        layout.addWidget(self.delete_button)
        backend = 'GEM-X' if analysis_backend(record) == GEM_BACKEND else 'SAM'
        self.setToolTip('\n'.join(filter(None, [state_label(record, active_job), record['title'],
                                                 f"{backend} · {KIND_LABELS[record['kind']]} · {created}",
                                                 record.get('source') or record.get('url')])))
        cached = Path(record['job']) / 'thumbnail.jpg'
        if cached.is_file():
            self.set_thumbnail(QImage(str(cached)))

    def enterEvent(self, event):
        if not isinstance(self.status, Equalizer):  # a running job keeps its bars
            self.delete_button.show()
            if self.status is not None:
                self.status.hide()

    def leaveEvent(self, event):
        self.delete_button.hide()
        if self.status is not None:
            self.status.show()

    def set_thumbnail(self, image):
        """Cover-crop into a rounded 64×36 tile at 2x; a missing source shows grey and dim."""
        if image.isNull():
            return
        ratio = 2
        size = self.thumb.size() * ratio
        if self.dim:
            image = image.convertToFormat(QImage.Format.Format_Grayscale8)
        source = QPixmap.fromImage(image).scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                                 Qt.TransformationMode.SmoothTransformation)
        target = QPixmap(size)
        target.fill(Qt.GlobalColor.transparent)
        painter = QPainter(target)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(target.rect()), 6 * ratio, 6 * ratio)
        painter.setClipPath(path)
        painter.drawPixmap((size.width() - source.width()) // 2, (size.height() - source.height()) // 2, source)
        if self.dim:
            painter.fillRect(target.rect(), QColor(0, 0, 0, 110))
        painter.end()
        target.setDevicePixelRatio(ratio)
        self.thumb.setPixmap(target)
