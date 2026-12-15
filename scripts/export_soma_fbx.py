"""Bake official SOMA bind skin/world joint transforms to an unchanged native rig."""
import argparse
import json
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix
from scipy.spatial.transform import Rotation

C = np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], dtype=np.float64)

# Mixamo-style names so Unity/Unreal auto-map a Humanoid rig. SOMA's own names trip the
# mappers: its "LeftLeg" is the thigh and finger joint 1 is the metacarpal.
HUMANOID_NAMES = {'Spine1': 'Spine', 'Spine2': 'Spine1', 'Chest': 'Spine2', 'Neck1': 'Neck', 'Neck2': 'Neck1',
                  'HeadEnd': 'HeadTop_End'}
for _side in ('Left', 'Right'):
    HUMANOID_NAMES.update({f'{_side}Leg': f'{_side}UpLeg', f'{_side}Shin': f'{_side}Leg',
                           f'{_side}ToeEnd': f'{_side}Toe_End', f'{_side}HandThumbEnd': f'{_side}HandThumb4'})
    for _number, _finger in enumerate(('Index', 'Middle', 'Ring', 'Pinky'), 1):
        _bone = f'{_side}Hand{_finger}'
        HUMANOID_NAMES.update({_bone + '1': f'{_side}HandMeta{_number}', _bone + '2': _bone + '1',
                               _bone + '3': _bone + '2', _bone + '4': _bone + '3', _bone + 'End': _bone + '4'})


def main(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    with np.load(source, allow_pickle=False) as data:
        names, parents = data['names'].tolist(), data['parents'].copy()
        vertices, faces, weights = data['vertices'].copy(), data['faces'].copy(), data['weights'].copy()
        rest = C @ data['rest_world'] @ C.T
        world = C @ data['world'] @ C.T
        times, fps = data['timestamps'].copy(), float(data['fps'])
        sample_indices = data['sample_indices'].copy()
        sample_vertices = data['sample_vertices'] @ C[:3, :3].T
    if len(names) != 78 or len(world) != len(times) or weights.shape != (len(vertices), 78):
        raise ValueError('Expected the original SOMA 77-joint skeleton plus its dummy Root.')
    if np.max(np.abs(weights.sum(axis=1) - 1)) > 1e-4:
        raise ValueError('Invalid native SOMA skin weights.')
    names = [HUMANOID_NAMES.get(name, name) for name in names]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = round(fps)
    scene.render.fps_base = round(fps) / fps
    scene.frame_start, scene.frame_end = 0, len(times) - 1
    scene.name = destination.stem
    skeleton = bpy.data.armatures.new('SOMA')
    arm = bpy.data.objects.new('SOMA', skeleton)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    for j, name in enumerate(names):
        bone = skeleton.edit_bones.new(name)
        if parents[j] >= 0:
            bone.parent = skeleton.edit_bones[names[parents[j]]]
        bone.head, bone.tail = (0, 0, 0), (0, .04, 0)
        bone.matrix = Matrix(rest[j].tolist())
        # Display length only; bind frames and skin weights are unchanged.
    bpy.ops.object.mode_set(mode='OBJECT')
    rest_blender = np.array([np.array(skeleton.bones[name].matrix_local) for name in names])
    mesh_data = bpy.data.meshes.new('SOMA native skin')
    mesh_data.from_pydata((vertices @ C[:3, :3].T).tolist(), [], faces.tolist())
    mesh_data.update()
    mesh_data.polygons.foreach_set('use_smooth', [True] * len(mesh_data.polygons))
    mesh = bpy.data.objects.new('SOMA native skin', mesh_data)
    scene.collection.objects.link(mesh)
    mesh.parent = arm
    modifier = mesh.modifiers.new('Native skin', 'ARMATURE')
    modifier.object = arm
    for j, name in enumerate(names):
        group = mesh.vertex_groups.new(name=name)
        for vertex in np.flatnonzero(weights[:, j] > 0):
            group.add([int(vertex)], float(weights[vertex, j]), 'REPLACE')
    material = bpy.data.materials.new('GEM orange')
    material.diffuse_color = (.95, .44, .15, 1)
    mesh.data.materials.append(material)
    arm.animation_data_create()
    action = bpy.data.actions.new(destination.stem)
    arm.animation_data.action = action
    key_times = times * fps
    for j, name in enumerate(names):
        parent = parents[j]
        posed_local = world[:, j] if parent < 0 else np.linalg.inv(world[:, parent]) @ world[:, j]
        rest_local = rest_blender[j] if parent < 0 else np.linalg.inv(rest_blender[parent]) @ rest_blender[j]
        basis = np.linalg.inv(rest_local) @ posed_local
        scale = np.linalg.norm(basis[:, :3, :3], axis=1)
        rotation = basis[:, :3, :3] / scale[:, None, :]
        quaternion = Rotation.from_matrix(rotation).as_quat()[:, [3, 0, 1, 2]]
        for i in range(1, len(quaternion)):
            if np.dot(quaternion[i-1], quaternion[i]) < 0:
                quaternion[i] *= -1
        arm.pose.bones[name].rotation_mode = 'QUATERNION'
        for prop, values in [('location', basis[:, :3, 3]), ('rotation_quaternion', quaternion), ('scale', scale)]:
            for axis in range(values.shape[1]):
                curve = action.fcurves.new(f'pose.bones["{name}"].{prop}', index=axis, action_group=name)
                curve.keyframe_points.add(len(times))
                curve.keyframe_points.foreach_set('co', np.column_stack((key_times, values[:, axis])).ravel())
                for point in curve.keyframe_points:
                    point.interpolation = 'LINEAR'
                curve.update()
    # Blender 4.5 creates a legacy slot when fcurves are added after assigning an
    # empty action; bind it explicitly so the actual pose evaluates those curves.
    if action.slots:
        arm.animation_data.action_slot = action.slots[0]
    maximum, mesh_error = 0.0, 0.0
    for i in range(len(times)):
        scene.frame_set(i)
        actual = np.array([tuple(arm.pose.bones[name].matrix.translation) for name in names])
        maximum = max(maximum, float(np.linalg.norm(actual - world[i, :, :3, 3], axis=-1).max()))
        if i in sample_indices:
            evaluated = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
            points = np.array([tuple(vertex.co) for vertex in evaluated.data.vertices])
            expected = sample_vertices[np.flatnonzero(sample_indices == i)[0]]
            mesh_error = max(mesh_error, float(np.linalg.norm(points - expected, axis=-1).max()))
    if maximum > .0005 or mesh_error > .001:
        raise ValueError(f'Native SOMA rig fidelity failed: joints={maximum}, mesh={mesh_error}')
    destination.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(destination.with_suffix('.reference.npz'), positions=world[..., :3, 3],
                        names=names, fps=fps, start=0, end=len(times)-1,
                        sample_indices=sample_indices, sample_vertices=sample_vertices)
    scene.frame_set(0)
    bpy.ops.object.select_all(action='DESELECT')
    arm.select_set(True)
    mesh.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.fbx(filepath=str(destination), use_selection=True, object_types={'ARMATURE', 'MESH'},
        add_leaf_bones=False, axis_forward='-Z', axis_up='Y', apply_unit_scale=True,
        bake_anim=True, bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False,
        bake_anim_simplify_factor=0, use_armature_deform_only=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(destination.with_suffix('.blend')))
    report = {'frames': len(times), 'fps': fps, 'bones': len(names), 'mesh_vertices': len(vertices),
              'duration': float(times[-1]), 'max_source_joint_error_m': maximum,
              'max_source_mesh_error_m': mesh_error, 'retargeting': False,
              'bone_names': 'Mixamo-style humanoid',
              'scope': 'Official SOMA skeletal deformation preserved, not human reconstruction accuracy.'}
    metadata_path = source.with_suffix('.json')
    if metadata_path.is_file():
        metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
        postprocess = metadata.get('postproc')
        if type(postprocess) is not bool or (postprocess and metadata.get('postprocess_method') != 'gem-x-official-contact'):
            raise ValueError('Expected raw GEM output or a recorded official contact postprocess result.')
        report.update(pipeline='gem-soma', postprocess=postprocess,
                      postprocess_method=metadata.get('postprocess_method'),
                      coordinate_space=metadata.get('coordinate_space', 'global'),
                      analysis_start_seconds=metadata.get('analysis_start_seconds', 0.),
                      skipped_leading_frames=metadata.get('skipped_leading_frames', 0))
    destination.with_suffix('.export.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('SOMA_FBX_EXPORTED', json.dumps(report), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('destination')
    args = parser.parse_args()
    main(args.source, args.destination)
