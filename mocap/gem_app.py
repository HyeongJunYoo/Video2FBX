"""Desktop GEM-X stages with an optional, separately cached official correction."""
import argparse
import json
from pathlib import Path
import sys
import time
import traceback

import numpy as np

from .app_worker import event
from .history import GEM_DEFAULT_EXPORT_SPACE, content_hash, read_json, source_identity, validate_source, write_json

ROOT = Path(__file__).resolve().parents[1]
GEM = ROOT / '.deps/GEM-X'


def ensure_ready():
    files = [GEM / name for name in ('inputs/pretrained/gem_soma.ckpt',
        'inputs/checkpoints/vitpose/vitpose.pth', 'inputs/soma_data/scale_mean.pth',
        'inputs/soma_data/scale_comps.pth', 'inputs/soma_assets/SOMA_neutral.npz',
        'inputs/checkpoints/sam-3d-body-dinov3/model.ckpt')]
    if any(not path.is_file() for path in files):
        raise ValueError('GEM-X models are missing. Run Setup-Gem.ps1.')


def save_npz(path, **arrays):
    from .atomic_io import atomic_write
    atomic_write(path, lambda stream: np.savez_compressed(stream, **arrays))


def sample_timeline(source_times, boxes):
    if len(source_times) < 2 or not np.isfinite(source_times).all() or np.any(np.diff(source_times) <= 0):
        raise ValueError('The video needs at least two frames in the correct order.')
    # GEM's motion time scale is trained at 30 Hz. Select actual source frames
    # nearest that timeline without modifying the original video file.
    timeline = np.arange(int(np.floor(source_times[-1] * 30 + 1e-5)) + 1, dtype=np.float64) / 30
    if len(timeline) < 2:
        raise ValueError('The video is too short. Choose a video with at least two analysis frames.')
    hi = np.minimum(np.searchsorted(source_times, timeline), len(source_times) - 1)
    lo = np.maximum(hi - 1, 0)
    indices = np.where(abs(source_times[lo] - timeline) < abs(source_times[hi] - timeline), lo, hi)
    return {'timestamps': timeline, 'source_indices': indices, 'source_times': source_times[indices],
            'boxes': boxes[indices]}


def write_input(job, video, source_times, boxes, width, height, source_start, source_fps,
                *, source_frame_offset=0, video_start_time=None):
    output = job / 'gem'
    output.mkdir(parents=True, exist_ok=True)
    arrays = sample_timeline(np.asarray(source_times), np.asarray(boxes))
    # Motion starts at zero; decoder indices still address the original video.
    arrays['source_indices'] += source_frame_offset
    save_npz(output / 'input.npz', **arrays)
    identity = validate_source(job)
    metadata = {'pipeline': 'gem-x-app', 'video': str(video), 'video_sha256': identity['sha256'],
                'frames': len(arrays['timestamps']), 'fps': 30., 'duration': float(arrays['timestamps'][-1]),
                'width': width, 'height': height, 'source_start_time': source_start,
                'source_fps': float(source_fps), 'source_frames': len(source_times),
                'source_duration': float(source_times[-1]), 'camera': 'static', 'postprocess': False,
                'skipped_leading_frames': int(source_frame_offset),
                'original_source_frames': int(source_frame_offset + len(source_times)),
                'analysis_start_seconds': float(source_start - (source_start if video_start_time is None else video_start_time)),
                'gem_revision': '32992550dba114c62243fb55e361311972dce8f9',
                'soma_revision': 'e0f8ff0ecfa3edbbb6058b1e0f08822ee2f84ee5'}
    write_json(output / 'input.json', metadata)
    return metadata


def detect(video, job):
    import av
    if not video.is_file() or video.suffix.lower() != '.mp4':
        raise ValueError('Choose an MP4 video.')
    try:
        with av.open(str(video)) as container:
            if not container.streams.video:
                raise ValueError('This file has no video track.')
            stream = container.streams.video[0]
            rate = float(stream.average_rate or 30)
            width, height, total = stream.width, stream.height, stream.frames
            duration = float(stream.duration * stream.time_base) if stream.duration else 0
            if width <= 0 or height <= 0 or not np.isfinite(rate) or rate <= 0:
                raise ValueError("Couldn't read the video info.")
    except av.FFmpegError as error:
        raise ValueError("Couldn't read the MP4 video. Check that the file isn't damaged.") from error
    ensure_ready()
    identity = source_identity(video)
    identity['sha256'] = content_hash(video)
    cached = read_json(job / 'gem/input.json')
    if cached and (job / 'gem/input.npz').is_file():
        if identity['sha256'] != cached['video_sha256']:
            raise ValueError('The source video has changed. Start a new analysis.')
        write_json(job / 'source.json', identity)
        return
    write_json(job / 'source.json', identity)
    event('status', text='Finding the person in the video for GEM-X analysis.')
    from .gem_engine import bootstrap
    bootstrap()
    import cv2
    import torch
    from .local_models import load_detector
    detector = load_detector()
    boxes, timestamps, previous = [], [], None
    video_start = last_stamp = first_person_frame = None
    decoded_frames = 0
    with av.open(str(video)) as container:
        for i, frame in enumerate(container.decode(video=0)):
            stamp = float(frame.time) if frame.time is not None else i / rate
            if not np.isfinite(stamp) or (last_stamp is not None and stamp <= last_stamp):
                raise ValueError('The video has invalid frame timestamps.')
            if video_start is None:
                video_start = stamp
            last_stamp, decoded_frames = stamp, i + 1
            rgb = frame.to_ndarray(format='rgb24')
            if rgb.shape[:2] != (height, width):
                raise ValueError("Videos whose resolution changes between frames aren't supported.")
            scale = min(1., 900 / max(height, width))
            small = cv2.resize(rgb, None, fx=scale, fy=scale)
            with torch.inference_mode():
                tensor = torch.from_numpy(small.copy()).permute(2, 0, 1).cuda().float() / 255
                prediction = detector([tensor])[0]
                keep = (prediction['labels'] == 1) & (prediction['scores'] > .65)
                candidates = prediction['boxes'][keep].cpu().numpy() / scale
            if len(candidates):
                areas = np.prod(candidates[:, 2:] - candidates[:, :2], axis=1)
                if previous is None:
                    box = candidates[areas.argmax()]
                    first_person_frame = i
                    event('status', text=f'Found a person at {stamp - video_start:.2f}s in the source video. Analysis starts here.')
                else:
                    overlap = np.prod(np.maximum(np.minimum(candidates[:, 2:], previous[2:]) -
                                                np.maximum(candidates[:, :2], previous[:2]), 0), axis=1)
                    union = areas + np.prod(previous[2:] - previous[:2]) - overlap
                    box = candidates[np.argmax(overlap / np.maximum(union, 1))]
                previous = box
            elif previous is not None:
                box = previous
            else:
                if i % 10 == 0:
                    event('progress', frames=i + 1, total=total, seconds=stamp - video_start, duration=duration)
                    event('status', text=f'Looking for a person · checking {stamp - video_start:.2f}s of the source video')
                continue
            boxes.append(box.copy())
            timestamps.append(stamp)
            if i % 10 == 0:
                event('progress', frames=i + 1, total=total, seconds=stamp - video_start, duration=duration)
    validate_source(job)
    if first_person_frame is None:
        raise ValueError(f'Checked all {decoded_frames:,} frames of the video but found no person. '
                         'Choose a video where the person is clearly visible.')
    stamps = np.asarray(timestamps)
    if len(stamps) < 2 or stamps[-1] - stamps[0] < 1 / 30 - 1e-6:
        raise ValueError('Found a person, but the rest of the video is too short. The range needs at least two analysis frames.')
    write_input(job, video, stamps - stamps[0], np.asarray(boxes), width, height, float(stamps[0]), rate,
                source_frame_offset=first_person_frame, video_start_time=video_start)


def project_preview(job, *, postprocess=False):
    import torch
    from soma import SOMALayer, Unit
    from gem.utils.cam_utils import perspective_projection
    from .gem_engine import source
    _, times, _, metadata = source(job, job / 'gem')
    from .postprocess_cache import folder
    destination = folder(job) if postprocess else job
    pred = torch.load(folder(job) / 'gem_prediction.pt' if postprocess else job / 'gem/gem_prediction.pt', map_location='cpu')
    if metadata.get('input_id') and pred.get('input_id') != metadata['input_id']:
        raise ValueError("The selected person doesn't match the motion preview.")
    if pred.get('comparison_options', {}).get('postproc') is not postprocess:
        raise ValueError("The selected refinement setting doesn't match the preview.")
    if postprocess and pred.get('comparison_options', {}).get('postprocess_method') != 'gem-x-official-contact':
        raise ValueError("Couldn't verify the GEM-X refinement result.")
    spaces = {'camera': pred['body_params_incam'], 'global': pred['body_params_global']}
    if any(len(params['global_orient']) != len(times) for params in spaces.values()):
        raise ValueError("The GEM-X result's frame count doesn't match the input.")
    layer = SOMALayer(data_root=GEM / 'inputs/soma_assets', low_lod=False, device='cuda',
                      identity_model_type='mhr', mode='warp', output_unit=Unit.METERS)
    projected, joints, done, total = [], {space: [] for space in spaces}, 0, 2 * len(times)
    with torch.inference_mode():
        event('progress', frames=0, total=total, seconds=0, duration=0, cached=0)
        for space, params in spaces.items():
            # Same identity and pose evaluation as export_rig, so the 3D view shows the FBX's joints.
            scale = params['scale_params'].mean(dim=0, keepdim=True).cuda()
            layer.prepare_identity(params['identity_coeffs'].mean(dim=0, keepdim=True).cuda(), scale[:, 1:],
                                   repose_to_bind_pose=False, global_scale=scale[:, :1])
            for start in range(0, len(times), 8):
                stop = min(start + 8, len(times))
                rotations = torch.cat((params['global_orient'][start:stop, None],
                                      params['body_pose'][start:stop].reshape(-1, 76, 3)), dim=1).cuda()
                result = layer.pose(rotations, transl=params['transl'][start:stop].cuda(), apply_correctives=False)
                joints[space].append(result['joints'].cpu().numpy())
                if space == 'camera':
                    points = perspective_projection(result['joints'], pred['K_fullimg'][start:stop].cuda())
                    points[result['joints'][..., 2] <= 1e-5] = float('nan')
                    projected.append(points.cpu().numpy())
                done += stop - start
                if done % 160 == 0 or done == total:
                    event('progress', frames=done, total=total, seconds=0, duration=0)
    validate_source(job)
    # Camera coordinates are Y-down/Z-forward; flip to Y-up exactly as export_rig does.
    save_npz(destination / 'preview.npz', pred_keypoints_2d=np.concatenate(projected), timestamps=times,
             video_timestamps=metadata['_source_times'], fps=30.,
             joints_camera=(np.concatenate(joints['camera']) * [1, -1, -1]).astype(np.float32),
             joints_global=np.concatenate(joints['global']).astype(np.float32))
    # Publish the completion metadata only after the actual model result and
    # matching projection are ready; intermediate stages are never previewed.
    result = {key: value for key, value in metadata.items() if not key.startswith('_')}
    result.update(backend='gem-x', model='NVIDIA GEM-X / SOMA', keypoint_format='soma77',
                  preview='GEM camera-space joint projection', postprocess=postprocess,
                  postprocess_method='gem-x-official-contact' if postprocess else None,
                  additional_smoothing=postprocess, foot_contact_ik=postprocess, default_export_space=GEM_DEFAULT_EXPORT_SPACE)
    write_json(destination / 'inference.json', result)


def prepare_postprocess(job):
    from . import postprocess_cache as cache
    if cache.ready(job, verify_hashes=True):
        event('status', text='Loading the saved GEM-X refinement.')
        return
    from .gem_postprocess import apply_official_postprocess
    original_stamp = cache.inputs(job)
    cache.folder(job).mkdir(parents=True, exist_ok=True)
    event('status', text='Preparing data for GEM-X refinement.')
    apply_official_postprocess(job, cache.folder(job) / 'gem_prediction.pt', diagnostics=False,
                              progress=lambda text: event('status', text=text))
    event('status', text='Building a preview of the refined motion.')
    project_preview(job, postprocess=True)
    validate_source(job)
    cache.publish(job, original_stamp)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['detect', 'vitpose', 'features', 'infer', 'preview', 'rig', 'postprocess'])
    parser.add_argument('job', type=Path)
    parser.add_argument('--video', type=Path)
    parser.add_argument('--space', choices=['global', 'camera'], default=GEM_DEFAULT_EXPORT_SPACE)
    parser.add_argument('--postprocess', action='store_true', help='Export the published official correction variant.')
    args = parser.parse_args()
    job = args.job.resolve()
    stage = 'gem_' + args.stage
    def execute():
        try:
            if args.stage == 'detect':
                if args.video is None:
                    raise ValueError('An input video is required.')
                detect(args.video.resolve(), job)
            else:
                ensure_ready()
                validate_source(job)
                from . import gem_engine as engine
                engine.bootstrap()
                import torch
                from .progress_estimate import runtime_description
                event('runtime', runtime=runtime_description(torch))
                engine.PROGRESS_CALLBACK = lambda frames, total, cached=0: event('progress', frames=frames,
                    total=total, cached=cached, seconds=0, duration=0)
                output = job / 'gem'
                if args.stage == 'vitpose':
                    engine.extract_vitpose(job, output)
                elif args.stage == 'features':
                    engine.extract_sam_features(job, output)
                elif args.stage == 'infer':
                    engine.infer_gem(job, output)
                elif args.stage == 'preview':
                    project_preview(job)
                elif args.stage == 'postprocess':
                    prepare_postprocess(job)
                else:
                    from .postprocess_cache import require_ready
                    variant = require_ready(job, verify_hashes=True) if args.postprocess else output
                    engine.export_rig(job, output, space=args.space, destination=variant / ('rig-' + args.space),
                                      prediction_path=variant / 'gem_prediction.pt', postprocess=args.postprocess)
                validate_source(job)
            event('complete', stage=stage)
            return 0
        except Exception as error:
            traceback.print_exc()
            event('error', message=str(error))
            return 1
    from .worker_runtime import run_worker
    return run_worker(args.job.resolve(), stage, execute)


if __name__ == '__main__':
    sys.exit(main())
