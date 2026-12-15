"""Lightweight identity checks for the separately published corrected variant."""
import json
from pathlib import Path

from .atomic_io import atomic_write
from .history import content_hash, read_json

ROOT = Path(__file__).resolve().parents[1]
METHOD = 'gem-x-official-contact'


def folder(job):
    return Path(job) / 'gem/official-postprocess'


def stamp(path):
    value = Path(path).stat()
    return {'size': value.st_size, 'mtime_ns': value.st_mtime_ns}


def implementation():
    names = ('mocap/gem_postprocess.py', 'mocap/gem_app.py',
             '.deps/GEM-X/gem/pipeline/postprocess.py', '.deps/GEM-X/gem/utils/ccd_ik.py')
    return {name: content_hash(ROOT / name) for name in names}


def inputs(job):
    job = Path(job)
    names = ('gem/gem_prediction.pt', 'gem/input.npz', 'gem/input.json', 'inference.json')
    return {name: stamp(job / name) for name in names}


def ready(job, *, verify_hashes=False):
    """A manifest is committed only after prediction AND preview are complete."""
    try:
        cache = folder(job)
        manifest = read_json(cache / 'ready.json')
        if (manifest.get('schema') != 1 or manifest.get('method') != METHOD
                or manifest.get('inputs') != inputs(job) or manifest.get('implementation') != implementation()):
            return False
        meta = read_json(cache / 'inference.json')
        original = read_json(Path(job) / 'inference.json')
        if (meta.get('postprocess') is not True or meta.get('postprocess_method') != METHOD
                or meta.get('input_id') != original.get('input_id') or meta.get('frames') != original.get('frames')):
            return False
        for name in ('gem_prediction.pt', 'preview.npz', 'inference.json'):
            info = manifest['outputs'][name]
            if stamp(cache / name) != info['stamp']:
                return False
            if verify_hashes and content_hash(cache / name) != info['sha256']:
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def publish(job, source_stamp):
    cache = folder(job)
    if inputs(job) != source_stamp:
        raise ValueError('The source analysis changed during refinement. Reload the result.')
    manifest = {'schema': 1, 'method': METHOD, 'inputs': source_stamp, 'implementation': implementation(),
                'outputs': {name: {'stamp': stamp(cache / name), 'sha256': content_hash(cache / name)}
                            for name in ('gem_prediction.pt', 'preview.npz', 'inference.json')}}
    atomic_write(cache / 'ready.json', lambda stream: stream.write(json.dumps(manifest).encode('utf-8')))


def require_ready(job, *, verify_hashes=False):
    if not ready(job, verify_hashes=verify_hashes):
        raise ValueError('The GEM-X refinement result must be rebuilt. Turn GEM-X refinement off and back on.')
    return folder(job)
