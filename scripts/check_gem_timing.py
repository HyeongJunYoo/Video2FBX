"""Verify 24/60/VFR source selection and actual preview pixels on the GEM 30 Hz timeline."""
from fractions import Fraction
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import av
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from mocap.gem_app import sample_timeline, write_input
from mocap.gem_engine import frames as inference_frames, source
from mocap.history import source_identity, content_hash, write_json
from mocap.preview import VideoPreview


def wait(predicate):
    deadline = time.monotonic() + 10
    while not predicate():
        QApplication.processEvents()
        QTest.qWait(5)
        if time.monotonic() > deadline:
            raise AssertionError('Preview frame timed out')


application = QApplication([])
root = ROOT / 'output/gem-app-check'
root.mkdir(exist_ok=True, parents=True)
folder = Path(tempfile.mkdtemp(prefix='timing-', dir=root))
cases = {'24fps': [round(i * 1000/24) for i in range(24)],
         '60fps': [round(i * 1000/60) for i in range(60)],
         'vfr': [0, 40, 100, 135, 200, 310, 340, 420, 600, 650, 730, 900]}
for name, stamps in cases.items():
    path = folder / (name + '.mp4')
    with av.open(str(path), 'w') as container:
        stream = container.add_stream('mpeg4', rate=30)
        stream.width, stream.height, stream.pix_fmt = 96, 64, 'yuv420p'
        stream.time_base = stream.codec_context.time_base = Fraction(1, 1000)
        for index, stamp in enumerate(stamps):
            pixels = np.zeros((64, 96, 3), dtype=np.uint8)
            pixels[:, :, 0] = index * 3
            pixels[:, :, 1] = 100
            frame = av.VideoFrame.from_ndarray(pixels, format='rgb24')
            # A nonzero container origin catches mixing video PTS with clip time.
            frame.pts, frame.time_base = stamp + 2000, Fraction(1, 1000)
            for packet in stream.encode(frame): container.mux(packet)
        for packet in stream.encode(): container.mux(packet)
    with av.open(str(path)) as container:
        frames = list(container.decode(video=0))
        times = np.array([float(frame.time) for frame in frames])
        expected = [frame.to_ndarray(format='rgb24') for frame in frames]
    sampling = sample_timeline(times-times[0], np.tile([0, 0, 96, 64], (len(times), 1)))
    assert np.allclose(np.diff(sampling['timestamps']), 1/30)
    assert sampling['timestamps'][-1] <= times[-1]-times[0] + 1e-5
    assert times[-1]-times[0] - sampling['timestamps'][-1] < 1/30 + 1e-5
    distances = abs((times-times[0])[None] - sampling['timestamps'][:, None])
    assert np.allclose(distances.min(axis=1), abs(sampling['source_times'] - sampling['timestamps']))
    sampled = list(inference_frames(path, sampling['timestamps'], start=2, sampling={
        '_source_indices': sampling['source_indices'], '_source_times': sampling['source_times']}))
    assert [i for i, _ in sampled] == list(range(2, len(sampling['timestamps'])))
    assert all(np.array_equal(pixels, expected[sampling['source_indices'][i]]) for i, pixels in sampled)
    raw = folder / (name + '.npz')
    np.savez(raw, timestamps=sampling['timestamps'], video_timestamps=sampling['source_times'], fps=30.,
             pred_keypoints_2d=np.zeros((len(sampling['timestamps']), 77, 2)))
    preview = VideoPreview()
    errors = []
    preview.failed.connect(errors.append)
    preview.load(path, raw, {'width': 96, 'height': 64, 'source_start_time': float(times[0]), 'keypoint_format': 'soma77'})
    try:
        count = len(sampling['timestamps'])
        visits = [0, count-1, 2, 3, 4, 5, 1, 0]
        visits += [i for i in range(1, count) if sampling['source_indices'][i] == sampling['source_indices'][i-1]]
        for index in visits:
            preview.seek(index)
            wait(lambda: preview.index == index and not preview.image.isNull() or bool(errors))
            assert not errors, errors
            image = preview.image
            actual = np.asarray(image.constBits()).reshape(image.height(), image.bytesPerLine())[:, :image.width()*3].reshape(64,96,3)
            assert np.array_equal(actual, expected[sampling['source_indices'][index]]), (name,index)
        print('TIMING_PASS', name, 'source', len(times), 'analysis', count, flush=True)
    finally:
        preview.clear()
    # Skip a leading segment without rewriting the source. Exercise both actual
    # GEM frame loading and preview seeks with absolute indices and rebased time.
    offset = 5
    job = folder / (name + '-intro'); job.mkdir()
    identity = source_identity(path); identity['sha256'] = content_hash(path)
    write_json(job/'source.json', identity)
    metadata = write_input(job,path,times[offset:]-times[offset],np.tile([0,0,96,64],(len(times)-offset,1)),
                           96,64,float(times[offset]),30.,source_frame_offset=offset,video_start_time=float(times[0]))
    _, stamps, _, info = source(job,job/'gem')
    selected = info['_source_indices']
    assert selected[0] == offset and stamps[0] == 0
    for resume in (0,2):
        sampled = list(inference_frames(path,stamps,start=resume,sampling=info))
        assert len(sampled) == len(stamps)-resume
        assert all(np.array_equal(rgb,expected[selected[index]]) for index,rgb in sampled)
    preview_file = job/'preview.npz'
    np.savez(preview_file,timestamps=stamps,video_timestamps=info['_source_times'],fps=30.,
             pred_keypoints_2d=np.zeros((len(stamps),77,2)))
    preview = VideoPreview(); errors=[]; preview.failed.connect(errors.append)
    preview.load(path,preview_file,{**metadata,'keypoint_format':'soma77'})
    try:
        for index in [0,len(stamps)-1,2,3,0]:
            preview.seek(index)
            wait(lambda:preview.index==index and not preview.image.isNull() or bool(errors))
            assert not errors,errors
            image=preview.image
            pixels=np.asarray(image.constBits()).reshape(image.height(),image.bytesPerLine())[:,:image.width()*3].reshape(64,96,3)
            assert np.array_equal(pixels,expected[selected[index]]),(name,index,'intro')
        print('INTRO_TIMING_PASS',name,'skipped',offset,'analysis',len(stamps),'video PTS',times[0],flush=True)
    finally:
        preview.clear()
