"""Exact source-frame indexing and immutable analysis range selections."""
from pathlib import Path

import av
import numpy as np

from .history import content_hash, read_json, source_identity, validate_source, write_json
from .person_tracking import fingerprint
from .job_lock import locked_job


def index_video(video, job, emit=lambda *args, **kwargs: None):
    video, job = Path(video), Path(job)
    if not video.is_file() or video.suffix.lower() != '.mp4':
        raise ValueError('Choose an MP4 video.')
    identity = source_identity(video)
    old = read_json(job / 'source.json')
    if all(old.get(k) == identity[k] for k in identity) and old.get('sha256'):
        try:
            load_timeline(job)
            return
        except (OSError, ValueError, KeyError):
            pass
    identity['sha256'] = content_hash(video)
    emit('status', text='Preparing the video for range selection.')
    times = []
    with av.open(str(video)) as container:
        if not container.streams.video:
            raise ValueError('This file has no video track.')
        stream = container.streams.video[0]
        fps = float(stream.average_rate or 30)
        width, height = stream.width, stream.height
        if not np.isfinite(fps) or fps <= 0:
            raise ValueError('The video frame rate is invalid.')
        for i, frame in enumerate(container.decode(stream)):
            stamp = float(frame.time) if frame.time is not None else i / fps
            if not np.isfinite(stamp) or times and stamp <= times[-1]:
                raise ValueError('The video frame timestamps are invalid.')
            if (frame.width, frame.height) != (width, height):
                raise ValueError('The video resolution changes partway through.')
            times.append(stamp)
            if i % 100 == 0:
                emit('progress', frames=i + 1, total=stream.frames, seconds=0, duration=0)
    if len(times) < 2:
        raise ValueError('The video needs at least two frames.')
    if source_identity(video) != {k: identity[k] for k in ('path', 'size', 'mtime_ns')}:
        raise ValueError('The source video changed while it was being checked.')
    write_json(job / 'source.json', identity)
    temporary = job / 'source-timeline.partial.npz'
    np.savez_compressed(temporary, timestamps=np.asarray(times, dtype=np.float64))
    temporary.replace(job / 'source-timeline.npz')
    write_json(job / 'source-timeline.json', dict(schema=1, source_sha256=identity['sha256'],
        frames=len(times), fps=fps, width=width, height=height, video_start_time=times[0],
        data_sha256=content_hash(job / 'source-timeline.npz')))


def load_timeline(job):
    job = Path(job)
    identity = validate_source(job)
    info = read_json(job / 'source-timeline.json')
    path = job / 'source-timeline.npz'
    if not info or info.get('source_sha256') != identity.get('sha256'):
        raise ValueError('The video timing data needs to be rebuilt. Open the video again.')
    if not path.is_file() or content_hash(path) != info.get('data_sha256'):
        raise ValueError('The video timing data changed. Open the video again.')
    with np.load(path, allow_pickle=False) as data:
        times = data['timestamps'].copy()
    if (times.ndim != 1 or len(times) != info['frames'] or len(times) < 2 or
            not np.isfinite(times).all() or np.any(np.diff(times) <= 0)):
        raise ValueError('The video timing data is invalid.')
    return times, info


def check_span(times, start, end):
    if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= len(times):
        raise ValueError('The start or end is outside the video.')
    if end - start < 2 or times[end - 1] - times[start] < 1 / 30 - 1e-6:
        raise ValueError('Set the end after the start. The range needs at least two analysis frames.')


@locked_job
def save_range(job, start, end, *, automatic=False, end_explicit=True):
    job = Path(job)
    times, info = load_timeline(job)
    check_span(times, start, end)
    record = dict(schema=1, source_sha256=info['source_sha256'], start_frame=start, end_frame=end,
        start_timestamp=float(times[start]), last_timestamp=float(times[end - 1]),
        video_start_time=info['video_start_time'], start_mode='automatic' if automatic else 'manual',
        end_explicit=bool(end_explicit), source_frames=len(times))
    record['range_id'] = fingerprint(record)
    previous = read_json(job / 'analysis-range.json')
    if (job / 'person-target.json').is_file() and previous.get('range_id') != record['range_id']:
        raise ValueError('To change the analysis range, start a new analysis.')
    write_json(job / 'analysis-range.json', record)
    return record


def validate_range(job):
    record = read_json(Path(job) / 'analysis-range.json')
    if not record:
        return None  # Earlier jobs remain readable and retain their original whole-video policy.
    identity = validate_source(job)
    if (record.get('source_sha256') != identity.get('sha256') or record.get('range_id') !=
            fingerprint({k: v for k, v in record.items() if k != 'range_id'})):
        raise ValueError('The analysis range record changed. Start a new analysis.')
    if (record.get('start_mode') not in ('manual', 'automatic') or
            not 0 <= record['start_frame'] < record['end_frame'] <= record['source_frames']):
        raise ValueError('The analysis range is invalid.')
    return record
