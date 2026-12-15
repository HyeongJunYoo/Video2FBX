"""Direct desktop worker: candidate detection, then selected-person tracking."""
import argparse
import hashlib
from pathlib import Path
import sys
import time
import traceback

import av
import cv2
import numpy as np
import torch

from .app_worker import event
from .history import content_hash, read_json, source_identity, validate_source, write_json
from .local_models import load_detector
from .person_tracking import TRACKING_SCHEMA, fingerprint, validate_target
from .tracker_backends import ROOT, create_tracker
from .video_range import validate_range


def atomic_npz(path, **arrays):
    temp=path.with_suffix('.partial.npz');np.savez_compressed(temp,**arrays);temp.replace(path)


def probe(video, job):
    job.mkdir(parents=True,exist_ok=True)
    if not video.is_file() or video.suffix.lower()!='.mp4':raise ValueError('Choose an MP4 video.')
    identity=source_identity(video);identity['sha256']=content_hash(video)
    write_json(job/'source.json',identity)
    requested=validate_range(job)
    first=requested['start_frame'] if requested else 0
    end=requested['end_frame'] if requested else None
    manual=bool(requested and requested['start_mode']=='manual')
    old=read_json(job/'person-candidates.json')
    if (old.get('source_sha256')==identity['sha256'] and
        old.get('range_id')==(requested or {}).get('range_id') and (job/'person-candidates.png').is_file()):return
    event('status',text='Looking for a person in the chosen start frame.' if manual else 'Finding where a person first appears in the analysis range.')
    detector=load_detector();first_time=None;last_time=None;decoded_count=0
    with av.open(str(video)) as container:
        stream=container.streams.video[0];fps=float(stream.average_rate or 30)
        for index,frame in enumerate(container.decode(video=0)):
            if end is not None and index>=end:break
            decoded_count=index+1
            stamp=float(frame.time) if frame.time is not None else index/fps
            if first_time is None:first_time=stamp
            if not np.isfinite(stamp) or last_time is not None and stamp<=last_time:
                raise ValueError('The video has invalid frame timestamps.')
            last_time=stamp
            if index<first:continue
            if requested and index==first and abs(stamp-requested['start_timestamp'])>1e-4:
                raise ValueError("The chosen start frame doesn't match the video timing.")
            rgb=frame.to_ndarray(format='rgb24');h,w=rgb.shape[:2]
            scale=min(1.,900/max(h,w));small=cv2.resize(rgb,None,fx=scale,fy=scale)
            with torch.inference_mode():
                tensor=torch.from_numpy(small.copy()).permute(2,0,1).cuda().float()/255
                output=detector([tensor])[0]
            keep=(output['labels']==1)&(output['scores']>.65)
            boxes=output['boxes'][keep].cpu().numpy()/scale;scores=output['scores'][keep].cpu().numpy()
            if len(boxes):
                candidates=[dict(bbox=box.tolist(),score=float(score)) for box,score in zip(boxes,scores)
                            if box[2]>box[0] and box[3]>box[1]]
                if not candidates:
                    if manual:raise ValueError('No person found in the chosen start frame. Choose a different start.')
                    continue
                image=cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR)
                cv2.imencode('.png',image)[1].tofile(str(job/'person-candidates.partial.png'))
                (job/'person-candidates.partial.png').replace(job/'person-candidates.png')
                validate_source(job)
                write_json(job/'person-candidates.json',dict(schema=TRACKING_SCHEMA,
                    source_sha256=identity['sha256'],frame_index=index,timestamp=stamp,
                    video_start_time=first_time,source_fps=fps,width=w,height=h,candidates=candidates,
                    range_id=(requested or {}).get('range_id')))
                return
            if manual:raise ValueError('No person found in the chosen start frame. Choose a different start.')
            if index%10==0:event('progress',frames=index-first+1,total=(end or stream.frames)-first,seconds=stamp-first_time,duration=0)
    raise ValueError(f'Checked {max(0,decoded_count-first):,} frames in the selected range but found no person. Choose a different start and end.')


def track(job):
    from .gem_app import write_input
    target=validate_target(job);identity=validate_source(job);video=Path(identity['path'])
    previous=read_json(job/'person-tracking.json')
    if previous.get('target_id')==target['target_id'] and previous.get('status') in ('ready','needs_review'):
        from .person_tracking import validate_tracking
        validate_tracking(job, require_complete=False)
        cached_input=read_json(job/'gem/input.json')
        if cached_input.get('input_id') and cached_input.get('tracking_id')==previous['tracking_id']:
            from .gem_engine import source
            source(job,job/'gem')
            event('progress',frames=previous['frames'],total=previous['frames'],cached=previous['frames'],seconds=0,duration=0)
            return
        event('progress',frames=previous['frames'],total=previous['frames'],cached=previous['frames'],seconds=0,duration=0)
        if previous['status']=='ready':prepare(job)
        return
    checkpoint=ROOT/'checkpoints/tracking/sam2.1_hiera_large.pt'
    if not checkpoint.is_file():raise ValueError('The person tracking model is missing. Run Setup-Tracking.ps1.')
    masks=job/'person-masks';masks.mkdir(exist_ok=True)
    event('status',text='Tracking the chosen person.')
    tracker=create_tracker(target['backend'],target['bbox'],target['source_fps'])
    times=[];boxes=[];qualities=[];states=[];problems=[]
    started=time.monotonic();torch.cuda.reset_peak_memory_stats()
    with av.open(str(video)) as container:
        stream=container.streams.video[0];end=target.get('end_frame')
        total=max(0,(end or stream.frames)-target['frame_index'])
        event('progress',frames=0,total=total,seconds=0,duration=0,cached=0)
        for index,frame in enumerate(container.decode(video=0)):
            if end is not None and index>=end:break
            if index<target['frame_index']:continue
            stamp=float(frame.time) if frame.time is not None else index/target['source_fps']
            if times and stamp<=times[-1]:raise ValueError('The video has invalid frame timestamps.')
            rgb=frame.to_ndarray(format='rgb24')
            if rgb.shape[:2]!=(target['height'],target['width']):raise ValueError('The video resolution changed.')
            if not times and abs(stamp-target['timestamp'])>1e-4:raise ValueError("The person selection time doesn't match the video.")
            out=tracker.update(rgb,np.empty((0,4),np.float32),np.empty(0,np.float32),stamp)
            quality=out['confidence'];presence=out.get('presence',1.)
            valid=out['box'] is not None and np.isfinite(out['box']).all() and presence>=.5 and quality>=.4
            state='observed' if valid else 'missing' if out['box'] is None else 'uncertain'
            box=out['box'] if out['box'] is not None else np.full(4,np.nan,np.float32)
            times.append(stamp);boxes.append(box);qualities.append([quality,presence]);states.append(state)
            if not valid:
                if not problems:
                    cv2.imencode('.png',cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR))[1].tofile(str(job/'person-problem.png'))
                    event('review_needed')
                problems.append(index)
            if out.get('mask') is not None:
                cv2.imencode('.png',out['mask'].astype(np.uint8)*255)[1].tofile(str(masks/f'{index:08d}.png'))
            if len(times)%10==0:event('progress',frames=len(times),total=total,seconds=stamp-times[0],duration=0,cached=0)
    if end is not None and len(times)!=end-target['frame_index']:
        raise ValueError("Couldn't read video frames up to the chosen end.")
    validate_source(job)
    if len(times)<2 or times[-1]-times[0]<1/30-1e-6:
        raise ValueError('Found a person, but the rest of the video is too short. The range needs at least two analysis frames.')
    times=np.asarray(times);boxes=np.asarray(boxes)
    data=job/'person-tracking.npz'
    atomic_npz(data,timestamps=times,boxes=boxes,quality=np.asarray(qualities),states=np.asarray(states),
               source_indices=np.arange(target['frame_index'],target['frame_index']+len(times)))
    tracking=dict(schema=TRACKING_SCHEMA,target_id=target['target_id'],backend=target['backend'],
        status='needs_review' if problems else 'ready',frames=len(times),problem_source_frames=problems,
        data_sha256=content_hash(data),options=tracker.options,wall_seconds=time.monotonic()-started,
        gpu_allocated_peak_bytes=torch.cuda.max_memory_allocated(),
        policy='No target reselection, no gap fill. Presence/quality are not identity probabilities.')
    tracking['tracking_id']=fingerprint(tracking)
    write_json(job/'person-tracking.json',tracking)
    if problems:
        event('status',text=f"Couldn't reliably track the chosen person in {len(problems)} frames.")
        return
    prepare(job)


def prepare(job, start_frame=None, end_frame=None):
    from .gem_app import write_input
    from .person_tracking import validate_tracking
    target=validate_target(job);tracking=validate_tracking(job,require_complete=False)
    identity=validate_source(job)
    requested=validate_range(job)
    with np.load(job/'person-tracking.npz',allow_pickle=False) as data:
        indices=data['source_indices'];times=data['timestamps'];boxes=data['boxes'];states=data['states']
        first=int(indices[0]) if start_frame is None else start_frame
        last=int(indices[-1])+1 if end_frame is None else end_frame
        if requested and (first<requested['start_frame'] or last>requested['end_frame']):
            raise ValueError('The selection is outside the original analysis range.')
        selected=(indices>=first)&(indices<last)
        if selected.sum()<2 or not np.all(states[selected]=='observed') or not np.isfinite(boxes[selected]).all():
            raise ValueError('Choose a continuous range where tracking holds.')
        indices,times,boxes=indices[selected],times[selected],boxes[selected]
        if times[-1]-times[0]<1/30-1e-6:
            raise ValueError('Choose a continuous range of at least two analysis frames.')
        if indices[0]!=first or indices[-1]+1!=last or np.any(np.diff(indices)!=1):
            raise ValueError("The frames in the selected analysis range don't line up.")
    cached=read_json(job/'gem/input.json')
    if cached.get('input_id') and cached.get('tracking_id')==tracking['tracking_id'] and cached.get('tracking_range')==[first,last]:
        from .gem_engine import source
        source(job,job/'gem')
        return
    metadata=write_input(job,Path(identity['path']),times-times[0],boxes,target['width'],target['height'],float(times[0]),
        target['source_fps'],source_frame_offset=first,video_start_time=target['video_start_time'])
    metadata.update(target_id=target['target_id'],tracking_id=tracking['tracking_id'],tracking_backend=target['backend'],
                    tracking_range=[first,last],range_selected=start_frame is not None)
    if requested:
        metadata.update(requested_range=[requested['start_frame'],requested['end_frame']],
                        range_id=requested['range_id'], start_mode=requested['start_mode'],
                        original_source_frames=requested['source_frames'])
    metadata['input_id']=fingerprint(dict(video=identity['sha256'],target=target['target_id'],
        tracking=tracking['tracking_id'],range=[first,last],input_sha256=content_hash(job/'gem/input.npz')))
    write_json(job/'gem/input.json',metadata)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['probe','track','prepare']);parser.add_argument('job',type=Path)
    parser.add_argument('--video',type=Path);parser.add_argument('--start-frame',type=int);parser.add_argument('--end-frame',type=int)
    args=parser.parse_args()
    torch.set_num_threads(6)
    def execute():
        try:
            from .progress_estimate import runtime_description
            event('runtime',runtime=runtime_description(torch))
            if args.stage=='probe':probe(args.video.resolve(),args.job.resolve())
            elif args.stage=='track':track(args.job.resolve())
            else:prepare(args.job.resolve(),args.start_frame,args.end_frame)
            event('complete',stage='person_'+args.stage)
            return 0
        except Exception as error:
            traceback.print_exc();event('error',message=str(error));return 1
    from .worker_runtime import run_worker
    return run_worker(args.job.resolve(), 'person_' + args.stage, execute)


if __name__=='__main__':sys.exit(main())
