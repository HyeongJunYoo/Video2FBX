"""Worker-owned job state, locks and logs, also used by direct CLI execution."""
from contextlib import redirect_stdout, redirect_stderr
import os
from pathlib import Path
import sys
import threading
import traceback
import uuid

from .events import context, event
from .job_lock import job_lock, JobBusyError


class Tee:
    def __init__(self, original, log, mutex):
        self.original, self.log, self.mutex = original, log, mutex
    def write(self, text):
        with self.mutex:
            if self.original:
                self.original.write(text)
            try:
                self.log.write(text); self.log.flush()
            except (OSError, ValueError):
                pass  # stdout remains available if file logging becomes inaccessible.
        return len(text)
    def flush(self):
        if self.original:
            self.original.flush()
    def __getattr__(self, name):
        return getattr(self.original, name)


def run_worker(job, stage, callback, *, run_id=None):
    job = Path(job).resolve()
    active = context.get()
    if active is not None:
        if active['job'] != str(job) or active['stage'] != stage:
            raise RuntimeError('Worker context does not match the requested job/stage')
        return callback()
    run_id = run_id or uuid.uuid4().hex
    info = dict(job=str(job), stage=stage, run_id=run_id, error='', pid=os.getpid())
    token = context.set(info)
    try:
        with job_lock(job):
            from .history import HistoryStore, has_analysis, read_record, GEM_ANALYSIS_STAGES, GEM_POSTPROCESS_STAGES, PERSON_STAGES, EXPORT_STAGES
            store = HistoryStore(job.parent)
            mutating = stage in ('download', 'video_index') + GEM_ANALYSIS_STAGES + GEM_POSTPROCESS_STAGES + PERSON_STAGES + EXPORT_STAGES
            log_path = job / f'{stage}.log'
            info['log_path'] = str(log_path)
            # Append, so retries and early failures never erase the prior evidence.
            with log_path.open('a', encoding='utf-8') as log:
                mutex = threading.RLock()
                with redirect_stdout(Tee(sys.stdout, log, mutex)), redirect_stderr(Tee(sys.stderr, log, mutex)):
                    updates = dict(worker_run_id=run_id, worker_pid=os.getpid())
                    if mutating:
                        updates.update(stage=stage, state='downloading' if stage == 'download' else
                                       'exporting' if stage in EXPORT_STAGES else 'analyzing', error='')
                    store.update(job, **updates)
                    event('worker_started', stage=stage, pid=os.getpid(), log_path=str(log_path))
                    try:
                        code = callback()
                        code = 0 if code is None else code
                    except SystemExit as error:
                        code = 0 if error.code is None else error.code if isinstance(error.code, int) else 1
                    except Exception as error:
                        traceback.print_exc()
                        event('error', message=str(error))
                        code = 1
                    # Persist completion/failure while still owning the OS lock.
                    if mutating:
                        if code:
                            store.update(job, state='failed', error=info['error'] or "The job didn't finish.")
                        elif stage == 'gem_preview':
                            store.update(job, state='ready', error='', analysis_valid=True, backend='gem-x', postprocess=False)
                        else:
                            record = read_record(job)
                            store.update(job, state='ready' if record and has_analysis(record) else 'incomplete', error='')
                    event('worker_finished', stage=stage, returncode=code)
                    return code
    except JobBusyError as error:
        event('job_busy', message=str(error), stage=stage)
        return 75
    except Exception as error:
        traceback.print_exc(); event('error', message=str(error))
        return 1
    finally:
        context.reset(token)
