"""Exercise durable library recovery, relinking and retry with real Qt and worker processes."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
from ui_test_helpers import accept_source_range, accept_person_selection

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from mocap.desktop import MocapWindow
from mocap.history import (HistoryStore, content_hash, effective_state, read_json, read_record,
                          source_identity, state_label, write_json)


def wait_for(predicate, seconds=20):
    deadline = time.monotonic() + seconds
    while not predicate():
        QApplication.processEvents()
        QTest.qWait(20)
        if time.monotonic() > deadline:
            raise AssertionError('Timed out waiting for history state')


def close(window):
    if window.process is not None:
        window.cancel()
        wait_for(lambda: window.process is None)
    if window.stopper is not None:
        wait_for(lambda: window.stopper is None)
    window.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--analyze', action='store_true')
    args = parser.parse_args()
    application = QApplication([])
    artifacts = ROOT / 'output/history-check'
    artifacts.mkdir(parents=True, exist_ok=True)
    test_root = Path(tempfile.mkdtemp(prefix='case-', dir=artifacts))
    jobs = test_root / 'jobs'
    store = HistoryStore(jobs)
    window = MocapWindow(jobs)
    window.show()
    application.processEvents()
    assert not window.sidebar.isVisible() and window.pages.currentWidget() is window.drop
    close(window)
    original = test_root / '원본 영상.mp4'
    shutil.copy2(ROOT / 'samples/prototype.mp4', original)

    def legacy(name, *, complete=False, source=original, url=None):
        job = jobs / name
        job.mkdir()
        write_json(job / 'source.json', source_identity(source))
        if url:
            write_json(job / 'download.json', {'kind': 'youtube', 'title': 'URL로 입력한 영상',
                'url': url, 'video': str(source), 'suggested_name': 'url-motion'})
        if complete:
            shutil.copyfile(ROOT / 'output/prototype/raw.npz', job / 'raw.npz')
            shutil.copyfile(ROOT / 'output/prototype/inference.json', job / 'inference.json')
        return job

    first = legacy('20260101-100000-local', complete=True)
    duplicate = legacy('20260101-100001-duplicate')
    downloaded = legacy('20260101-100002-url', url='https://youtu.be/jNQXAC9IVRw')
    store.update(downloaded, state='cancelled', stage='analyze')
    interrupted = legacy('20260101-100003-interrupted')
    store.update(interrupted, state='analyzing', stage='analyze')
    failed = jobs / '20260101-100004-url-failed'
    failed.mkdir()
    store.register(failed, url='https://example.test/video.mp4', kind='direct')
    store.update(failed, state='failed', stage='download', error='서버 연결 실패')
    corrupt = legacy('20260101-100005-corrupt-record')
    (corrupt / 'job.json').write_text('{broken', encoding='utf-8')
    (jobs / 'empty-folder').mkdir()
    assert len(store.scan()) == 6
    assert effective_state(read_record(first)) == 'ready'
    assert effective_state(read_record(duplicate)) == 'incomplete'
    assert effective_state(read_record(interrupted)) == 'incomplete'
    assert effective_state(read_record(downloaded)) == 'cancelled'
    assert effective_state(read_record(failed)) == 'failed'
    store.remember(first)
    raw_digest = content_hash(first / 'raw.npz')
    checks = ['empty library shows only input', 'legacy and corrupt-record recovery',
              'duplicates remain separate; interrupted jobs show incomplete; explicit failure/cancel preserved']
    window = MocapWindow(jobs)
    window.show()
    try:
        wait_for(lambda: window.ready and not window.preview.image.isNull())
        assert window.job == first and window.stage == 'inspect'
        assert not (first / 'analyze.log').exists()
        assert content_hash(first / 'raw.npz') == raw_digest
        assert read_json(first / 'source.json')['sha256'] == content_hash(original)
        assert 'width' in read_json(first / 'inference.json')
        wait_for(lambda: (first / 'thumbnail.jpg').exists())
        checks.append('restart restores selection, thumbnails and existing analysis without inference')
        window.grab().save(str(artifacts / 'test-library.png'))

        # Actual list click switches to a cancelled item, then back to the completed clip.
        def select_item(job):
            item = next(window.library.item(i) for i in range(window.library.count())
                        if window.library.item(i).data(Qt.ItemDataRole.UserRole) == str(job))
            window.library.scrollToItem(item)
            QTest.mouseClick(window.library.viewport(), Qt.MouseButton.LeftButton,
                             pos=window.library.visualItemRect(item).center())
        select_item(downloaded)
        assert window.pages.currentWidget() is window.detail_page and not window.ready
        select_item(first)
        wait_for(lambda: window.ready)
        checks.append('clicking list rows switches between completed preview and incomplete details')

        # Relocate the same bytes; wrong files must never reuse the saved skeleton.
        window.choose()  # Release Windows' open video handle before moving the source.
        moved = test_root / '이동한 원본.mp4'
        original.rename(moved)
        window.select_job(first)
        assert 'missing' in window.detail_status.text() and not window.export_button.isEnabled()
        wrong = test_root / '다른 영상.mp4'
        wrong.write_bytes(b'wrong video')
        before = (first / 'source.json').read_bytes()
        window.start_relink(wrong)
        wait_for(lambda: window.process is None)
        assert 'different from' in window.result_text.text()
        assert (first / 'source.json').read_bytes() == before
        window.start_relink(moved)
        wait_for(lambda: window.process is None)
        assert window.ready and window.source == moved
        assert content_hash(first / 'raw.npz') == raw_digest
        checks.append('missing source blocks preview; content-verified relink rejects different file and restores moved original')

        # A job started from the result (saving, refinement) keeps that screen behind the progress.
        assert window.pages.currentWidget() is window.preview_page
        window._busy('Saving test')
        shown = window.progress_view
        assert window.pages.currentWidget() is window.progress_page
        assert not shown.candidates and shown.current == -1
        assert not shown.image.isNull() and shown.image.size() == window.views.grab().size()
        window._idle()
        assert window.pages.currentWidget() is window.preview_page
        checks.append('saving from the result keeps the result frame behind the progress, not the person picker')

        output = test_root / 'retired-sam-export.fbx'
        window.start_export(output)
        assert window.process is None and not output.exists()
        assert 'new GEM-X analysis' in window.result_text.text()
        assert window.reanalyze_button.isVisible() and not window.export_button.isVisible()
        close(window)
        window = MocapWindow(jobs)
        window.show()
        wait_for(lambda: window.ready)
        assert window.job == first and window.destination is None
        assert content_hash(first / 'raw.npz') == raw_digest
        checks.append('legacy SAM preview remains readable; export routes users to GEM-X reanalysis')

        # Mutation invalidates preview even if the original path is unchanged.
        window.choose()
        with moved.open('ab') as file:
            file.write(b'changed')
        window.select_job(first)
        assert 'changed' in window.detail_status.text() and not window.ready
        shutil.copy2(ROOT / 'samples/prototype.mp4', moved)
        window.start_relink(moved)
        wait_for(lambda: window.process is None)
        assert window.ready
        checks.append('changed original is blocked until the matching source is reconnected')

        # Older records without an original or digest cannot prove that a replacement matches.
        missing_old = legacy('20260101-100006-old-missing', complete=True, source=moved)
        identity = read_json(missing_old / 'source.json')
        identity['path'] = str(test_root / 'gone.mp4')
        write_json(missing_old / 'source.json', identity)
        window.select_job(missing_old)
        window.start_relink(moved)
        wait_for(lambda: window.process is None)
        assert 'fingerprint' in window.result_text.text()
        checks.append('old missing sources without a digest cannot be silently relinked to an arbitrary video')

        invalid = test_root / 'invalid.mp4'
        invalid.write_bytes(b'invalid')
        window.start_analysis(invalid)
        failed_job = window.job
        wait_for(lambda: window.process is None)
        assert read_record(failed_job)['state'] == 'failed'
        window.retry_job()
        assert window.job == failed_job
        assert not window.library.isEnabled() and not window.add_button.isEnabled()
        wait_for(lambda: window.process is None)
        assert read_record(failed_job)['state'] == 'failed'
        window.start_analysis(moved)
        cancelled_job = window.job
        window.cancel()
        wait_for(lambda: window.process is None)
        assert read_record(cancelled_job)['state'] == 'cancelled'
        close(window)
        window = MocapWindow(jobs)
        window.show()
        wait_for(lambda: window.job == cancelled_job)
        assert 'cancelled' in window.detail_status.text().lower()
        checks.append('failed retry uses the same job; processing disables item switching; cancellation survives restart')

        if args.analyze:
            window.retry_job()
            accept_source_range(window)
            accept_person_selection(window)
            assert window.job == cancelled_job
            wait_for(lambda: window.process is None, 360)
            assert window.ready, window.result_text.text()
            assert read_record(cancelled_job)['state'] == 'ready'
            assert read_json(cancelled_job / 'source.json')['sha256'] == content_hash(moved)
            close(window)
            window = MocapWindow(jobs)
            window.show()
            wait_for(lambda: window.ready)
            assert window.job == cancelled_job
            checks.append('actual cancelled-task retry runs GEM-X, saves completion and reopens after restart')
        report = {'passed': True, 'actual_gem_inference': args.analyze,
                  'library': str(jobs), 'checks': checks}
        write_json(artifacts / 'verification.json', report)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    finally:
        close(window)


if __name__ == '__main__':
    main()
