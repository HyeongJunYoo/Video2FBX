"""Actual production DAM inference without networking or optional evaluation imports."""
from pathlib import Path
import socket
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import av
import numpy as np


def main():
    attempts=[]
    def denied(*args,**kwargs):
        attempts.append(str(args[1:2]));raise RuntimeError('Network forbidden during local tracking')
    socket.socket.connect=denied
    socket.create_connection=denied
    socket.getaddrinfo=denied
    from mocap.tracker_backends import create_tracker
    tracker=create_tracker('dam_bounded',[125,15,285,435],30)
    with av.open(str(ROOT/'samples/prototype.mp4')) as container:
        for i,frame in enumerate(container.decode(video=0)):
            rgb=frame.to_ndarray(format='rgb24')
            if i==0:
                # Use the detector box from an already verified production job.
                import json
                report=json.loads((ROOT/'output/gem-app-check/verification.json').read_text(encoding='utf-8'))
                target=json.loads((Path(report['job'])/'person-target.json').read_text(encoding='utf-8'))
                tracker.initial_box=np.asarray(target['bbox'],dtype=np.float32)
            result=tracker.update(rgb,np.empty((0,4)),np.empty(0),float(frame.time))
            assert result['box'] is not None and np.isfinite(result['box']).all()
            if i==1:break
    assert not attempts,attempts
    unwanted=[name for name in sys.modules if name=='vot' or name.startswith('vot.') or name=='boxmot' or name.startswith('boxmot.')]
    assert not unwanted,unwanted
    print('TRACKING_OFFLINE_PASS network_attempts=0 VOT_imports=0 BoxMOT_imports=0 actual_frames=2')


if __name__=='__main__':main()
