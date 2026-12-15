"""Real disappearance/reappearance: block gaps, restore review, export selected valid span."""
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
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from mocap.desktop import MocapWindow
from mocap.history import content_hash, has_analysis, read_json, read_record, write_json
from ui_test_helpers import accept_source_range, accept_person_selection


def wait(predicate,seconds=240):
    end=time.monotonic()+seconds
    while not predicate():
        QApplication.processEvents();QTest.qWait(20)
        if time.monotonic()>end:raise TimeoutError('Review workflow timed out')


def main():
    app=QApplication([])
    root=ROOT/'output/tracking-review-check';root.mkdir(parents=True,exist_ok=True)
    test=Path(tempfile.mkdtemp(prefix='case-',dir=root));clip=test/'exit-and-return.mp4'
    original=ROOT/'output/tracker-comparison/reentry/video.mp4'
    with av.open(str(original)) as incoming,av.open(str(clip),'w') as outgoing:
        stream=outgoing.add_stream('libx264',rate=10);stream.width=768;stream.height=576
        stream.pix_fmt='yuv420p';stream.options={'crf':'18','preset':'fast'}
        for i,frame in enumerate(incoming.decode(video=0)):
            if i<110:continue
            if i>=190:break
            frame.pts=i-110;frame.time_base=Fraction(1,10)
            for packet in stream.encode(frame):outgoing.mux(packet)
        for packet in stream.encode():outgoing.mux(packet)
    window=MocapWindow(test/'library',restore_selection=False);window.show()
    try:
        window.start_analysis(clip);accept_source_range(window);wait(lambda:window.process is None)
        assert window.pages.currentWidget() is window.person_page,window.result_text.text()
        job=window.job;probe=read_json(job/'person-candidates.json')
        reference=np.array([127,167,155,232])
        selected=min(range(len(probe['candidates'])),key=lambda i:np.linalg.norm(np.array(probe['candidates'][i]['bbox'])-reference))
        QTest.keyClicks(window.person_canvas, str(selected+1));window._confirm_person()
        wait(lambda:window.process is None)
        assert not window.ready and not has_analysis(read_record(job))
        assert read_record(job)['state']=='needs_review',window.result_text.text()
        assert window.pages.currentWidget() is window.tracking_review_page
        assert not window.export_button.isEnabled() and not (job/'gem/gem_prediction.pt').exists()
        assert window.tracking_ranges.count()>=2
        window.grab().save(str(test/'review.png'))
        target=read_json(job/'person-target.json')
        window.close();window=MocapWindow(test/'library');window.show()
        wait(lambda:window.job==job and window.pages.currentWidget() is window.tracking_review_page)
        interval=window.tracking_ranges.itemData(window.tracking_ranges.count()-1)
        assert interval['start']>30
        window.tracking_ranges.setCurrentIndex(window.tracking_ranges.count()-1)
        window._confirm_tracking_range()
        wait(lambda:window.stage=='gem_features' and window.process is not None)
        input_hash=content_hash(job/'gem/input.npz')
        window.cancel();wait(lambda:window.process is None and window.stopper is None,30)
        window.retry_job();accept_person_selection(window,selected);wait(lambda:window.process is None)
        assert window.ready,window.result_text.text()
        assert content_hash(job/'gem/input.npz')==input_hash, 'Resuming a selected range must not change its cache identity'
        metadata=read_json(job/'inference.json')
        assert metadata['range_selected'] and metadata['tracking_range']==[interval['start'],interval['end']]
        assert metadata['target_id']==target['target_id']
        with np.load(job/'gem/input.npz') as data:
            assert data['source_indices'][0]==interval['start']
            assert data['source_indices'][-1]<interval['end']
            assert data['timestamps'][0]==0.
        assert '선택한 연속 구간' in window.preview_caption.text()
        destination=test/'reappeared-person.fbx';window.start_export(destination)
        wait(lambda:window.process is None,180)
        assert destination.is_file() and 'Animation saved' in window.result_text.text()
        subprocess.run([str(ROOT/'.deps/blender-python/Scripts/python.exe'),str(ROOT/'scripts/check_soma_fbx.py'),
                        str(window.export_stage/destination.name)],cwd=ROOT,check=True)
        window.grab().save(str(test/'selected-range.png'))
        report=dict(passed=True,job=str(job),selected_range=interval,fbx=str(destination),
            checks=['real offscreen gap','no inference across gap','review persists after restart',
                    'user selects continuous interval','selected-range cancel/retry preserves cache identity',
                    'same target after reappearance','source offset preserved',
                    'actual GEM inference','native FBX reimport'])
        write_json(root/'verification.json',report);print('TRACKING_REVIEW_PASS',json.dumps(report),flush=True)
    finally:
        if window.process is not None:
            window.cancel();wait(lambda:window.process is None and window.stopper is None,30)
        window.close()


if __name__=='__main__':main()
