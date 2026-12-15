"""Exercise source ranges and four-interval review with real decoded VFR pixels."""
from fractions import Fraction
import json
import os
from pathlib import Path
import sys
import tempfile
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import av
import numpy as np
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QSlider
from PySide6.QtCore import QPoint, Qt
from mocap.desktop import MocapWindow
from mocap.history import content_hash, read_json, read_record, write_json
from mocap.person_tracking import fingerprint, select_candidate
from mocap.video_range import load_timeline, save_range


def wait(predicate, seconds=30):
    deadline = time.monotonic() + seconds
    while not predicate():
        QApplication.processEvents()
        QTest.qWait(10)
        if time.monotonic() > deadline:
            raise TimeoutError('Range UI timed out')


def pixels(image):
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width()*3].reshape(image.height(), image.width(), 3).copy()


def make_video(path, fps=60, variable=True):
    with av.open(str(path), 'w') as container:
        stream = container.add_stream('libx264', rate=fps)
        stream.width, stream.height = 192, 128
        stream.pix_fmt = 'yuv420p'
        stream.options = {'crf': '15', 'preset': 'fast'}
        pts = fps * 3
        for i in range(120):
            rgb = np.zeros((128, 192, 3), np.uint8)
            rgb[:, :, :] = (i*2, (i*7) % 255, (i*11) % 255)
            rgb[20:100, i: i+12] = 255
            frame = av.VideoFrame.from_ndarray(rgb, format='rgb24')
            frame.pts, frame.time_base = pts, Fraction(1, fps)
            pts += 2 if variable and i % 3 == 0 else 1
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    with av.open(str(path)) as container:
        frames = list(container.decode(video=0))
        return [frame.to_ndarray(format='rgb24') for frame in frames], np.array([float(frame.time) for frame in frames])


def main():
    app = QApplication([])
    artifacts = ROOT / 'output/range-ui-check'
    artifacts.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='case-', dir=artifacts))
    video = folder / '구간 VFR.mp4'
    expected, timestamps = make_video(video)
    original_hash = content_hash(video)
    assert timestamps[0] > 0 and len(np.unique(np.round(np.diff(timestamps), 6))) > 1
    window = MocapWindow(folder / 'library', restore_selection=False)
    window.show()
    try:
        window.start_analysis(video)
        wait(lambda: window.process is None)
        assert window.pages.currentWidget() is window.range_page, window.result_text.text()
        job = window.job
        times, info = load_timeline(job)
        assert np.array_equal(times, timestamps)
        player = window.range_player
        assert player.slider is player.overview and len(player.findChildren(QSlider)) == 1
        assert len([b for b in window.range_page.findChildren(QPushButton) if b.isVisible()]) == 2  # reset and Next
        timeline = player.slider
        def drag(start, end):
            QTest.mousePress(timeline, Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(timeline, end)
            QTest.mouseRelease(timeline, Qt.MouseButton.LeftButton, pos=end)
        def click_frame(index):
            point = QPoint(round(timeline.x(index)), timeline.track_y)
            assert timeline.index_at(point.x()) == index
            QTest.mouseClick(timeline, Qt.MouseButton.LeftButton, pos=point)
            wait(lambda: player.preview.index == index and not player.preview.image.isNull())
        # Time-based clicks, keyboard steps and dragging preserve the selected range.
        selected = player.selection
        click_frame(20)
        assert np.array_equal(pixels(player.preview.image), expected[20])
        QTest.keyClick(timeline, Qt.Key.Key_Right)
        wait(lambda: player.preview.index == 21)
        assert np.array_equal(pixels(player.preview.image), expected[21])
        drag(QPoint(round(timeline.x(21)), timeline.track_y), QPoint(round(timeline.x(80)), timeline.track_y))
        wait(lambda: player.preview.index == 80)
        assert player.selection == selected and np.array_equal(pixels(player.preview.image), expected[80])
        QTest.keyClick(timeline, Qt.Key.Key_O)
        assert player.automatic and player.selection[1] == 81
        click_frame(15);QTest.keyClick(timeline, Qt.Key.Key_I)
        assert not player.automatic and player.selection[0] == 15
        selected = player.selection
        player.speed.menu().actions()[0].trigger()
        assert player.speed.text() == '0.25×' and player.preview.speed == .25 and player.selection == selected
        player.set_speed(1.)
        # Flags: drag the start, then the end; the preview follows the frame under the flag.
        player.reset_selection()
        flag = lambda index, side: QPoint(round(timeline.x(index)) + 5 * side, 6)
        drag(flag(player.selection[0], 1), flag(30, 1))
        wait(lambda: player.preview.index == 30 and not player.preview.image.isNull())
        assert player.selection == (30, player.base[1]) and player.start_explicit and not player.end_explicit
        assert np.array_equal(pixels(player.preview.image), expected[30])
        drag(flag(player.selection[1], -1), flag(60, -1))
        wait(lambda: player.preview.index == 59 and not player.preview.image.isNull())
        assert player.selection == (30, 60) and player.end_explicit and np.array_equal(pixels(player.preview.image), expected[59])
        # Play stays between the flags: from before the start it begins at the start and stops at the end.
        player.seek(10); wait(lambda: player.preview.index == 10)
        shown = []
        record = lambda index: shown.append(index)
        player.preview.frameChanged.connect(record)
        player.preview.set_speed(2.)
        player.preview.toggle()
        wait(lambda: not player.preview.playing)
        wait(lambda: player.preview.index == 59)
        player.preview.frameChanged.disconnect(record)
        player.preview.set_speed(1.)
        assert shown and min(shown) >= 30 and max(shown) == 59, (shown[:3], shown[-3:])
        drag(flag(30, 1), flag(100, 1))  # the start stops two frames before the end
        assert player.selection == (58, 60)
        player.reset_selection()
        # Nothing marked: the first step asks for the start, and Next takes the whole video.
        assert player.automatic and player.step() == 'start' and player.selection == player.base
        assert window.range_title.text() == 'Drag the start flag' and window.range_confirm.isEnabled()
        # The editor and its action bar fit a 740px-tall window.
        window.resize(1130,740);QTest.qWait(100)
        assert window.height()<=740
        assert window.range_confirm.mapTo(window.centralWidget(),window.range_confirm.rect().bottomRight()).y()<=window.centralWidget().height()
        window.resize(1260,920)
        for index in (119, 12, 70, 12):
            player.seek(index)
            wait(lambda: player.preview.index == index and not player.preview.image.isNull())
            assert np.array_equal(pixels(player.preview.image), expected[index]), index
        player.mark_start()
        assert not player.automatic and player.step() == 'end' and window.range_title.text() == 'Now drag the end flag'
        player.seek(5); wait(lambda: player.preview.index == 5); player.mark_end()
        # The end can never be placed before the start.
        assert not player.end_explicit and window.range_confirm.isEnabled()
        player.seek(99); wait(lambda: player.preview.index == 99); player.mark_end()
        assert player.selection == (12, 100) and window.range_confirm.isEnabled() and player.step() == ''
        # A start past the end drops that end and asks for it again.
        player.seek(110); wait(lambda: player.preview.index == 110); player.mark_start()
        assert player.selection == (110, player.base[1]) and player.step() == 'end'
        player.seek(12); wait(lambda: player.preview.index == 12); player.mark_start()
        player.seek(99); wait(lambda: player.preview.index == 99); player.mark_end()
        assert player.selection == (12, 100)
        captured = []
        begin = window._begin_gem_analysis
        window._begin_gem_analysis = lambda: captured.append(True)
        window._confirm_source_range()
        window._begin_gem_analysis = begin
        assert captured == [True]
        selected = read_json(job / 'analysis-range.json')
        assert selected['start_frame'] == 12 and selected['end_frame'] == 100 and selected['start_mode'] == 'manual'
        assert selected['start_timestamp'] == timestamps[12] and selected['last_timestamp'] == timestamps[99]
        window.grab().save(str(folder / 'source-range.png'))
        window.close()
        window = MocapWindow(folder / 'library'); window.show()
        wait(lambda: window.pages.currentWidget() is window.range_page)
        wait(lambda: window.range_player.preview.index == 99 and not window.range_player.preview.image.isNull())
        assert window.range_player.selection == (12, 100)
        assert not window.range_player.automatic

        # Stored review fixture: four real source spans separated by missing observations.
        identity = read_json(job / 'source.json')
        write_json(job / 'person-candidates.json', dict(source_sha256=identity['sha256'],
            frame_index=12, timestamp=float(times[12]), video_start_time=float(times[0]),
            width=192, height=128, source_fps=60., range_id=selected['range_id'],
            candidates=[dict(bbox=[20, 10, 100, 120], score=.99)]))
        target = select_candidate(job, 0)
        indices = np.arange(12, 100)
        states = np.full(len(indices), 'missing', dtype='<U10')
        spans = [(12, 30), (34, 50), (54, 74), (80, 100)]
        for start, end in spans:
            states[(indices >= start) & (indices < end)] = 'observed'
        boxes = np.tile([20., 10., 100., 120.], (len(indices), 1))
        boxes[states == 'missing'] = np.nan
        np.savez_compressed(job / 'person-tracking.npz', source_indices=indices, timestamps=times[indices],
                            states=states, boxes=boxes, quality=np.ones((len(indices), 2)))
        record = dict(schema=1, target_id=target['target_id'], backend='dam_bounded', status='needs_review',
            frames=len(indices), data_sha256=content_hash(job / 'person-tracking.npz'),
            problem_source_frames=indices[states == 'missing'].tolist())
        record['tracking_id'] = fingerprint(record)
        write_json(job / 'person-tracking.json', record)
        window._show_tracking_review()
        assert window.tracking_ranges.count() == 4
        player = window.review_player
        QApplication.processEvents()
        assert player.overview.y() >= player.preview.y() + player.preview.height()
        assert player.overview is player.slider
        timeline = player.slider
        click_frame(6)
        assert np.array_equal(pixels(player.preview.image),expected[18])
        selected = player.selection
        click_frame(19)  # Source frame 31: a tracking gap.
        assert player.selection == selected and not player._mark_enabled()
        assert 'Outside the selected range' in player.playback_label.text()
        click_frame(6)  # Returning to the unchanged slider value must still decode.
        assert player._mark_enabled() and np.array_equal(pixels(player.preview.image),expected[18])
        click_frame(24)
        assert window.tracking_ranges.currentIndex() == 1
        assert player.base == (22,38) and np.array_equal(pixels(player.preview.image),expected[36])
        for number, (start, end) in enumerate(spans):
            window.tracking_ranges.setCurrentIndex(number)
            index = (start + end)//2 - 12
            player.seek(index)
            wait(lambda: player.preview.index == index and not player.preview.image.isNull())
            assert player.slider.minimum() == start-12 and player.slider.maximum() == end-13
            assert np.array_equal(pixels(player.preview.image), expected[int(indices[index])])
            assert player.preview.tracking_states[index] == 'observed'
        window.tracking_ranges.setCurrentIndex(2)
        for index in (50, 43, 58, 45, 55):
            player.seek(index)
        wait(lambda: player.preview.index == 55)
        assert np.array_equal(pixels(player.preview.image), expected[67])
        player.mark_start()
        player.seek(60); wait(lambda: player.preview.index == 60); player.mark_end()
        assert player.selection == (55, 61)
        window._review_problem()
        wait(lambda: player.preview.index in (41, 62))
        assert 'Outside the selected range' in player.playback_label.text()
        assert not player._mark_enabled() and player.selection == (55, 61)
        player.seek(57); wait(lambda: player.preview.index == 57)
        player.preview.set_speed(.25)
        player.preview.toggle()
        wait(lambda: not player.preview.playing)
        wait(lambda: player.preview.index == 60)  # the end flag, not the interval's end (61)
        assert player.preview.index == player.selection[1] - 1
        window.grab().save(str(folder / 'four-interval-review.png'))
        window._save_drafts()
        window.close()
        window = MocapWindow(folder / 'library'); window.show()
        wait(lambda: window.pages.currentWidget() is window.tracking_review_page)
        assert window.tracking_ranges.currentIndex() == 2
        assert window.review_player.selection == (55, 61)
        calls = []
        window._launch_person = lambda stage, extra=None: calls.append((stage, extra))
        window._confirm_tracking_range()
        assert calls == [('prepare', ['--start-frame', '67', '--end-frame', '73'])], calls
        assert not (job / 'gem/gem_prediction.pt').exists()
        try:
            save_range(job, 13, 100)
            raise AssertionError('Range change must require a new job once a target exists')
        except ValueError:
            pass
        assert content_hash(video) == original_hash
        report = dict(passed=True, folder=str(folder), fixture_job=str(job),
            checks=['single timeline and two default actions', 'mouse/keyboard/drag VFR seeking',
                    'automatic start/manual start/end semantics', 'speed menu preserves selection',
                    'timeline gaps inspected without merging intervals', 'same-position return from a gap',
                    'timeline changes active tracking interval',
                    'guided start then end, end never before start', 'draggable start/end flags with clamping', 'nonzero PTS and VFR exact pixels',
                    'source range and frame restore', 'four independently navigable intervals',
                    'rapid seeks discard stale frames', 'source overlays synchronized',
                    'missing boundary inspection without changing range', 'quarter-speed endpoint stop',
                    'trimmed interval restore and prepare arguments', 'no model inference while reviewing',
                    'source unchanged and range mutation protected'])
        write_json(artifacts / 'verification.json', report)
        print('RANGE_UI_PASS', json.dumps(report), flush=True)
    finally:
        if window.process is not None:
            window.cancel(); wait(lambda: window.process is None)
        window.close()


if __name__ == '__main__':
    main()
