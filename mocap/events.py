"""Worker events without dependencies on Qt, Torch or the application controller."""
from contextvars import ContextVar
import json
import sys

EVENT_PREFIX = 'MOCAP_EVENT '
context = ContextVar('mocap_worker', default=None)


def event(kind, **values):
    current = context.get()
    if current:
        values = dict(values, run_id=current['run_id'])
        if kind == 'error':
            current['error'] = values.get('message', '')
    # One write keeps diagnostic-thread events from splitting the JSON newline.
    sys.stdout.write(EVENT_PREFIX + json.dumps(dict(event=kind, **values), ensure_ascii=False) + '\n')
    sys.stdout.flush()
