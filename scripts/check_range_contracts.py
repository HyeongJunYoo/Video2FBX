"""Bounded tracking, cache identities, and conservative ETA behavior."""
from pathlib import Path
import json
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
import torch
from mocap import tracking_worker as worker
from mocap.history import content_hash, read_json, write_json
from mocap.person_tracking import select_candidate
from mocap.progress_estimate import StageEstimate, TimingHistory
from mocap.video_range import index_video, load_timeline, save_range


class Detector:
    def __init__(self, present=True):
        self.present, self.calls = present, 0

    def __call__(self, images):
        self.calls += 1
        n = int(self.present(self.calls) if callable(self.present) else self.present)
        return [dict(labels=torch.ones(n, dtype=torch.int64), scores=torch.ones(n),
                     boxes=torch.tensor([[20., 10., 100., 120.]])[:n])]


class Tracker:
    options = {'test': 'bounded-frame-contract'}

    def __init__(self, missing=8):
        self.calls, self.missing = 0, missing

    def update(self, rgb, boxes, scores, timestamp):
        missing = self.calls == self.missing
        self.calls += 1
        return dict(box=None if missing else np.array([20., 10., 100., 120.]),
                    confidence=1., presence=0. if missing else 1.)


def eta_checks(folder):
    history = TimingHistory(folder / 'timing.json', {'machine': 'test', 'version': 1})
    now = [0.]
    timer = StageEstimate(history, clock=lambda: now[0])
    context = history.context('gem_features', 192, 128)
    timer.begin('gem_features', 200, context)
    assert timer.remaining() is None
    now[0] = 20
    timer.progress(100, 200, cached=100)
    now[0] = 22
    timer.progress(120, 200, cached=100)
    initial = timer.remaining()
    assert 7 < initial < 9, initial
    now[0] = 24
    timer.progress(140, 200, cached=100)
    faster = timer.remaining()
    assert faster < initial
    now[0] = 34
    timer.progress(150, 200, cached=100)
    assert timer.remaining() > initial  # Real slowdowns may increase the estimate.
    now[0] = 100
    assert timer.remaining() is None  # Stalled progress must not count down to a fake zero.
    timer.finish(False)
    assert not history.records
    timer.begin('gem_features', 200, context)
    now[0] += 5; timer.progress(100, 200, cached=100)
    now[0] += 10; timer.progress(200, 200, cached=100)
    assert timer.remaining() is None
    now[0] += 2; timer.finish(True)
    assert history.records[-1]['setup'] == 5 and history.records[-1]['tail'] == 2
    predicted = history.predict('gem_features', 100, context)
    assert 16 < predicted < 18
    assert history.predict('gem_infer', 100, context) is None
    assert history.predict('gem_features', 100, dict(context, width=384)) is None
    assert TimingHistory(folder / 'timing.json', {'machine': 'different'}).records == []


def main():
    artifacts = ROOT / 'output/range-contract-check'
    artifacts.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='case-', dir=artifacts))
    ui = read_json(ROOT / 'output/range-ui-check/verification.json')
    video = Path(ui['folder']) / '구간 VFR.mp4'
    job = folder / 'bounded'; job.mkdir()
    index_video(video, job)
    times, info = load_timeline(job)
    first_range = save_range(job, 10, 60, automatic=False)
    detector = Detector()
    worker.load_detector = lambda: detector
    worker.probe(video, job)
    assert detector.calls == 1
    assert read_json(job / 'person-candidates.json')['frame_index'] == 10
    second_range = save_range(job, 10, 55, automatic=False)
    assert second_range['range_id'] != first_range['range_id']
    worker.probe(video, job)
    assert detector.calls == 2, 'A changed endpoint invalidates the candidate cache'
    target = select_candidate(job, 0)
    tracker = Tracker()
    worker.create_tracker = lambda *a, **kw: tracker
    worker.track(job)
    assert tracker.calls == 45
    assert read_json(job / 'person-tracking.json')['status'] == 'needs_review'
    assert not (job / 'gem/input.npz').exists()
    with np.load(job / 'person-tracking.npz') as data:
        assert list(data['source_indices']) == list(range(10, 55))
        assert np.array_equal(data['timestamps'], times[10:55])
        assert data['states'][8] == 'missing' and np.all(data['states'][9:] == 'observed')
    worker.prepare(job, 20, 40)
    meta = read_json(job / 'gem/input.json')
    assert meta['requested_range'] == [10, 55] and meta['tracking_range'] == [20, 40]
    assert meta['range_id'] == second_range['range_id'] and meta['target_id'] == target['target_id']
    with np.load(job / 'gem/input.npz') as data:
        assert data['source_indices'][0] == 20 and data['source_indices'][-1] < 40
        assert data['timestamps'][0] == 0.
    stable = content_hash(job / 'gem/input.npz')
    for bad in [(10, 30), (20, 56), (20, 21)]:
        try:
            worker.prepare(job, *bad)
            raise AssertionError(f'Invalid range accepted: {bad}')
        except ValueError:
            pass
        assert content_hash(job / 'gem/input.npz') == stable
    worker.track(job)
    assert tracker.calls == 45 and content_hash(job / 'gem/input.npz') == stable

    for mode, expected_calls in [('manual', 1), ('automatic', 10)]:
        empty = folder / mode; empty.mkdir()
        index_video(video, empty)
        save_range(empty, 0, 10, automatic=mode == 'automatic')
        detector = Detector(False)
        worker.load_detector = lambda: detector
        try:
            worker.probe(video, empty)
            raise AssertionError('Empty selection must not move to another frame')
        except ValueError:
            pass
        assert detector.calls == expected_calls
        assert not (empty / 'person-candidates.json').exists()

    delayed = folder / 'delayed-person'; delayed.mkdir()
    index_video(video, delayed)
    save_range(delayed, 5, 15, automatic=True)
    detector = Detector(lambda calls: calls >= 4)
    worker.load_detector = lambda: detector
    worker.probe(video, delayed)
    delayed_target = select_candidate(delayed, 0)
    assert delayed_target['frame_index'] == 8 and delayed_target['end_frame'] == 15
    tracker = Tracker(missing=-1)
    worker.create_tracker = lambda *a, **kw: tracker
    worker.track(delayed)
    assert tracker.calls == 7
    delayed_input = read_json(delayed / 'gem/input.json')
    assert delayed_input['tracking_range'] == [8, 15] and delayed_input['requested_range'] == [5, 15]
    assert delayed_input['analysis_start_seconds'] == times[8] - times[0]

    eta_checks(folder)
    report = dict(passed=True, folder=str(folder), checks=[
        'manual probe uses exact one frame', 'automatic search stays before selected end',
        'end change invalidates candidates', 'tracking stops at exclusive end', 'automatic intro skip retains end and original PTS',
        'missing frame retained and later observations recovered', 'GEM respects both requested and reviewed ranges',
        'invalid spans preserve existing input', 'retry reuses same tracking and input',
        'ETA excludes cache and loading from speed', 'ETA responds to slowdown and stalled progress',
        'failed timings excluded and runtime context separated'])
    write_json(artifacts / 'verification.json', report)
    print('RANGE_CONTRACT_PASS', json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
