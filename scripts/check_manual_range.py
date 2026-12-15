"""Real manual start/end -> DAM -> GEM -> both FBX spaces, with live ETA."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from mocap.desktop import MocapWindow
from mocap.history import content_hash, read_json, write_json
from ui_test_helpers import accept_person_selection


def wait(predicate, window, seconds=240, observations=None):
    deadline = time.monotonic()+seconds
    while not predicate():
        QApplication.processEvents(); QTest.qWait(20)
        if observations is not None and window.process is not None:
            value = (window.stage, window.eta_label.text())
            if not observations or observations[-1] != value:
                observations.append(value)
        if time.monotonic()>deadline:
            raise TimeoutError(window.result_text.text() or 'Manual range timed out')


def main():
    app = QApplication([])
    root = ROOT / 'output/manual-range-check'; root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='case-', dir=root))
    video = ROOT / 'samples/prototype.mp4'
    original_hash = content_hash(video)
    window = MocapWindow(folder / 'library', restore_selection=False); window.show()
    observations = []
    try:
        window.start_analysis(video)
        wait(lambda: window.process is None, window)
        assert window.pages.currentWidget() is window.range_page, window.result_text.text()
        job = window.job
        player = window.range_player
        for index, marker in ((15, player.mark_start), (59, player.mark_end)):
            player.seek(index)
            wait(lambda: player.preview.index == index and not player.preview.image.isNull(), window)
            marker()
        window.grab().save(str(folder / 'manual-range.png'))
        window._confirm_source_range()
        accept_person_selection(window)
        wait(lambda: window.process is None, window, observations=observations)
        assert window.ready, window.result_text.text()
        target = read_json(job / 'person-target.json')
        assert target['frame_index'] == 15 and target['end_frame'] == 60
        with np.load(job / 'person-tracking.npz') as data:
            assert list(data['source_indices']) == list(range(15, 60))
        metadata = read_json(job / 'inference.json')
        assert metadata['requested_range'] == [15, 60] and metadata['tracking_range'] == [15, 60]
        assert metadata['frames'] == 45 and metadata['analysis_start_seconds'] == .5
        assert metadata['postprocess'] is False
        wait(lambda: not window.preview.image.isNull(), window)
        assert any('about ' in text for _, text in observations), observations
        exports = []
        for space in ('global', 'camera'):
            destination = folder / f'manual-{space}.fbx'
            window.start_export(destination, space)
            wait(lambda: window.process is None, window, observations=observations)
            assert destination.is_file() and 'Animation saved' in window.result_text.text(), window.result_text.text()
            report = read_json(window.export_stage / destination.with_suffix('.export.json').name)
            assert report['frames'] == 45 and report['bones'] == 78
            subprocess.run([str(ROOT / '.deps/blender-python/Scripts/python.exe'),
                str(ROOT / 'scripts/check_soma_fbx.py'), str(window.export_stage / destination.name)], check=True)
            exports.append(str(destination))
        window.grab().save(str(folder / 'completed.png'))
        timings = read_json(folder / 'library/timing-history.json')
        assert {'person_track', 'gem_vitpose', 'gem_features', 'gem_infer', 'gem_preview'}.issubset({r['stage'] for r in timings['records']})
        window.reanalyze_gem()
        wait(lambda: window.process is None, window)
        assert window.job != job and window.pages.currentWidget() is window.range_page
        player = window.range_player
        for index, marker in ((15, player.mark_start), (59, player.mark_end)):
            player.seek(index); wait(lambda: player.preview.index == index and not player.preview.image.isNull(), window); marker()
        assert 'about ' in window.range_estimate.text(), window.range_estimate.text()
        assert (job / 'gem/gem_prediction.pt').is_file() and content_hash(video) == original_hash
        result = dict(passed=True, job=str(job), folder=str(folder), exports=exports,
            eta_observations=observations, second_run_estimate=window.range_estimate.text(),
            checks=['manual exact original endpoints', 'DAM stops at selected end', 'GEM 45 frames and correct original offset',
                    'live stage ETA from actual model progress', 'native Global and Camera FBX reimport',
                    'comparable history used before next run', 'range changes create new job and preserve completed output'])
        write_json(root / 'verification.json', result)
        print('MANUAL_RANGE_PASS', json.dumps({k:v for k,v in result.items() if k!='eta_observations'}), flush=True)
    finally:
        if window.process is not None:
            window.cancel(); wait(lambda: window.process is None, window)
        window.close()


if __name__ == '__main__':
    main()
