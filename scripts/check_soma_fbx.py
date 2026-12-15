"""Independently reimport a GEM native FBX and compare every joint sample."""
import json
from pathlib import Path
import sys

import bpy
import numpy as np

path = Path(sys.argv[1]).resolve()
with np.load(path.with_suffix('.reference.npz'), allow_pickle=False) as data:
    positions, names = data['positions'].copy(), data['names'].tolist()
    samples, expected_mesh = data['sample_indices'].copy(), data['sample_vertices'].copy()
    fps = float(data['fps'])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.render.fps = round(fps)
bpy.context.scene.render.fps_base = round(fps) / fps
bpy.ops.import_scene.fbx(filepath=str(path), use_anim=True, anim_offset=0)
arms = [obj for obj in bpy.data.objects if obj.type == 'ARMATURE']
meshes = [obj for obj in bpy.data.objects if obj.type == 'MESH']
assert len(arms) == len(meshes) == 1
arm, mesh = arms[0], meshes[0]
assert set(arm.data.bones.keys()) == set(names) and len(names) == 78
assert tuple(arm.animation_data.action.frame_range) == (0, len(positions) - 1)
joint_error, mesh_error = 0.0, 0.0
for frame in range(len(positions)):
    bpy.context.scene.frame_set(frame)
    actual = np.array([tuple(arm.matrix_world @ arm.pose.bones[name].matrix.translation) for name in names])
    joint_error = max(joint_error, float(np.linalg.norm(actual - positions[frame], axis=-1).max()))
    if frame in samples:
        evaluated = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
        vertices = np.array([tuple(evaluated.matrix_world @ vertex.co) for vertex in evaluated.data.vertices])
        mesh_error = max(mesh_error, float(np.linalg.norm(vertices - expected_mesh[np.flatnonzero(samples == frame)[0]], axis=-1).max()))
assert joint_error < .0005 and mesh_error < .001, (joint_error, mesh_error)
report = {'passed': True, 'frames': len(positions), 'bones': len(names), 'vertices': len(mesh.data.vertices),
          'max_joint_error_m': joint_error, 'max_mesh_error_m': mesh_error,
          'scope': 'FBX format fidelity against official SOMA output, not accuracy against ground-truth human motion.'}
path.with_suffix('.verification.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print('SOMA_FBX_REIMPORT_PASS', report)
