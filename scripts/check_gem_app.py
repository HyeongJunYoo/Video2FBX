"""Real GEM-X desktop flow, cancellation/restart, native export and original-video alignment."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import av
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from mocap.desktop import MocapWindow
from mocap.motion_view import skinned
from mocap.history import GEM_BACKEND, analysis_backend, has_analysis, read_record, read_json, write_json
from ui_test_helpers import accept_source_range, accept_person_selection


def wait_for(predicate, seconds=25):
    deadline = time.monotonic() + seconds
    while not predicate():
        QApplication.processEvents()
        QTest.qWait(20)
        if time.monotonic() > deadline:
            raise AssertionError('Timed out waiting for GEM desktop state')


def close(window):
    if window.process is not None:
        window.cancel()
        wait_for(lambda: window.process is None)
    window.close()


def main():
    application = QApplication([])
    artifacts = ROOT / 'output/gem-app-check'
    artifacts.mkdir(parents=True, exist_ok=True)
    jobs = Path(tempfile.mkdtemp(prefix='library-', dir=artifacts))
    window = MocapWindow(jobs)
    window.show()
    source = ROOT / 'samples/prototype.mp4'
    try:
        window.start_analysis(source)
        job = window.job
        assert analysis_backend(read_record(job)) == GEM_BACKEND
        assert not window.preview.isVisible()
        window.cancel()
        wait_for(lambda: window.process is None)
        assert read_record(job)['state'] == 'cancelled'
        close(window)
        window = MocapWindow(jobs)
        window.show()
        wait_for(lambda: window.job == job)
        stages = []
        launch = window._launch
        def record(stage, *args):
            stages.append(stage)
            return launch(stage, *args)
        window._launch = record
        window.retry_job()
        accept_source_range(window)
        accept_person_selection(window)
        wait_for(lambda: window.process is None, 420)
        assert window.ready, window.result_text.text()
        assert stages == ['video_index', 'person_probe', 'person_track', 'gem_vitpose', 'gem_features', 'gem_infer', 'gem_preview', 'gem_postprocess'], stages  # refinement is on by default
        assert read_json(job / 'person-target.json')['selection_method'] == 'user_click'
        assert read_json(job / 'person-tracking.json')['status'] == 'ready'
        assert not (job / 'raw.npz').exists(), 'GEM must not require a full SAM pose analysis first'
        assert has_analysis(read_record(job))
        meta = read_json(job / 'inference.json')
        assert meta['backend'] == GEM_BACKEND and meta['postprocess'] is False
        assert not meta['additional_smoothing'] and not meta['foot_contact_ik']
        with np.load(job / 'preview.npz') as data:
            assert data['pred_keypoints_2d'].shape == (90, 77, 2)
            assert np.isfinite(data['pred_keypoints_2d']).mean() > .99
            assert data['joints_global'].shape == data['joints_camera'].shape == (90, 77, 3)
        wait_for(lambda: not window.preview.image.isNull())
        for index in (0, 60, 12, 89):
            window.preview.seek(index)
            wait_for(lambda: window.preview.index == index)
            with av.open(str(source)) as container:
                expected = next(frame for i, frame in enumerate(container.decode(video=0)) if i == index).to_ndarray(format='rgb24')
            image = window.preview.image
            actual = np.asarray(image.constBits()).reshape(image.height(), image.bytesPerLine())[:, :image.width()*3]
            assert np.array_equal(actual.reshape(expected.shape), expected)
        window.preview.seek(42)
        wait_for(lambda: window.preview.index == 42)
        window.grab().save(str(artifacts / 'preview.png'))
        assert window._export_space() == 'global'
        assert set(window.preview.joints) == {'global', 'camera'}
        assert window.motion_view.isVisible() and window.preview.isVisible() and window.space_button.isVisible()
        assert not window.motion_view.meshes, 'nothing saved yet, so skeletons only'
        window.space_button.click()
        assert window.motion_view.space == 'camera'
        window.grab().save(str(artifacts / 'preview-3d.png'))
        window.space_button.click()
        # Official correction is on by default; raw exports here, correction in check_postprocess_app.
        assert window.preview_postprocess and read_record(job)['postprocess'] is True
        window.postprocess_toggle.setChecked(False)
        wait_for(lambda: window.process is None and window.ready)
        assert not window.preview_postprocess
        exports = []
        for coordinate in ('camera', 'global'):
            path = artifacts / ('GEM-' + coordinate + '.fbx')
            window.start_export(path, coordinate)
            wait_for(lambda: window.process is None, 180)
            assert 'Animation saved' in window.result_text.text(), window.result_text.text()
            report = read_json(window.export_stage / (path.stem + '.export.json'))
            assert report['pipeline'] == 'gem-soma' and report['bones'] == 78 and report['frames'] == 90
            assert report['postprocess'] is False and report['coordinate_space'] == coordinate
            # The 3D preview shows exactly the joints the FBX carries. The reference is Blender
            # Z-up (x, -z, y) and its rig joint 0 is the dummy Root.
            with np.load(window.export_stage / (path.stem + '.reference.npz')) as reference:
                shown = window.preview.joints[coordinate][..., [0, 2, 1]] * [1, -1, 1]
                error = np.abs(shown - reference['positions'][:, 1:]).max()
            assert error < 1e-4, (coordinate, error)
            # Saving lands the 3D view on that space with the saved rig's SOMA mesh; its skinning
            # reproduces SOMA's own vertices at full resolution.
            assert window.motion_view.space == coordinate and coordinate in window.motion_view.meshes
            with np.load(job / 'gem' / f'rig-{coordinate}' / 'soma-rig.npz') as rig:
                transforms = (rig['world'] @ np.linalg.inv(rig['rest_world']))[..., :3, :]
                frame = int(rig['sample_indices'][-1])
                posed = skinned(rig['vertices'].astype(float), rig['weights'].astype(float), transforms[frame])
                error = np.abs(posed - rig['sample_vertices'][-1]).max()
            assert error < 1e-4, ('mesh skinning', coordinate, error)
            window.grab().save(str(artifacts / f'preview-mesh-{coordinate}.png'))
            subprocess.run([str(ROOT / '.deps/blender-python/Scripts/python.exe'),
                            str(ROOT / 'scripts/check_soma_fbx.py'),
                            str(window.export_stage / path.name)], check=True)
            exports.append({'coordinate_space': coordinate, 'fbx': str(path), 'report': report})
        close(window)
        window = MocapWindow(jobs)
        window.show()
        wait_for(lambda: window.ready)
        assert window.job == job and window._export_space() == 'global'
        assert window.history.default_export_space() == 'global'
        assert window.preview.points.shape[1] == 77
        report = {'passed': True, 'actual_gem_inference': True, 'job': str(job), 'stages': stages,
                  'postprocess': False, 'default_export_space': 'global', 'exports': exports,
                  'checks': ['GEM default', 'cancel/restart/retry', 'no SAM raw precondition',
                             'actual GEM-projected 77-joint preview', 'source frame alignment',
                             'space remembered from the last save', 'new-job preference remembered',
                             'camera/global raw exports', 'native FBX reimport', '3D preview joints match the FBX', 'saved space shows its SOMA mesh', 'history restoration']}
        write_json(artifacts / 'verification.json', report)
        print('GEM_DESKTOP_PASS', json.dumps(report, ensure_ascii=False), flush=True)
    finally:
        close(window)


if __name__ == '__main__':
    main()
