"""Require an explicit choice for every candidate screen, including one person."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from mocap.desktop import MocapWindow
from mocap.history import content_hash, read_json, read_record, write_json
from mocap.person_tracking import fingerprint


def copy_candidates(window, fixture):
    job = window._new_job()
    source = Path(read_json(fixture / 'source.json')['path'])
    window.history.register(job, source=source)
    for name in ('source.json', 'source-timeline.json', 'source-timeline.npz', 'analysis-range.json',
                 'person-candidates.json', 'person-candidates.png'):
        if (fixture / name).is_file():
            shutil.copyfile(fixture / name, job / name)
    window.source = source
    window._after_person_probe()
    QApplication.processEvents()
    return job


def assert_waiting(window):
    assert window.process is None
    assert window.pages.currentWidget() is window.person_page
    assert read_record(window.job)['state'] == 'awaiting_person'
    assert window.person_canvas.current == -1
    assert not window.person_start.isEnabled()


def main():
    app = QApplication([])
    output = ROOT / 'output/person-confirmation-check'
    output.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='case-', dir=output))
    single = Path(read_json(ROOT / 'output/manual-range-check/verification.json')['job'])
    multiple = Path(read_json(ROOT / 'output/person-tracking-check/verification.json')['job'])
    window = MocapWindow(folder / 'library', restore_selection=False)
    window.show()
    launches = []
    window._launch_person = lambda stage, extra=None: launches.append((window.job, stage))
    try:
        job = copy_candidates(window, single)
        probe = read_json(job / 'person-candidates.json')
        assert len(probe['candidates']) == 1
        assert_waiting(window)
        window._confirm_person()
        QTest.qWait(150); app.processEvents()
        assert not launches and not (job / 'person-target.json').exists()
        area = window.person_canvas.area()
        x1, y1, x2, y2 = probe['candidates'][0]['bbox']
        point = QPoint(round(area.left() + (x1+x2)/2/probe['width']*area.width()),
                       round(area.top() + (y1+y2)/2/probe['height']*area.height()))
        QTest.mouseClick(window.person_canvas, Qt.MouseButton.LeftButton, pos=point)
        assert window.person_canvas.current == 0 and window.person_start.isEnabled()
        assert not launches and not (job / 'person-target.json').exists()
        QTest.mouseClick(window.person_start, Qt.MouseButton.LeftButton)
        target = read_json(job / 'person-target.json')
        assert target['selection_method'] == 'user_click'
        assert read_record(job)['confirmed_target_id'] == target['target_id']
        assert launches == [(job, 'track')]
        (job / 'gem').mkdir()
        cache = job / 'gem/input.npz'; cache.write_bytes(b'preserve-existing-input')
        before_target = content_hash(job / 'person-target.json')
        before_cache = content_hash(cache)
        window._after_person_probe()
        assert_waiting(window)
        assert launches == [(job, 'track')]
        QTest.keyClicks(window.person_canvas, '1')
        window._confirm_person()
        assert content_hash(job / 'person-target.json') == before_target
        assert content_hash(cache) == before_cache
        assert launches == [(job, 'track'), (job, 'track')]

        # Previously automatic selections also wait, without invalidating their caches.
        target['selection_method'] = 'automatic_single'
        target['target_id'] = fingerprint({k:v for k,v in target.items() if k != 'target_id'})
        write_json(job / 'person-target.json', target)
        legacy_target = content_hash(job / 'person-target.json')
        window._after_person_probe(); assert_waiting(window)
        QTest.keyClicks(window.person_canvas, '1'); window._confirm_person()
        assert content_hash(job / 'person-target.json') == legacy_target
        assert content_hash(cache) == before_cache
        assert read_record(job)['confirmed_target_id'] == target['target_id']
        window._after_person_probe()
        window.close()
        window = MocapWindow(folder / 'library', restore_selection=False); window.show()
        window._launch_person = lambda stage, extra=None: launches.append((window.job, stage))
        window.select_job(job); app.processEvents(); assert_waiting(window)

        old_job = copy_candidates(window, multiple)
        assert len(read_json(old_job / 'person-candidates.json')['candidates']) >= 2
        assert_waiting(window)
        QTest.keyClicks(window.person_canvas, '1'); window._confirm_person()
        old_target = content_hash(old_job / 'person-target.json')
        (old_job / 'gem').mkdir(); (old_job / 'gem/input.npz').write_bytes(b'old-person-input')
        window._after_person_probe(); assert_waiting(window)
        QTest.keyClicks(window.person_canvas, '2'); window._confirm_person()
        new_job = window.job
        assert new_job != old_job and read_record(new_job)['reanalyzed_from'] == str(old_job)
        assert content_hash(old_job / 'person-target.json') == old_target
        assert (old_job / 'gem/input.npz').read_bytes() == b'old-person-input'
        assert not (new_job / 'gem/input.npz').exists()
        assert read_json(new_job / 'person-target.json')['candidate_index'] == 1
        assert launches[-1] == (new_job, 'track')
        result = dict(passed=True, folder=str(folder), checks=[
            'one actual detected candidate still waits with nothing preselected',
            'choosing a person alone does not launch analysis', 'explicit confirmation launches tracking',
            'candidate screen always shown again after retry', 'same-person confirmation preserves cache identity',
            'legacy automatic choice requires confirmation without changing cached identity',
            'selection wait survives restart', 'different confirmed person creates an isolated job'])
        write_json(output / 'verification.json', result)
        print('PERSON_CONFIRMATION_PASS', json.dumps(result), flush=True)
    finally:
        window.close()


if __name__ == '__main__':
    main()
