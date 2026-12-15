"""Source video range picking and review using the existing video decoder."""
import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QPolygonF, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QSlider, QToolButton, QVBoxLayout, QWidget

from . import theme
from .preview import VideoPreview
from .stage_widgets import deck
from .video_range import check_span

SPEEDS = [(f'{value:g}×', value) for value in (.25, .5, 1., 2.)]
OVERLAYS = [('Overlay: box', 'box'), ('Overlay: mask', 'mask'), ('Overlay: off', 'none')]
MARGIN = 32  # timeline side margin matches the video card
FLAG_TAB = 14  # width of a range flag's swallowtail tab; its white stem stops just above the track


def stamp(seconds):
    if seconds < 0:
        return '-' + stamp(-seconds)
    return f'{int(seconds // 60):02d}:{seconds % 60:06.3f}'


def tool(icon_name, tip, callback):
    widget = QToolButton()
    widget.setObjectName('icon')
    widget.setIcon(theme.icon(icon_name))
    widget.setIconSize(QSize(16, 16))
    widget.setToolTip(tip)
    widget.setAccessibleName(tip.split(' (')[0])
    widget.clicked.connect(callback)
    return widget


def menu_button(tip, options, callback):
    """Quiet button that pops a short list; the owner sets its text."""
    widget = QToolButton()
    widget.setObjectName('quiet')
    widget.setToolTip(tip)
    widget.setAccessibleName(tip)
    widget.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    menu = QMenu(widget)
    for title, value in options:
        menu.addAction(title, lambda *_, value=value: callback(value))
    widget.setMenu(menu)
    return widget


def icon_button(icon_name, tip, callback, *, name=None, colour=theme.TEXT_2):
    """Round icon-only push button; the tooltip carries the words."""
    widget = QPushButton()
    widget.setObjectName('icon')
    widget.setIcon(theme.icon(icon_name, colour, 18))
    widget.setIconSize(QSize(18, 18))
    widget.setToolTip(tip)
    widget.setAccessibleName(name or tip.split(' (')[0])
    widget.clicked.connect(callback)
    return widget


def play_button(callback):
    """The big white play circle; owners swap its icon to pause with PLAY_INK."""
    widget = tool('play', 'Play', callback)
    widget.setObjectName('play')
    widget.setIcon(theme.icon('play', theme.PLAY_INK, 20))
    widget.setIconSize(QSize(20, 20))
    return widget


def time_row(label):
    """Under the timeline: the time on the left, a slot for a one-line caption on the right."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(MARGIN, 0, MARGIN, 0)
    layout.addWidget(label)
    layout.addStretch()
    return row, layout


def toggle(icon_name, tip, callback, *, checked=False):
    """Checkable icon button: grey when off, accent when on. Keeps QCheckBox's toggled/isChecked API."""
    widget = QToolButton()
    widget.setObjectName('icon')
    widget.setCheckable(True)
    widget.setChecked(checked)
    widget.setIcon(theme.toggle_icon(icon_name))
    widget.setIconSize(QSize(18, 18))
    widget.setToolTip(tip)
    widget.setAccessibleName(tip.split(':')[0])
    widget.toggled.connect(callback)
    return widget


def timecode(current, end, *notes):
    """'00:01.20 / 00:02.96' plus coloured (text, colour) notes."""
    return f'{current}<span style="color:{theme.TEXT_3}"> / {end}</span>' + ''.join(
        f'<span style="color:{colour}"> · {text}</span>' for text, colour in notes)


class RangeTimeline(QSlider):
    """One time-based seek control showing both selection and tracking gaps.

    The native slider value/range retain frame-accurate keyboard controls within
    the active interval. Mouse coordinates use source timestamps, including VFR.
    """
    intervalSelected = Signal(int)
    contextRequested = Signal(int)
    samePositionRequested = Signal(int)
    flagMoved = Signal(str, int)  # 'start' or 'end', the frame under the dragged flag
    TIP = 'Click or drag to find a frame. The pink part is what gets analyzed.'

    def __init__(self, parent=None, *, flags=False):
        super().__init__(Qt.Orientation.Horizontal, parent)
        # flags: draggable start/end bookmarks above the track (range picking); room for them on top.
        self.flags = flags
        self.track_y = 28 if flags else 14
        self.setFixedHeight(42 if flags else 28)
        self.setMouseTracking(flags)
        self.dragging = None  # (which flag, pointer-to-flag x offset) while a flag is held
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName('Video timeline')
        self.setToolTip(self.TIP)
        self.auto_start = False  # guided picker: an unset start follows the first visible person
        self.played = False  # result preview: fill the track up to the playhead
        self.times = np.empty(0)
        self.origin = 0.
        self.intervals = []
        self.selected = (0, 0)
        self.marked = (True, True)  # which ends the user set; unset flags are faint
        self.position = 0
        self.current = -1
        self.tracking = False

    def _end(self):
        return self.times[-1] + (self.times[-1] - self.times[-2] if len(self.times) > 1 else 1.)

    def x(self, index):
        if not len(self.times):
            return float(MARGIN)
        end = self._end()
        time = end if index >= len(self.times) else self.times[max(0, index)]
        return MARGIN + (self.width() - 2 * MARGIN) * float((time - self.times[0]) / (end - self.times[0]))

    def index_at(self, x):
        end = self._end()
        ratio = np.clip((x - MARGIN) / max(1, self.width() - 2 * MARGIN), 0, 1)
        time = self.times[0] + ratio * (end - self.times[0])
        hi = min(int(np.searchsorted(self.times, time)), len(self.times) - 1)
        lo = max(0, hi - 1)
        return lo if abs(self.times[lo] - time) < abs(self.times[hi] - time) else hi

    def paintEvent(self, event):
        if not len(self.times):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)

        def bar(x0, x1, colour, height=4.):
            width = max(2., x1 - x0)
            painter.setBrush(colour)
            painter.drawRoundedRect(QRectF(x0, self.track_y - height / 2, width, height), min(width, height) / 2, min(width, height) / 2)

        left, right = self.x(0), self.x(len(self.times))
        # Tracking review: everything outside an analysable interval is a problem area.
        bar(left, right, theme.color(theme.WARN, 150) if self.tracking else QColor(255, 255, 255, 41))
        for i, (first, last) in enumerate(self.intervals):
            if self.tracking:
                bar(self.x(first), self.x(last), QColor(theme.STAGE))  # hide the warning under analysable parts
            bar(self.x(first), self.x(last), QColor(255, 255, 255, 90 if i == self.current else 41))
        if self.played:
            bar(left, self.x(self.position), QColor(255, 255, 255, 184))
        first, last = self.selected
        if last > first:
            # Faint until the user marks an end, so an untouched timeline doesn't look already chosen.
            bar(self.x(first), self.x(last), theme.color(theme.RANGE, 255 if any(self.marked) else 80), 6)
            if self.flags:
                for x, side, on in ((self.x(first), 1, self.marked[0]), (self.x(last), -1, self.marked[1])):
                    # White stem and outline keep the flag apart from the pink range bar.
                    edge = QColor(255, 255, 255, 235 if on else 120)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(edge)
                    painter.drawRect(QRectF(x - .75, 2, 1.5, self.track_y - 7))
                    painter.setPen(QPen(edge, 1.5))
                    painter.setBrush(theme.color(theme.RANGE, 255 if on else 90))
                    tip = x + side * FLAG_TAB
                    painter.drawPolygon(QPolygonF([QPointF(x, 2), QPointF(tip, 2), QPointF(tip - side * 4, 9),
                                                   QPointF(tip, 16), QPointF(x, 16)]))
                painter.setPen(Qt.PenStyle.NoPen)
        knob = QPointF(self.x(self.position), self.track_y)
        painter.setBrush(QColor(0, 0, 0, 110))
        painter.drawEllipse(knob + QPointF(0, 1), 7, 7)
        painter.setBrush(QColor(theme.TEXT))
        painter.drawEllipse(knob, 6, 6)
        if self.hasFocus():
            painter.setPen(QPen(QColor(theme.ACCENT), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(knob, 8.5, 8.5)

    def _seek_at(self, x):
        if not len(self.times):
            return
        index = self.index_at(x)
        if self.tracking:
            interval = next((i for i,(first,last) in enumerate(self.intervals) if first <= index < last), None)
            if interval is None:
                # Inspect a missing observation without changing valid endpoints.
                self.position = index
                self.contextRequested.emit(index)
                self.update()
                return
            if interval != self.current:
                self.intervalSelected.emit(interval)
        self.position = index
        previous = self.value()
        self.setValue(index)
        if previous == index:
            self.samePositionRequested.emit(index)
        self.update()

    def _flag_at(self, x, y):
        """('start' | 'end', flag x) whose tab or upper stem is under the pointer, else None."""
        first, last = self.selected
        if not self.flags or last <= first or y > self.track_y - 5:
            return None
        hits = [(abs(x - (fx + side * FLAG_TAB / 2)), which, fx)
                for which, fx, side in (('start', self.x(first), 1), ('end', self.x(last), -1))
                if fx - 4 - (side < 0) * FLAG_TAB <= x <= fx + 4 + (side > 0) * FLAG_TAB]
        return min(hits)[1:] if hits else None

    def _drag_flag(self, x):
        which, offset = self.dragging
        self.flagMoved.emit(which, self.index_at(x + offset))

    def mousePressEvent(self, event):
        flag = self._flag_at(event.position().x(), event.position().y()) if event.button() == Qt.MouseButton.LeftButton else None
        if flag:
            self.dragging = (flag[0], flag[1] - event.position().x())
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            event.accept()
        elif event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.setSliderDown(True)
            self._seek_at(event.position().x())
            event.accept()

    def mouseMoveEvent(self, event):
        if self.dragging:
            self._drag_flag(event.position().x())
            event.accept()
            return
        if self.flags and not self.isSliderDown():
            flag = self._flag_at(event.position().x(), event.position().y())
            self.setCursor(Qt.CursorShape.SizeHorCursor if flag else Qt.CursorShape.ArrowCursor)
            start = 'Start flag. Drag it to where the motion begins (I sets it at the playhead).'
            if flag and flag[0] == 'start' and not self.marked[0] and self.auto_start:
                start = 'Start flag, not set: analysis begins where the person first appears. Drag it to choose.'
            end = 'End flag. Drag it to where the motion ends (O sets it at the playhead).'
            self.setToolTip({'start': start, 'end': end}.get(flag and flag[0], self.TIP))
        if self.isSliderDown():
            self._seek_at(event.position().x())
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.dragging:
            self._drag_flag(event.position().x())
            self.dragging = None
            event.accept()
        elif event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self._seek_at(event.position().x())
            self.setSliderDown(False)
            event.accept()


class RangePlayer(QWidget):
    """Video + transport row + timeline. Callers may add widgets to `extras`."""
    selectionChanged = Signal()
    positionChanged = Signal(int)
    failed = Signal(str)

    def __init__(self, parent=None, *, guided=False):
        super().__init__(parent)
        self.times = np.empty(0)
        self.indices = np.empty(0, dtype=int)
        self.states = None
        self.video_start = 0.
        self.base = (0, 0)
        self.selection = (0, 0)
        self.start_explicit = self.end_explicit = False
        # guided: the source-range picker. It walks the user through start, then end, and
        # an unmarked start follows the first visible person (see `automatic`).
        self.guided = guided
        self._loading = False
        self.error = ''
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.preview = VideoPreview()
        self.preview.setMinimumSize(420, 220)
        self.preview.frameChanged.connect(self._displayed)
        self.preview.failed.connect(self._preview_failed)
        layout.addWidget(self.preview, 1)
        self.slider = RangeTimeline(flags=True)
        self.slider.auto_start = guided
        self.overview = self.slider  # Same widget, preserving interval-selection API.
        self.slider.flagMoved.connect(self.move_flag)
        self.slider.sliderPressed.connect(self.preview.pause)
        self.slider.valueChanged.connect(self._seek)
        self.slider.samePositionRequested.connect(self._seek)
        self.slider.contextRequested.connect(lambda index: self.seek(index, context=True))
        layout.addWidget(self.slider)
        self.playback_label = QLabel('Loading video…')
        self.playback_label.setObjectName('num')
        times, self.badge = time_row(self.playback_label)
        layout.addWidget(times)
        self.play = play_button(self.preview.toggle)
        self.preview.playingChanged.connect(
            lambda running: self.play.setIcon(theme.icon('pause' if running else 'play', theme.PLAY_INK, 20)))
        self.speed = menu_button('Playback speed', SPEEDS, self.set_speed)
        self.speed.setObjectName('speed')
        self.speed.setText('1×')
        self.overlay = menu_button(OVERLAYS[0][0], OVERLAYS, self._overlay_changed)
        self.overlay.setObjectName('icon')
        self.overlay.setIcon(theme.icon('overlay', theme.TEXT_2, 18))
        self.overlay.setIconSize(QSize(18, 18))
        self.overlay.setAccessibleName('Tracking overlay')
        self.reset_button = icon_button('reset', 'Clear both marks and use the whole range', self.reset_selection,
                                        name='Clear marks')
        self.deck = deck([self.reset_button, self.overlay],
                         [self.speed, tool('prev', 'Previous frame (←)', lambda: self.preview.step(-1)), self.play,
                          tool('next', 'Next frame (→)', lambda: self.preview.step(1))])
        self.extras, _, self.actions = self.deck.zones
        layout.addWidget(self.deck)
        for key, slot in (('I', self.mark_start), ('O', self.mark_end)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
        self.setEnabled(False)

    def set_speed(self, value):
        self.preview.set_speed(value)
        self.speed.setText(f'{value:g}×')
        if len(self.times):
            self._displayed(self.preview.index)

    def load(self, video, times, info, *, indices=None, boxes=None, states=None, masks=None):
        self._loading = True
        self.error = ''
        self.times = np.asarray(times, dtype=np.float64)
        self.indices = np.arange(len(times)) if indices is None else np.asarray(indices)
        self.states = states
        self.video_start = float(info.get('video_start_time', self.times[0]))
        self.start_explicit = self.end_explicit = False
        self.overview.times = self.times
        self.overview.origin = self.video_start
        self.overview.intervals = []
        self.overview.current = -1
        self.overview.tracking = states is not None
        self.overlay.setVisible(states is not None)
        self.preview.load_source(video, times, info, source_indices=self.indices, boxes=boxes, states=states, masks=masks)
        self.set_interval(0, len(times))
        self._loading = False
        self.setEnabled(True)
        self._selection_changed()

    def set_interval(self, first, end, *, selection=None, position=None):
        self.base = (int(first), int(end))
        if selection is None:
            self.start_explicit = self.end_explicit = False
        self.selection = self.base if selection is None else tuple(map(int, selection))
        if not (first <= self.selection[0] < end and first < self.selection[1] <= end):
            self.selection = self.base
        self.slider.blockSignals(True)
        self.slider.setRange(first, end - 1)
        self.slider.setValue(first if position is None else max(first, min(end - 1, position)))
        self.slider.blockSignals(False)
        self.preview.set_bounds(first, end, position=position)
        self._selection_changed()

    def seek(self, index, *, context=False):
        self.preview.pause()
        self.preview.seek(index, context=context)

    def _seek(self, index):
        self.seek(index)

    def _overlay_changed(self, value):
        self.overlay.setToolTip(next(title for title, item in OVERLAYS if item == value))
        self.preview.tracking_style = value
        self.preview.update()

    def _preview_failed(self, message):
        self.error = message
        self.setEnabled(False)
        self.failed.emit(message)

    def _mark_enabled(self):
        i = self.preview.index
        return not self.preview.image.isNull() and self.preview.requested == i and self.base[0] <= i < self.base[1]

    def _displayed(self, index):
        if not self.slider.isSliderDown() and self.base[0] <= index < self.base[1]:
            self.slider.blockSignals(True)
            self.slider.setValue(index)
            self.slider.blockSignals(False)
        self._show_position(index)
        self.overview.position = index
        self.overview.update()
        self.positionChanged.emit(index)

    def _show_position(self, index):
        if not 0 <= index < len(self.times):
            return
        notes = []
        if self.start_explicit and index == self.selection[0]:
            notes.append(('Start', theme.RANGE))
        elif self.start_explicit and index < self.selection[0]:
            notes.append(('before the start', theme.TEXT_3))
        if self.end_explicit and index == self.selection[1] - 1:
            notes.append(('End', theme.RANGE))
        if self.states is not None and str(self.states[index]) != 'observed':
            notes.append(({'missing': 'Person lost', 'uncertain': 'Tracking unsure'}.get(str(self.states[index]), 'Check'), theme.WARN))
        if not self.base[0] <= index < self.base[1]:
            notes.append(('Outside the selected range', theme.WARN))
        current = stamp(self.times[index] - self.video_start)[:-1]
        end = stamp(self.times[-1] - self.video_start)[:-1]
        self.playback_label.setText(timecode(current, end, *notes))
        self.playback_label.setToolTip(f'Frame {int(self.indices[index]) + 1} · '
                                       f'{stamp(self.times[index] - self.times[self.base[0]])} into the range')

    @property
    def automatic(self):
        """ponytail: no checkbox. An unmarked start follows the first visible person."""
        return self.guided and not self.start_explicit

    def step(self):
        """The mark the user should set next: 'start', then 'end'; '' once both are set."""
        return 'start' if not self.start_explicit else 'end' if not self.end_explicit else ''

    def mark_start(self):
        if self._mark_enabled():
            index = self.preview.index
            if self.end_explicit and index >= self.selection[1] - 1:
                # A start past the end drops that end, so the end step comes back.
                self.selection, self.end_explicit = (index, self.base[1]), False
            else:
                self.selection = (index, self.selection[1])
            self.start_explicit = True
            self._selection_changed()

    def mark_end(self):
        if self._mark_enabled() and self.preview.index > self.selection[0]:
            self.selection = (self.selection[0], self.preview.index + 1)
            self.end_explicit = True
            self._selection_changed()

    def move_flag(self, which, index):
        """A dragged flag: keep two frames between start and end, stay in the base, show the frame."""
        first, end = self.selection
        if which == 'start':
            first = max(self.base[0], min(index, end - 2))
            self.start_explicit = True
        else:
            end = min(self.base[1], max(index, first + 2))
            self.end_explicit = True
        self.selection = (first, end)
        self._selection_changed()
        self.seek(first if which == 'start' else end - 1)

    def reset_selection(self):
        self.selection = self.base
        self.start_explicit = self.end_explicit = False
        self._selection_changed()

    def validation_error(self):
        if self.error:
            return self.error
        try:
            check_span(self.times, *self.selection)
            if not self.base[0] <= self.selection[0] < self.selection[1] <= self.base[1]:
                raise ValueError('Pick one trackable range, then set the start and end inside it.')
        except ValueError as error:
            return str(error)
        return ''

    def summary(self):
        """'00:03.20 – 00:38.90 · 35.7 s' for the action bar."""
        first, last = self.selection
        start = stamp(self.times[first] - self.video_start)[:-1]
        end = stamp(self.times[last - 1] - self.video_start)[:-1]
        return f'{start} – {end} · {self.times[last - 1] - self.times[first]:.1f} s'

    def _selection_changed(self):
        if not len(self.times):
            return
        self.overview.selected = self.selection
        self.preview.play_span = self.selection  # play runs between the flags
        self.overview.marked = (self.start_explicit, self.end_explicit)
        self.overview.update()
        self.reset_button.setEnabled(self.start_explicit or self.end_explicit)
        self._show_position(self.preview.index)
        if not self._loading:
            self.selectionChanged.emit()

    def draft(self):
        return dict(selection=list(self.selection), position=self.preview.index,
                    start_explicit=self.start_explicit, end_explicit=self.end_explicit)

    def restore(self, draft):
        selection = draft.get('selection', list(self.base))
        position = draft.get('position', self.base[0])
        if not (isinstance(selection, list) and len(selection) == 2 and all(type(x) is int for x in selection)):
            selection = list(self.base)
        if type(position) is not int:
            position = self.base[0]
        self._loading = True
        # Older drafts stored `automatic`; a manual start there was a marked start.
        self.start_explicit = bool(draft.get('start_explicit', draft.get('automatic') is False and self.guided))
        self.end_explicit = bool(draft.get('end_explicit', False))
        self.set_interval(*self.base, selection=selection, position=position)
        self._loading = False
        self._selection_changed()

    def clear(self):
        self.preview.clear()
        self.times = np.empty(0)
        self.indices = np.empty(0, dtype=int)
        self.states = None
        self.error = ''
        self.base = self.selection = (0, 0)
        self.overview.times = np.empty(0)
        self.overview.update()
        self.setEnabled(False)
