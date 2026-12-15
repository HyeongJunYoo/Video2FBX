"""Official GEM-X inference and native SOMA export for desktop jobs.

Stages run separately to release GPU memory. Video frames are streamed; upstream
demo helpers otherwise materialize the entire 4K video in RAM. No model weights,
network architecture or learned features are substituted.
"""
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
GEM = ROOT / '.deps/GEM-X'
PROGRESS_CALLBACK = None


def bootstrap():
    import torch
    os.chdir(GEM)
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['WANDB_MODE'] = 'disabled'
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(GEM / 'third_party/sam-3d-body'))
    torch.set_num_threads(6)
    original = torch.jit.load
    def load_jit(path, *args, **kwargs):
        if isinstance(path, (str, Path)):
            with open(path, 'rb') as stream:
                return original(stream, *args, **kwargs)
        return original(path, *args, **kwargs)
    torch.jit.load = load_jit
    load = torch.load
    def trusted_load(*args, **kwargs):
        kwargs.setdefault('weights_only', False)
        return load(*args, **kwargs)
    torch.load = trusted_load
    if sys.platform == 'win32':
        # Warp resolves junctions before constructing its NVRTC include path.
        # Keep the prepared ASCII spelling: NVRTC cannot read Korean header paths.
        import warp._src.build as warp_build
        alias = Path(os.environ.get('MOCAP_WARP_HOME', str(
            Path(os.environ['LOCALAPPDATA']) / 'mocap-gem-runtime/Lib/site-packages/warp')))
        if alias.is_dir() and alias.samefile(Path(warp_build.warp_home)):
            warp_build.warp_home = str(alias)
    if not torch.cuda.is_available():
        raise RuntimeError('GEM-X requires the prepared NVIDIA CUDA environment.')


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def source(job, output):
    from .history import validate_source
    identity = validate_source(job)
    video = Path(identity['path'])
    app_input = job / 'gem/input.npz'
    if app_input.is_file():
        manifest = json.loads((job / 'gem/input.json').read_text(encoding='utf-8'))
        if manifest.get('pipeline') != 'gem-x-app' or digest(video) != manifest['video_sha256']:
            raise ValueError('The source video of this GEM job has changed. Start a new analysis.')
        if manifest.get('target_id'):
            from .person_tracking import fingerprint, validate_tracking
            tracking = validate_tracking(job, require_complete=False)
            if tracking['target_id'] != manifest['target_id'] or tracking['tracking_id'] != manifest.get('tracking_id'):
                raise ValueError("The selected person doesn't match the GEM input. Start a new analysis.")
            expected = fingerprint(dict(video=manifest['video_sha256'], target=manifest['target_id'],
                tracking=tracking['tracking_id'], range=manifest['tracking_range'], input_sha256=digest(app_input)))
            if expected != manifest.get('input_id'):
                raise ValueError('The GEM input or analysis range has changed.')
        with np.load(app_input, allow_pickle=False) as data:
            times, boxes = data['timestamps'].copy(), data['boxes'].copy()
            manifest['_source_indices'] = data['source_indices'].copy()
            manifest['_source_times'] = data['source_times'].copy()
        manifest['video'] = str(video)
        return video, times, boxes, manifest
    raise ValueError('No GEM-X input found. Analyze the video in the app first.')


def frames(video, times, *, start=0, end=None, format='rgb24', sampling=None):
    import av
    end = len(times) if end is None else min(end, len(times))
    if sampling is not None and '_source_indices' in sampling:
        wanted = sampling['_source_indices']
        sample = start
        with av.open(str(video)) as container:
            first_time = None
            for source_index, frame in enumerate(container.decode(video=0)):
                if first_time is None:
                    first_time = float(frame.time or 0)
                if sample >= end:
                    break
                if source_index != wanted[sample]:
                    continue
                segment_start = sampling.get('source_start_time', first_time)
                if frame.time is not None and abs(float(frame.time) - segment_start - sampling['_source_times'][sample]) > 1e-4:
                    raise ValueError("The video's frame timestamps don't match the analysis record.")
                image = frame.to_ndarray(format=format)
                while sample < end and wanted[sample] == source_index:
                    yield sample, image
                    sample += 1
        if sample != end:
            raise ValueError("Couldn't read all video frames for analysis.")
        return
    with av.open(str(video)) as container:
        first_time = None
        for i, frame in enumerate(container.decode(video=0)):
            if i >= end:
                break
            if first_time is None:
                first_time = float(frame.time or 0)
            if frame.time is not None and abs(float(frame.time) - first_time - times[i]) > 1e-4:
                raise ValueError(f'Video/analysis timestamps differ at frame {i}.')
            if i >= start:
                yield i, frame.to_ndarray(format=format)


def save_tensor(path, data, *, saved_frames=None):
    import torch
    from .atomic_io import atomic_write
    values = next((data[k] for k in ('kp2d', 'pose_tokens', 'timestamps') if k in data), [])
    atomic_write(path, lambda stream: torch.save(data, stream),
                 details=dict(saved_frames=saved_frames, frames=len(values), input_id=data.get('input_id')))


def cached_prefix(path, keys, input_id=None):
    import torch
    if not path.exists():
        return {key: [] for key in keys}, 0
    data = torch.load(path, map_location='cpu', mmap=False)
    if not isinstance(data, dict) or any(not isinstance(data.get(key), torch.Tensor) for key in keys):
        raise ValueError('The feature cache has an invalid data format.')
    if input_id is not None and data.get('input_id') != input_id:
        raise ValueError('This feature cache belongs to a different person or range. Start a new analysis.')
    if any(data[key].ndim < 1 or not torch.isfinite(data[key]).all() for key in keys):
        raise ValueError('The feature cache has invalid values.')
    if 'kp2d' in keys and tuple(data['kp2d'].shape[1:]) != (77, 3):
        raise ValueError('The joint cache has an invalid shape.')
    count = len(data[keys[0]])
    if 'transls' in keys and tuple(data['transls'].shape[1:]) != (3,):
        raise ValueError('The camera position cache has an invalid shape.')
    if 'pose_tokens' in keys and tuple(data['pose_tokens'].shape[1:]) != (1024,):
        raise ValueError('The GEM image feature cache has an invalid shape.')
    if count < 1 or any(len(data[key]) != count for key in keys):
        raise ValueError('Incomplete feature cache.')
    return {key: [data[key]] for key in keys}, count


def announce(stage, index, total, started, *, cached=0):
    import torch
    print(json.dumps({'stage': stage, 'frames': index, 'total': total,
                      'seconds': round(time.monotonic() - started, 2),
                      'peak_gpu_gb': round(torch.cuda.max_memory_allocated() / 2**30, 2)}), flush=True)
    if PROGRESS_CALLBACK is not None:
        PROGRESS_CALLBACK(index, total, cached=cached)


def extract_vitpose(job, output, limit=0):
    import torch
    from .local_models import local_backbone
    from gem.utils.geo_transform import get_bbx_xys_from_xyxy
    from gem.utils.vitpose_extractor import VitPoseExtractor
    from gem.utils import vitpose_extractor as vitpose_module
    video, times, boxes, info = source(job, output)
    stop = min(limit or len(times), len(times))
    path = output / 'vitpose.pt'
    records, start = cached_prefix(path, ['kp2d'], info.get('input_id'))
    if start > len(times):
        raise ValueError('The joint cache is longer than the current analysis range.')
    saved_frames = start
    if start >= stop:
        print('ViTPose cache complete', start, flush=True)
        announce('vitpose', stop, stop, time.monotonic(), cached=stop)
        return
    with local_backbone():
        extractor = VitPoseExtractor(tqdm_leave=False)
    vitpose_module.tqdm = lambda iterable, **kwargs: iterable
    boxes = get_bbx_xys_from_xyxy(torch.from_numpy(boxes).float(), base_enlarge=1.2)
    started = time.monotonic()
    announce('vitpose', start, stop, started, cached=start)
    for i, image in frames(video, times, start=start, end=stop, format='bgr24', sampling=info):
        # The upstream crop helper explicitly expects BGR and converts to RGB.
        result = extractor.extract(image[None], boxes[i:i+1], batch_size=1)
        if result.shape != (1, 77, 3) or not result.isfinite().all():
            raise ValueError('Invalid official ViTPose prediction.')
        records['kp2d'].append(result)
        if (i + 1) % 50 == 0 or i + 1 == stop:
            save_tensor(path, {'kp2d': torch.cat(records['kp2d']), 'input_id': info.get('input_id')}, saved_frames=saved_frames)
            saved_frames = i + 1
        if (i + 1) % 10 == 0 or i + 1 == stop:
            announce('vitpose', i + 1, stop, started, cached=start)


def extract_sam_features(job, output, limit=0):
    import torch
    from .local_models import local_backbone
    from gem.utils.geo_transform import get_bbx_xys_from_xyxy
    from gem.utils import sam3db_extractor as upstream
    video, times, boxes, info = source(job, output)
    stop = min(limit or len(times), len(times))
    path = output / 'sam_features.pt'
    records, start = cached_prefix(path, ['pose_tokens', 'transls'], info.get('input_id'))
    if start > len(times):
        raise ValueError('The feature cache is longer than the current analysis range.')
    saved_frames = start
    if start >= stop:
        print('SAM feature cache complete', start, flush=True)
        announce('sam_features', stop, stop, time.monotonic(), cached=stop)
        return
    with local_backbone():
        extractor = upstream.SAM3DBExtractor(
            checkpoint_path=str(GEM / 'inputs/checkpoints/sam-3d-body-dinov3/model.ckpt'),
            mhr_path=str(GEM / 'inputs/soma_assets/MHR/mhr_model_lod1.pt'), tqdm_leave=False)
    original_step = extractor.estimator.model.forward_step
    def checked_step(*args, **kwargs):
        result = original_step(*args, **kwargs)
        if result.get('pose_token') is None:
            raise RuntimeError('Real decoder pose tokens are required; parameter padding fallback is forbidden.')
        return result
    extractor.estimator.model.forward_step = checked_step
    boxes = get_bbx_xys_from_xyxy(torch.from_numpy(boxes).float(), base_enlarge=1.2)
    started = time.monotonic()
    announce('sam_features', start, stop, started, cached=start)
    for i, image in frames(video, times, start=start, end=stop, sampling=info):
        # Preserve official preprocessing/feature computation, streaming one source frame.
        with patch.object(upstream, 'read_video_np', return_value=image[None]):
            result = extractor.extract_video_features(str(video), boxes[i:i+1], batch_size=1)
        for key in records:
            if not result[key].isfinite().all():
                raise ValueError('Nonfinite SAM feature values.')
            records[key].append(result[key])
        if (i + 1) % 50 == 0 or i + 1 == stop:
            save_tensor(path, {**{key: torch.cat(value) for key, value in records.items()}, 'input_id': info.get('input_id')}, saved_frames=saved_frames)
            saved_frames = i + 1
        if (i + 1) % 10 == 0 or i + 1 == stop:
            announce('sam_features', i + 1, stop, started, cached=start)


def infer_gem(job, output, limit=0):
    import torch
    from hydra import compose, initialize_config_dir
    from hydra.utils import instantiate
    from gem.utils.geo_transform import get_bbx_xys_from_xyxy, compute_cam_angvel, compute_cam_tvel
    from gem.utils.cam_utils import estimate_K, get_a_pred_cam
    from gem.utils.net_utils import detach_to_cpu
    video, times, boxes, info = source(job, output)
    n = min(limit or len(times), len(times))
    keypoints = torch.load(output / 'vitpose.pt', map_location='cpu')
    kp2d = keypoints['kp2d'][:n]
    features = torch.load(output / 'sam_features.pt', map_location='cpu')
    if info.get('input_id') and any(record.get('input_id') != info['input_id'] for record in (keypoints, features)):
        raise ValueError("Can't estimate motion from features of a different person or range.")
    if len(kp2d) != n or len(features['pose_tokens']) < n:
        raise ValueError('All source frames must have real image features and keypoints before inference.')
    bbx = get_bbx_xys_from_xyxy(torch.from_numpy(boxes[:n]).float(), base_enlarge=1.2)
    K = estimate_K(info['width'], info['height']).repeat(n, 1, 1)
    rotation = torch.eye(3).repeat(n, 1, 1)
    data = {'meta': [{'vid': video.stem}], 'length': torch.tensor(n), 'bbx_xys': bbx,
            'kp2d': kp2d, 'K_fullimg': K, 'cam_angvel': compute_cam_angvel(rotation),
            'cam_tvel': compute_cam_tvel(torch.zeros(n, 3)), 'R_w2c': rotation,
            'T_w2c': torch.eye(4).repeat(n, 1, 1), 'f_imgseq': features['pose_tokens'][:n],
            'noisy_pred_cam': get_a_pred_cam(features['transls'][:n], bbx, K),
            'has_text': torch.tensor([False]),
            'mask': {key: torch.full((n,), value, dtype=torch.bool) for key, value in (
                ('valid', True), ('has_img_mask', True), ('has_2d_mask', True), ('has_cam_mask', True),
                ('has_audio_mask', False), ('has_music_mask', False))}}
    with initialize_config_dir(version_base='1.3', config_dir=str(GEM / 'configs')):
        cfg = compose(config_name='demo_soma', overrides=['static_cam=true', 'use_wandb=false', 'task=test'])
    model = instantiate(cfg.model, _recursive_=False)
    model.load_pretrained_model(str(GEM / 'inputs/pretrained/gem_soma.ckpt'))
    model = model.eval().cuda()
    started = time.monotonic()
    announce('gem_inference', 0, n, started)
    with torch.inference_mode():
        pred = model.predict(data, static_cam=True, postproc=False)
    # Keep original network predictions separately from any file-format conversion.
    pred = detach_to_cpu(pred)
    pred['timestamps'] = torch.from_numpy(times[:n])
    pred['fps'] = info['fps']
    pred['input_id'] = info.get('input_id')
    pred['comparison_options'] = {'postproc': False, 'static_cam': True, 'shared_boxes': True,
                                  'native_model': 'GEM-X SOMA', 'body_shape_export': 'official temporal mean'}
    save_tensor(output / 'gem_prediction.pt', pred)
    announce('gem_inference', n, n, started)


def export_rig(job, output, limit=0, *, space='global', destination=None,
               prediction_path=None, postprocess=False):
    """Evaluate the original SOMA rig and retain its bind skin and world transforms."""
    import torch
    from soma import SOMALayer, Unit
    _, times, _, info = source(job, output)
    prediction = torch.load(Path(prediction_path) if prediction_path is not None else output / 'gem_prediction.pt', map_location='cpu')
    if info.get('input_id') and prediction.get('input_id') != info['input_id']:
        raise ValueError("The selected person doesn't match the motion result to export.")
    options = prediction.get('comparison_options', {})
    if space not in ('camera', 'global') or options.get('postproc') is not postprocess:
        raise ValueError("The selected refinement setting doesn't match the GEM result.")
    if postprocess and (options.get('postprocess_method') != 'gem-x-official-contact'
                        or not prediction.get('postprocess_provenance', {}).get('source_prediction_sha256')):
        raise ValueError('The GEM-X refinement result has no record of its source prediction.')
    params = prediction['body_params_incam' if space == 'camera' else 'body_params_global']
    destination = Path(destination) if destination is not None else output
    destination.mkdir(parents=True, exist_ok=True)
    n = len(params['global_orient'])
    if n != min(limit or len(times), len(times)):
        raise ValueError('GEM prediction does not cover the requested complete time range.')
    layer = SOMALayer(data_root=GEM / 'inputs/soma_assets', low_lod=False, device='cuda',
                      identity_model_type='mhr', mode='warp', output_unit=Unit.METERS)
    identity = params['identity_coeffs'].mean(dim=0, keepdim=True).cuda()
    scale = params['scale_params'].mean(dim=0, keepdim=True).cuda()
    # This is exactly the identity handling in GEM's SomaLayer.temporal_forward.
    with torch.inference_mode():
        layer.prepare_identity(identity, scale[:, 1:], repose_to_bind_pose=False, global_scale=scale[:, :1])
    rest_vertices = layer._cached_rest_shape[0].cpu().numpy()
    rest_world = layer._cached_bind_transforms_world[0].cpu().numpy()
    captured = []
    original_skin = layer.batched_skinning.pose
    def record_skin(*args, **kwargs):
        result = original_skin(*args, **kwargs)
        captured.append(result[1].detach().cpu().numpy())
        return result
    layer.batched_skinning.pose = record_skin
    sample_indices = np.unique(np.linspace(0, n - 1, min(20, n)).round().astype(int))
    samples = {}
    started = time.monotonic()
    announce('soma_rig', 0, n, started)
    with torch.inference_mode():
        for start in range(0, n, 8):
            stop = min(start + 8, n)
            orient = params['global_orient'][start:stop].cuda()
            body = params['body_pose'][start:stop].reshape(stop - start, 76, 3).cuda()
            poses = torch.cat((orient[:, None], body), dim=1)
            result = layer.pose(poses, transl=params['transl'][start:stop].cuda(), apply_correctives=False)
            for index in sample_indices:
                if start <= index < stop:
                    samples[int(index)] = result['vertices'][index - start].cpu().numpy()
            if stop % 160 == 0 or stop == n:
                announce('soma_rig', stop, n, started)
    world = np.concatenate(captured)
    # Camera coordinates use Y-down/Z-forward. Apply a constant coordinate
    # basis conversion to Y-up for FBX; do not alter the predicted trajectory.
    coordinate_basis = np.diag([1., -1., -1., 1.]) if space == 'camera' else np.eye(4)
    world = coordinate_basis @ world @ coordinate_basis.T
    rest_world = coordinate_basis @ rest_world @ coordinate_basis.T
    rest_vertices = rest_vertices @ coordinate_basis[:3, :3].T
    samples = {index: vertices @ coordinate_basis[:3, :3].T for index, vertices in samples.items()}
    if not np.isfinite(world).all() or not np.isfinite(rest_vertices).all():
        raise ValueError('Nonfinite native SOMA rig.')
    names = layer.rig_data['joint_names'].tolist()
    parents = layer.joint_parent_ids.cpu().numpy().copy()
    parents[0] = -1  # The upstream dummy Root is self-parented; FBX uses an unparented root.
    np.savez_compressed(destination / 'soma-rig.npz', names=names, parents=parents,
        vertices=rest_vertices, faces=layer.faces.cpu().numpy(),
        weights=layer.skinning_weights.cpu().numpy(), rest_world=rest_world, world=world,
        timestamps=times[:n], fps=info['fps'], sample_indices=sample_indices,
        sample_vertices=np.stack([samples[int(i)] for i in sample_indices]))
    report = {'model': 'official GEM-X / SOMA', 'frames': n, 'fps': info['fps'],
              'bones': len(names), 'vertices': len(rest_vertices), 'duration': float(times[n-1]),
              'world_coordinates': space == 'global', 'coordinate_space': space,
              'postproc': postprocess, 'postprocess_method': options.get('postprocess_method'), 'retargeting': False,
              'body_shape': 'Official GEM temporal mean identity and scale',
              'mesh_pose_correctives': False, 'source_sha256': info['video_sha256'],
              'analysis_start_seconds': info.get('analysis_start_seconds', 0.),
              'skipped_leading_frames': info.get('skipped_leading_frames', 0)}
    (destination / 'soma-rig.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    from scipy.spatial.transform import Rotation
    r_camera = Rotation.from_rotvec(prediction['body_params_incam']['global_orient'][0].numpy()).as_matrix()
    r_global = Rotation.from_rotvec(params['global_orient'][0].numpy()).as_matrix()
    # Match the fixed source-camera heading for presentation. MHR flips camera
    # Y/Z; the Blender FBX -> Unity importer reflects native X. Only yaw is used
    # so each model's estimated gravity/tilt remains visible in the comparison.
    flip = np.diag([-1., 1., 1.])
    rotation_to_unity = flip @ np.diag([1., -1., -1.]) @ r_camera @ r_global.T @ flip
    display = {'gemYawDegrees': float(np.degrees(np.arctan2(rotation_to_unity[0, 2], rotation_to_unity[2, 2]))),
               'sourceFrames': n, 'sourceFps': info['fps'],
               'note': 'One constant camera-frame yaw; native animation files are not modified.'}
    (destination / 'unity-display.json').write_text(json.dumps(display, indent=2), encoding='utf-8')


