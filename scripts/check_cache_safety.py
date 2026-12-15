"""Real Windows file locks, worker contention, retry bounds and checkpoint integrity."""
import ctypes
from ctypes import wintypes
import errno
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def helper():
    mode, path = sys.argv[1:3]
    if mode == '--hold-job':
        from mocap.job_lock import job_lock
        with job_lock(path):
            print('LOCKED', flush=True); sys.stdin.readline()
    else:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.CreateFileW(path, 0x80000000, 3, None, 3, 0x80, None)  # no FILE_SHARE_DELETE
        if handle == ctypes.c_void_p(-1).value: raise ctypes.WinError(ctypes.get_last_error())
        try:
            print('LOCKED', flush=True); sys.stdin.readline()
        finally: kernel.CloseHandle(handle)


def spawn(mode, path):
    process = subprocess.Popen([sys.executable, '-X', 'utf8', str(Path(__file__).resolve()), mode, str(path)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if process.stdout.readline().strip() != 'LOCKED':
        raise AssertionError(process.stderr.read())
    return process


def release(process):
    if process.poll() is None:
        process.stdin.write('\n'); process.stdin.flush(); process.wait(timeout=10)


def main():
    import torch
    from mocap.atomic_io import atomic_write
    from mocap.gem_engine import save_tensor, cached_prefix
    from mocap.history import HistoryStore, read_json, write_json
    from mocap.job_lock import job_lock, JobBusyError
    from mocap.windows_diagnostics import file_users
    out = ROOT/'output/cache-safety'; out.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='잠금-', dir=out)); job = folder/'job'; job.mkdir()
    store = HistoryStore(folder); store.register(job, source=ROOT/'samples/prototype.mp4')
    path = job/'vitpose.pt'; path.write_bytes(b'last-good-cache'); checks=[]
    # Actual target lock: serialization runs once, then only publication retries.
    holder=spawn('--hold-file',path)
    users=file_users([str(path)])
    events=[]; writes=[]
    timer=threading.Timer(.45,release,args=(holder,));timer.start()
    try:
        atomic_write(path,lambda f:(writes.append(1),f.write(b'new-cache')),
                     emit=lambda kind,**kw:events.append((kind,kw)),diagnose=False)
    finally:release(holder);timer.join()
    assert path.read_bytes()==b'new-cache' and len(writes)==1
    assert [k for k,_ in events]==['save_retry','save_recovered']
    assert events[0][1]['winerror'] in (5,32,33)
    checks.append('real target lock releases: retries publication without serializing twice')
    # Hold the newly written temporary itself, using a real OS handle.
    replace=os.replace; blocked=[]
    def lock_temp(src,dst):
        if not blocked:
            p=spawn('--hold-file',src);blocked.append(p)
            threading.Timer(.4,release,args=(p,)).start()
        return replace(src,dst)
    with patch('mocap.atomic_io.os.replace',side_effect=lock_temp):
        atomic_write(path,lambda f:f.write(b'temp-lock-recovered'),diagnose=False,emit=lambda *a,**k:None)
    release(blocked[0]);assert path.read_bytes()==b'temp-lock-recovered'
    checks.append('real temporary file lock releases successfully')
    # Full default 10-second timeout; original bytes remain intact.
    old=path.read_bytes();holder=spawn('--hold-file',path);events=[];started=time.monotonic()
    try:
        try: atomic_write(path,lambda f:f.write(b'never-published'),details={'saved_frames':400,'frames':450},
                          diagnose=False,emit=lambda kind,**kw:events.append((kind,kw)))
        except OSError as e: assert '400' in str(e)
        else: raise AssertionError('Persistent lock was ignored')
    finally:release(holder)
    elapsed=time.monotonic()-started
    assert 9.9<=elapsed<13 and path.read_bytes()==old
    assert Path(events[-1][1]['temporary']).read_bytes()==b'never-published'
    checks.append('persistent real lock times out after 10s with prior cache and new temporary preserved')
    # Error whitelist and non-retryable disk failure.
    for code in (5,32,33):
        error=PermissionError('controlled sharing error');error.winerror=code
        calls=[]
        def transient(src,dst):
            calls.append(1)
            if len(calls)==1:raise error
            return replace(src,dst)
        with patch('mocap.atomic_io.os.replace',side_effect=transient):
            atomic_write(path,lambda f:f.write(b'ok'),diagnose=False,emit=lambda *a,**k:None)
        assert len(calls)==2
    with patch('mocap.atomic_io.os.replace',side_effect=OSError(errno.ENOSPC,'full')) as operation:
        try:atomic_write(path,lambda f:f.write(b'not-written'),diagnose=False,emit=lambda *a,**k:None)
        except OSError:pass
        else:raise AssertionError('Disk error ignored')
        assert operation.call_count==1 and path.read_bytes()==b'ok'
    def bad_writer(f):f.write(b'partial');raise ValueError('serialization failed')
    try:atomic_write(path,bad_writer,diagnose=False,emit=lambda *a,**k:None)
    except ValueError:pass
    else:raise AssertionError('Serialization error ignored')
    assert path.read_bytes()==b'ok'
    checks.append('5/32/33 retried; disk and serialization errors preserve old bytes without retry')
    # Two processes and CLI entry points; rejected execution cannot mutate stage logs.
    log=job/'gem_vitpose.log';log.write_text('previous log',encoding='utf-8')
    old_record=(job/'job.json').read_bytes(); holder=spawn('--hold-job',job)
    try:
        command=[sys.executable,'-X','utf8','-m','mocap.gem_app','vitpose',str(job)]
        result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=30)
        assert result.returncode==75 and 'job_busy' in result.stdout,(result.returncode,result.stderr)
        assert log.read_text()=='previous log' and (job/'job.json').read_bytes()==old_record
        for action in [lambda:store.update(job,state='failed'),
                       lambda:__import__('mocap.person_tracking',fromlist=['select_candidate']).select_candidate(job,0),
                       lambda:__import__('mocap.video_range',fromlist=['save_range']).save_range(job,0,10)]:
            try:action()
            except JobBusyError:pass
            else:raise AssertionError('Concurrent mutation was accepted')
        other=folder/'other';other.mkdir()
        with job_lock(other):pass
    finally:release(holder)
    checks.append('same-job CLI/history/target/range changes blocked; other folders independent')
    # Kill the actual holder (sys.executable is a venv redirector on Windows).
    holder=spawn('--hold-job',job)
    subprocess.run(['taskkill','/PID',str(holder.pid),'/T','/F'],capture_output=True,check=True)
    holder.wait(timeout=10)
    with job_lock(job):
        with job_lock(job):pass
    checks.append('forced process-tree exit releases OS lock; leftover file and nested calls safe')
    # Real torch serialization in a Korean path, cache identity and shape validation.
    for i in range(220):
        save_tensor(path,{'kp2d':torch.ones((i+1,77,3)),'input_id':'same-input'},saved_frames=i)
    records,count=cached_prefix(path,['kp2d'],'same-input');assert count==220
    try:cached_prefix(path,['kp2d'],'wrong-input')
    except ValueError:pass
    else:raise AssertionError('Input mismatch accepted')
    save_tensor(path,{'kp2d':torch.zeros((10,2,3)),'input_id':'same-input'})
    try:cached_prefix(path,['kp2d'],'same-input')
    except ValueError:pass
    else:raise AssertionError('Bad shape accepted')
    checks.append('220 Korean-path torch checkpoint replacements and invalid cache rejection')
    report={'passed':True,'folder':str(folder),'checks':checks,'restart_manager':users,'timeout_seconds':elapsed}
    write_json(out/'verification.json',report);print('CACHE_SAFETY_PASS',json.dumps(report),flush=True)


if __name__=='__main__':
    if len(sys.argv)>1:helper()
    else:main()
