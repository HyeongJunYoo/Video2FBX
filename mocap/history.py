"""Persistent desktop job records and conservative recovery of older jobs."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import time
from .job_lock import job_lock

ACTIVE_STATES = {'downloading', 'analyzing', 'exporting'}
STATE_LABELS = {'registered': 'Waiting', 'downloading': 'Downloading', 'analyzing': 'Analyzing',
                'exporting': 'Saving animation', 'ready': 'Analyzed', 'failed': 'Failed',
                'cancelled': 'Cancelled', 'incomplete': 'Needs analysis',
                'awaiting_range': 'Choose a range',
                'awaiting_person': 'Choose a person', 'needs_review': 'Check the tracking'}
KIND_LABELS = {'file': 'Video file', 'youtube': 'YouTube', 'direct': 'Video link'}
GEM_BACKEND = 'gem-x'
GEM_DEFAULT_EXPORT_SPACE = 'global'
SAM_BACKEND = 'sam-3d-body'
GEM_ANALYSIS_STAGES = ('gem_detect', 'gem_vitpose', 'gem_features', 'gem_infer', 'gem_preview')
GEM_POSTPROCESS_STAGES = ('gem_postprocess',)
PERSON_STAGES = ('person_probe', 'person_track', 'person_prepare')
# What a job keeps when its analysis restarts from person selection; logs are kept too.
SETUP_FILES = ('job.json', 'source.json', 'source-timeline.json', 'source-timeline.npz', 'analysis-range.json',
               'person-candidates.json', 'person-candidates.png', 'download.json', 'download.mp4', 'thumbnail.jpg',
               'thumbnail.partial.jpg', '.worker.lock')  # the library thumbnail thread writes the partial concurrently
EXPORT_STAGES = ('gem_rig', 'fbx')


def read_json(path):
    try:
        data = Path(path).read_text(encoding='utf-8')
        result = json.loads(data)
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path, data):
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.tmp',
                                         prefix='.' + path.stem + '-', dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def source_identity(path):
    path = Path(path).resolve()
    stat = path.stat()
    return {'path': str(path), 'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns}


def content_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def validate_source(job):
    identity = read_json(Path(job) / 'source.json')
    if not identity.get('path'):
        raise ValueError('The source video record is missing. Analyze the video again.')
    try:
        current = source_identity(identity['path'])
    except OSError:
        raise ValueError('The source video file is missing. Use Find source video.') from None
    if any(current.get(key) != identity.get(key) for key in ('path', 'size', 'mtime_ns')):
        raise ValueError('The source video changed after the analysis. Start a new analysis of this video.')
    return identity


def analysis_backend(record):
    if record.get('backend'):
        return record['backend']
    return read_json(Path(record['job']) / 'inference.json').get('backend', SAM_BACKEND)


def preview_file(record):
    return Path(record['job']) / ('preview.npz' if analysis_backend(record) == GEM_BACKEND else 'raw.npz')


def has_analysis(record):
    job = Path(record['job'])
    files = ('preview.npz', 'gem/gem_prediction.pt', 'inference.json', 'source.json') if analysis_backend(record) == GEM_BACKEND else ('raw.npz', 'inference.json', 'source.json')
    present = record.get('analysis_valid', True) and all((job / name).is_file() for name in files)
    if present and record.get('tracking_required'):
        metadata = read_json(job / 'inference.json')
        inputs = read_json(job / 'gem/input.json')
        target = read_json(job / 'person-target.json')
        tracking = read_json(job / 'person-tracking.json')
        present = bool(target.get('target_id') and inputs.get('input_id') and
            metadata.get('input_id') == inputs['input_id'] and
            metadata.get('target_id') == target['target_id'] == tracking.get('target_id') and
            metadata.get('tracking_id') == tracking.get('tracking_id'))
    return present


def source_problem(record):
    source = record.get('source')
    if not source or not Path(source).is_file():
        return 'missing' if source else None
    identity = read_json(Path(record['job']) / 'source.json')
    if not identity:
        return None
    try:
        current = source_identity(source)
    except OSError:
        return 'missing'
    if any(current.get(key) != identity.get(key) for key in ('path', 'size', 'mtime_ns')):
        return 'changed'
    return None


def effective_state(record, active_job=None):
    if active_job and Path(record['job']) == Path(active_job) and record['state'] in ACTIVE_STATES:
        return record['state']
    problem = source_problem(record)
    if problem:
        return problem
    state = record['state']
    if state in ACTIVE_STATES:
        # An interrupted app cannot tell whether the last stage actually finished.
        return 'ready' if has_analysis(record) else 'incomplete'
    if state == 'ready' and not has_analysis(record):
        return 'incomplete'
    return state


def state_label(record, active_job=None):
    state = effective_state(record, active_job)
    if state == 'missing':
        return 'Source video missing'
    if state == 'changed':
        return 'Source video changed'
    text = STATE_LABELS.get(state, 'Needs analysis')
    if state in ('failed', 'cancelled') and record.get('stage') in EXPORT_STAGES and has_analysis(record):
        return ('Save failed' if state == 'failed' else 'Save cancelled') + ' · analyzed'
    return text


def read_record(job):
    job = Path(job).resolve()
    saved = read_json(job / 'job.json')
    source = read_json(job / 'source.json')
    download = read_json(job / 'download.json')
    if not saved and not source and not download:
        return None
    try:
        created = datetime.strptime(job.name[:15], '%Y%m%d-%H%M%S').timestamp()
    except ValueError:
        created = job.stat().st_ctime
    source_path = source.get('path') or saved.get('source') or download.get('video')
    if source_path is not None and not isinstance(source_path, str):
        source_path = None
    record = {'version': 1, 'job': str(job), 'created_at': created,
              'kind': download.get('kind', 'file'), 'url': download.get('url'),
              'source': source_path, 'title': download.get('title') or (Path(source_path).name if source_path else job.name),
              'state': 'incomplete', 'stage': None, 'error': '', 'last_export': None}
    if saved:
        record.update(saved)
        record['job'] = str(job)
        record['source'] = source_path
    elif has_analysis(record):
        record['state'] = 'ready'
    if not isinstance(record.get('kind'), str) or record['kind'] not in KIND_LABELS:
        record['kind'] = 'file'
    if not isinstance(record.get('state'), str) or record['state'] not in STATE_LABELS:
        record['state'] = 'incomplete'
    try:
        datetime.fromtimestamp(record['created_at'])
    except (TypeError, ValueError, OverflowError, OSError):
        record['created_at'] = created
    for key in ('url', 'stage', 'last_export'):
        if not isinstance(record.get(key), str):
            record[key] = None
    if not isinstance(record.get('error'), str):
        record['error'] = ''
    if not isinstance(record.get('analysis_valid', True), bool):
        record['analysis_valid'] = True
    record['title'] = str(record.get('title') or job.name)
    return record


class HistoryStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def scan(self):
        records = []
        for folder in self.root.iterdir():
            if not folder.is_dir() or folder.is_symlink():
                continue
            try:
                record = read_record(folder)
                if record:
                    records.append(record)
            except OSError:
                continue
        return sorted(records, key=lambda r: (r['created_at'], r['job']), reverse=True)

    def register(self, job, *, source=None, url=None, kind='file', title=None, backend=GEM_BACKEND):
        record = {'version': 1, 'job': str(Path(job).resolve()), 'created_at': time.time(),
                  'kind': kind, 'source': str(source) if source else None, 'url': url,
                  'title': title or (Path(source).name if source else 'YouTube video' if kind == 'youtube' else 'URL video'),
                  'state': 'registered', 'stage': None, 'error': '', 'last_export': None,
                  'backend': backend, 'postprocess': False, 'export_space': self.default_export_space()}
        write_json(Path(job) / 'job.json', record)
        return record

    def update(self, job, **changes):
        with job_lock(job):
            record = read_record(job)
            if record is None:
                return None
            record.update(changes, updated_at=time.time())
            write_json(Path(job) / 'job.json', record)
            return record

    def delete(self, job):
        """Remove one job folder. The source video it points to and exported FBX files are kept."""
        path = Path(job)
        if path.is_symlink() or not path.is_dir() or path.resolve().parent != self.root:
            raise ValueError("This isn't an analysis record that can be deleted.")
        job = path.resolve()
        # Windows keeps .worker.lock open while locked: empty the folder under the
        # lock so a running worker blocks deletion, then remove the folder itself.
        with job_lock(job):
            for child in job.iterdir():
                if child.name == '.worker.lock':
                    continue
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
        shutil.rmtree(job)

    def reset_analysis(self, job):
        """Forget the chosen person and all partial work, so a restart never reuses it."""
        job = Path(job).resolve()
        with job_lock(job):
            for child in job.iterdir():
                if child.name in SETUP_FILES or child.suffix == '.log':
                    continue
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink(missing_ok=True)
        self.update(job, state='awaiting_person', analysis_valid=False, error='')

    def remember(self, job):
        settings = read_json(self.root / 'library.json')
        settings['selected'] = str(Path(job).resolve())
        write_json(self.root / 'library.json', settings)

    def remembered(self):
        return read_json(self.root / 'library.json').get('selected')

    def default_export_space(self):
        space = read_json(self.root / 'library.json').get('export_space')
        return space if space in ('global', 'camera') else GEM_DEFAULT_EXPORT_SPACE

    def set_default_export_space(self, space):
        if space not in ('global', 'camera'):
            raise ValueError('Unsupported GEM-X coordinate space.')
        settings = read_json(self.root / 'library.json')
        settings['export_space'] = space
        write_json(self.root / 'library.json', settings)
