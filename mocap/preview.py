"""Timestamp-aligned, bounded-memory video playback for the desktop app."""
from pathlib import Path
import threading

import av
import numpy as np
from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import theme

# SAM MHR70 body indices; fingers are deliberately omitted from the body preview.
BODY_LINKS = (
    (0, 69), (69, 5), (69, 6), (5, 6), (5, 7), (7, 62), (6, 8), (8, 41),
    (5, 9), (6, 10), (9, 10), (9, 11), (11, 13), (10, 12), (12, 14),
    (13, 15), (13, 17), (15, 17), (14, 18), (14, 20), (18, 20),
)
BODY_POINTS = sorted({index for pair in BODY_LINKS for index in pair})
SOMA_LINKS = ((0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (6, 7),
              (3, 11), (11, 12), (12, 13), (13, 14), (3, 39), (39, 40), (40, 41), (41, 42),
              (0, 67), (67, 68), (68, 69), (69, 70), (70, 71),
              (0, 72), (72, 73), (73, 74), (74, 75), (75, 76))
# Body sides, so a left/right swap is visible at a glance (SOMA index = rig joint - 1).
SIDES = {
    'soma': ({11, 12, 13, 14, 67, 68, 69, 70, 71}, {39, 40, 41, 42, 72, 73, 74, 75, 76}),
    'body': ({5, 7, 62, 9, 11, 13, 15, 17}, {6, 8, 41, 10, 12, 14, 18, 20}),
}


def side_color(a, b, sides):
    left, right = sides
    found = {('left' if i in left else 'right' if i in right else None) for i in (a, b)} - {None}
    return theme.LEFT if found == {'left'} else theme.RIGHT if found == {'right'} else theme.TEXT


class FrameDecoder(QThread):
    """Decode off the UI thread; coalesce seeks instead of queuing full videos."""
    decoded = Signal(int, QImage, QImage)
    failed = Signal(str)

    def __init__(self, video, timestamps, source_start, parent=None, *, masks=None, source_indices=None):
        super().__init__(parent)
        self.video = str(video)
        self.timestamps = timestamps
        self.source_start = source_start
        self.condition = threading.Condition()
        self.pending = None
        self.stopping = False
        self.masks = Path(masks) if masks else None
        self.source_indices = source_indices

    def read_mask(self, index):
        if self.masks is None or self.source_indices is None:
            return QImage()
        mask = QImage(str(self.masks / f'{int(self.source_indices[index]):08d}.png'))
        if mask.isNull():
            return mask
        mask = mask.convertToFormat(QImage.Format.Format_Grayscale8)
        values = np.frombuffer(mask.constBits(), np.uint8).reshape(mask.height(), mask.bytesPerLine())[:, :mask.width()]
        rgba = np.zeros((mask.height(), mask.width(), 4), np.uint8)
        rgba[:, :, :3] = (232, 230, 225)
        rgba[:, :, 3] = (values > 0) * 85
        return QImage(rgba.data, mask.width(), mask.height(), rgba.strides[0], QImage.Format.Format_RGBA8888).copy()

    def request(self, index):
        with self.condition:
            self.pending = index
            self.condition.notify()

    def stop(self):
        with self.condition:
            self.stopping = True
            self.condition.notify()
        self.wait()

    def run(self):
        try:
            with av.open(self.video) as container:
                stream = container.streams.video[0]
                stream.thread_type = 'AUTO'
                decoder = iter(container.decode(stream))
                previous_index = -1
                previous_image = None
                previous_mask = QImage()
                previous_target = None
                while True:
                    with self.condition:
                        while self.pending is None and not self.stopping:
                            self.condition.wait()
                        if self.stopping:
                            return
                        index, self.pending = self.pending, None
                    if index == previous_index and previous_image is not None:
                        self.decoded.emit(index, previous_image, previous_mask)
                        continue
                    target = self.source_start + float(self.timestamps[index])
                    if previous_image is not None and previous_target is not None and abs(target - previous_target) < 1e-6:
                        previous_index = index
                        self.decoded.emit(index, previous_image, self.read_mask(index))
                        continue
                    if index <= previous_index or index > previous_index + 30:
                        container.seek(int(target / stream.time_base), stream=stream,
                                       backward=True, any_frame=False)
                        decoder = iter(container.decode(stream))
                    chosen = None
                    for frame in decoder:
                        if self.stopping:
                            return
                        if frame.time is None or float(frame.time) >= target - 1e-5:
                            chosen = frame
                            break
                    if chosen is None:
                        raise ValueError("Can't read the video frame at this point. Analyze the video again.")
                    # Display images are capped; keypoints are scaled from source dimensions.
                    scale = min(1.0, 1280 / max(chosen.width, chosen.height))
                    rgb = np.ascontiguousarray(chosen.reformat(
                        width=max(1, round(chosen.width * scale)),
                        height=max(1, round(chosen.height * scale)), format='rgb24').to_ndarray())
                    image = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0],
                                   QImage.Format.Format_RGB888).copy()
                    mask = self.read_mask(index)
                    previous_index, previous_image = index, image
                    previous_mask = mask
                    previous_target = target
                    with self.condition:
                        obsolete = self.pending is not None and self.pending != index
                    if not obsolete:
                        self.decoded.emit(index, image, mask)
        except Exception as error:
            if not self.stopping:
                self.failed.emit(str(error))


class VideoPreview(QWidget):
    frameChanged = Signal(int)
    playingChanged = Signal(bool)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(480, 280)
        self.decoder = None
        self._generation = 0
        self._decoded_slot = self._failed_slot = None
        self.image = QImage()
        self.points = np.empty((0, 70, 2))
        self.timestamps = np.empty(0)
        self.source_size = (1, 1)
        self.joints = {}
        self.index = 0
        self.requested = -1
        self.show_skeleton = True
        self.links = BODY_LINKS
        self.body_points = BODY_POINTS
        self.sides = SIDES['body']
        self.playing = False
        self.bounds = (0, 0)
        self.play_span = None  # (start, end) that play stays inside; seeking still covers `bounds`
        self.tracking_boxes = None
        self.tracking_states = None
        self.tracking_style = 'box'
        self.mask = QImage()
        self.speed = 1.0
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(12)
        self.timer.timeout.connect(self._tick)

    def load(self, video, raw, metadata):
        self.clear()
        with np.load(raw, allow_pickle=False) as data:
            self.points = data['pred_keypoints_2d'].copy()
            self.timestamps = data['timestamps'].copy()
            video_times = data['video_timestamps'].copy() if 'video_timestamps' in data else self.timestamps
            self.fps = float(data['fps'])
            # 3D joints per export space; results made before the 3D preview have none.
            self.joints = {space: data[key].astype(np.float64) for space in ('global', 'camera')
                           if (key := 'joints_' + space) in data.files
                           and data[key].shape == (len(self.timestamps), 77, 3) and np.isfinite(data[key]).all()}
        soma = metadata.get('keypoint_format') == 'soma77'
        self.links = SOMA_LINKS if soma else BODY_LINKS
        self.sides = SIDES['soma' if soma else 'body']
        self.body_points = sorted({index for pair in self.links for index in pair})
        if (len(self.timestamps) < 2 or self.points.shape != (len(self.timestamps), 77 if soma else 70, 2)
                or not np.isfinite(self.timestamps).all() or np.any(np.diff(self.timestamps) <= 0)
                or video_times.shape != self.timestamps.shape or not np.isfinite(video_times).all()
                or np.any(np.diff(video_times) < 0)
                or not np.isfinite(self.fps) or self.fps <= 0):
            raise ValueError('The frame data in the analysis result is invalid.')
        self.source_size = (metadata['width'], metadata['height'])
        self.bounds = (0, len(self.timestamps))
        self.decoder = FrameDecoder(video, video_times, metadata.get('source_start_time', 0), self)
        self._connect_decoder()
        self.seek(0)

    def load_source(self, video, times, metadata, *, source_indices=None, boxes=None, states=None, masks=None):
        """Preview original frames without any GEM outputs or inference."""
        self.clear()
        times = np.asarray(times, dtype=np.float64)
        if not len(times) or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
            raise ValueError('The source video timing data is invalid.')
        self.timestamps = times - times[0]
        self.fps = float(metadata.get('source_fps', metadata.get('fps', 30.)))
        self.source_size = (metadata['width'], metadata['height'])
        self.bounds = (0, len(times))
        self.tracking_boxes, self.tracking_states = boxes, states
        self.decoder = FrameDecoder(video, times, 0., self, masks=masks, source_indices=source_indices)
        self._connect_decoder()
        self.seek(0)

    def _connect_decoder(self):
        generation = self._generation
        self._decoded_slot = lambda i, image, mask: self._display(i, image, mask) if generation == self._generation else None
        self._failed_slot = lambda message: self._error(message) if generation == self._generation else None
        self.decoder.decoded.connect(self._decoded_slot)
        self.decoder.failed.connect(self._failed_slot)
        self.decoder.start()

    def set_bounds(self, start, end, *, position=None):
        if not 0 <= start < end <= len(self.timestamps):
            raise ValueError('The preview range is invalid.')
        self.pause()
        self.bounds = (int(start), int(end))
        self.seek(start if position is None else position)

    def clear(self):
        self.pause()
        self._generation += 1
        if self.decoder is not None:
            self.decoder.decoded.disconnect(self._decoded_slot)
            self.decoder.failed.disconnect(self._failed_slot)
            self.decoder.stop()
            self.decoder.deleteLater()
            self.decoder = None
        self.image = QImage()
        self.mask = QImage()
        self.tracking_boxes = self.tracking_states = None
        self.bounds = (0, 0)
        self.play_span = None
        self.points = np.empty((0, 70, 2))
        self.timestamps = np.empty(0)
        self.joints = {}
        self.index, self.requested = 0, -1
        self.update()

    def seek(self, index, *, context=False):
        if self.decoder is None:
            return
        low, high = (0, len(self.timestamps)) if context else self.bounds
        index = int(np.clip(index, low, high - 1))
        if index != self.requested:
            self.requested = index
            self.decoder.request(index)

    def step(self, delta):
        self.pause()
        self.seek(max(self.requested, 0) + delta)

    def _play_range(self):
        low, high = self.bounds
        if self.play_span is not None:
            low, high = max(low, self.play_span[0]), min(high, self.play_span[1])
        return (low, high) if low < high else self.bounds

    def toggle(self):
        if self.playing:
            self.pause()
        elif len(self.timestamps):
            low, high = self._play_range()
            start = self.requested
            if not low <= start < high - 1:  # outside the span or on its last frame: play it from the start
                start = low
                self.seek(low)
            self.anchor = float(self.timestamps[start])
            self.clock.start()
            self.playing = True
            self.timer.start()
            self.playingChanged.emit(True)

    def pause(self):
        self.timer.stop()
        self.playing = False
        self.playingChanged.emit(False)

    def set_speed(self, speed):
        was_playing = self.playing
        self.pause()
        self.speed = speed
        if was_playing:
            self.toggle()

    def _tick(self):
        current = self.anchor + self.clock.elapsed() / 1000 * self.speed
        high = self._play_range()[1]
        self.seek(min(np.searchsorted(self.timestamps, current, side='right') - 1, high - 1))
        if current >= self.timestamps[high - 1]:
            self.pause()

    def _display(self, index, image, mask=QImage()):
        if index != self.requested:
            return
        self.index, self.image, self.mask = index, image, mask
        self.frameChanged.emit(index)
        self.update()

    def _error(self, message):
        self.pause()
        self.failed.emit(message)

    def area(self):
        """Where the frame sits: centred inside the card margins."""
        if self.image.isNull():
            return QRectF()
        return theme.fit(self.rect(), self.image.width(), self.image.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.image.isNull():
            painter.setPen(QColor(theme.TEXT_3))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Loading video…')
            return
        area = self.area()
        theme.card(painter, area)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(area, self.image)
        if self.tracking_boxes is not None and self.tracking_style != 'none':
            state = str(self.tracking_states[self.index])
            box = self.tracking_boxes[self.index]
            if state != 'missing' and np.isfinite(box).all():
                painter.save()
                painter.setClipRect(area, Qt.ClipOperation.IntersectClip)
                if self.tracking_style == 'mask' and not self.mask.isNull():
                    painter.drawImage(area, self.mask)
                sx, sy = area.width() / self.source_size[0], area.height() / self.source_size[1]
                painter.setPen(QPen(QColor(theme.TEXT if state == 'observed' else theme.WARN), 2))
                painter.drawRect(QRectF(area.left() + float(box[0]) * sx, area.top() + float(box[1]) * sy,
                    float(box[2] - box[0]) * sx, float(box[3] - box[1]) * sy))
                painter.restore()
        if not self.show_skeleton or not len(self.points):
            return
        painter.setClipRect(area, Qt.ClipOperation.IntersectClip)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        points = self.points[self.index]
        sx, sy = area.width() / self.source_size[0], area.height() / self.source_size[1]

        def point(i):
            return QPointF(area.left() + float(points[i, 0]) * sx,
                           area.top() + float(points[i, 1]) * sy)

        for a, b in self.links:
            if not np.isfinite(points[[a, b]]).all():
                continue
            painter.setPen(QPen(QColor(0, 0, 0, 170), 5))
            painter.drawLine(point(a), point(b))
            painter.setPen(QPen(QColor(side_color(a, b, self.sides)), 2.5))
            painter.drawLine(point(a), point(b))
        painter.setBrush(QColor(theme.VIEW))
        left, right = self.sides
        for i in self.body_points:
            if np.isfinite(points[i]).all():
                painter.setPen(QPen(QColor(theme.LEFT if i in left else theme.RIGHT if i in right else theme.TEXT), 1.5))
                painter.drawEllipse(point(i), 3.5, 3.5)
