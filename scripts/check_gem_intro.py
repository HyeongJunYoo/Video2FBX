"""Real detector + GEM: empty intro, empty video, too-short tail and correct export timing."""
import json
from fractions import Fraction
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import av
import numpy as np
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from mocap.desktop import MocapWindow
from mocap.gem_engine import frames, source
from mocap.history import content_hash, read_json, read_record, write_json
from ui_test_helpers import accept_source_range, accept_person_selection


def wait(predicate, timeout=240):
    deadline = time.monotonic() + timeout
    while not predicate():
        QApplication.processEvents(); QTest.qWait(20)
        if time.monotonic() > deadline:
            raise TimeoutError('Intro analysis did not finish')


def video(path, person_frames):
    with av.open(str(ROOT/'samples/prototype.mp4')) as container:
        samples = [f.to_ndarray(format='rgb24') for f in container.decode(video=0)]
    pixels = [np.zeros_like(samples[0]) for _ in range(45)] + samples[:person_frames]
    with av.open(str(path), 'w') as container:
        stream = container.add_stream('libx264', rate=30)
        stream.width, stream.height = pixels[0].shape[1], pixels[0].shape[0]
        stream.pix_fmt = 'yuv420p'; stream.options = {'crf': '18', 'preset': 'fast'}
        for i, rgb in enumerate(pixels):
            frame = av.VideoFrame.from_ndarray(rgb, format='rgb24')
            frame.pts, frame.time_base = i, Fraction(1, 30)
            for packet in stream.encode(frame): container.mux(packet)
        for packet in stream.encode(): container.mux(packet)


def main():
    application = QApplication([])
    artifacts = ROOT/'output/gem-intro-check'
    artifacts.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='case-', dir=artifacts))
    path = folder/'intro-person.mp4'; video(path, 90)
    before = content_hash(path)
    window = MocapWindow(folder/'library', restore_selection=False)
    try:
        window.start_analysis(path)
        accept_source_range(window)
        accept_person_selection(window)
        job = window.job
        wait(lambda: window.process is None)
        assert window.ready, window.result_text.text()
        meta = read_json(job/'inference.json')
        assert meta['skipped_leading_frames'] == 45 and abs(meta['analysis_start_seconds']-1.5)<1e-5, meta
        assert meta['frames'] == 90 and meta['postprocess'] is False
        assert window.analysis_start_seconds == 1.5 and 'where the person first appears' in window.preview_caption.text()
        with av.open(str(path)) as c:
            expected = [f.to_ndarray(format='rgb24') for f in c.decode(video=0)]
        _, times, boxes, sampling = source(job, job/'gem')
        assert sampling['_source_indices'][0] == 45 and times[0] == 0
        # Actual frames sent to GEM after seeking/resuming are original frames 45 onward.
        sampled = list(frames(path, times, sampling=sampling))
        assert len(sampled) == 90
        for i, rgb in sampled:
            assert np.array_equal(rgb, expected[i+45])
        for index in [0,89,12,60,0]:
            window.preview.seek(index)
            wait(lambda: window.preview.index == index and not window.preview.image.isNull())
            image = window.preview.image
            rgb = np.asarray(image.constBits()).reshape(image.height(),image.bytesPerLine())[:,:image.width()*3].reshape(image.height(),image.width(),3)
            assert np.array_equal(rgb, expected[index+45]), index
        exports = []
        window.postprocess_toggle.setChecked(False)  # alignment check uses the raw result
        wait(lambda: window.process is None and window.ready)
        for space in ['global','camera']:
            destination = folder/f'intro-{space}.fbx'; window.start_export(destination, space)
            wait(lambda: window.process is None)
            assert 'Animation saved' in window.result_text.text(), window.result_text.text()
            report = read_json(window.export_stage/destination.with_suffix('.export.json').name)
            assert report['frames'] == 90 and abs(report['duration']-89/30)<1e-5
            assert report['skipped_leading_frames']==45 and report['analysis_start_seconds']==1.5
            assert report['coordinate_space']==space and report['postprocess'] is False
            subprocess.run([str(ROOT/'.deps/blender-python/Scripts/python.exe'), str(ROOT/'scripts/check_soma_fbx.py'),
                            str(window.export_stage/destination.name)],check=True)
            exports.append(report)
        window.close()
        window = MocapWindow(folder/'library')
        wait(lambda: window.ready)
        assert window.job == job and window.analysis_start_seconds == 1.5
        assert 'where the person first appears' in window.preview_caption.text()
        # Cached retry keeps the same offset instead of skipping the intro twice.
        cache_before = content_hash(job/'gem/input.npz')
        subprocess.run([str(ROOT/'.deps/gem-python/Scripts/python.exe'),'-X','utf8','-m','mocap.gem_app',
                        'detect',str(job),'--video',str(path)],cwd=ROOT,check=True)
        assert cache_before == content_hash(job/'gem/input.npz') and before == content_hash(path)
        failures = []
        for name,count,message in [('empty',0,'Checked 45 frames in the selected range'),('too-short',1,'rest of the video is too short')]:
            clip = folder/f'{name}.mp4'; video(clip,count)
            window.start_analysis(clip); accept_source_range(window); wait(lambda: window.process is None)
            if window.pages.currentWidget() is window.person_page:
                accept_person_selection(window); wait(lambda: window.process is None)
            assert not window.ready and message in window.result_text.text(), window.result_text.text()
            assert read_record(window.job)['state']=='failed'
            assert not (window.job/'gem/input.npz').exists() and not (window.job/'preview.npz').exists()
            failures.append(name)
        result = {'passed':True,'actual_gem_inference':True,'job':str(job),'skipped_frames':45,
                  'analysis_start_seconds':1.5,'source_unchanged':True,'exports':exports,
                  'checked':['original pixels for feature extraction and preview','restart offset','cached detect retry',*failures]}
        write_json(artifacts/'verification.json',result)
        print('GEM_INTRO_PASS',json.dumps(result),flush=True)
    finally:
        if window.process is not None:
            window.cancel();wait(lambda: window.process is None)
        window.close()


if __name__=='__main__':main()
