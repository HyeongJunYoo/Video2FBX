"""Process-owned OS locks. Lock files are stable and never used as stale-PID locks."""
from contextlib import contextmanager
from functools import wraps
import os
from pathlib import Path
import threading

_local = threading.local()


class JobBusyError(OSError):
    def __init__(self, job):
        self.job = Path(job)
        super().__init__('Another process is working on this job. Try again when it finishes.')


@contextmanager
def job_lock(job):
    job = Path(job).resolve()
    key = os.path.normcase(str(job))
    held = getattr(_local, 'held', None)
    if held is None:
        held = _local.held = set()
    if key in held:
        yield
        return
    # File is deliberately kept after release; deleting it creates lock races.
    stream = (job / '.worker.lock').open('a+b')
    os.set_inheritable(stream.fileno(), False)
    try:
        if os.name == 'nt':
            import msvcrt
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                if error.errno in (13, 11, 36) or getattr(error, 'winerror', None) in (32, 33):
                    raise JobBusyError(job) from error
                raise
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise JobBusyError(job) from error
        held.add(key)
        try:
            yield
        finally:
            held.remove(key)
            if os.name == 'nt':
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)
    finally:
        stream.close()


def locked_job(function):
    @wraps(function)
    def call(job, *args, **kwargs):
        with job_lock(job):
            return function(job, *args, **kwargs)
    return call
