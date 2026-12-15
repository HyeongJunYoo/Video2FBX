"""Publish a completed checkpoint without deleting the previous checkpoint."""
import os
from pathlib import Path
import tempfile
import threading
import time
from datetime import datetime, timezone

from .events import event, context


def file_state(path):
    try:
        stat = Path(path).stat()
        return dict(exists=True, bytes=stat.st_size, attributes=getattr(stat, 'st_file_attributes', None))
    except OSError as error:
        return dict(exists=False, error=str(error))


def _diagnostic(paths, context_values):
    # Bound reporting latency without holding up checkpoint retries or cancel.
    def monitor():
        result = {}
        def query():
            try:
                from .windows_diagnostics import file_users
                result['value'] = file_users(paths)
            except Exception as error:
                result['value'] = {'status': 'unknown', 'error': str(error)}
        query_thread = threading.Thread(target=query, daemon=True)
        query_thread.start(); query_thread.join(2.)
        try:
            event('save_diagnostic', **context_values, file_users=result.get('value', {'status': 'timeout'}))
        except Exception:
            pass  # Diagnostics must never replace the actual checkpoint failure.
    thread = threading.Thread(target=monitor, daemon=True, name='file-lock-diagnostic')
    thread.start()


def atomic_write(path, writer, *, timeout=10., details=None, emit=event, diagnose=True):
    path = Path(path)
    current = context.get() or {}
    info = dict(details or {}, run_id=current.get('run_id'), stage=current.get('stage'),
                pid=os.getpid(), parent_pid=os.getppid(), target=str(path))
    fd, temporary_name = tempfile.mkstemp(prefix='.' + path.stem + '.', suffix='.partial' + path.suffix, dir=path.parent)
    temporary = Path(temporary_name)
    info['temporary'] = str(temporary)
    def report(kind, **values):
        try:
            emit(kind, **values)
        except Exception:
            pass
    # Never delete a failed temporary: incomplete writes are labelled separately.
    try:
        with os.fdopen(fd, 'wb') as stream:
            writer(stream)
            stream.flush()
    except Exception as error:
        report('save_failed', **info, phase='write', temporary_complete=False, message=str(error))
        raise
    started = time.monotonic()
    delay, attempts = .1, 0
    while True:
        attempts += 1
        try:
            os.replace(temporary, path)
        except OSError as error:
            code = getattr(error, 'winerror', None)
            elapsed = time.monotonic() - started
            retryable = code in (5, 32, 33)
            snapshot = dict(info, phase='replace', temporary_complete=True, winerror=code, errno=error.errno,
                attempts=attempts, elapsed=round(elapsed, 3), utc=datetime.now(timezone.utc).isoformat(),
                target_state=file_state(path), temporary_state=file_state(temporary))
            if attempts == 1:
                report('save_retry' if retryable else 'save_failed', **snapshot)
                if diagnose and retryable:
                    _diagnostic([str(path), str(temporary)], info)
            if not retryable or elapsed >= timeout:
                report('save_failed', **snapshot, message=str(error))
                saved = info.get('saved_frames')
                if saved:
                    hint = f'A retry resumes from the last good save at frame {saved:,}.'
                elif snapshot['target_state']['exists']:
                    hint = 'The existing file was kept. A retry checks it and continues.'
                else:
                    hint = 'Nothing was saved yet, so this step has to start over.'
                raise OSError(f"Couldn't save the analysis result (Windows error {code}). {hint}\n"
                              f'Earlier results were kept. Diagnostic log: {current.get("log_path", path.parent)}\n{error}') from error
            time.sleep(min(delay, max(0., timeout - elapsed)))
            delay = min(1., delay * 2)
        else:
            if attempts > 1:
                report('save_recovered', **info, attempts=attempts, elapsed=round(time.monotonic() - started, 3))
            return
