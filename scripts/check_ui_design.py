"""Design contracts for the Apple Music-style UI. Offscreen; no video decoding or inference."""
import json
import atexit
import os
from pathlib import Path
import shutil
import sys
import tempfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QImage, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QFrame, QLabel, QProgressBar, QPushButton, QToolButton, QWidget

app = QApplication.instance() or QApplication([])
from mocap import theme
from mocap.desktop import MocapWindow

CHECKS = []
FOLDERS = []
atexit.register(lambda: [shutil.rmtree(f, ignore_errors=True) for f in FOLDERS])


def scratch():
    FOLDERS.append(Path(tempfile.mkdtemp(prefix='ui-design-', dir=ROOT / 'output')))
    return FOLDERS[-1]


def icon_centred(field):
    """The leading icon button (QLineEditIconButton) sits on the field's vertical centre."""
    button = field.findChildren(QToolButton)[0]
    assert abs(button.geometry().center().y() - field.rect().center().y()) <= 1, (button.geometry(), field.rect())


def check(function):
    CHECKS.append(function)
    return function


def new_window():
    """Empty library in a throwaway folder under output/; nothing is analysed."""
    folder = scratch()
    window = MocapWindow(jobs_root=folder / 'jobs', restore_selection=False)
    window.resize(1260, 820)
    window.show()
    app.processEvents()
    return window


def frame(colour='#ff0000', width=160, height=90):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(colour))
    return image


def render(widget, background=None):
    """Paint `widget` alone onto a transparent (or coloured) image, without the palette fill."""
    image = QImage(widget.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(background) if background else Qt.GlobalColor.transparent)
    widget.render(image, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    return image


@check
def theme_foundation():
    assert theme.load_fonts(), f'{theme.FONT_FILE} did not register'
    font = QApplication.font()
    assert font.family() == 'Pretendard Variable' and font.featureValue(QFont.Tag('tnum')) == 1
    metrics = QFontMetrics(font)
    assert metrics.horizontalAdvance('1') == metrics.horizontalAdvance('0'), 'digits must be tabular'
    for name in theme._PATHS:
        image = theme.icon(name).pixmap(16, 16).toImage()
        assert any(image.pixelColor(x, y).alpha() for x in range(image.width()) for y in range(image.height())), name
    toggle = theme.toggle_icon('skel')
    on = toggle.pixmap(18, 18, QIcon.Mode.Normal, QIcon.State.On).toImage()
    off = toggle.pixmap(18, 18, QIcon.Mode.Normal, QIcon.State.Off).toImage()
    assert on != off
    area = theme.fit(QRectF(0, 0, 640, 400), 16, 9)
    assert area.left() >= 32 and area.bottom() <= 382 and abs(area.width() / area.height() - 16 / 9) < 1e-6
    return 'Pretendard with tabular digits; every icon renders; toggle icons change colour; card fit keeps margins'


@check
def stage_shell():
    from mocap.person_widgets import PersonCanvas
    from mocap.preview import VideoPreview
    from mocap.stage_widgets import Stage
    stage = Stage()
    stage.resize(400, 300)
    stage.set_frame(frame())
    QTest.qWait(400)
    centre = stage.grab().toImage().pixelColor(200, 110)
    assert centre.red() > centre.green() + 40, centre.name()
    for widget in (VideoPreview(), PersonCanvas()):
        widget.resize(640, 400)
        widget.image = frame()
        image = render(widget)
        assert image.pixelColor(1, 1).alpha() == 0, type(widget).__name__
        assert image.pixelColor(320, 200).red() > 200, type(widget).__name__
    window = new_window()
    assert window.sidebar.isAncestorOf(window.add_button) and window.pages.parentWidget() is window.backdrop
    window.pages.setCurrentWidget(window.range_page)
    app.processEvents()
    assert window.steps.height() < 52 and window.steps.y() > 0, window.steps.geometry()
    assert [text.isVisibleTo(window.steps) for _, _, text, _ in window.step_items] == [True, False, False, False]
    window.close()
    return 'frame-coloured backdrop; video corners left to the backdrop; brand and add in the sidebar; only the current step is named'


@check
def library_rows():
    from mocap.library_widgets import Equalizer, LibraryRow
    job = str(ROOT / 'output' / 'ui-design-no-such-job')
    base = dict(job=job, title='walk.mp4', kind='youtube', created_at=0, source='', url='https://example.com/v', backend='gem-x')
    done, waiting, running = (LibraryRow(dict(base, state='incomplete')), LibraryRow(dict(base, state='awaiting_person')),
                              LibraryRow(dict(base, state='analyzing'), job))  # keep the rows alive: Qt deletes children with them
    assert done.status is None and waiting.status.objectName() == 'dot' and isinstance(running.status, Equalizer)
    row = LibraryRow(dict(base, state='failed'))
    assert row.toolTip().splitlines()[0] == 'Failed' and row.meta.text().startswith('YouTube · ')
    row.set_thumbnail(frame())
    thumb = row.thumb.pixmap().toImage()
    assert thumb.pixelColor(0, 0).alpha() == 0 and thumb.pixelColor(thumb.width() // 2, thumb.height() // 2).red() > 200
    return 'no mark when done, a dot when waiting on you, bars while running; status words in the tooltip; rounded thumbnails'


@check
def range_controls():
    from mocap.range_widgets import RangePlayer, RangeTimeline
    from mocap.stage_widgets import Floating
    player = RangePlayer(guided=True)
    assert not player.reset_button.text() and player.reset_button.accessibleName() and not hasattr(player, 'start_button')
    assert player.play.objectName() == 'play' and player.extras.indexOf(player.reset_button) >= 0
    flagged = RangeTimeline(flags=True)
    flagged.resize(600, flagged.height())
    flagged.times = np.linspace(0, 10, 101)
    flagged.selected, flagged.marked = (20, 60), (True, False)
    image = render(flagged, theme.STAGE)
    start, end = image.pixelColor(round(flagged.x(20)) + 5, 6), image.pixelColor(round(flagged.x(60)) - 5, 6)
    # A set flag is solid accent; an unset one is faint.
    assert flagged.height() > 28 and start.red() > 200 and start.green() < 90 and 60 < end.red() < 160, (start.name(), end.name())
    timeline = RangeTimeline()
    timeline.resize(600, timeline.height())
    timeline.times = np.linspace(0, 10, 101)
    timeline.selected, timeline.marked, timeline.position = (20, 60), (True, True), 40
    image = render(timeline, theme.STAGE)
    inside, outside = image.pixelColor(round(timeline.x(30)), 14), image.pixelColor(round(timeline.x(80)), 14)
    assert inside.red() > 200 and inside.green() < 90 and outside.red() < 120, (inside.name(), outside.name())
    tracked = RangeTimeline()
    tracked.resize(600, tracked.height())
    tracked.times = np.linspace(0, 10, 101)
    tracked.tracking, tracked.intervals, tracked.selected = True, [(10, 30), (60, 90)], (0, 0)
    image = render(tracked, theme.STAGE)
    good, gap = image.pixelColor(round(tracked.x(20)), 14), image.pixelColor(round(tracked.x(45)), 14)
    assert abs(good.green() - gap.green()) > 20 and gap.red() > 120 and gap.blue() < 80, (good.name(), gap.name())
    host, text = QWidget(), QLabel()
    host.setFixedSize(500, 200)
    text.setObjectName('pill')
    Floating(host, text)
    host.show()
    assert text.isHidden()
    text.setText('a much longer message than before')
    text.show()
    app.processEvents()
    assert text.width() == text.sizeHint().width() and abs(text.x() + text.width() / 2 - host.width() / 2) <= 1, (text.geometry(), text.sizeHint())
    host.close()
    window = new_window()
    assert window.range_title.objectName() == 'pill' and window.range_title.parentWidget() is window.range_player.preview
    assert window.range_player.actions.indexOf(window.range_confirm) >= 0
    assert window.review_player.actions.indexOf(window.tracking_range_start) >= 0
    window.close()
    return 'draggable flags (solid when set, faint when not); accent range on a thin track; guided step as a pill over the video'


@check
def person_pick():
    from mocap.person_widgets import PersonCanvas, PersonChips
    candidates = [{'bbox': [20, 20, 120, 170]}, {'bbox': [200, 40, 260, 170]}]
    chips = PersonChips()
    chips.load(frame('#335577', 320, 180), candidates)
    picked = []
    chips.selected.connect(picked.append)
    QTest.mouseClick(chips.buttons[1], Qt.MouseButton.LeftButton)
    chips.choose(1)
    assert picked == [1] and [b.isChecked() for b in chips.buttons] == [False, True]
    assert chips.buttons[0].accessibleName() == 'Person 1'
    readonly = PersonCanvas(interactive=False)
    assert readonly.pulse.interval() == 60
    window = new_window()
    assert window.person_title.objectName() == 'pill' and window.person_title.parentWidget() is window.person_canvas
    assert not window.person_back.text() and window.person_start.text() == 'Analyze'
    window.close()
    return 'round candidate chips mirror the box pick; prompt as a pill; running analysis pulses the chosen box'


@check
def progress_ring():
    from mocap.stage_widgets import ProgressRing
    ring = ProgressRing()
    ring.set_stage(3, 6)
    ring.setRange(0, 100)
    ring.setValue(50)
    assert abs(ring.fraction() - 3.5 / 6) < 1e-9
    ring.setRange(0, 0)
    assert ring.busy() and not ring.spinner.isActive()  # hidden rings never spin
    clicked = []
    ring.clicked.connect(lambda: clicked.append(True))
    QTest.mouseClick(ring, Qt.MouseButton.LeftButton)
    assert clicked
    window = new_window()
    assert window.progress is window.cancel_button and not window.progress_page.findChildren(QProgressBar)
    window.close()
    return 'one ring for the whole job: finished stages plus the running share; the middle square cancels'


@check
def result_page():
    window = new_window()
    assert window.skeleton.isCheckable() and window.skeleton.isChecked() and not window.skeleton.text()
    assert window.postprocess_toggle.isCheckable() and not window.postprocess_toggle.isChecked()
    assert window.export_button.text() == 'Save FBX' and window.reanalyze_button.accessibleName()
    window.show_result('Animation saved: a.fbx', success=True)
    assert window.folder_button.isVisibleTo(window.result) and not window.log_button.isVisibleTo(window.result)
    long_line = 'C:\\Users\\someone\\Desktop\\a very long folder name\\clip-motion.fbx'
    window.show_result('Animation saved · a.fbx\n' + long_line, success=True)
    app.processEvents()
    advance = max(window.result_text.fontMetrics().horizontalAdvance(t) for t in window.result_text.text().splitlines())
    assert window.result_text.width() >= min(560, advance), (window.result_text.width(), advance)
    window.show_result('boom', error=True)
    assert window.log_button.isVisibleTo(window.result) and window.result_icon.isVisibleTo(window.result)
    window.close()
    return 'skeleton and refinement as accent toggles; Save FBX pill; result as a pill with one follow-up'


@check
def export_sheet():
    from mocap.export_dialog import SPACES, ExportDialog
    folder = scratch()
    host = new_window()
    dialog = ExportDialog(host, folder / 'clip-motion.fbx', 'camera', '10 frames · 0.3 s')
    dialog.show()
    app.processEvents()
    icon_centred(dialog.name)
    assert dialog.space() == 'camera' and dialog.description.text() == SPACES[1][2]
    QTest.mouseClick(dialog.spaces['global'], Qt.MouseButton.LeftButton)
    assert dialog.space() == 'global' and dialog.description.text() == SPACES[0][2]
    dialog.name.setText('take')
    assert dialog.path() == folder / 'take.fbx'
    dialog.close()
    host.close()
    return 'segmented Global/Camera with one live description; file name and folder fields with icons'


@check
def empty_and_detail():
    window = new_window()
    drop = window.drop
    icon_centred(drop.url_input)
    assert drop.url_button.parent() is drop.url_input and not drop.url_button.text() and not drop.url_button.isEnabled()
    drop.url_input.setText('https://example.com/a.mp4')
    assert drop.url_button.isEnabled()
    assert not [label for label in drop.findChildren(QLabel) if label.text() == 'or']
    assert window.detail_icon.objectName() == 'alert' and window.retry_button.objectName() == 'primary'
    assert window.detail_page.findChild(QFrame, 'deck') is None and window.detail_page.findChild(QFrame, 'actions') is None
    window.close()
    return 'drop tile, Open file pill and a link capsule with its send button; centred detail with icon and pill actions'


@check
def accessible_names():
    window = new_window()
    icon_only = {'icon', 'solid', 'play', 'send', 'chip'}
    unnamed = [type(b).__name__ + ':' + b.objectName() for b in window.findChildren(QAbstractButton)
               if b.objectName() in icon_only and not b.text() and not b.accessibleName()]
    assert not unnamed, unnamed
    assert window.progress.accessibleName() == 'Cancel'
    window.close()
    return 'every icon-only button has an accessible name and a tooltip-backed meaning'


if __name__ == '__main__':
    print('UI_DESIGN_PASS', json.dumps({'passed': True, 'checks': [function() for function in CHECKS]}, ensure_ascii=False))
