"""History deletion: only the job folder goes; busy jobs and foreign folders are refused."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QMessageBox
from mocap import desktop
from mocap.desktop import MocapWindow
from mocap.history import HistoryStore, write_json
from mocap.job_lock import JobBusyError, job_lock


def make_job(store, name, source):
    job = store.root / name
    job.mkdir()
    store.register(job, source=source)
    (job / 'gem').mkdir()
    (job / 'gem/gem_prediction.pt').write_bytes(b'x')
    (job / 'person-masks').mkdir()
    (job / 'person-masks/00000000.png').write_bytes(b'x')
    write_json(job / 'source.json', {'path': str(source)})
    return job


def main():
    artifacts = ROOT / 'output/history-delete-check'
    artifacts.mkdir(parents=True, exist_ok=True)
    case = Path(tempfile.mkdtemp(prefix='case-', dir=artifacts))
    source = case / '원본 영상.mp4'
    shutil.copy2(ROOT / 'samples/prototype.mp4', source)
    store = HistoryStore(case / 'jobs')
    first = make_job(store, '20260101-100000-first', source)
    second = make_job(store, '20260101-100001-second', source)
    fbx = case / 'exported.fbx'
    fbx.write_bytes(b'fbx')

    store.delete(first)
    assert not first.exists() and second.is_dir() and source.is_file() and fbx.is_file()
    assert [r['job'] for r in store.scan()] == [str(second)]
    for foreign in (case, source, case / 'missing'):
        try:
            store.delete(foreign)
            raise AssertionError(f'deleted outside the library: {foreign}')
        except ValueError:
            pass
    assert source.is_file()

    held, release = threading.Event(), threading.Event()
    def hold():
        with job_lock(second):
            held.set()
            release.wait()
    worker = threading.Thread(target=hold)
    worker.start()
    held.wait()
    try:
        store.delete(second)
        raise AssertionError('deleted a job owned by a worker')
    except JobBusyError:
        pass
    finally:
        release.set()
        worker.join()
    assert (second / 'gem/gem_prediction.pt').is_file()

    application = QApplication([])
    window = MocapWindow(store.root, restore_selection=False)
    answers = []
    desktop.QMessageBox.question = lambda *args, **kwargs: answers.pop(0)
    try:
        window.library.setCurrentRow(0)
        application.processEvents()
        assert window.job == second
        answers.append(QMessageBox.StandardButton.No)
        window.delete_job(window.library.currentItem())
        assert second.is_dir() and window.library.count() == 1
        window.process = object()  # Running work must block deletion.
        window.delete_job(window.library.currentItem())
        window.process = None
        assert second.is_dir() and not answers
        answers.append(QMessageBox.StandardButton.Yes)
        window.rows[str(second)].delete_button.click()  # hover trash button
        application.processEvents()
        assert not second.exists() and source.is_file() and fbx.is_file()
        assert window.job is None and window.pages.currentWidget() is window.drop
        assert window.library.count() == 0 and 'Deleted' in window.result_text.text()
    finally:
        window.thumbnails.stop()
        window.close()
    report = {'passed': True, 'checks': ['job folder removed, source/FBX kept', 'foreign paths refused',
              'busy job refused intact', 'UI cancel keeps job', 'UI blocked while processing',
              'row trash button deletes and clears current job']}
    print('HISTORY_DELETE_PASS', json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
