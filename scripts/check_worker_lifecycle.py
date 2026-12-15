"""Exercise Qt worker contention, retry status, cancellation and stale signals."""
from pathlib import Path
import os
import sys
import tempfile
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def write_worker():
    from mocap.atomic_io import atomic_write
    from mocap.events import event
    path=Path(sys.argv[2])
    atomic_write(path,lambda f:f.write(b'new checkpoint'),details={'saved_frames':400,'frames':450})
    event('complete',stage='gem_vitpose')


def main():
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtTest import QTest
    from PySide6.QtCore import QTimer
    from mocap.desktop import MocapWindow,WORKER_PYTHON
    from mocap.history import read_record,write_json
    from mocap.job_lock import job_lock
    from check_cache_safety import spawn,release
    app=QApplication([])
    out=ROOT/'output/worker-lifecycle-check';out.mkdir(exist_ok=True)
    folder=Path(tempfile.mkdtemp(prefix='case-',dir=out))
    window=MocapWindow(folder,restore_selection=False)
    def wait(predicate,seconds=20):
        end=time.monotonic()+seconds
        while not predicate():
            app.processEvents();QTest.qWait(10)
            if time.monotonic()>end:raise TimeoutError(window.result_text.text())
    holders=[]
    try:
        job=folder/'job';job.mkdir();window.history.register(job,source=ROOT/'samples/prototype.mp4')
        window.job=job;window.source=ROOT/'samples/prototype.mp4'
        path=job/'vitpose.pt';path.write_bytes(b'committed 400')
        (job/'gem_vitpose.log').write_text('prior log\n',encoding='utf-8')
        original=(job/'job.json').read_bytes()
        command=['-u',str(Path(__file__).resolve()),'--write',str(path)]
        holder=spawn('--hold-job',job);holders.append(holder)
        window._busy('Test contention');window._launch('gem_vitpose',WORKER_PYTHON,command)
        wait(lambda:window.process is None)
        assert 'another window or program' in window.result_text.text()
        assert (job/'job.json').read_bytes()==original and (job/'gem_vitpose.log').read_text()=='prior log\n'
        release(holder)
        # Actual file lock provokes save_retry on the screen; cancel while waiting.
        holder=spawn('--hold-file',path);holders.append(holder)
        window._busy('Test cancel');window._launch('gem_vitpose',WORKER_PYTHON,command)
        wait(lambda:'Retrying the save' in window.progress_detail.text())
        old_id=window.run_id;old_process=window.process
        beats=[];timer=QTimer();timer.setInterval(10);timer.timeout.connect(lambda:beats.append(1));timer.start()
        QTest.qWait(150);assert len(beats)>3
        window.cancel()
        window._launch('gem_vitpose',WORKER_PYTHON,command)
        assert window.run_id==old_id
        wait(lambda:window.process is None and window.stopper is None)
        timer.stop();assert read_record(job)['state']=='cancelled'
        assert path.read_bytes()==b'committed 400'
        with job_lock(job):pass
        release(holder)
        # Restart successfully, and prove late signals cannot complete the new worker.
        next_stages=[];window._launch_gem=lambda stage:next_stages.append(stage)
        window._busy('Test resume');window._launch('gem_vitpose',WORKER_PYTHON,command)
        new_id=window.run_id;assert new_id!=old_id
        stale=[];window._worker_signal(old_process,old_id,lambda:stale.append(1));assert not stale
        wait(lambda:window.process is None)
        assert next_stages==['gem_features'] and path.read_bytes()==b'new checkpoint'
        log=(job/'gem_vitpose.log').read_text(encoding='utf-8')
        assert log.startswith('prior log') and 'save_retry' in log and 'worker_finished' in log
        assert read_record(job)['worker_run_id']==new_id
        holder=spawn('--hold-file',path);holders.append(holder)
        window._busy('Test close during save');window._launch('gem_vitpose',WORKER_PYTHON,command)
        wait(lambda:'Retrying the save' in window.progress_detail.text())
        with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Yes):
            window.close()
        wait(lambda:window.process is None and window.stopper is None)
        assert read_record(job)['state']=='cancelled' and path.read_bytes()==b'new checkpoint', (read_record(job)['state'],window.result_text.text())
        with job_lock(job):pass
        release(holder)
        write_json(out/'verification.json',dict(passed=True,folder=str(folder),checks=[
            'busy UI preserves job and prior logs','real sharing error displayed as retry',
            'UI heartbeat continues','cancel/relaunch race blocked','killed worker lock released',
            'old signals ignored','resume publishes checkpoint and advances once','close while saving persists cancellation']))
        print('WORKER_LIFECYCLE_PASS',flush=True)
    finally:
        for holder in holders:release(holder)
        if window.process is not None:
            window.cancel();wait(lambda:window.process is None and window.stopper is None)
        window.close()


if __name__=='__main__':
    if len(sys.argv)>1:write_worker()
    else:main()
