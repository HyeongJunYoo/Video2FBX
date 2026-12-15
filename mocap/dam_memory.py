"""Bound forward-only DAM4SAM history without discarding occlusion fallback memories.

This policy targets the pinned SAM 2.1 configuration and monotonically advancing
single-target calls. It does not support seeking/reverse propagation in this state.
"""


def prune_forward_history(tracker):
    state=tracker.inference_state;model=tracker.predictor;current=tracker.frame_index
    outputs=state['output_dict'];cond=outputs['cond_frame_outputs'];normal=outputs['non_cond_frame_outputs']
    stride=int(model.memory_temporal_stride_for_eval)
    count=int(model.num_maskmem)+int(model.max_cond_frames_in_attn)+2
    horizon=max(int(model.max_obj_ptrs_in_encoder)+2,count*stride+2)
    keep={0,current}
    keep.update(range(max(0,current-horizon),current+1))
    # Initial identity plus newest conditioning memories (including the last frame,
    # which the next call excludes from the distractor-memory selection).
    keep.update(sorted(cond)[-(int(model.max_cond_frames_in_attn)+2):])
    positive=sorted(i for i,out in normal.items() if out['n_pixels_pos']>=1)
    keep.update(positive[-count:])
    # The RAM fallback walks older observations in stride-sized steps. Retain
    # recent positive observations in each residue class even across long absence.
    for residue in range(stride):
        keep.update([i for i in positive if i%stride==residue][-count:])
    for objects in state['temp_output_dict_per_obj'].values():
        for group in objects.values():keep.update(group)

    def trim(mapping):
        for key in list(mapping):
            if key not in keep:del mapping[key]

    for group in outputs.values():trim(group)
    for objects in state['output_dict_per_obj'].values():
        for group in objects.values():trim(group)
    for key in ('point_inputs_per_obj','mask_inputs_per_obj','frames_tracked_per_obj'):
        for group in state.get(key,{}).values():trim(group)
    for obj,frames in state['adds_in_drm_per_obj'].items():
        state['adds_in_drm_per_obj'][obj]=[i for i in frames if i in keep]
    for group in state['consolidated_frame_inds'].values():group.intersection_update(keep)
    trim(state['frames_already_tracked'])
    tracker.object_sizes=tracker.object_sizes[-300:]
    return len(cond)+len(normal)
