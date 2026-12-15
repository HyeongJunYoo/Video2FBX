"""Record the README step clips by driving the real app.

The app runs offscreen with an empty job folder. QTest clicks and drags the real widgets, a drawn
cursor shows where, and each step becomes OUT/<step>.mp4 and an animated OUT/<step>.webp (GitHub
READMEs play WebP inline, at about a seventh of a GIF's size). Needs ffmpeg on PATH.
The FBX is saved next to VIDEO and the folder is shown on screen, so keep VIDEO in a neutral folder.

    .venv/Scripts/python.exe scripts/record_readme_demo.py D:/Video2FBX-demo/jumping-jacks.mp4 OUT
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PySide6.QtCore import QMimeData, QPoint, QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QImage, QPainter, QPen, QPolygonF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from mocap.desktop import MocapWindow

FPS = 12
SIZE = (1160, 780)
WIDTH = 860
ARROW = [(0, 0), (0, 17), (4.5, 13), (7.5, 20), (10, 19), (7, 12), (12.5, 12)]


def ease(t):
    return t * t * (3 - 2 * t)


class Recorder:
    def __init__(self, window, out):
        self.window, self.out = window, out
        self.cursor = QPointF(window.width() * .82, window.height() * .8)
        self.pressed = False
        self.chip = ''
        self.timer = QTimer()
        self.timer.timeout.connect(self.frame)

    def start(self, name, speed=1):
        """speed > 1 records a time-lapse: one frame every `speed` frame intervals."""
        self.name, self.frames = name, 0
        self.encoder = subprocess.Popen(
            ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgra', '-s', '%dx%d' % SIZE,
             '-r', str(FPS), '-i', '-', '-c:v', 'libx264', '-crf', '16', '-pix_fmt', 'yuv420p',
             str(self.out / f'{name}.mp4')], stdin=subprocess.PIPE)
        self.timer.start(round(1000 / FPS * speed))
        self.frame()

    def pace(self, speed):
        self.timer.setInterval(round(1000 / FPS * speed))

    def stop(self, seconds=None):
        """seconds: squeeze the clip to this length (for time-lapses of unknown duration)."""
        self.timer.stop()
        self.encoder.stdin.close()
        self.encoder.wait()
        squeeze = f'setpts=PTS*{seconds / (self.frames / FPS):.4f},' if seconds else ''
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(self.out / f'{self.name}.mp4'),
                        '-vf', f'{squeeze}fps={FPS},scale={WIDTH}:-1:flags=lanczos', '-c:v', 'libwebp_anim',
                        '-lossless', '0', '-q:v', '70', '-compression_level', '6', '-loop', '0',
                        str(self.out / f'{self.name}.webp')], check=True)

    def dialog_origin(self, dialog):
        """Modal dialogs are separate windows offscreen; draw them centred over the app."""
        return QPoint((self.window.width() - dialog.width()) // 2, (self.window.height() - dialog.height()) // 2)

    def frame(self):
        image = self.window.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dialog = QApplication.activeModalWidget()
        if dialog is not None and dialog is not self.window:
            painter.drawPixmap(self.dialog_origin(dialog), dialog.grab())
        if self.pressed:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 70))
            painter.drawEllipse(self.cursor, 15, 15)
        if self.chip:
            box = QRectF(self.cursor + QPointF(14, 18), painter.fontMetrics().size(0, self.chip).toSizeF()).adjusted(-8, -5, 8, 5)
            painter.setPen(QPen(QColor(255, 255, 255, 90), 1))
            painter.setBrush(QColor(40, 40, 46, 230))
            painter.drawRoundedRect(box, 6, 6)
            painter.setPen(QColor(235, 235, 240))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self.chip)
        painter.setPen(QPen(QColor(0, 0, 0), 1.3))
        painter.setBrush(QColor(255, 255, 255))
        painter.drawPolygon(QPolygonF([self.cursor + QPointF(x, y) * 1.15 for x, y in ARROW]))
        painter.end()
        self.encoder.stdin.write(bytes(image.constBits()))
        self.frames += 1

    def hold(self, seconds):
        QTest.qWait(round(seconds * 1000))

    def to_window(self, widget, point):
        top = widget.window()
        offset = QPointF(self.dialog_origin(top)) if top is not self.window else QPointF()
        return offset + QPointF(widget.mapTo(top, point))

    def move(self, widget, point, seconds=.6):
        start, end = QPointF(self.cursor), self.to_window(widget, point)
        steps = max(1, round(seconds * 60))
        for step in range(1, steps + 1):
            self.cursor = start + (end - start) * ease(step / steps)
            QTest.qWait(16)

    def click(self, widget, point=None, *, opens=None):
        """opens: called once the click has opened a modal dialog (the click blocks until it closes)."""
        point = point or widget.rect().center()
        self.move(widget, point)
        self.pressed = True
        self.hold(.12)
        self.pressed = False
        if opens:
            QTimer.singleShot(300, opens)
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=point)
        self.hold(.25)

    def drag(self, widget, a, b, seconds=1.):
        self.move(widget, a)
        QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=a)
        self.pressed = True
        steps = max(1, round(seconds * 60))
        for step in range(1, steps + 1):
            t = ease(step / steps)
            point = QPoint(round(a.x() + (b.x() - a.x()) * t), round(a.y() + (b.y() - a.y()) * t))
            QTest.mouseMove(widget, point)
            self.cursor = self.to_window(widget, point)
            QTest.qWait(16)
        QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=b)
        self.pressed = False


def wait(window, predicate, seconds):
    deadline = time.monotonic() + seconds
    while not predicate():
        QTest.qWait(50)
        if time.monotonic() > deadline:
            raise TimeoutError(f'Timed out. On screen: {window.result_text.text()!r}')


def idle_on(window, page):
    return window.process is None and window.stopper is None and window.pages.currentWidget() is page


def main():
    video, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(video.parent.glob(video.stem + '-motion*.fbx')):
        sys.exit(f'Remove the earlier {video.stem}-motion*.fbx next to the video first.')
    app = QApplication([])
    app.setApplicationName('Video2FBX')
    window = MocapWindow(Path(tempfile.mkdtemp(prefix='readme-demo-')), restore_selection=False)
    window.resize(*SIZE)
    window.show()
    QTest.qWait(500)
    rec = Recorder(window, out)

    rec.start('1-input')
    rec.hold(.8)
    rec.chip = video.name
    drop = window.drop
    rec.move(drop, drop.rect().center(), 1.2)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(video))])
    centre = drop.rect().center()
    buttons, keys = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    QApplication.sendEvent(drop, QDragEnterEvent(centre, Qt.DropAction.CopyAction, mime, buttons, keys))
    rec.hold(.6)
    rec.chip = ''
    QApplication.sendEvent(drop, QDropEvent(QPointF(centre), Qt.DropAction.CopyAction, mime, buttons, keys))
    player = window.range_player
    wait(window, lambda: idle_on(window, window.range_page) and not player.preview.image.isNull(), 120)
    rec.hold(1.2)
    rec.stop()

    rec.start('2-range')
    rec.hold(.8)
    timeline, frames = player.slider, len(player.times)
    flag = lambda index, side: QPoint(round(timeline.x(index)) + 5 * side, 6)
    rec.drag(timeline, flag(player.selection[0], 1), flag(int(frames * .3), 1))
    rec.hold(.6)
    rec.drag(timeline, flag(player.selection[1], -1), flag(int(frames * .62), -1))
    rec.hold(.6)
    rec.click(player.play)
    wait(window, lambda: not player.preview.playing, 60)
    rec.hold(.8)
    rec.click(window.range_confirm)
    rec.hold(.6)
    rec.stop()

    canvas = window.person_canvas
    wait(window, lambda: idle_on(window, window.person_page) and canvas.candidates, 600)
    rec.start('3-person')
    rec.hold(1)
    box = min(canvas.candidates, key=lambda c: c['bbox'][0])['bbox']  # the person on the left
    area = canvas.area()
    rec.click(canvas, QPoint(round(area.left() + (box[0] + box[2]) / 2 / canvas.image.width() * area.width()),
                             round(area.top() + (box[1] + box[3]) / 2 / canvas.image.height() * area.height())))
    rec.hold(.8)
    rec.click(window.person_start)
    rec.hold(1.2)
    rec.stop()

    rec.start('4-analyze', speed=4)
    while not (idle_on(window, window.preview_page) and window.ready):
        wait(window, lambda: idle_on(window, window.preview_page) and window.ready
             or idle_on(window, window.tracking_review_page) or window.result_icon.isVisible()
             and window.process is None and not window.ready and window.pages.currentWidget() is not window.progress_page,
             1800)
        if idle_on(window, window.tracking_review_page):
            rec.click(window.tracking_range_start)
        elif not window.ready:
            raise RuntimeError(f'Analysis stopped: {window.result_text.text()!r}')
    rec.hold(2)
    rec.stop(seconds=8)

    rec.start('5-preview')
    rec.hold(1)
    rec.click(window.play_button)
    rec.hold(3.5)
    rec.click(window.space_button)  # Camera
    rec.hold(2.5)
    rec.click(window.space_button)  # back to Global
    rec.hold(1.5)
    rec.stop()

    def save_sheet():
        dialog = QApplication.activeModalWidget()
        rec.hold(1.5)
        rec.click(next(b for b in dialog.findChildren(QPushButton) if b.text() == 'Save'))

    rec.start('6-save')
    rec.hold(.8)
    rec.click(window.export_button, opens=save_sheet)
    rec.pace(4)  # the export wait plays at 4x
    wait(window, lambda: idle_on(window, window.preview_page) and window.result.isVisible(), 900)
    rec.pace(1)
    rec.hold(3)
    rec.stop()

    rec.start('7-mesh')  # the saved space now plays as the SOMA mesh in the 3D view
    rec.hold(.8)
    rec.click(window.play_button)
    rec.hold(4.5)
    rec.stop()
    window.close()
    print('README_DEMO_DONE', out, flush=True)


if __name__ == '__main__':
    main()
