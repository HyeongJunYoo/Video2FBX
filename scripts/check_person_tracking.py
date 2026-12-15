"""Actual desktop multi-person selection, persistence, cancellation, GEM, and FBX."""
import ctypes
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import av
import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from mocap.desktop import MocapWindow
from mocap.history import content_hash, has_analysis, read_json, read_record, write_json
from ui_test_helpers import accept_source_range, accept_person_selection


def wait(predicate, seconds=240):
    end=time.monotonic()+seconds
    while not predicate():
        QApplication.processEvents();QTest.qWait(20)
        if time.monotonic()>end:raise TimeoutError('Tracking UI operation timed out')


def alive(pid):
    kernel=ctypes.windll.kernel32
    kernel.OpenProcess.restype=ctypes.c_void_p
    handle=kernel.OpenProcess(0x1000,False,pid)
    if not handle:return False
    try:
        code=ctypes.c_ulong();kernel.GetExitCodeProcess(ctypes.c_void_p(handle),ctypes.byref(code))
        return code.value==259
    finally:kernel.CloseHandle(ctypes.c_void_p(handle))


def children(root):
    raw=subprocess.check_output(['powershell','-NoProfile','-Command',
        'Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId | ConvertTo-Json -Compress'],text=True)
    rows=json.loads(raw);result={root}
    while True:
        new={r['ProcessId'] for r in rows if r['ParentProcessId'] in result}
        if new.issubset(result):return result
        result.update(new)


def main():
    app=QApplication([])
    root=ROOT/'output/person-tracking-check';root.mkdir(parents=True,exist_ok=True)
    test=Path(tempfile.mkdtemp(prefix='case-',dir=root))
    source=ROOT/'output/tracker-comparison/crossing/video.mp4'
    if not source.is_file():raise FileNotFoundError('Prepare the public crossing evaluation clip first.')
    clip=test/'다인 영상.mp4'
    with av.open(str(source)) as incoming,av.open(str(clip),'w') as outgoing:
        stream=outgoing.add_stream('libx264',rate=10);stream.width=768;stream.height=576
        stream.pix_fmt='yuv420p';stream.options={'crf':'18','preset':'fast'}
        for i,frame in enumerate(incoming.decode(video=0)):
            if i>=30:break
            frame.pts=i;frame.time_base=Fraction(1,10)
            for packet in stream.encode(frame):outgoing.mux(packet)
        for packet in stream.encode():outgoing.mux(packet)
    original=content_hash(clip)
    window=MocapWindow(test/'library',restore_selection=False);window.show()
    try:
        window.start_analysis(clip)
        accept_source_range(window)
        wait(lambda:window.process is None)
        job=window.job
        assert read_record(job)['state']=='awaiting_person',window.result_text.text()
        assert window.pages.currentWidget() is window.person_page
        assert not window.person_start.isEnabled() and not window.export_button.isEnabled()
        assert not (job/'gem/input.npz').exists()
        probe=read_json(job/'person-candidates.json');assert len(probe['candidates'])>=3
        window.grab().save(str(test/'person-selection.png'))
        # Waiting for a choice is persisted across app restarts.
        window.close();window=MocapWindow(test/'library');window.show()
        wait(lambda:window.job==job and window.pages.currentWidget() is window.person_page)
        # Pick the brown-jacket subject nearest the reference box, not a fixed detector order.
        reference=np.array([371,231,421,326])
        selected=min(range(len(probe['candidates'])),key=lambda i:np.linalg.norm(np.array(probe['candidates'][i]['bbox'])-reference))
        x1,y1,x2,y2=probe['candidates'][selected]['bbox'];area=window.person_canvas.area()
        point=QPoint(round(area.left()+(x1+x2)/2/probe['width']*area.width()),
                     round(area.top()+(y1+y2)/2/probe['height']*area.height()))
        QTest.mouseClick(window.person_canvas,Qt.MouseButton.LeftButton,pos=point)
        assert window.person_canvas.current == selected
        QTest.mouseClick(window.person_start,Qt.MouseButton.LeftButton)
        wait(lambda:window.stage=='person_track' and window.process is not None and window.process.processId()!=0)
        QTest.qWait(1800)
        worker_pids=children(int(window.process.processId()))
        window.cancel();wait(lambda:window.process is None and window.stopper is None,30)
        wait(lambda:not any(alive(pid) for pid in worker_pids),15)
        assert read_record(job)['state']=='cancelled' and not has_analysis(read_record(job))
        chosen=read_json(job/'person-target.json')
        assert chosen['candidate_index']==selected and chosen['selection_method']=='user_click'
        window.close();window=MocapWindow(test/'library');window.show();wait(lambda:window.job==job)
        window.retry_job();accept_person_selection(window,selected);wait(lambda:window.process is None,240)
        assert window.ready,window.result_text.text()
        record=read_record(job);assert has_analysis(record)
        assert read_json(job/'person-target.json')==chosen
        metadata=read_json(job/'inference.json')
        assert metadata['target_id']==chosen['target_id'] and metadata['tracking_backend']=='dam_bounded'
        assert metadata['postprocess'] is False
        with np.load(job/'preview.npz') as data:
            assert data['pred_keypoints_2d'].shape[1:]==(77,2)
        window.grab().save(str(test/'gem-preview.png'))
        destination=test/'selected-person.fbx'
        window.start_export(destination,'camera');wait(lambda:window.process is None,180)
        assert destination.is_file() and 'Animation saved' in window.result_text.text(),window.result_text.text()
        subprocess.run([str(ROOT/'.deps/blender-python/Scripts/python.exe'),str(ROOT/'scripts/check_soma_fbx.py'),
                        str(window.export_stage/destination.name)],cwd=ROOT,check=True)
        assert content_hash(clip)==original
        # Tampering with a selected target must not reuse an existing feature cache.
        changed=chosen.copy();changed['candidate_index']=(selected+1)%len(probe['candidates'])
        write_json(job/'person-target.json',changed)
        result=subprocess.run([str(ROOT/'.deps/gem-python/Scripts/python.exe'),'-X','utf8','-m','mocap.gem_app',
                               'vitpose',str(job)],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
        write_json(job/'person-target.json',chosen)
        assert result.returncode!=0 and 'person selection record' in result.stdout+result.stderr
        report=dict(passed=True,job=str(job),export=str(destination),worker_pids=sorted(worker_pids),
            checks=['actual multi-person detector','click maps to source coordinates','selection waits and persists',
                    'cancel kills job process tree','retry retains target','actual DAM and GEM inference',
                    '77-joint preview','SOMA FBX reimport','source unchanged','target tampering rejected'])
        write_json(root/'verification.json',report);print('PERSON_TRACKING_PASS',json.dumps(report),flush=True)
    finally:
        if window.process is not None:
            window.cancel();wait(lambda:window.process is None and window.stopper is None,30)
        window.close()


if __name__=='__main__':main()
