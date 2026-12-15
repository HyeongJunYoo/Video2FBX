"""Apply the pinned, unmodified GEM contact postprocessor to saved raw results.

The caller initializes the GEM runtime with gem_engine.bootstrap(). The raw
prediction is read only; a separate output retains its source hash and input ID.
"""
import copy
import json
from pathlib import Path
import time


def apply_official_postprocess(job, destination, *, diagnostics=True, progress=None):
    import numpy as np
    import torch
    from hydra import compose, initialize_config_dir
    from hydra.utils import instantiate
    from gem.pipeline.postprocess import refine_translation_with_contacts, refine_pose_with_contact_ik
    from gem.utils.net_utils import detach_to_cpu
    from .gem_engine import GEM, digest, save_tensor, source

    job, destination = Path(job).resolve(), Path(destination).resolve()
    original_path = job / 'gem/gem_prediction.pt'
    if destination == original_path:
        raise ValueError('The raw GEM prediction must be preserved.')
    _, times, _, info = source(job, job / 'gem')
    original_hash = digest(original_path)
    original = torch.load(original_path, map_location='cpu', weights_only=False)
    if original.get('comparison_options', {}).get('postproc') is not False:
        raise ValueError('Require the original unprocessed GEM prediction.')
    if original.get('input_id') != info.get('input_id'):
        raise ValueError('Prediction does not belong to the selected person/range.')
    contacts = original.get('net_outputs', {}).get('static_conf_logits')
    if not isinstance(contacts, torch.Tensor) or contacts.shape != (1, len(times), 6) or not torch.isfinite(contacts).all():
        raise ValueError('This analysis lacks the contact data needed for refinement. Start a new GEM-X analysis.')
    with initialize_config_dir(version_base='1.3', config_dir=str(GEM / 'configs')):
        cfg = compose(config_name='demo_soma', overrides=['static_cam=true', 'use_wandb=false', 'task=test'])
    if cfg.pipeline.args.infer_version != 2:
        raise ValueError('This adapter follows the official infer_version=2 postprocess path.')
    endecoder = instantiate(cfg.pipeline.args.endecoder_opt).eval().cuda()
    outputs = {'pred_body_params_global': {key:value[None].clone().cuda() for key,value in original['body_params_global'].items()},
               'static_conf_logits': contacts.clone().cuda()}
    started = time.monotonic()
    print('OFFICIAL_POSTPROCESS_START', len(times), flush=True)
    with torch.inference_mode():
        # Official get_skeleton evaluates one temporally averaged identity in
        # zero pose L times. Cache that identical skeleton once so long clips do
        # not allocate L copies of the mesh just to obtain joint rest positions.
        endecoder._ensure_soma_model()
        params = outputs['pred_body_params_global']
        skeleton = endecoder.soma_model.get_skeleton(params['identity_coeffs'].mean(1, keepdim=True),
                                                     params['scale_params'].mean(1, keepdim=True))
        def fixed_skeleton(identity_coeffs, scale_params=None):
            return skeleton.expand(identity_coeffs.shape[0], identity_coeffs.shape[1], -1, -1)
        endecoder.soma_model.get_skeleton = fixed_skeleton
        if progress:
            progress('Refining the movement path with contact data.')
        if diagnostics:
            before = endecoder.fk_v2(**params).cpu().numpy()
        # Exact calls/order used by gem.pipeline.gem_pipeline.Pipeline.forward.
        outputs['pred_body_params_global']['transl'] = refine_translation_with_contacts(outputs, endecoder)
        if progress:
            progress('Refining foot and hand motion with GEM-X IK.')
        outputs['pred_body_params_global']['body_pose'] = refine_pose_with_contact_ik(outputs, endecoder)
        if diagnostics:
            after = endecoder.fk_v2(**outputs['pred_body_params_global']).cpu().numpy()
    for tensor in outputs['pred_body_params_global'].values():
        if not torch.isfinite(tensor).all():
            raise ValueError('Official postprocess returned nonfinite values.')
    result = copy.deepcopy(original)
    global_params = detach_to_cpu(outputs['pred_body_params_global'])
    pose = global_params['body_pose']
    result['body_params_global'] = {key:value[0] for key,value in global_params.items()}
    result['body_params_incam']['body_pose'] = pose[0].clone()
    result['net_outputs']['pred_body_params_global'] = global_params
    result['net_outputs']['pred_body_params_incam']['body_pose'] = pose.clone()
    result['net_outputs']['decode_dict']['body_pose'] = pose.clone()
    result['comparison_options'].update(postproc=True, postprocess_method='gem-x-official-contact')
    provenance = dict(source_prediction=str(original_path), source_prediction_sha256=original_hash,
        input_id=info.get('input_id'), frames=len(times), fps=info['fps'], source_start_seconds=info['analysis_start_seconds'],
        method='gem-x-official-contact',
        functions=['refine_translation_with_contacts', 'refine_pose_with_contact_ik'],
        implementation_sha256=digest(GEM/'gem/pipeline/postprocess.py'),
        ik_implementation_sha256=digest(GEM/'gem/utils/ccd_ik.py'),
        settings='Upstream defaults; no altered thresholds, smoothing kernels or IK iteration count.',
        seconds=time.monotonic()-started)
    result['postprocess_provenance'] = provenance
    destination.parent.mkdir(parents=True, exist_ok=True)
    save_tensor(destination, result)
    from .atomic_io import atomic_write
    if diagnostics:
        atomic_write(destination.with_suffix('.joints.npz'), lambda stream: np.savez_compressed(stream,
            before=before[0], after=after[0], contact_confidence=contacts.sigmoid()[0].numpy(), timestamps=times))
    atomic_write(destination.with_suffix('.json'), lambda stream: stream.write(json.dumps(provenance, indent=2).encode('utf-8')))
    if digest(original_path) != original_hash:
        raise RuntimeError('Original prediction changed during comparison.')
    print('OFFICIAL_POSTPROCESS_DONE', round(provenance['seconds'], 3), flush=True)
    return destination
