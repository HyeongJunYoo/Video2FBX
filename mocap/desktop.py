"""Native Python application: MP4/URL -> completed pose preview -> animation FBX."""
import codecs
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import uuid
import numpy as np

from PySide6.QtCore import QLockFile, QProcess, QProcessEnvironment, QSize, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton, QSplitter, QStackedWidget,
    QToolButton, QVBoxLayout, QWidget,
)

from . import theme
from .app_worker import EVENT_PREFIX, ROOT
from .job_lock import job_lock, JobBusyError
from .ui_messages import error_summary
from .preview import VideoPreview
from .motion_view import MotionView
from .download import validate_url
from .history import (HistoryStore, KIND_LABELS, effective_state, has_analysis, read_json,
                      read_record, source_problem, state_label, validate_source,
                      GEM_BACKEND, GEM_ANALYSIS_STAGES, GEM_POSTPROCESS_STAGES, PERSON_STAGES, EXPORT_STAGES, analysis_backend, preview_file)
from . import postprocess_cache
from .export_dialog import ExportDialog, SPACES, SPACE_ICONS
from .library_widgets import ElidedLabel, LibraryRow, ThumbnailLoader, TONES
from .person_widgets import PersonCanvas, PersonChips
from .stage_widgets import Floating, ProgressRing, Stage, deck
from .person_tracking import select_candidate, validate_target, valid_intervals
from .range_widgets import (RangePlayer, RangeTimeline, SPEEDS, icon_button, menu_button, play_button, time_row,
                            timecode, toggle, tool)
from .video_range import load_timeline, save_range
from .progress_estimate import TimingHistory, StageEstimate, software_profile, pretty_duration

WORKER_PYTHON = Path(sys.executable).with_name('python.exe') if sys.platform == 'win32' else Path(sys.executable)
JOBS_ROOT = Path(os.environ.get('MOCAP_DATA_DIR', str(ROOT / 'output'))) / 'desktop'
GEM_PYTHON = ROOT / '.deps/gem-python/Scripts/python.exe'
# Tracking and GEM run in separate processes but share one CUDA installation.
TRACKING_PYTHON = GEM_PYTHON
MUTATING_STAGES = ('download', 'video_index') + PERSON_STAGES + GEM_ANALYSIS_STAGES + GEM_POSTPROCESS_STAGES + EXPORT_STAGES
GEM_STAGE_LABELS = {'gem_detect': 'Finding the person', 'gem_rig': 'Preparing the animation file', 'gem_postprocess': 'Applying GEM-X refinement'}
# Everything after the person is picked, drawn as one progress ring.
CHAIN = [('person_track', 'Tracking the person'), ('gem_vitpose', 'Finding joints'), ('gem_features', 'Extracting motion features'),
         ('gem_infer', 'Computing 3D motion'), ('gem_preview', 'Preparing the result'), ('gem_postprocess', 'GEM-X refinement')]
CHAIN_STAGES = [stage for stage, _ in CHAIN]
STEPS = ('Range', 'Person', 'Analyze', 'Save')
STEP_ICONS = ('range', 'person', 'spark', 'export')


def label(text, name=None):
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(True)
    return widget


def button(text, callback, primary=False):
    widget = QPushButton(text)
    widget.clicked.connect(callback)
    if primary:
        widget.setObjectName('primary')
    return widget


def sub(text=''):
    """One-line secondary text that elides instead of widening the window."""
    widget = ElidedLabel(text)
    widget.setObjectName('sub')
    widget.setMinimumWidth(1)
    return widget


def timestamp(seconds):
    return f'{int(seconds // 60):02d}:{seconds % 60:05.2f}'


class PageStack(QStackedWidget):
    """Hidden editor controls must not force the visible page to stay tall."""
    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        if self.currentWidget() is not None:
            hint.setHeight(self.currentWidget().minimumSizeHint().height())
        return hint


class DropArea(QFrame):
    selected = Signal(str)
    urlSelected = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName('drop')
        self.setAcceptDrops(True)
        self.setToolTip('Works best with a still camera and the whole body in view.')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 40, 40, 40)
        layout.setSpacing(0)
        layout.addStretch()
        self.tile = QLabel()
        self.tile.setObjectName('tile')
        self.tile.setFixedSize(88, 88)
        self.tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.tile.setPixmap(theme.icon('import', theme.TEXT_2, 38).pixmap(38, 38))
        layout.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(18)
        heading = label('Drop an MP4 video here', 'heading')
        heading.setWordWrap(False)
        layout.addWidget(heading, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(16)
        choose = button('Open file', self.choose, True)
        choose.setIcon(theme.icon('folder', theme.ON_ACCENT))
        layout.addWidget(choose, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(22)
        self.url_input = QLineEdit()
        self.url_input.setObjectName('url')
        self.url_input.setPlaceholderText('YouTube or MP4 link')
        self.url_input.setMaxLength(16384)
        self.url_input.setFixedSize(380, 40)
        self.url_input.addAction(theme.icon('link', theme.TEXT_3), QLineEdit.ActionPosition.LeadingPosition)
        self.url_input.setTextMargins(0, 0, 34, 0)
        self.url_input.returnPressed.connect(self.submit_url)
        # The send button lives inside the fixed-size field, so a fixed spot keeps it centred.
        self.url_button = QPushButton(self.url_input)
        self.url_button.setObjectName('send')
        self.url_button.setIcon(theme.icon('up', theme.ON_ACCENT))
        self.url_button.setToolTip('Load (Enter)')
        self.url_button.setAccessibleName('Load')
        self.url_button.setFixedSize(30, 30)
        self.url_button.move(380 - 30 - 5, 5)
        self.url_button.clicked.connect(self.submit_url)
        self.url_button.setEnabled(False)
        self.url_input.textChanged.connect(lambda value: self.url_button.setEnabled(bool(value.strip())))
        layout.addWidget(self.url_input, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()

    def submit_url(self):
        if self.url_input.text().strip():
            self.urlSelected.emit(self.url_input.text())

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Choose a video to analyze', str(ROOT / 'samples'),
                                             'MP4 video (*.mp4)')
        if path:
            self.selected.emit(path)

    @staticmethod
    def dropped_path(event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            path = Path(urls[0].toLocalFile())
            if path.is_file() and path.suffix.lower() == '.mp4':
                return str(path)
        return None

    def dragEnterEvent(self, event):
        if self.dropped_path(event) or self.dropped_url(event):
            event.acceptProposedAction()
            theme.mark(self.tile, active=True)

    def dragLeaveEvent(self, event):
        theme.mark(self.tile, active=False)

    @staticmethod
    def dropped_url(event):
        urls = event.mimeData().urls()
        candidate = urls[0].toString() if len(urls) == 1 and not urls[0].isLocalFile() else ''
        if not urls and event.mimeData().hasText():
            candidate = event.mimeData().text().strip()
        if candidate:
            try:
                validate_url(candidate)
                return candidate
            except ValueError:
                pass
        return None

    def dropEvent(self, event):
        theme.mark(self.tile, active=False)
        path = self.dropped_path(event)
        if path:
            event.acceptProposedAction()
            self.selected.emit(path)
        elif url := self.dropped_url(event):
            event.acceptProposedAction()
            self.url_input.setText(url)
            self.submit_url()


class MocapWindow(QMainWindow):
    def __init__(self, jobs_root=None, restore_selection=True):
        super().__init__()
        self._set_title('')
        self.resize(1260, 860)
        self.setMinimumSize(900, 640)
        self.process = None
        self.job = None
        self.source = None
        self.destination = None
        self.download_name = None
        self.stopper = None
        self.run_id = None
        self._worker_started = False
        self._worker_busy = False
        self._finalizing = False
        self._pending_finish = None
        self.ready = False
        self.preview_postprocess = False
        self._postprocess_index = 0
        self._postprocess_prior = False
        self.analysis_start_seconds = 0.
        self.cancelled = False
        self.stage = None
        self.log = None
        self.error_message = ''
        self.error_details = ''
        self.buffer = ''
        self.completed_event = False
        self._review_loading = False
        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(250)
        self._draft_timer.timeout.connect(self._save_drafts)
        self.history = HistoryStore(jobs_root or JOBS_ROOT)
        self.timing_history = TimingHistory(self.history.root / 'timing-history.json', software_profile(ROOT))
        self.timing = StageEstimate(self.timing_history)
        self._elapsed_base = 0.
        self._timing_scope = 'analysis'
        self.rows = {}
        theme.load_fonts()
        self.setStyleSheet(theme.STYLE)
        theme.dark_caption(self)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)
        layout.addWidget(self.splitter, 1)
        self.library = QListWidget()
        self.library.setObjectName('library')
        self.library.setMinimumWidth(180)
        self.library.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.library.setToolTip('Right-click a record or press Delete to remove it.')
        self.library.currentItemChanged.connect(self._select_history_item)
        # Both follow the list's enabled state, so deletion is blocked while a job runs.
        self.library.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.library.customContextMenuRequested.connect(self._library_menu)
        delete_key = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.library)
        delete_key.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete_key.activated.connect(lambda: self.delete_job(self.library.currentItem()))
        self.splitter.addWidget(self._build_sidebar())
        self.backdrop = work = Stage()
        work_layout = QVBoxLayout(work)
        work_layout.setContentsMargins(0, 0, 0, 0)
        work_layout.setSpacing(0)
        work_layout.addWidget(self._build_bar())
        self.splitter.addWidget(work)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([220, 1040])
        self.pages = PageStack()
        work_layout.addWidget(self.pages, 1)
        self.drop = DropArea()
        self.drop.selected.connect(self.start_analysis)
        self.drop.urlSelected.connect(self.start_url)
        self.pages.addWidget(self.drop)
        self._build_progress()
        self._build_preview()
        self._build_person_pages()
        self._build_details()
        self._build_result(work_layout)
        self.pages.currentChanged.connect(lambda _: (self._update_steps(), self._refresh_ambient()))
        for player in (self.preview, self.range_player.preview, self.review_player.preview):
            player.frameChanged.connect(lambda _: self._refresh_ambient())
        self._update_steps()
        self.elapsed_timer = QTimer(self)
        self.elapsed_timer.setInterval(1000)
        self.elapsed_timer.timeout.connect(self._elapsed)
        self.thumbnails = ThumbnailLoader(self)
        self.thumbnails.available.connect(self._thumbnail_ready)
        self.thumbnails.start()
        self.refresh_history()
        if restore_selection and self.library.count():
            remembered = self.history.remembered()
            item = next((self.library.item(i) for i in range(self.library.count())
                         if self.library.item(i).data(Qt.ItemDataRole.UserRole) == remembered), self.library.item(0))
            QTimer.singleShot(0, lambda: self.library.setCurrentItem(item))

    def _build_sidebar(self):
        self.sidebar = QWidget()
        self.sidebar.setObjectName('side')
        column = QVBoxLayout(self.sidebar)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(52)
        row = QHBoxLayout(head)
        row.setContentsMargins(18, 0, 10, 0)
        brand = QLabel('Video2FBX')
        brand.setObjectName('brand')
        row.addWidget(brand)
        row.addStretch()
        self.add_button = tool('plus', 'Open an MP4 file or a YouTube link', self.choose)
        row.addWidget(self.add_button)
        column.addWidget(head)
        column.addWidget(self.library, 1)
        return self.sidebar

    def _build_bar(self):
        """Step capsule centred over the stage: icons, with the current step's name."""
        bar = QWidget()
        bar.setFixedHeight(52)
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.steps = QFrame()
        self.steps.setObjectName('steps')
        steps = QHBoxLayout(self.steps)
        steps.setContentsMargins(3, 3, 3, 3)
        steps.setSpacing(2)
        self.step_items = []
        for name, icon_name in zip(STEPS, STEP_ICONS):
            item = QFrame()
            item.setObjectName('step')
            item.setFixedHeight(30)
            item.setToolTip(name)
            line = QHBoxLayout(item)
            line.setSpacing(6)
            mark = QLabel()
            text = QLabel(name)
            text.setObjectName('steptext')
            line.addWidget(mark)
            line.addWidget(text)
            steps.addWidget(item)
            self.step_items.append((item, mark, text, icon_name))
        row.addStretch()
        row.addWidget(self.steps, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch()
        return bar

    def _update_steps(self):
        page = self.pages.currentWidget()
        stage = self.stage or ''
        if page is self.progress_page:
            current = (1 if stage in ('download', 'video_index') else 2 if stage == 'person_probe' else 0 if stage == 'relink'
                       else 4 if stage in EXPORT_STAGES + ('inspect',) or stage == 'gem_postprocess' and self.ready else 3)
        else:
            current = {self.range_page: 1, self.person_page: 2, self.tracking_review_page: 3, self.preview_page: 4}.get(page, 0)
        self.steps.setVisible(current > 0 or page is self.drop)
        for number, (item, mark, text, icon_name) in enumerate(self.step_items, 1):
            state = 'done' if number < current else 'now' if number == current else ''
            theme.mark(item, state=state)
            text.setVisible(state == 'now')
            item.layout().setContentsMargins(10 if state == 'now' else 7, 0, 13 if state == 'now' else 7, 0)
            colour = theme.TEXT if state == 'now' else theme.TEXT_2 if state == 'done' else theme.TEXT_3
            mark.setPixmap(theme.icon(icon_name, colour).pixmap(16, 16))

    def _refresh_ambient(self):
        """The stage backdrop follows whichever frame the current page shows."""
        page = self.pages.currentWidget()
        source = {self.preview_page: self.preview, self.range_page: self.range_player.preview,
                  self.tracking_review_page: self.review_player.preview, self.person_page: self.person_canvas,
                  self.progress_page: self.progress_view}.get(page)
        self.backdrop.set_frame(source.image if source is not None else None, dim=page is self.progress_page)

    def _set_title(self, text):
        self.setWindowTitle(f'{text} — Video2FBX' if text else 'Video2FBX')

    def refresh_history(self):
        records = self.history.scan()
        selected = str(self.job) if self.job else None
        self.library.blockSignals(True)
        self.library.clear()
        self.rows.clear()
        active = self.job if self.process is not None else None
        for record in records:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, record['job'])
            row = LibraryRow(record, active)
            # Deferred: deleting rebuilds the list, which removes this row and its button.
            row.deleteRequested.connect(lambda item=item: QTimer.singleShot(0, lambda: self.delete_job(item)))
            item.setSizeHint(QSize(180, row.sizeHint().height()))
            self.library.addItem(item)
            self.library.setItemWidget(item, row)
            self.rows[record['job']] = row
            if record['job'] == selected:
                self.library.setCurrentItem(item)
            self.thumbnails.request(record)
        if selected is None:
            self.library.setCurrentRow(-1)
        self.library.blockSignals(False)
        self.sidebar.setVisible(bool(records))

    def _thumbnail_ready(self, job, image):
        row = self.rows.get(job)
        if row:
            row.set_thumbnail(image)

    def _update_record(self, **changes):
        if self.job is not None:
            self.history.update(self.job, **changes)
            self.refresh_history()

    def _select_history_item(self, item, previous=None):
        if item is not None and self.process is None and self.stopper is None:
            self.select_job(Path(item.data(Qt.ItemDataRole.UserRole)))

    def select_job(self, job):
        if self.process is not None or self.stopper is not None:
            return
        record = read_record(job)
        if record is None:
            return
        self.preview.clear()
        self._clear_range_players()
        self.ready = False
        self.export_button.setEnabled(False)
        self.job = Path(record['job'])
        self.source = Path(record['source']) if record.get('source') else None
        self.destination = Path(record['last_export']) if record.get('last_export') else None
        self.error_details = record.get('error', '')
        self.stage = record.get('stage')
        downloaded = read_json(self.job / 'download.json')
        self.download_name = downloaded.get('suggested_name')
        self._set_title(record['title'])
        self.result.hide()
        self.history.remember(self.job)
        if has_analysis(record) and not source_problem(record):
            self._busy('Loading the saved analysis')
            self._launch('inspect', WORKER_PYTHON, ['-u', '-m', 'mocap.app_worker', 'inspect', str(self.job)])
        elif not source_problem(record) and record['state'] == 'awaiting_range':
            self._show_source_range()
        elif not source_problem(record) and record['state'] == 'awaiting_person':
            self._show_person_selection()
        elif not source_problem(record) and record['state'] == 'needs_review':
            self._show_tracking_review()
        else:
            self.refresh_history()
            self.show_details()

    @staticmethod
    def _page(*widgets):
        page = QWidget()
        page.setObjectName('stage')
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for widget in widgets:
            layout.addWidget(widget, 1 if widget is widgets[0] else 0)
        return page

    def _build_person_pages(self):
        self.range_player = RangePlayer(guided=True)
        self.range_player.selectionChanged.connect(self._range_changed)
        self.range_player.positionChanged.connect(lambda _: self._queue_draft())
        self.range_player.failed.connect(self._range_preview_error)
        self.range_title = QLabel()
        self.range_title.setObjectName('pill')
        Floating(self.range_player.preview, self.range_title)
        self.range_estimate = sub()
        self.range_player.badge.addWidget(self.range_estimate)
        self.range_confirm = button('Next', self._confirm_source_range, True)
        self.range_confirm.setIcon(theme.icon('right', theme.ON_ACCENT))
        self.range_confirm.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.range_player.actions.addWidget(self.range_confirm)
        self.range_page = self._page(self.range_player)
        self.pages.addWidget(self.range_page)

        self.person_canvas = PersonCanvas()
        self.person_canvas.selected.connect(self._person_picked)
        self.person_title = QLabel('Click the person to analyze')
        self.person_title.setObjectName('pill')
        Floating(self.person_canvas, self.person_title)
        self.person_chips = PersonChips()
        self.person_chips.selected.connect(self._chip_picked)
        self.person_back = icon_button('left', 'Back to the range', self._back_to_range, name='Back')
        self.person_back.setObjectName('solid')
        self.person_start = button('Analyze', self._confirm_person, True)
        self.person_start.setIcon(theme.icon('spark', theme.ON_ACCENT))
        self.person_start.setToolTip('Start analysis')
        self.person_start.setEnabled(False)
        self.person_page = self._page(self.person_canvas, deck([self.person_back], [self.person_chips], [self.person_start]))
        self.pages.addWidget(self.person_page)

        self.review_player = RangePlayer()
        self.review_player.overview.intervalSelected.connect(lambda index: self.tracking_ranges.setCurrentIndex(index))
        self.review_player.selectionChanged.connect(self._review_selection_changed)
        self.review_player.positionChanged.connect(lambda _: self._queue_draft())
        self.review_player.failed.connect(self._range_preview_error)
        self.review_problem = icon_button('warn', 'Yellow marks frames where the chosen person was lost or tracking is unsure. '
                                          'Jumps to the nearest one.', self._review_problem, name='Show problem',
                                          colour=theme.WARN)
        back = icon_button('left', 'Back to person selection', self._show_person_selection, name='Back')
        back.setObjectName('solid')
        self.review_player.extras.insertWidget(0, self.review_problem)
        self.review_player.extras.insertWidget(0, back)
        self._tracking_note = ''
        self.tracking_message = QLabel()
        self.tracking_message.setObjectName('pill')
        Floating(self.review_player.preview, self.tracking_message)
        self.tracking_ranges = QComboBox()
        self.tracking_ranges.setToolTip('Continuous ranges that can be analyzed')
        self.tracking_ranges.currentIndexChanged.connect(self._review_interval_changed)
        self.tracking_range_start = button('Analyze', self._confirm_tracking_range, True)
        self.tracking_range_start.setIcon(theme.icon('spark', theme.ON_ACCENT))
        self.tracking_range_start.setToolTip('Analyze this range')
        self.review_player.actions.addWidget(self.tracking_ranges)
        self.review_player.actions.addWidget(self.tracking_range_start)
        self.tracking_review_page = self._page(self.review_player)
        self.pages.addWidget(self.tracking_review_page)

    def _clear_range_players(self):
        self._save_drafts()
        self._draft_timer.stop()
        self.range_player.clear()
        self.review_player.clear()

    def _queue_draft(self):
        if not self._review_loading:
            self._draft_timer.start()

    def _save_drafts(self):
        if self.job is None or self._review_loading:
            return
        try:
            if self.pages.currentWidget() is self.range_page and len(self.range_player.times):
                self.history.update(self.job, range_draft=self.range_player.draft())
            elif self.pages.currentWidget() is self.tracking_review_page and len(self.review_player.times):
                tracking = read_json(self.job / 'person-tracking.json')
                self.history.update(self.job, review_draft=dict(self.review_player.draft(),
                    interval=self.tracking_ranges.currentIndex(), tracking_id=tracking.get('tracking_id')))
        except OSError as error:
            self.show_result(f"Couldn't save the current position. {error}", error=True)

    def _allow_selection(self):
        self.elapsed_timer.stop()
        self.add_button.setEnabled(True)
        self.library.setEnabled(True)
        self.ready = False
        self.export_button.setEnabled(False)

    def _prepare_source_range(self):
        self._busy('Preparing range selection')
        self._launch('video_index', WORKER_PYTHON,
                     ['-u', '-m', 'mocap.app_worker', 'index', str(self.job), str(self.source)])

    def _show_source_range(self):
        try:
            times, info = load_timeline(self.job)
            draft = (read_record(self.job) or {}).get('range_draft', {})
            self._review_loading = True
            self.range_player.load(self.source, times, info)
            self.range_player.restore(draft)
            self.pages.setCurrentWidget(self.range_page)
            self._allow_selection()
            self._update_record(state='awaiting_range', analysis_valid=False)
        except (OSError, ValueError, KeyError) as error:
            self._failed(str(error))
        finally:
            self._review_loading = False
        self._range_changed()

    def _range_changed(self):
        player = self.range_player
        error = player.validation_error() if len(player.times) else 'Loading video…'
        self.range_confirm.setEnabled(not error)
        # One step, two marks: the title says which mark comes next; Next with no marks takes the whole video.
        step = player.step() if len(player.times) else 'start'
        self.range_title.setText({'start': 'Drag the start flag', 'end': 'Now drag the end flag'}.get(step, 'Range set'))
        self.range_title.setVisible(bool(self.range_title.text()))
        text = error
        if not error:
            first, end = player.selection
            frames = int((player.times[end-1]-player.times[first])*30+1e-5)+1
            estimate = self._predict_sequence(CHAIN_STAGES, raw=end-first, sampled=frames)
            hint = {'start': 'Drag the flags to where the motion begins and ends, or press Next for the whole video',
                    'end': 'Drag the end flag to where the motion ends'}.get(step)
            text = ' · '.join(filter(None, (hint, player.summary() if step != 'start' else '',
                                            f'analysis takes {pretty_duration(estimate)}' if estimate is not None else '')))
        self.range_estimate.setText(text)
        self.range_estimate.setToolTip(text + '\nAnalysis time is estimated from past runs on this PC. I and O keys set the start and end.')
        theme.mark(self.range_estimate, warn=bool(error))
        self._queue_draft()

    def _confirm_source_range(self):
        if self.process is not None or self.stopper is not None or not self.range_confirm.isEnabled():
            return
        try:
            self._save_drafts()
            first, last = self.range_player.selection
            selection = save_range(self.job, first, last, automatic=self.range_player.automatic,
                                   end_explicit=self.range_player.end_explicit)
            self._update_record(range_id=selection['range_id'])
            self.range_player.preview.pause()
            self._begin_gem_analysis()
        except (OSError, ValueError) as error:
            self.show_result(str(error), error=True)

    def _range_preview_error(self, message):
        if self.pages.currentWidget() is self.range_page:
            self.range_confirm.setEnabled(False)
        else:
            self.tracking_range_start.setEnabled(False)
        self.show_result(f"Can't read the video.\n{message}")

    def _show_person_selection(self):
        probe = read_json(self.job / 'person-candidates.json')
        if not probe or not probe.get('candidates'):
            self._failed("Couldn't read the person candidates. Analyze the video again.")
            return
        self._save_drafts()
        self.review_player.preview.pause()
        self.elapsed_timer.stop()
        self.add_button.setEnabled(True)
        self.library.setEnabled(True)
        self.person_canvas.load(self.job / 'person-candidates.png', probe['candidates'])
        count = len(probe['candidates'])
        self.person_chips.load(self.person_canvas.image, probe['candidates'])
        self.person_chips.setToolTip(f"{count} {'person' if count == 1 else 'people'} found · Click a box or press its number")
        self._person_picked(-1)
        self.person_back.setEnabled(bool(self.source and self.source.is_file()))
        self.pages.setCurrentWidget(self.person_page)
        self.person_canvas.setFocus()
        self._update_record(state='awaiting_person', analysis_valid=False)
        self._refresh_ambient()

    def _person_picked(self, index):
        self.person_title.setVisible(index < 0)
        self.person_chips.choose(index)
        self.person_start.setEnabled(index >= 0)

    def _chip_picked(self, index):
        self.person_canvas.choose(index)
        self._person_picked(index)

    def _restart_from_person(self, message=None):
        """Analysis always starts over from person selection; nothing partial is reused."""
        try:
            self.history.reset_analysis(self.job)
        except (OSError, JobBusyError) as error:
            self._idle()
            self.show_result(f"Couldn't clear the previous analysis.\n{error}", error=True)
            return
        self._show_person_selection()
        if message:
            self.show_result(message)

    def _back_to_range(self):
        if (self.job / 'person-target.json').is_file():
            # ponytail: a confirmed person pins the range, so a different range needs a new job.
            self.reanalyze_gem()
        else:
            self._show_source_range()

    def _confirm_person(self):
        if self.process is not None or self.stopper is not None:
            return
        index = self.person_canvas.current
        if index < 0:
            return
        try:
            with job_lock(self.job):
                target = validate_target(self.job) if (self.job / 'person-target.json').is_file() else None
                if target and target['candidate_index'] != index:
                    self._new_person_job()
                    target = None
                # Confirming the same person preserves the input identity used by
                # completed or partial feature caches, including older selections.
                if target is None:
                    target = select_candidate(self.job, index)
                self._update_record(target_id=target['target_id'],
                                    confirmed_target_id=target['target_id'], analysis_valid=False)
            self._launch_person('track')
        except (OSError, ValueError) as error:
            self._failed(str(error))

    def _after_person_probe(self):
        self._show_person_selection()

    def _new_person_job(self):
        """A different confirmed person must never overwrite the previous caches."""
        previous_job = self.job
        previous = read_record(previous_job)
        source = Path(validate_source(previous_job)['path'])
        job = self._new_job()
        self.history.register(job, source=source, title=previous['title'], kind=previous['kind'],
                              url=previous.get('url'))
        for name in ('source.json', 'source-timeline.json', 'source-timeline.npz',
                     'analysis-range.json', 'person-candidates.json', 'person-candidates.png', 'download.json'):
            path = previous_job / name
            if path.is_file():
                shutil.copyfile(path, job / name)
        self.source = source
        self.history.remember(job)
        self._update_record(tracking_required=True, analysis_valid=False, state='awaiting_person',
                            range_required=previous.get('range_required', False),
                            range_id=previous.get('range_id'), reanalyzed_from=str(previous_job))
        self._set_title(previous['title'])
        self.download_name = read_json(job / 'download.json').get('suggested_name')

    def _show_tracking_review(self):
        try:
            self._review_loading = True
            intervals = valid_intervals(self.job)
            target = validate_target(self.job)
            tracking = read_json(self.job / 'person-tracking.json')
            count = len(tracking.get('problem_source_frames', []))
            self._allow_selection()
            self._tracking_note = ('The person is lost in some frames' if intervals else
                                   'No range can be analyzed · Choose another person or video')
            self.review_problem.setToolTip(f'Frames without the chosen person: {count:,}. Jumps to the nearest one; '
                                           'pick a continuous range that avoids the yellow parts.')
            draft = (read_record(self.job) or {}).get('review_draft', {})
            with np.load(self.job / 'person-tracking.npz', allow_pickle=False) as data:
                self.review_player.load(self.source, data['timestamps'].copy(), target,
                    indices=data['source_indices'].copy(), boxes=data['boxes'].copy(),
                    states=data['states'].copy(), masks=self.job / 'person-masks')
            self.tracking_ranges.blockSignals(True)
            self.tracking_ranges.clear()
            for number, interval in enumerate(intervals, 1):
                start = interval['start_time'] - target['video_start_time']
                end = interval['end_time'] - target['video_start_time']
                self.tracking_ranges.addItem(f'Range {number} · {timestamp(start)} – {timestamp(end)}', interval)
            self.tracking_ranges.blockSignals(False)
            self.review_player.overview.intervals = [
                (int(np.searchsorted(self.review_player.indices, item['start'])),
                 int(np.searchsorted(self.review_player.indices, item['end']))) for item in intervals]
            restore = draft.get('tracking_id') == tracking['tracking_id']
            selected = draft.get('interval', 0) if restore else 0
            self.tracking_ranges.blockSignals(True)
            self.tracking_ranges.setCurrentIndex(max(0, min(len(intervals)-1, selected)))
            self.tracking_ranges.blockSignals(False)
            self._review_interval_changed()
            if restore and intervals:
                self.review_player.restore(draft)
            self.tracking_range_start.setEnabled(bool(intervals))
            self.review_problem.setEnabled(bool(tracking.get('problem_source_frames')))
            self.review_problem.setVisible(bool(tracking.get('problem_source_frames')))
            self.pages.setCurrentWidget(self.tracking_review_page)
            self._update_record(state='needs_review', analysis_valid=False)
        except (OSError, ValueError) as error:
            self._failed(str(error))
        finally:
            self._review_loading = False
        self._review_selection_changed()

    def _review_interval_changed(self, *args):
        interval = self.tracking_ranges.currentData()
        if not interval or not len(self.review_player.times):
            return
        first = int(np.searchsorted(self.review_player.indices, interval['start']))
        end = int(np.searchsorted(self.review_player.indices, interval['end']))
        self.review_player.overview.current = self.tracking_ranges.currentIndex()
        self.review_player.set_interval(first, end)
        self._queue_draft()

    def _review_selection_changed(self):
        player = self.review_player
        chosen = self.tracking_ranges.currentData() is not None and bool(len(player.times))
        error = player.validation_error() if chosen else ''
        self.tracking_range_start.setEnabled(chosen and not error)
        self.tracking_message.setText(error or self._tracking_note + (' · ' + player.summary() if chosen else ''))
        theme.mark(self.tracking_message, warn=bool(error))
        self.tracking_message.setVisible(bool(self.tracking_message.text()))
        self._queue_draft()

    def _review_problem(self):
        states = self.review_player.states
        if states is None:
            return
        missing = np.flatnonzero(states != 'observed')
        if len(missing):
            first, end = self.review_player.base
            distance = np.minimum(abs(missing-first), abs(missing-(end-1)))
            self.review_player.seek(int(missing[np.argmin(distance)]), context=True)

    def _confirm_tracking_range(self):
        interval = self.tracking_ranges.currentData()
        if interval and self.process is None and self.stopper is None and not self.review_player.validation_error():
            self._save_drafts()
            first, end = self.review_player.selection
            start_frame = int(self.review_player.indices[first])
            end_frame = int(self.review_player.indices[end-1]) + 1
            self.review_player.preview.pause()
            self._launch_person('prepare', ['--start-frame', str(start_frame), '--end-frame', str(end_frame)])

    def _launch_person(self, stage, extra=None):
        titles = {'probe': 'Finding people', 'track': 'Tracking the chosen person', 'prepare': 'Preparing the chosen range'}
        self._busy(titles[stage])
        args = ['-u', '-m', 'mocap.tracking_worker', stage, str(self.job)]
        if stage == 'probe':
            args += ['--video', str(self.source)]
        args += extra or []
        self._launch('person_' + stage, TRACKING_PYTHON, args)

    def _build_details(self):
        block = QWidget()
        block.setMaximumWidth(520)
        layout = QVBoxLayout(block)
        layout.setSpacing(8)
        self.detail_icon = QLabel()
        self.detail_icon.setObjectName('alert')
        self.detail_icon.setFixedSize(64, 64)
        self.detail_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail_status = label('', 'status')
        self.detail_title = label('', 'heading')
        self.detail_title.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_message = label('', 'muted')
        self.detail_message.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_path = label('', 'sub')
        self.detail_path.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail_error_button = button('Show error details', self.open_log)
        self.detail_error_button.setObjectName('link')
        self.retry_button = button('Restart analysis', self.retry_job, True)
        self.relink_button = button('Find source', self.choose_relink)
        self.relink_button.setIcon(theme.icon('folder', theme.TEXT))
        self.relink_button.setToolTip('Find the original video file again')
        self.range_again = button('New analysis', self.reanalyze_gem)
        self.range_again.setIcon(theme.icon('redo', theme.TEXT))
        self.range_again.setToolTip('Pick the range or person again for a new analysis. The existing video and results are kept.')
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch()
        for widget in (self.relink_button, self.range_again, self.retry_button):
            actions.addWidget(widget)
        actions.addStretch()
        layout.addStretch()
        layout.addWidget(self.detail_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(6)
        for widget in (self.detail_status, self.detail_title, self.detail_message, self.detail_path):
            widget.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            layout.addWidget(widget)
        layout.addWidget(self.detail_error_button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(14)
        layout.addLayout(actions)
        layout.addStretch()
        content = QWidget()
        row = QHBoxLayout(content)
        row.addStretch()
        row.addWidget(block)
        row.addStretch()
        self.detail_page = self._page(content)
        self.pages.addWidget(self.detail_page)

    def show_details(self):
        record = read_record(self.job) if self.job else None
        if record is None:
            self.pages.setCurrentWidget(self.drop)
            return
        state = effective_state(record)
        continuation = 'Start the analysis again.'
        messages = {
            'missing': 'Choose the source video file again. It is checked against the file that was analyzed.',
            'changed': 'The source video changed after the analysis. Find the original again or start a new analysis.',
            'incomplete': continuation,
            'ready': 'A saved analysis exists. You can open its preview again.',
            'cancelled': 'The job was cancelled. ' + continuation,
            'failed': error_summary(record.get('error', ''), record.get('stage')),
        }
        self.error_details = record.get('error', '')
        self.detail_error_button.setVisible(state == 'failed' and bool(self.error_details))
        self.detail_title.setText(record['title'])
        self.detail_status.setText(state_label(record))
        theme.mark(self.detail_status, tone=TONES.get(state, ''))
        mark = (('unlink', theme.TEXT_2) if state in ('missing', 'changed') else ('check', theme.ACCENT) if state == 'ready'
                else ('alert', theme.BAD if state == 'failed' else theme.TEXT_2))
        self.detail_icon.setPixmap(theme.icon(*mark, 30).pixmap(30, 30))
        theme.mark(self.detail_icon, tone=TONES.get(state, ''))
        self.detail_message.setText(messages.get(state, 'Analyze the video to see a skeleton preview.'))
        self.detail_path.setText(record.get('source') or record.get('url') or '')
        url_available = bool(record.get('url'))
        source_available = bool(self.source and self.source.is_file())
        self.retry_button.setEnabled(source_available or url_available)
        self.range_again.setEnabled(source_available)
        self.retry_button.setText('Open preview' if has_analysis(record) and not source_problem(record) else
                                  'New analysis of this video' if state == 'changed' else
                                  'Download again' if not source_available and url_available else
                                  'Restart analysis')
        self.relink_button.setVisible(record['kind'] == 'file' or state in ('missing', 'changed'))
        self.pages.setCurrentWidget(self.detail_page)

    def retry_job(self):
        if self.process is not None or self.stopper is not None or self.job is None:
            return
        record = read_record(self.job)
        if not record:
            return
        if source_problem(record) == 'changed':
            self.start_analysis(record['source'])
            return
        if has_analysis(record):
            if source_problem(record) == 'missing' and record.get('url'):
                self.start_url(record['url'])
            else:
                self.select_job(self.job)
            return
        if not record.get('tracking_required') and (self.job / 'gem/input.npz').is_file() and self.source and self.source.is_file():
            # Old partial GEM features did not identify a selected person. Preserve
            # them in their original job instead of mixing them with new tracking.
            self.reanalyze_gem()
            return
        self.result.hide()
        if self.source and self.source.is_file():
            if record['state'] == 'awaiting_range':
                self._show_source_range()
            elif record['state'] == 'awaiting_person':
                self._show_person_selection()
            elif record['state'] == 'needs_review':
                self._show_tracking_review()
            else:
                if record.get('range_required') and not (self.job / 'analysis-range.json').is_file():
                    self._prepare_source_range()
                elif (self.job / 'person-candidates.json').is_file():
                    self._restart_from_person()
                else:
                    self._begin_gem_analysis()
        elif record.get('url'):
            self._busy('Downloading the video')
            self._launch('download', WORKER_PYTHON,
                         ['-u', '-m', 'mocap.app_worker', 'download', record['url'], str(self.job)])
        else:
            self.show_details()

    def choose_relink(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Find source video', str(Path.home()), 'MP4 video (*.mp4)')
        if path:
            self.start_relink(path)

    def start_relink(self, path):
        if self.process is not None or self.stopper is not None or self.job is None:
            return
        self.preview.clear()
        self.ready = False
        self.result.hide()
        self._busy('Checking that this is the same source video')
        self._launch('relink', WORKER_PYTHON, ['-u', '-m', 'mocap.app_worker', 'relink', str(self.job), str(path)])

    def _build_progress(self):
        self.progress_view = PersonCanvas(interactive=False)
        self.progress_title = label('Analyzing motion', 'title')
        self.progress_title.setWordWrap(False)
        self.progress_detail = sub()
        self.eta_label = label('', 'muted')
        self.eta_label.setWordWrap(False)
        self.progress = self.cancel_button = ProgressRing()
        self.cancel_button.clicked.connect(self.cancel)
        words = QWidget()
        column = QVBoxLayout(words)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        column.addWidget(self.progress_title)
        line = QHBoxLayout()
        line.setSpacing(8)
        line.addWidget(self.progress_detail)
        line.addWidget(self.eta_label)
        line.addStretch()
        column.addLayout(line)
        status = QWidget()
        row = QHBoxLayout(status)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        row.addWidget(self.progress)
        row.addWidget(words)
        self.progress_page = self._page(self.progress_view, deck(center=[status]))
        self.pages.addWidget(self.progress_page)

    def _show_segments(self, index=None):
        """index: position in CHAIN, or None for a standalone task drawn as one ring."""
        self.progress.set_stage(index or 0, len(CHAIN) if index is not None else 1)
        self.progress.setRange(0, 0)
        stages = ([f"{'✓' if i < index else '•' if i == index else '  '} {name}" for i, (_, name) in enumerate(CHAIN)]
                  if index is not None else [])
        self.progress.setToolTip('\n'.join(['Cancel'] + stages))

    def _show_progress_frame(self):
        """Dimmed frame while a job runs: the result screen as last seen for jobs started from it
        (saving, refinement), otherwise the candidate frame with the chosen person."""
        if self.ready:
            if self.pages.currentWidget() is self.preview_page:
                self.progress_view.set_image(self.views.grab().toImage())
            self._refresh_ambient()
            return
        try:
            probe = read_json(self.job / 'person-candidates.json')
            self.progress_view.load(self.job / 'person-candidates.png', probe.get('candidates', []))
            self.progress_view.choose(read_json(self.job / 'person-target.json').get('candidate_index', -1))
        except (TypeError, ValueError):
            self.progress_view.clear()
        self._refresh_ambient()

    def _build_preview(self):
        self.preview = VideoPreview()
        self.preview.frameChanged.connect(self._frame_changed)
        self.play_button = play_button(self.preview.toggle)
        self.preview.playingChanged.connect(
            lambda playing: self.play_button.setIcon(theme.icon('pause' if playing else 'play', theme.PLAY_INK, 20)))
        self.preview.failed.connect(self._preview_error)
        self.motion_view = MotionView()
        self.preview.frameChanged.connect(self.motion_view.set_frame)
        # The 3D view sits beside the video so both can be compared frame by frame.
        self.views = QWidget()
        row = QHBoxLayout(self.views)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.preview, 1)
        row.addWidget(self.motion_view, 1)
        self.space_button = QToolButton()
        self.space_button.setObjectName('quiet')
        self.space_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.space_button.clicked.connect(lambda: self._show_space('camera' if self.motion_view.space == 'global' else 'global'))
        self.space_button.hide()
        self._show_space('global')
        self.time_label = label('', 'num')
        self.time_label.setWordWrap(False)
        self.preview_speed = menu_button('Playback speed', SPEEDS, self._set_speed)
        self.preview_speed.setObjectName('speed')
        self.preview_speed.setText('1×')
        self.skeleton = toggle('skel', 'Skeleton: blue is the left side of the body, orange the right',
                               self._skeleton_toggled, checked=True)
        self.postprocess_toggle = toggle('wand', 'GEM-X refinement: uses foot and hand contacts to clean up pose and movement. '
                                         'Applies to the preview and the saved FBX; the original analysis is kept.',
                                         self._postprocess_changed)
        self.slider = RangeTimeline()
        self.slider.played = True
        self.slider.setToolTip('Click or drag to find a frame.')
        self.slider.sliderPressed.connect(self.preview.pause)
        self.slider.valueChanged.connect(self._seek)
        self.preview_caption = sub()
        times, slot = time_row(self.time_label)
        slot.addWidget(self.preview_caption)
        self.reanalyze_button = icon_button('redo', 'Pick the range or person again for a new analysis. '
                                            'The current result is kept.', self.reanalyze_gem, name='Analyze again')
        self.reanalyze_button.setObjectName('solid')
        self.export_button = button('Save FBX', self.choose_export, True)
        self.export_button.setIcon(theme.icon('export', theme.ON_ACCENT))
        self.export_button.setToolTip('Save as FBX (Ctrl+S)')
        self.export_button.setShortcut(QKeySequence(QKeySequence.StandardKey.Save))
        self.preview_page = self._page(self.views, self.slider, times, deck(
            [self.skeleton, self.postprocess_toggle, self.space_button],
            [self.preview_speed, tool('prev', 'Previous frame (←)', lambda: self.preview.step(-1)), self.play_button,
             tool('next', 'Next frame (→)', lambda: self.preview.step(1))],
            [self.reanalyze_button, self.export_button]))
        self.pages.addWidget(self.preview_page)

    def _show_space(self, space):
        """Which export space the 3D view shows; Save offers the same one."""
        self.motion_view.set_space(space)
        title, text = next((title, text) for value, title, text in SPACES if value == space)
        self.space_button.setText(title)
        self.space_button.setIcon(theme.icon(SPACE_ICONS[space]))
        self.space_button.setToolTip(f'Showing {title}: {text} Click to compare with '
                                     f"{'Camera' if space == 'global' else 'Global'}.")

    def _load_meshes(self):
        """Spaces saved as FBX show that file's SOMA mesh in 3D; the others stay skeletons."""
        variant = postprocess_cache.folder(self.job) if self.preview_postprocess else self.job / 'gem'
        for space in ('global', 'camera'):
            self.motion_view.set_mesh(space, variant / f'rig-{space}' / 'soma-rig.npz')

    def _set_speed(self, value):
        self.preview.set_speed(value)
        self.preview_speed.setText(f'{value:g}×')

    def _sync_postprocess_toggle(self):
        self.postprocess_toggle.blockSignals(True)
        self.postprocess_toggle.setChecked(self.preview_postprocess)
        self.postprocess_toggle.blockSignals(False)

    def _postprocess_changed(self, enabled):
        if not self.ready or self.process is not None or self.stopper is not None:
            self._sync_postprocess_toggle()
            return
        if enabled == self.preview_postprocess:
            return
        self.preview.pause()
        self._postprocess_index = max(self.preview.requested, 0)
        self._postprocess_prior = self.preview_postprocess
        self.result.hide()
        try:
            validate_source(self.job)
            if enabled and not postprocess_cache.ready(self.job):
                self._busy('Preparing GEM-X refinement')
                self._launch_gem('gem_postprocess')
            else:
                self._apply_postprocess_selection(enabled)
        except (OSError, ValueError) as error:
            self._sync_postprocess_toggle()
            self.show_result(str(error), error=True)

    def _apply_postprocess_selection(self, enabled):
        if enabled:
            postprocess_cache.require_ready(self.job)
        self._update_record(postprocess=enabled, state='ready', error='')
        self.destination = None
        self.load_preview(position=self._postprocess_index)

    def _restore_postprocess_selection(self):
        enabled = self._postprocess_prior and postprocess_cache.ready(self.job)
        self._update_record(postprocess=enabled, state='ready')
        self.load_preview(position=self._postprocess_index)

    def _build_result(self, parent_layout):
        """A pill under the page: what just happened, plus the one follow-up that fits."""
        self.result = QWidget()
        row = QHBoxLayout(self.result)
        row.setContentsMargins(16, 0, 16, 12)
        row.addStretch()
        pill = QFrame()
        pill.setObjectName('result')
        inner = QHBoxLayout(pill)
        inner.setContentsMargins(14, 5, 6, 5)
        inner.setSpacing(8)
        self.result_icon = QLabel()
        self.result_text = label('')
        self.result_text.setTextFormat(Qt.TextFormat.PlainText)
        self.result_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_text.setMaximumWidth(560)
        self.folder_button = tool('folder', 'Open folder', self.open_output)
        self.log_button = button('Error details', self.open_log)
        self.log_button.setObjectName('mini')
        for widget in (self.result_icon, self.result_text, self.folder_button, self.log_button):
            inner.addWidget(widget)
        row.addWidget(pill)
        row.addStretch()
        parent_layout.addWidget(self.result)
        self.result.hide()

    def choose(self):
        if self.process is None:
            self._clear_range_players()
            self.preview.clear()
            self.ready = False
            self.job = None
            self.source = None
            self._set_title('')
            self.library.blockSignals(True)
            self.library.setCurrentRow(-1)
            self.library.blockSignals(False)
            self.pages.setCurrentWidget(self.drop)
            self.result.hide()

    def _library_menu(self, position):
        item = self.library.itemAt(position)
        if item is not None:
            menu = QMenu(self)
            menu.addAction('Delete record…', lambda: self.delete_job(item))
            menu.exec(self.library.viewport().mapToGlobal(position))

    def delete_job(self, item):
        if item is None or self.process is not None or self.stopper is not None:
            return
        job = Path(item.data(Qt.ItemDataRole.UserRole))
        title = (read_record(job) or {}).get('title', job.name)
        answer = QMessageBox.question(self, 'Delete record',
            f'Delete "{title}"?\n\nIts analysis, preview and any downloaded video are deleted. This can\'t be undone.\n'
            'Your source video and saved FBX files are kept.')
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.job is not None and Path(self.job).resolve() == job.resolve():
            self.choose()  # Releases the preview's open video handle before deleting on Windows.
        try:
            self.history.delete(job)
        except (OSError, ValueError) as error:
            self.refresh_history()
            self.show_result(f"Couldn't delete the record.\n{error}", error=True)
            return
        self.refresh_history()
        self.show_result(f'Deleted "{title}".')

    def _new_job(self):
        self._clear_range_players()
        jobs = self.history.root
        jobs.mkdir(parents=True, exist_ok=True)
        job = Path(tempfile.mkdtemp(prefix=time.strftime('%Y%m%d-%H%M%S-'), dir=jobs))
        self.preview.clear()
        self.ready = False
        self.destination = None
        self.preview_postprocess = False
        self._sync_postprocess_toggle()
        self.download_name = None
        self.job = job
        self.source = None
        self.result.hide()
        return job

    def start_url(self, value):
        if self.process is not None or self.stopper is not None:
            return
        try:
            url, kind = validate_url(value)
            job = self._new_job()
            self.history.register(job, url=url, kind=kind)
            self.history.update(job, range_required=True)
            self.history.remember(job)
            self.refresh_history()
        except (ValueError, OSError) as error:
            self.show_result(str(error), error=True)
            return
        self._set_title('YouTube video' if kind == 'youtube' else 'URL video')
        self._busy('Downloading the video')
        self._launch('download', WORKER_PYTHON,
                     ['-u', '-m', 'mocap.app_worker', 'download', url, str(job)])

    def start_analysis(self, path):
        if self.process is not None or self.stopper is not None:
            return
        video = Path(path).resolve()
        if not video.is_file() or video.suffix.lower() != '.mp4':
            self.show_result('Choose an MP4 video file.')
            return
        try:
            job = self._new_job()
            self.history.register(job, source=video)
            self.history.update(job, range_required=True)
            self.history.remember(job)
        except OSError as error:
            self.show_result(f"Couldn't create the job folder.\n{error}", error=True)
            return
        self.source = video
        self.refresh_history()
        self._set_title(video.name)
        self._prepare_source_range()

    def _begin_gem_analysis(self):
        if not GEM_PYTHON.is_file():
            self.stage = 'gem_detect'
            self._failed('The GEM-X environment is missing. Run Setup-Gem.ps1.')
            return
        if not TRACKING_PYTHON.is_file():
            self.stage = 'person_probe'
            self._failed('The AI environment is missing. Run setup.ps1.')
            return
        try:
            self._update_record(backend=GEM_BACKEND, postprocess=False, tracking_required=True, analysis_valid=False)
        except JobBusyError as error:
            self._idle()
            self.show_result(str(error), error=True)
            return
        self._busy('Analyzing motion with GEM-X')
        self._launch_person('probe')

    def _launch_gem(self, stage):
        args = ['-u', '-m', 'mocap.gem_app', stage.removeprefix('gem_'), str(self.job)]
        if stage == 'gem_detect':
            args += ['--video', str(self.source)]
        elif stage == 'gem_rig':
            args += ['--space', self.chosen_space]
            if self.chosen_postprocess:
                args += ['--postprocess']
        self.progress.setRange(0, 0)
        self.progress_title.setText(GEM_STAGE_LABELS.get(stage, ''))
        self._launch(stage, GEM_PYTHON, args)

    def reanalyze_gem(self):
        if self.process is None and self.stopper is None and self.source is not None:
            path = self.source
            previous = read_record(self.job)
            downloaded = read_json(self.job / 'download.json')
            old_job = self.job
            self.start_analysis(str(path))
            if self.job != old_job and previous:
                self._update_record(title=previous['title'], kind=previous['kind'], url=previous.get('url'), reanalyzed_from=str(old_job))
                self._set_title(previous['title'])
                if downloaded:
                    from .history import write_json
                    write_json(self.job / 'download.json', downloaded)
                    self.download_name = downloaded.get('suggested_name')

    def _busy(self, title):
        self._save_drafts()
        self._draft_timer.stop()
        self.range_player.preview.pause()
        self.review_player.preview.pause()
        self.preview.pause()
        self.add_button.setEnabled(False)
        self.library.setEnabled(False)
        self.export_button.setEnabled(False)
        self.postprocess_toggle.setEnabled(False)
        self._show_progress_frame()
        self.pages.setCurrentWidget(self.progress_page)
        self.progress_title.setText(title)
        self.progress_detail.setText('Preparing…')
        self._show_segments()
        self.cancel_button.setEnabled(True)
        self.cancel_button.setText('Cancel')
        self.started = time.monotonic()
        self._elapsed()
        self.elapsed_timer.start()

    def _launch(self, stage, executable, arguments):
        if self.process is not None or self.stopper is not None:
            self.show_result('Wait for the previous job to stop.')
            return
        self.run_id = uuid.uuid4().hex
        self._worker_started = False
        self._worker_busy = False
        self._pending_finish = None
        self.stage = stage
        position = CHAIN_STAGES.index('person_track' if stage == 'person_prepare' else stage) if (
            stage in CHAIN_STAGES + ['person_prepare'] and not (stage == 'gem_postprocess' and self.ready)) else None
        if position is not None:
            self._show_segments(position)
            self.progress_title.setText(f'{CHAIN[position][1]} · {position + 1}/{len(CHAIN)}')
        self._update_steps()
        self.cancelled = False
        self.error_message = ''
        self.completed_event = False
        self.buffer = ''
        self.output_decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self._timing_scope = 'download' if stage == 'download' else 'export' if stage in EXPORT_STAGES else 'analysis'
        record = read_record(self.job) or {}
        self._prior_worker_id = record.get('worker_run_id')
        self._elapsed_base = record.get('timing_totals', {}).get(self._timing_scope, 0.)
        info, raw, sampled = self._timing_work()
        units = raw if stage in ('person_track', 'video_index') else sampled
        if stage == 'person_probe':
            units = 0
        self.timing.begin(stage, units, self.timing_history.context(stage, info.get('width', 0), info.get('height', 0)))
        self._elapsed()
        # The worker owns the job state and stage log after acquiring its OS lock.
        # A rejected duplicate must not truncate another worker's log or state.
        self.log = None
        process = QProcess(self)
        self.process = process
        self.refresh_history()
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert('PYTHONIOENCODING', 'utf-8')
        environment.insert('PYTHONUTF8', '1')
        process.setProcessEnvironment(environment)
        process.setWorkingDirectory(str(ROOT))
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        run_id = self.run_id
        process.readyReadStandardOutput.connect(lambda: self._worker_signal(process, run_id, self._read_output))
        process.finished.connect(lambda code, status: self._worker_signal(process, run_id, self._finished, code, status))
        process.errorOccurred.connect(lambda error: self._worker_signal(process, run_id, self._process_error, error))
        command = ['-u', '-m', 'mocap.worker_runner', '--job', str(self.job), '--stage', stage,
                   '--run-id', run_id, '--', *arguments]
        if self._finalizing:
            # Let the previous stage's finalization lock go before the next worker starts.
            QTimer.singleShot(0, lambda: process.start(str(executable), command) if self.process is process else None)
        else:
            process.start(str(executable), command)

    def _worker_signal(self, process, run_id, callback, *args):
        if self.process is process and self.run_id == run_id:
            callback(*args)

    def _read_output(self):
        if self.process is None:
            return
        chunk = self.output_decoder.decode(bytes(self.process.readAllStandardOutput()))
        if self.log is not None:
            self.log.write(chunk)
            self.log.flush()
        self.buffer += chunk
        while '\n' in self.buffer:
            line, self.buffer = self.buffer.split('\n', 1)
            if not line.startswith(EVENT_PREFIX):
                continue
            try:
                event = json.loads(line[len(EVENT_PREFIX):])
            except json.JSONDecodeError:
                continue
            if event.get('run_id') != self.run_id:
                continue
            if event['event'] == 'worker_started':
                self._worker_started = True
                self.refresh_history()
            elif event['event'] == 'job_busy':
                self._worker_busy = True
                self.error_message = event['message']
            elif event['event'] == 'save_retry':
                self.progress_detail.setText('Retrying the save. One moment.')
            elif event['event'] == 'save_recovered':
                self.progress_detail.setText('Saved. Continuing the analysis.')
            elif event['event'] == 'status':
                self.progress_detail.setText(event['text'])
            elif event['event'] == 'download_progress':
                downloaded, total = event['downloaded'], event['total']
                self.timing.progress(downloaded, total)
                if total > 0:
                    self.progress.setRange(0, 100)
                    percent = min(99, int(downloaded / total * 100))
                    self.progress.setValue(percent)
                    self.progress_detail.setText(f'{downloaded / 1048576:.1f} / {total / 1048576:.1f} MB · {percent}%')
                else:
                    self.progress.setRange(0, 0)
                    self.progress_detail.setText(f'{downloaded / 1048576:.1f} MB downloaded')
            elif event['event'] == 'progress':
                frames, total = event['frames'], event['total']
                self.timing.progress(frames, total, event.get('cached', 0))
                if total:
                    percent = min(99, int(frames / total * 100))
                    self.progress.setRange(0, 100)
                    self.progress.setValue(percent)
                    self.progress_detail.setText(f'{frames:,} / {total:,} frames · {percent}%')
                else:
                    if event['duration'] > 0:
                        self.progress.setRange(0, 100)
                        self.progress.setValue(min(99, int(event['seconds'] / event['duration'] * 100)))
                    self.progress_detail.setText(f'{frames:,} frames analyzed')
            elif event['event'] == 'runtime':
                self.timing_history.runtime(self.stage, event['runtime'])
                self.timing.context['runtime'] = event['runtime']
            elif event['event'] == 'review_needed':
                self.timing.review_needed = True
            elif event['event'] == 'error':
                self.error_message = event['message']
            elif event['event'] == 'complete':
                self.completed_event = event.get('stage') == self.stage
        self._elapsed()

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            message = self.process.errorString()
            self.error_message = f"Couldn't start the worker.\n{message}"
            self._finished(1, QProcess.ExitStatus.CrashExit)

    def _dispose_process(self):
        if self.log is not None:
            self.log.close()
            self.log = None
        if self.process is not None:
            self.process.deleteLater()
            self.process = None

    def _finished(self, code, exit_status):
        if self.stopper is not None:
            self._pending_finish = (self.process, self.run_id, code, exit_status)
            return
        self._read_output()
        if self._worker_busy:
            self._dispose_process()
            self.timing.finish(False)
            self._idle()
            self.show_result(self.error_message, error=True)
            return
        try:
            with job_lock(self.job):
                owner = (read_record(self.job) or {}).get('worker_run_id')
                if (self._worker_started and owner != self.run_id or
                        not self._worker_started and owner not in (self.run_id, self._prior_worker_id)):
                    raise JobBusyError(self.job)
                self._finalizing = True
                try:
                    self._finished_owned(code, exit_status)
                finally:
                    self._finalizing = False
        except JobBusyError as error:
            self._dispose_process()
            self.timing.finish(False)
            self._idle()
            self.show_result(str(error), error=True)
        except OSError as error:
            self._dispose_process()
            self.timing.finish(False)
            self._idle()
            self.show_result(f"Couldn't save the job state.\n{error}", error=True)

    def _finished_owned(self, code, exit_status):
        self._read_output()
        self._dispose_process()
        succeeded = not self.cancelled and code == 0 and exit_status == QProcess.ExitStatus.NormalExit
        if self.stage != 'fbx' or not succeeded:
            self._finish_timing(succeeded and self.completed_event)
        if self.cancelled:
            if self.stage in MUTATING_STAGES:
                self._update_record(state='cancelled')
            if self.stage == 'gem_postprocess':
                self._restore_postprocess_selection()
                self.show_result('Refinement cancelled. The unrefined result is still available.')
                return
            if self.stage == 'person_probe':
                self._show_source_range()
                self.show_result('Person search cancelled.')
                return
            if self.stage in ('person_track', 'person_prepare') + GEM_ANALYSIS_STAGES:
                # No resume: partial work is dropped once this finalization releases the job lock.
                QTimer.singleShot(0, lambda: self._restart_from_person('Analysis cancelled. Pick the person and start again.'))
                return
            self._idle()
            self.show_result('Job cancelled.')
            return
        if code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
            self._failed(self.error_message or "The job didn't finish. The error log has the details.")
            return
        try:
            if self.stage != 'fbx' and not self.completed_event:
                raise RuntimeError("Couldn't confirm that the job finished. Try again.")
            if self.stage == 'download':
                metadata = json.loads((self.job / 'download.json').read_text(encoding='utf-8'))
                self.source = self.job / 'download.mp4'
                if not self.source.is_file():
                    raise ValueError("Can't find the downloaded video file.")
                self.download_name = metadata['suggested_name']
                self._set_title(metadata['title'])
                self._update_record(source=str(self.source), title=metadata['title'])
                self._prepare_source_range()
            elif self.stage == 'video_index':
                self._show_source_range()
            elif self.stage == 'person_probe':
                self._after_person_probe()
            elif self.stage == 'person_track':
                tracking = read_json(self.job / 'person-tracking.json')
                inputs = read_json(self.job / 'gem/input.json')
                accepted_range = inputs.get('input_id') and inputs.get('tracking_id') == tracking.get('tracking_id')
                if tracking.get('status') == 'ready' or accepted_range:
                    self._launch_gem('gem_vitpose')
                else:
                    self._show_tracking_review()
            elif self.stage == 'person_prepare':
                self._launch_gem('gem_vitpose')
            elif self.stage in GEM_ANALYSIS_STAGES[:-1]:
                self._launch_gem(GEM_ANALYSIS_STAGES[GEM_ANALYSIS_STAGES.index(self.stage) + 1])
            elif self.stage == 'gem_preview':
                # Official correction is on by default; load_preview prepares it on first open.
                self._update_record(state='ready', error='', analysis_valid=True, backend=GEM_BACKEND, postprocess=True)
                self.load_preview()
            elif self.stage == 'gem_postprocess':
                self._apply_postprocess_selection(True)
            elif self.stage == 'inspect':
                self.load_preview()
                record = read_record(self.job)
                if self.process is None and record and record.get('last_export'):
                    self.show_result(f"Last saved file\n{record['last_export']}", success=True)
            elif self.stage == 'relink':
                identity = read_json(self.job / 'source.json')
                self.source = Path(identity['path'])
                self._update_record(source=str(self.source))
                self._idle()
                self.select_job(self.job)
            elif self.stage == 'gem_rig':
                self.export_stage = Path(tempfile.mkdtemp(prefix='export-', dir=self.job))
                self.progress_detail.setText('Writing the body model and animation to FBX.')
                variant = postprocess_cache.require_ready(self.job) if self.chosen_postprocess else self.job / 'gem'
                rig = variant / ('rig-' + self.chosen_space) / 'soma-rig.npz'
                self._launch('fbx', ROOT / '.deps/blender-python/Scripts/python.exe',
                             ['-u', str(ROOT / 'scripts/export_soma_fbx.py'), str(rig),
                              str(self.export_stage / (self.destination.stem + '.fbx'))])
            else:
                self._save_export()
        except Exception as error:
            if self.stage in ('gem_preview', 'inspect'):
                record = read_record(self.job)
                if record and not source_problem(record):
                    self._update_record(analysis_valid=False)
            self._failed(str(error))

    def load_preview(self, *, position=0):
        identity = validate_source(self.job)
        self.source = Path(identity['path'])
        record = read_record(self.job)
        is_gem = analysis_backend(record) == GEM_BACKEND
        enabled = is_gem and record.get('postprocess') is True
        if enabled and not postprocess_cache.ready(self.job):
            self._postprocess_prior = False
            self._postprocess_index = position
            self._busy('Preparing GEM-X refinement from the saved analysis')
            self._launch_gem('gem_postprocess')
            return
        variant = postprocess_cache.folder(self.job) if enabled else self.job
        metadata = json.loads((variant / 'inference.json').read_text(encoding='utf-8'))
        self.preview.load(self.source, variant / 'preview.npz' if enabled else preview_file(record), metadata)
        self.motion_view.load(self.preview.joints, self.preview.source_size)
        # Results analysed before the 3D preview existed show the video alone.
        self.motion_view.setVisible(len(self.preview.joints) == 2)
        self.space_button.setVisible(len(self.preview.joints) == 2)
        self.preview_postprocess = enabled
        self._load_meshes()
        self._sync_postprocess_toggle()
        self.postprocess_toggle.setVisible(is_gem)
        self.export_button.setVisible(is_gem)
        self.reanalyze_button.setVisible(True)
        self.reanalyze_button.setAccessibleName('Analyze again' if is_gem else 'New GEM-X analysis')
        self.reanalyze_button.setToolTip('Pick the range or person again for a new analysis. The current result is kept.'
                                         if is_gem else 'Start a new GEM-X analysis of this video')
        self.analysis_start_seconds = float(metadata.get('analysis_start_seconds', 0.))
        times = self.preview.timestamps
        caption = (f'{len(times):,} frames · {times[-1] - times[0]:.1f} s' if is_gem else
                   'Older analysis · Start a new GEM-X analysis to save FBX')
        if is_gem and (metadata.get('range_selected') or metadata.get('requested_range') and (
                metadata.get('start_mode') == 'manual' or
                metadata['requested_range'][1] < metadata.get('original_source_frames', metadata['requested_range'][1]))):
            caption += f' · analyzed from {timestamp(self.analysis_start_seconds)} · the FBX starts at 0 s'
        elif is_gem and self.analysis_start_seconds > 0:
            caption += f' · analyzed from {timestamp(self.analysis_start_seconds)}, where the person first appears'
        self.preview_caption.setText(caption)
        self.preview_caption.setToolTip(caption + '\nThe preview plays without sound.')
        self.slider.times = np.asarray(times, dtype=np.float64)
        self.slider.origin = float(self.slider.times[0])
        self.slider.setRange(0, len(self.preview.timestamps) - 1)
        position = min(max(0, position), len(self.preview.timestamps) - 1)
        self.slider.setValue(position)
        self.preview.seek(position)
        self._frame_changed(position)
        self.ready = True
        self._idle()

    def _idle(self):
        self.elapsed_timer.stop()
        self.add_button.setEnabled(True)
        self.library.setEnabled(True)
        self.export_button.setEnabled(self.ready and self.job is not None and analysis_backend(read_record(self.job)) == GEM_BACKEND)
        self.postprocess_toggle.setEnabled(self.export_button.isEnabled())
        self._sync_postprocess_toggle()
        self.refresh_history()
        if self.ready:
            self.pages.setCurrentWidget(self.preview_page)
        else:
            self.show_details()

    def _failed(self, message):
        self._finish_timing(False)
        # Keep the original diagnostic intact in history and the details dialog.
        if self.stage in MUTATING_STAGES:
            try:
                self._update_record(state='failed', error=message)
            except OSError:
                message += "\nThe job state couldn't be saved either. Check free space and permissions in the data folder."
        if self.stage == 'gem_postprocess':
            self._restore_postprocess_selection()
        self._idle()
        self.show_result(message, error=True)
        if self.pages.currentWidget() is self.detail_page:
            self.detail_message.setText(self.result_text.text())
            self.detail_error_button.show()
            self.result.hide()

    def _preview_error(self, message):
        self.ready = False
        self._update_record(analysis_valid=False)
        self._idle()
        self.show_result(f"Can't play the video.\n{message}", error=True)

    def choose_export(self):
        if not self.ready or self.process is not None or self.stopper is not None:
            return
        self.preview.pause()
        suggested = Path.home() / (self.download_name + '.fbx') if self.download_name else self.source.with_name(self.source.stem + '-motion.fbx')
        if self.preview_postprocess:
            suggested = suggested.with_name(suggested.stem + '-corrected.fbx')
        default = self.destination or suggested
        times = self.preview.timestamps
        summary = (f'{len(times):,} frames · {times[-1] - times[0]:.1f} s · '
                   f"GEM-X refinement {'on' if self.preview_postprocess else 'off'}")
        dialog = ExportDialog(self, default, self.motion_view.space, summary)  # Global unless 3D was switched to Camera
        if dialog.exec():
            self.start_export(dialog.path(), dialog.space())

    def _export_space(self):
        return (read_record(self.job) or {}).get('export_space') or self.history.default_export_space()

    def start_export(self, path, space=None):
        if not self.ready or self.process is not None or self.stopper is not None:
            return
        if analysis_backend(read_record(self.job)) != GEM_BACKEND:
            self.show_result('This is an older analysis. Start a new GEM-X analysis, then save the animation.')
            return
        try:
            validate_source(self.job)
        except ValueError as error:
            self.preview.clear()
            self.ready = False
            self._idle()
            self.show_result(str(error), error=True)
            return
        if self.preview_postprocess and not postprocess_cache.ready(self.job):
            self._postprocess_prior = False
            self._postprocess_index = max(self.preview.requested, 0)
            self._busy('Preparing GEM-X refinement again before saving')
            self._launch_gem('gem_postprocess')
            return
        destination = Path(path).resolve()
        if destination.suffix.lower() != '.fbx':
            destination = destination.with_suffix('.fbx')
            if destination.exists():
                answer = QMessageBox.question(self, 'Overwrite file', f'Overwrite {destination.name}?')
                if answer != QMessageBox.StandardButton.Yes:
                    return
        if (destination.is_reserved() or not destination.stem.strip() or any(c in destination.stem for c in '<>:"/\\|?*')
                or destination.stem.endswith((' ', '.'))):
            self.show_result('Check the file name.')
            return
        if not destination.parent.is_dir():
            self.show_result("The save folder doesn't exist.")
            return
        self.destination = destination
        self.result.hide()
        self._busy('Exporting the animation')
        self.chosen_space = space or self._export_space()
        self.chosen_postprocess = self.preview_postprocess
        self._launch_gem('gem_rig')

    def _save_export(self):
        generated = self.export_stage / (self.destination.stem + '.fbx')
        report_path = generated.with_suffix('.export.json')
        report = json.loads(report_path.read_text(encoding='utf-8'))
        with generated.open('rb') as stream:
            signature = b'Kaydara FBX Binary  \x00'
            if (stream.read(len(signature)) != signature or report['frames'] < 2
                    or report['bones'] != 78 or report.get('pipeline') != 'gem-soma'
                    or report.get('postprocess') is not self.chosen_postprocess
                    or self.chosen_postprocess and report.get('postprocess_method') != postprocess_cache.METHOD
                    or report.get('coordinate_space') != self.chosen_space):
                raise ValueError("Couldn't verify the finished FBX.")
        # Publish only a complete result. Cancellation or failed export preserves existing files.
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(prefix='.mocap-', suffix='.tmp',
                                             dir=self.destination.parent, delete=False) as file:
                temporary = Path(file.name)
                with generated.open('rb') as source:
                    shutil.copyfileobj(source, file)
            os.replace(temporary, self.destination)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()
        self._update_record(state='ready', error='', last_export=str(self.destination), export_space=self.chosen_space,
                            last_export_postprocess=self.chosen_postprocess)
        self.history.set_default_export_space(self.chosen_space)
        self._load_meshes()
        self._show_space(self.chosen_space)  # land on the mesh just saved
        self._finish_timing(True)
        self._idle()
        correction = 'refinement on' if self.chosen_postprocess else 'refinement off'
        self.show_result(f'Animation saved · {self.chosen_space.title()} · {correction}\n{self.destination}', success=True)

    def show_result(self, text, *, error=False, success=False):
        if error:
            self.error_details = str(text)
        self.result_text.setText(error_summary(text, self.stage) if error else text)
        metrics = self.result_text.fontMetrics()
        self.result_text.setMinimumWidth(min(560, max(map(metrics.horizontalAdvance, self.result_text.text().splitlines() or ['']), default=0) + 1))
        mark = ('alert', theme.BAD) if error else ('check', theme.ACCENT) if success else None
        self.result_icon.setVisible(mark is not None)
        if mark:
            self.result_icon.setPixmap(theme.icon(*mark).pixmap(16, 16))
        self.folder_button.setVisible(success)
        self.log_button.setVisible(error)
        self.result.show()

    def _timing_work(self):
        if self.job is None:
            return {}, 0, 0
        info = read_json(self.job / 'gem/input.json')
        target = read_json(self.job / 'person-target.json')
        timeline = read_json(self.job / 'source-timeline.json')
        requested = read_json(self.job / 'analysis-range.json')
        shape = info or target or timeline
        first = target.get('frame_index', requested.get('start_frame', 0))
        end = requested.get('end_frame', timeline.get('frames', 0))
        raw = max(0, end - first)
        if requested:
            duration = requested['last_timestamp'] - target.get('timestamp', requested['start_timestamp'])
            sampled = int(duration * 30 + 1e-5) + 1
        else:
            sampled = 0
        return shape, raw, info.get('frames', sampled)

    def _predict_sequence(self, stages, *, raw=None, sampled=None):
        info, source_frames, gem_frames = self._timing_work()
        raw = source_frames if raw is None else raw
        sampled = gem_frames if sampled is None else sampled
        predictions = []
        for stage in stages:
            units = raw if stage == 'person_track' else sampled
            context = self.timing_history.context(stage, info.get('width', 0), info.get('height', 0))
            value = self.timing_history.predict(stage, units, context)
            if value is None and stage == 'gem_postprocess':
                continue  # ponytail: no correction history yet counts as zero rather than hiding the whole estimate
            if value is None:
                return None
            predictions.append(value)
        return sum(predictions)

    def _finish_timing(self, success):
        if not self.timing.running:
            return
        try:
            elapsed = self.timing.finish(success)
            if self.job is not None and self.stage in MUTATING_STAGES:
                record = read_record(self.job) or {}
                totals = record.get('timing_totals', {})
                totals[self._timing_scope] = self._elapsed_base + elapsed
                self.history.update(self.job, timing_totals=totals)
                self._elapsed_base += elapsed
        except OSError:
            # Estimation records must not prevent a completed analysis from being used.
            self.timing.running = False

    def _elapsed(self):
        title = {'analysis': 'analysis', 'download': 'download', 'export': 'export'}[self._timing_scope]
        self.eta_label.setToolTip(f'Total {title} time {timestamp(self._elapsed_base + self.timing.elapsed)}')
        if not self.timing.running or self.stage == 'person_probe':
            self.eta_label.setText('')
            return
        remaining = self.timing.remaining()
        if self.timing.total > 0 and self.timing.completed >= self.timing.total:
            self.eta_label.setText('Saving…')
            return
        if remaining is None:
            self.eta_label.setText('Estimating time left')
            return
        later = None
        if self.stage in CHAIN_STAGES and not self.timing.review_needed:
            later = self._predict_sequence(CHAIN_STAGES[CHAIN_STAGES.index(self.stage) + 1:])
        elif self.stage == 'gem_rig':
            later = self._predict_sequence(['fbx'])
        self.eta_label.setText(pretty_duration(remaining + later) + ' left' if later is not None else
                               'This step: ' + pretty_duration(remaining) + ' left')

    def _frame_changed(self, index):
        if not self.slider.isSliderDown():
            self.slider.blockSignals(True)
            self.slider.setValue(index)
            self.slider.blockSignals(False)
        times = self.preview.timestamps
        if len(times):
            self.slider.position = index
            self.slider.update()
            self.time_label.setText(timecode(timestamp(times[index]), timestamp(times[-1])))
            self.time_label.setToolTip(f'Frame {index + 1:,} of {len(times):,}' + (
                f' · source video {timestamp(self.analysis_start_seconds + times[index])}' if self.analysis_start_seconds > 0 else ''))

    def _seek(self, index):
        self.preview.pause()
        self.preview.seek(index)

    def _skeleton_toggled(self, checked):
        self.preview.show_skeleton = checked
        self.preview.update()

    def cancel(self):
        if self.process is not None and not self.cancelled:
            self.cancelled = True
            self.cancel_button.setEnabled(False)
            self.cancel_button.setText('Cancelling…')
            if sys.platform == 'win32' and self.process.processId():
                # Windows venv redirectors and download runtimes can create child processes.
                # Stop only this job's tree so a cancelled GPU worker cannot outlive its UI job.
                target = self.process
                self.stopper = QProcess(self)
                stopper = self.stopper

                def fallback(*args):
                    if self.process is target:
                        target.kill()

                def finished(*args):
                    fallback()
                    if self.stopper is stopper:
                        self.stopper = None
                    stopper.deleteLater()
                    pending, self._pending_finish = self._pending_finish, None
                    if pending:
                        process, run_id, code, status = pending
                        self._worker_signal(process, run_id, self._finished, code, status)

                stopper.errorOccurred.connect(lambda error: finished() if error == QProcess.ProcessError.FailedToStart else fallback())
                stopper.finished.connect(finished)
                stopper.start('taskkill.exe', ['/PID', str(target.processId()), '/T', '/F'])
            else:
                self.process.kill()

    def open_output(self):
        if self.destination is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.destination.parent)))

    def open_log(self):
        details = self.error_details
        if not details and self.job:
            details = (read_record(self.job) or {}).get('error', '')
        dialog = QDialog(self)
        dialog.setWindowTitle('Error details')
        dialog.resize(720, 460)
        layout = QVBoxLayout(dialog)
        summary = label(error_summary(details, self.stage))
        summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(summary)
        diagnostic = QPlainTextEdit(details or 'No further error information.')
        diagnostic.setReadOnly(True)
        diagnostic.setAccessibleName('Error details')
        layout.addWidget(diagnostic, 1)
        actions = QHBoxLayout()
        log_path = self.job / f'{self.stage}.log' if self.job and self.stage else None
        if log_path and log_path.is_file():
            actions.addWidget(button('Open full log', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_path)))))
        actions.addStretch()
        actions.addWidget(button('Close', dialog.accept))
        layout.addLayout(actions)
        dialog.exec()

    def closeEvent(self, event):
        if self.process is not None:
            answer = QMessageBox.question(self, 'Quit', 'Cancel the running job and close the app?')
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.cancel()
            process = self.process
            process.waitForFinished(5000)
        self._clear_range_players()
        self.preview.clear()
        self.thumbnails.stop()
        if self.stopper is not None:
            self.stopper.waitForFinished(5000)
        event.accept()


def main():
    application = QApplication(sys.argv)
    application.setApplicationName('Video2FBX')
    jobs = JOBS_ROOT
    jobs.mkdir(parents=True, exist_ok=True)
    # A single owner keeps saved job states consistent across app restarts.
    lock = QLockFile(str(jobs / 'app.lock'))
    if not lock.tryLock(0):
        QMessageBox.information(None, 'Video2FBX', 'Video2FBX is already running. Use the open window.')
        return 0
    window = MocapWindow()
    window.show()
    return application.exec()
