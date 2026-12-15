"""Conservative stage estimates from measured progress and comparable local runs."""
from collections import deque
import hashlib
import math
import platform
from statistics import median
import time

from .history import read_json, write_json

SCHEMA = 1
LINEAR_STAGES = {'person_track', 'gem_vitpose', 'gem_features', 'gem_preview', 'gem_rig', 'video_index'}


def family(stage):
    if stage.startswith('person_'):
        return 'tracking'
    if stage.startswith('gem_'):
        return 'gem'
    return stage


def software_profile(root):
    digest = hashlib.sha256()
    for name in ('requirements-gem.txt', 'mocap/gem_engine.py',
                 'mocap/tracker_backends.py', 'mocap/dam_memory.py', 'scripts/export_soma_fbx.py'):
        path = root / name
        if path.is_file():
            digest.update(path.read_bytes())
    return dict(machine=f'{platform.node()}:{platform.machine()}:{platform.processor()}',
                software=digest.hexdigest(), schema=SCHEMA)


def pretty_duration(seconds):
    if seconds is None or not math.isfinite(seconds):
        return 'estimating'
    seconds = max(1, int(math.ceil(seconds)))
    if seconds < 60:
        return f'about {seconds} s'
    minutes = math.ceil(seconds / 60)
    if minutes < 60:
        return f'about {minutes} min'
    return f'about {minutes // 60} h {minutes % 60} min'


class TimingHistory:
    def __init__(self, path, profile):
        self.path = path
        self.profile = profile
        saved = read_json(path)
        self.records = saved.get('records', []) if saved.get('profile') == profile else []
        self.runtimes = saved.get('runtimes', {}) if saved.get('profile') == profile else {}

    def context(self, stage, width=0, height=0):
        return dict(width=int(width), height=int(height), runtime=self.runtimes.get(family(stage)))

    def runtime(self, stage, data):
        self.runtimes[family(stage)] = data

    def save(self):
        write_json(self.path, dict(profile=self.profile, runtimes=self.runtimes, records=self.records[-240:]))

    def record(self, item):
        if item['elapsed'] > 0 and math.isfinite(item['elapsed']):
            self.records.append(item)
            self.records = self.records[-240:]
            self.save()

    def predict(self, stage, units, context):
        if units <= 0:
            return None
        choices = []
        for item in self.records:
            if item.get('stage') != stage or item.get('context') != context or item.get('units', 0) <= 0:
                continue
            # Cache-only or partial runs cannot stand in for a full sequence inference.
            if stage not in LINEAR_STAGES and item.get('cached', 0):
                continue
            new = item['units'] - item.get('cached', 0)
            if new <= 0:
                continue
            ratio = units / new
            if stage in LINEAR_STAGES and .25 <= ratio <= 4:
                setup, tail = item.get('setup', 0), item.get('tail', 0)
                estimate = setup + max(0, item['elapsed'] - setup - tail) * ratio + tail
            elif stage not in LINEAR_STAGES and .8 <= ratio <= 1.25:
                estimate = item['elapsed']
            else:
                continue
            choices.append((abs(math.log(ratio)), estimate))
        return median(value for _, value in sorted(choices)[:5]) if choices else None

    def overhead(self, stage, context, field):
        values = [item.get(field, 0) for item in self.records
                  if item.get('stage') == stage and item.get('context') == context]
        return median(values[-8:]) if values else 0.


class StageEstimate:
    def __init__(self, history, clock=time.monotonic):
        self.history, self.clock = history, clock
        self.stage = None
        self.running = False

    def begin(self, stage, units, context):
        self.stage, self.total, self.context = stage, units, context
        self.started = self.clock()
        self.running = True
        self.samples = deque(maxlen=12)
        self.completed = self.cached = 0
        self.setup = None
        self.last_progress = None
        self.review_needed = False

    @property
    def elapsed(self):
        return max(0., self.clock() - self.started) if self.running else 0.

    def progress(self, completed, total, cached=0):
        if not self.running:
            return
        now = self.clock()
        if total > 0:
            self.total = total
        if completed < self.completed or cached != self.cached:
            self.samples.clear()
        self.cached = max(0, cached)
        self.completed = max(0, completed)
        if self.setup is None and completed == cached:
            self.setup = now - self.started
        new = max(0, completed - self.cached)
        if not self.samples or now - self.samples[-1][0] >= .1:
            self.samples.append((now, new))
        self.last_progress = now

    def remaining(self):
        if not self.running or self.total <= 0:
            return None
        if self.completed >= self.total:
            return None  # The caller displays finalization until the process succeeds.
        if len(self.samples) >= 2:
            duration = self.samples[-1][0] - self.samples[0][0]
            delta = self.samples[-1][1] - self.samples[0][1]
            if duration >= 1 and delta > 0:
                if self.clock() - self.samples[-1][0] > max(20., duration * 2):
                    return None
                rate = delta / duration
                tail = self.history.overhead(self.stage, self.context, 'tail')
                return (self.total - self.completed) / rate + tail
        predicted = self.history.predict(self.stage, self.total - self.cached, self.context)
        if predicted is not None and predicted > self.elapsed:
            return predicted - self.elapsed
        return None

    def finish(self, success):
        if not self.running:
            return 0.
        elapsed = self.elapsed
        self.running = False
        if success and self.stage not in ('download', 'inspect', 'relink', 'person_probe'):
            self.history.record(dict(stage=self.stage, context=self.context, units=self.total,
                cached=self.cached, elapsed=elapsed, setup=self.setup or 0.,
                tail=max(0., self.clock() - self.last_progress) if self.last_progress else 0.))
        return elapsed


def runtime_description(torch):
    return dict(gpu=torch.cuda.get_device_name(0), torch=torch.__version__, cuda=torch.version.cuda,
                device_memory=torch.cuda.get_device_properties(0).total_memory)
