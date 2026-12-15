"""Versioned target selection and tracking records, shared by UI and worker."""
import hashlib
import json
from pathlib import Path

from .history import read_json, validate_source, write_json
from .job_lock import locked_job

TRACKING_SCHEMA = 1
DEFAULT_TRACKER = 'dam_bounded'


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


@locked_job
def select_candidate(job, index):
    job=Path(job)
    probe=read_json(job/'person-candidates.json')
    identity=validate_source(job)
    from .video_range import validate_range
    requested=validate_range(job)
    if probe.get('range_id') != (requested or {}).get('range_id'):
        raise ValueError('These person candidates are from a different analysis range. Try again.')
    if not probe or probe['source_sha256']!=identity.get('sha256'):
        raise ValueError("The person selection doesn't match the source video. Analyze it again.")
    if not isinstance(index,int) or not 0<=index<len(probe['candidates']):
        raise ValueError('Choose the person to track in the video.')
    target={'schema':TRACKING_SCHEMA,'source_sha256':probe['source_sha256'],
            'frame_index':probe['frame_index'],'timestamp':probe['timestamp'],
            'video_start_time':probe['video_start_time'], 'width':probe['width'],'height':probe['height'],
            'source_fps':probe['source_fps'],'candidate_index':index,
            'bbox':probe['candidates'][index]['bbox'],'backend':DEFAULT_TRACKER,
            'selection_method':'user_click'}
    if requested:
        target.update(range_id=requested['range_id'], end_frame=requested['end_frame'])
    target['target_id']=fingerprint(target)
    write_json(job/'person-target.json',target)
    return target


def validate_target(job):
    target=read_json(Path(job)/'person-target.json')
    identity=validate_source(job)
    if not target or target.get('source_sha256')!=identity.get('sha256'):
        raise ValueError('Choose the person to track first.')
    if target.get('target_id')!=fingerprint({k:v for k,v in target.items() if k!='target_id'}):
        raise ValueError('The person selection record has changed. Start a new analysis.')
    from .video_range import validate_range
    requested=validate_range(job)
    if target.get('range_id') != (requested or {}).get('range_id'):
        raise ValueError("The analysis range doesn't match the person record. Start a new analysis.")
    return target


def validate_tracking(job, *, require_complete=True):
    job=Path(job);target=validate_target(job);record=read_json(job/'person-tracking.json')
    if not record or record.get('target_id')!=target['target_id']:
        raise ValueError('No tracking result for the chosen person.')
    if require_complete and record.get('status')!='ready':
        raise ValueError('Some frames need a tracking review. Check the tracking result.')
    path=job/'person-tracking.npz'
    if not path.is_file():raise ValueError('Person tracking data is missing.')
    with path.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
    if actual!=record.get('data_sha256'):raise ValueError('Person tracking data has changed.')
    return record


def valid_intervals(job):
    """Source-frame half-open ranges; never join across a missing observation."""
    import numpy as np
    validate_tracking(job, require_complete=False)
    with np.load(Path(job)/'person-tracking.npz',allow_pickle=False) as data:
        states=data['states'];indices=data['source_indices'];times=data['timestamps']
        result=[];start=None
        for i in range(len(states)+1):
            valid=i<len(states) and states[i]=='observed'
            if valid and start is None:start=i
            if not valid and start is not None:
                if i-start>=2 and times[i-1]-times[start]>=1/30-1e-6:
                    result.append(dict(start=int(indices[start]),end=int(indices[i-1])+1,
                                       start_time=float(times[start]),end_time=float(times[i-1])))
                start=None
    return result
