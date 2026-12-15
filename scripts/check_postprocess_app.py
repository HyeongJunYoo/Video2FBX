"""Real completed-job UI toggle, cache, cancel, failure and corrected/raw FBX."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import numpy as np
from mocap.desktop import MocapWindow, GEM_PYTHON
from mocap.history import read_json, read_record, write_json
from mocap import postprocess_cache


def main():
    if len(sys.argv)<2:sys.exit('usage: check_postprocess_app.py <completed GEM job folder>')
    app=QApplication([])
    artifacts=ROOT/'output/postprocess-ui-check';artifacts.mkdir(exist_ok=True)
    case=Path(tempfile.mkdtemp(prefix='case-',dir=artifacts));library=case/'library';library.mkdir()
    previous=Path(sys.argv[1])
    job=library/'recorded-15s';job.mkdir();(job/'gem').mkdir()
    for source in previous.iterdir():
        if source.is_file() and source.suffix in ('.json','.npz','.png','.jpg'):
            shutil.copy2(source,job/source.name)
    for name in ('gem_prediction.pt','input.npz','input.json'):
        shutil.copy2(previous/'gem'/name,job/'gem'/name)
    window=MocapWindow(library,restore_selection=False)
    window.history.update(job,postprocess=False,state='ready',stage='gem_preview',last_export=None,error='')
    paths=[job/'gem/gem_prediction.pt',job/'preview.npz',job/'inference.json',job/'gem/input.npz']
    digest=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
    original={str(path):digest(path) for path in paths}
    stages=[]

    def wait(predicate,seconds=180):
        deadline=time.monotonic()+seconds
        while not predicate():
            QTest.qWait(25)
            if time.monotonic()>deadline:raise TimeoutError(str(dict(stage=window.stage,index=window.preview.index,
                requested=window.preview.requested,pending_position=window._postprocess_index,result=window.result_text.text(),error=window.error_details)))

    def instrument():
        launch=window._launch
        def record(stage,*args):stages.append(stage);return launch(stage,*args)
        window._launch=record

    def click(enabled):
        assert window.postprocess_toggle.isChecked()!=enabled
        QTest.mouseClick(window.postprocess_toggle,Qt.MouseButton.LeftButton,pos=QPoint(9,window.postprocess_toggle.height()//2))

    def exported(name,enabled,space):
        output=case/name;window.start_export(output,space)
        wait(lambda:window.process is None and window.stopper is None)
        assert output.is_file(),window.result_text.text()
        report=read_json(window.export_stage/output.with_suffix('.export.json').name)
        assert report['postprocess'] is enabled and report['coordinate_space']==space
        assert report['frames']==450 and report['bones']==78
        subprocess.run([str(ROOT/'.deps/blender-python/Scripts/python.exe'),str(ROOT/'scripts/check_soma_fbx.py'),
                        str(window.export_stage/output.name)],check=True)
        return str(output)

    try:
        window.show();instrument();window.select_job(job)
        wait(lambda:window.ready and window.process is None)
        assert not window.preview_postprocess and not window.postprocess_toggle.isChecked()
        raw_points=window.preview.points.copy()
        window.preview.seek(180);wait(lambda:window.preview.index==180)
        window.grab().save(str(case/'off.png'))

        click(True);QTest.qWait(80);window.cancel()
        wait(lambda:window.process is None and window.stopper is None)
        assert window.ready and not window.postprocess_toggle.isChecked()
        assert read_record(job)['postprocess'] is False and not postprocess_cache.ready(job)
        assert np.array_equal(window.preview.points,raw_points,equal_nan=True)

        click(True);wait(lambda:window.process is None and window.stopper is None)
        assert window.ready and window.preview_postprocess,window.result_text.text()
        assert window.postprocess_toggle.isChecked() and read_record(job)['postprocess'] is True
        assert postprocess_cache.ready(job,verify_hashes=True)
        wait(lambda:window.preview.index==180,30)
        assert not np.array_equal(raw_points,window.preview.points,equal_nan=True)
        corrected=window.preview.points.copy()
        window.grab().save(str(case/'on.png'))
        exports=[exported('official-global.fbx',True,'global'),exported('official-camera.fbx',True,'camera')]
        count=len(stages)
        click(False);assert not window.preview_postprocess
        assert np.array_equal(raw_points,window.preview.points,equal_nan=True)
        click(True);assert window.preview_postprocess
        assert np.array_equal(corrected,window.preview.points,equal_nan=True)
        assert len(stages)==count,'Cached switching should not launch models.'
        window.close()

        window=MocapWindow(library);window.show();instrument()
        wait(lambda:window.ready and window.process is None)
        assert window.job==job and window.preview_postprocess and window.postprocess_toggle.isChecked()
        assert window._export_space()=='camera'
        assert np.array_equal(corrected,window.preview.points,equal_nan=True)

        # Reject a variant when the raw checkpoint or preview no longer matches.
        raw=job/'gem/gem_prediction.pt';old_stat=raw.stat()
        os.utime(raw,ns=(old_stat.st_atime_ns,old_stat.st_mtime_ns+100000000))
        assert not postprocess_cache.ready(job)
        os.utime(raw,ns=(old_stat.st_atime_ns,old_stat.st_mtime_ns))
        assert postprocess_cache.ready(job)
        preview=postprocess_cache.folder(job)/'preview.npz';preview_stat=preview.stat()
        os.utime(preview,ns=(preview_stat.st_atime_ns,preview_stat.st_mtime_ns+100000000))
        assert not postprocess_cache.ready(job)
        os.utime(preview,ns=(preview_stat.st_atime_ns,preview_stat.st_mtime_ns))
        assert postprocess_cache.ready(job)

        click(False)
        # A genuine missing-contact failure must leave the raw result usable.
        backup=case/'raw-backup.pt';shutil.copy2(raw,backup)
        subprocess.run([str(GEM_PYTHON),'-c',
            'import torch,sys;p=sys.argv[1];d=torch.load(p,weights_only=False);d["net_outputs"].pop("static_conf_logits");torch.save(d,p)',str(raw)],check=True)
        click(True);wait(lambda:window.process is None and window.stopper is None)
        assert window.ready and not window.preview_postprocess and not window.postprocess_toggle.isChecked()
        assert read_record(job)['postprocess'] is False and 'contact data' in window.result_text.text()
        assert np.array_equal(window.preview.points,raw_points,equal_nan=True)
        shutil.copy2(backup,raw)
        exports.append(exported('raw-global.fbx',False,'global'))
        assert all(digest(Path(path))==value for path,value in original.items())
        assert not any(stage in stages for stage in ('gem_detect','person_probe','person_track','gem_vitpose','gem_features','gem_infer'))
        write_json(artifacts/'verification.json',dict(passed=True,case=str(case),job=str(job),exports=exports,stages=stages,
            checks=['real official postprocessor and corrected preview','cancel preserves raw selection','missing-contact failure falls back to raw',
                    'completed variant caching','selection and coordinate persistence','source and output fingerprint invalidation',
                    'corrected Global/Camera and raw FBX reimport','original tensors/projection preserved','no video reanalysis']))
        print('POSTPROCESS_APP_PASS',case,flush=True)
    finally:
        if window.process is not None:
            window.cancel();wait(lambda:window.process is None and window.stopper is None)
        window.close()


if __name__=='__main__':main()
