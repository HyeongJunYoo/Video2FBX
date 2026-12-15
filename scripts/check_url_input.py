"""URL input integration checks; local HTTP fixtures are deterministic and need no website."""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from ui_test_helpers import accept_source_range, accept_person_selection

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from mocap.desktop import MocapWindow
from mocap.download import download_video, suggested_name, validate_url
from mocap.history import read_record

SAMPLE = (ROOT / 'samples/prototype.mp4').read_bytes()


class VideoServer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/redirect':
            self.send_response(302)
            self.send_header('Location', '/sample.mp4?token=keep%2Bthis')
            self.end_headers()
            return
        if path == '/missing.mp4':
            self.send_error(404)
            return
        if path == '/forbidden.mp4':
            self.send_error(403)
            return
        payload = b'<html>not a video</html>' if path in ('/page', '/fake.mp4') else SAMPLE
        self.send_response(200)
        self.send_header('Content-Type', 'text/html' if path == '/page' else 'video/mp4')
        if path != '/no-length.mp4':
            self.send_header('Content-Length', len(payload) * 100 if path == '/slow.mp4' else len(payload))
        self.end_headers()
        try:
            if path == '/slow.mp4':
                for _ in range(100):
                    self.wfile.write(payload)
                    self.wfile.flush()
                    time.sleep(.1)
            else:
                self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


def wait_for(predicate, seconds=20):
    deadline = time.monotonic() + seconds
    while not predicate():
        QApplication.processEvents()
        QTest.qWait(20)
        if time.monotonic() > deadline:
            raise AssertionError('Timed out waiting for URL workflow')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--analyze', action='store_true', help='Run actual SAM and FBX export after HTTP download')
    parser.add_argument('--youtube', action='store_true', help='Also check an actual public YouTube download')
    args = parser.parse_args()
    folder = ROOT / 'output/url-check'
    folder.mkdir(parents=True, exist_ok=True)
    checks = []
    for value in ('file:///C:/video.mp4', 'ftp://example.com/video.mp4', 'javascript:alert(1)',
                  'https://user:pass@example.com/a.mp4', 'https://www.youtube.com/playlist?list=123',
                  'https://www.youtube.com/@channel', 'https://example.com:abc/a.mp4', 'not a link'):
        try:
            validate_url(value)
        except ValueError:
            continue
        raise AssertionError(value)
    for value in ('https://youtu.be/jNQXAC9IVRw?t=2', 'https://www.youtube.com/shorts/jNQXAC9IVRw',
                  'youtube.com/watch?v=jNQXAC9IVRw&list=123', 'https://m.youtube.com/watch?v=jNQXAC9IVRw'):
        assert validate_url(value) == ('https://www.youtube.com/watch?v=jNQXAC9IVRw', 'youtube')
    assert validate_url('https://example.com/dl?token=a%2Bb')[0].endswith('?token=a%2Bb')
    assert '\\' not in suggested_name('../../CON:*?') and '/' not in suggested_name('../../CON:*?')
    checks.append('URL schemes, credentials, single-video YouTube links and signed query handling')

    server = ThreadingHTTPServer(('127.0.0.1', 0), VideoServer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    application = QApplication([])
    jobs = Path(tempfile.mkdtemp(prefix='library-', dir=folder))
    window = MocapWindow(jobs)
    window.show()
    application.processEvents()
    window.grab().save(str(folder / 'url-input.png'))
    report = {'checks': checks}
    try:
        for path in ('/redirect', '/no-length.mp4'):
            job = Path(tempfile.mkdtemp(prefix='download-', dir=folder))
            events = []
            download_video(base + path, job, lambda kind, **kw: events.append((kind, kw)))
            assert hashlib.sha256((job / 'download.mp4').read_bytes()).digest() == hashlib.sha256(SAMPLE).digest()
            assert events[-1] == ('complete', {'stage': 'download'})
        checks.append('direct MP4 download, redirects, unknown content length and exact bytes')

        for path in ('/page', '/fake.mp4', '/missing.mp4', '/forbidden.mp4'):
            window.choose()
            window.drop.url_input.setText(base + path)
            QTest.mouseClick(window.drop.url_button, Qt.MouseButton.LeftButton)
            wait_for(lambda: window.process is None)
            assert not window.ready and bool(window.error_details), path
            assert not (window.job / 'raw.npz').exists(), path
            assert not (window.job / 'download.mp4').exists(), path
        checks.append('HTML, malformed video, HTTP 404 and 403 rejected before analysis')

        failed_job = window.job
        assert read_record(failed_job)['state'] == 'failed'
        assert read_record(failed_job)['url'] == base + '/forbidden.mp4'
        window.close()
        window = MocapWindow(jobs)
        window.show()
        wait_for(lambda: window.job == failed_job)
        assert window.pages.currentWidget() is window.detail_page
        window.retry_job()
        wait_for(lambda: window.process is None)
        assert window.job == failed_job and read_record(failed_job)['state'] == 'failed'
        checks.append('failed URL and reason survive restart; retry reuses the recorded address')

        window.choose()
        window.drop.url_input.setText(base + '/slow.mp4')
        QTest.keyClick(window.drop.url_input, Qt.Key.Key_Return)
        wait_for(lambda: window.job is not None and (window.job / 'download.partial.mp4').exists())
        window.cancel()
        wait_for(lambda: window.process is None)
        assert not window.ready and window.pages.currentWidget() is window.detail_page
        assert not (window.job / 'raw.npz').exists()
        assert not (window.job / 'download.mp4').exists()
        wait_for(lambda: window.stopper is None)
        assert read_record(window.job)['state'] == 'cancelled'
        checks.append('Enter submits URL; cancellation stops download without starting analysis')

        if args.analyze:
            window.choose()
            window.drop.url_input.setText(base + '/sample.mp4?token=keep%2Bthis')
            QTest.mouseClick(window.drop.url_button, Qt.MouseButton.LeftButton)
            assert window.stage == 'download' and not window.preview.isVisible()
            accept_source_range(window)
            assert window.stage == 'person_probe', window.result_text.text()
            accept_person_selection(window)
            assert not window.preview.isVisible()
            wait_for(lambda: window.process is None, 360)
            assert window.ready, window.result_text.text()
            wait_for(lambda: not window.preview.image.isNull())
            assert len(window.preview.timestamps) == 90
            assert window.download_name == 'sample-motion'
            assert not (window.job / 'pose-overlay.mp4').exists()
            window.preview.seek(60)
            wait_for(lambda: window.preview.index == 60)
            output = folder / 'URL 모션.fbx'
            window.start_export(output)
            wait_for(lambda: window.process is None, 90)
            assert 'Animation saved' in window.result_text.text(), window.result_text.text()
            assert output.stat().st_size > 1000
            window.grab().save(str(folder / 'url-exported.png'))
            report.update(analysis_job=str(window.job), fbx=str(output))
            checks.append('actual HTTP -> GEM-X 90 frames -> synchronized skeleton preview -> FBX export')
        if args.youtube:
            job = Path(tempfile.mkdtemp(prefix='youtube-', dir=folder))
            download_video('https://youtu.be/jNQXAC9IVRw', job, lambda *a, **kw: None)
            metadata = json.loads((job / 'download.json').read_text(encoding='utf-8'))
            assert metadata['kind'] == 'youtube' and (job / 'download.mp4').stat().st_size > 0
            report['youtube'] = metadata
            checks.append('actual public YouTube download and decoded MP4 validation')
        report['passed'] = True
        (folder / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False), flush=True)
    finally:
        if window.process is not None:
            window.cancel()
            wait_for(lambda: window.process is None)
        if window.stopper is not None:
            wait_for(lambda: window.stopper is None)
        window.close()
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    main()
